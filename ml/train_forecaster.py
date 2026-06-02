"""train_forecaster.py — train a next-hour pollution forecaster.

Reads mart_aqi_features from Athena, splits chronologically, trains a
gradient-boosting regression on PM2.5, evaluates against a naive baseline,
and saves the model to ml/artifacts/.

Run locally:
    set -a; source .env; set +a
    python3 ml/train_forecaster.py
"""

import os
import sys
from pathlib import Path

import awswrangler as wr
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

# ---------- Config ----------
BUCKET = os.environ["AIRCAST_S3_BUCKET"]
DATABASE = "aircast_dbt_marts"
TARGET_PARAMETER = "pm25"     # train on PM2.5 only for now (most actionable)
TEST_FRACTION = 0.2           # last 20% of rows per city held out for evaluation
MIN_TRAIN_ROWS = 3            # bail out if we have less than this (set low for demo)

# Minimal feature set — works from row 2 of each (city, parameter) series.
# Once EventBridge has run for 24+ hours, expand to include lag_2h, lag_3h,
# rolling_avg_6h, rolling_std_6h for richer signal.
FEATURE_COLS = [
    "value",            # current value
    "value_lag_1h",     # value 1 hour ago
    "hour_of_day",      # daily cycle
    "day_of_week",      # weekly cycle
]
TARGET_COL = "target_next_hour"

OUTPUT_DIR = Path("ml/artifacts")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ---------- Load ----------

def load_features() -> pd.DataFrame:
    """Pull the features mart into a pandas DataFrame via Athena."""
    sql = f"""
        SELECT
            city,
            parameter,
            hour_utc,
            value,
            value_lag_1h,
            value_lag_2h,
            value_lag_3h,
            value_rolling_avg_6h,
            value_rolling_std_6h,
            hour_of_day,
            day_of_week,
            target_next_hour
        FROM {DATABASE}.mart_aqi_features
        WHERE parameter = '{TARGET_PARAMETER}'
        ORDER BY city, hour_utc
    """
    print(f"Loading features from Athena ({DATABASE}.mart_aqi_features, parameter={TARGET_PARAMETER})…")
    df = wr.athena.read_sql_query(
        sql=sql,
        database=DATABASE,
        s3_output=f"s3://{BUCKET}/athena-results/",
        ctas_approach=False,
    )
    print(f"  → {len(df)} rows, {df['city'].nunique()} cities")
    return df


# ---------- Split ----------

def chronological_split(df: pd.DataFrame, test_fraction: float):
    """Split each city's data chronologically — train on early, test on late."""
    df = df.sort_values(["city", "hour_utc"]).reset_index(drop=True)

    train_frames, test_frames = [], []
    for city, group in df.groupby("city"):
        cutoff = int(len(group) * (1 - test_fraction))
        if cutoff < 2:
            print(f"  ⚠️  {city}: only {len(group)} rows — keeping all for train, skipping test")
            train_frames.append(group)
            continue
        train_frames.append(group.iloc[:cutoff])
        test_frames.append(group.iloc[cutoff:])

    train = pd.concat(train_frames, ignore_index=True) if train_frames else pd.DataFrame()
    test = pd.concat(test_frames, ignore_index=True) if test_frames else pd.DataFrame()
    return train, test


# ---------- Features / target prep ----------

def prepare_xy(df: pd.DataFrame):
    """Drop rows with any NaN in features or target."""
    if df.empty:
        return pd.DataFrame(), pd.Series(dtype=float)
    clean = df.dropna(subset=FEATURE_COLS + [TARGET_COL])
    X = clean[FEATURE_COLS].astype(float)
    y = clean[TARGET_COL].astype(float)
    return X, y


# ---------- Baseline ----------

def evaluate_baseline(test: pd.DataFrame):
    """Naive baseline: next-hour value == current value. The bar to beat."""
    if test.empty:
        return float("nan"), float("nan")
    clean = test.dropna(subset=["value", TARGET_COL])
    if len(clean) == 0:
        return float("nan"), float("nan")
    y_true = clean[TARGET_COL]
    y_pred = clean["value"]
    mae = mean_absolute_error(y_true, y_pred)
    rmse = np.sqrt(mean_squared_error(y_true, y_pred))
    return mae, rmse


# ---------- Train + evaluate ----------

def train_and_evaluate(train: pd.DataFrame, test: pd.DataFrame):
    X_train, y_train = prepare_xy(train)
    X_test, y_test = prepare_xy(test)

    print(f"\nTraining rows: {len(X_train)}")

    if len(X_train) < MIN_TRAIN_ROWS:
        print(f"\n⚠️  Only {len(X_train)} usable rows (need ≥{MIN_TRAIN_ROWS}).")
        print(f"    The pipeline works — just waiting for EventBridge to accumulate hourly buckets.")
        print(f"    Try again in a few hours once dbt rebuilds the features mart.")
        if not train.empty:
            print(f"    Diagnostic info:")
            print(f"      - Distinct cities in features: {train['city'].nunique()}")
            print(f"      - Earliest hour_utc:           {train['hour_utc'].min()}")
            print(f"      - Latest hour_utc:             {train['hour_utc'].max()}")
        return None

    # The model: gradient boosting. Decent default for tabular + small data.
    model = GradientBoostingRegressor(
        n_estimators=100,
        max_depth=3,
        learning_rate=0.05,
        random_state=42,
    )
    model.fit(X_train, y_train)
    print("✅ Model trained")

    # Baseline
    baseline_mae, baseline_rmse = evaluate_baseline(test)

    # Model evaluation
    if X_test is None or len(X_test) == 0:
        print("\n⚠️  Not enough data for a real test split — reporting train-set metrics only.")
        y_pred_train = model.predict(X_train)
        train_mae = mean_absolute_error(y_train, y_pred_train)
        train_rmse = np.sqrt(mean_squared_error(y_train, y_pred_train))
        print(f"\n  Train MAE:  {train_mae:.3f} µg/m³")
        print(f"  Train RMSE: {train_rmse:.3f} µg/m³")
        print(f"  (no held-out test — interpret cautiously)")
    else:
        y_pred = model.predict(X_test)
        model_mae = mean_absolute_error(y_test, y_pred)
        model_rmse = np.sqrt(mean_squared_error(y_test, y_pred))

        print("\n--- Evaluation (held-out test set) ---")
        print(f"  Test rows:     {len(X_test)}")
        print(f"  Baseline MAE:  {baseline_mae:.3f}  RMSE: {baseline_rmse:.3f}  (naive: next = current)")
        print(f"  Model MAE:     {model_mae:.3f}  RMSE: {model_rmse:.3f}")

        if not np.isnan(baseline_mae) and baseline_mae > 0:
            improvement = (baseline_mae - model_mae) / baseline_mae * 100
            verdict = "✅ beats" if improvement > 0 else "❌ worse than"
            print(f"  → Model {verdict} baseline by {abs(improvement):.1f}% on MAE")

    # Feature importance
    print("\n--- Feature importance ---")
    importances = sorted(zip(FEATURE_COLS, model.feature_importances_), key=lambda x: -x[1])
    for feat, imp in importances:
        bar = "█" * int(imp * 40)
        print(f"  {feat:24s} {imp:.3f}  {bar}")

    return model


# ---------- Persist ----------

def save_model(model):
    import joblib
    path = OUTPUT_DIR / f"forecaster_{TARGET_PARAMETER}.pkl"
    joblib.dump(model, path)
    print(f"\n✅ Saved model to {path} ({path.stat().st_size:,} bytes)")


# ---------- Main ----------

def main():
    df = load_features()
    if df.empty:
        sys.exit("❌ No features available. Has the EventBridge rule been collecting? "
                 "Have you run `dbt build` recently?")

    train, test = chronological_split(df, TEST_FRACTION)
    print(f"\nSplit: {len(train)} train rows, {len(test)} test rows")

    model = train_and_evaluate(train, test)
    if model is not None:
        save_model(model)


if __name__ == "__main__":
    main()