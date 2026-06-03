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
TARGET_PARAMETER = "pm25"
TEST_FRACTION = 0.2
MIN_TRAIN_ROWS = 3

# Only require value + target to be non-null.
# Lag features are allowed to be NaN (first few rows of each series).
REQUIRED_COLS = ["value", "target_next_hour"]
FEATURE_COLS = [
    "value",
    "value_lag_1h",
    "hour_of_day",
    "day_of_week",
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
    test  = pd.concat(test_frames,  ignore_index=True) if test_frames  else pd.DataFrame()
    return train, test


# ---------- Features / target prep ----------

def prepare_xy(df: pd.DataFrame):
    """Drop rows missing value or target; fill lag NaNs with current value."""
    if df.empty:
        return pd.DataFrame(), pd.Series(dtype=float)
    # Only require the columns we absolutely need
    clean = df.dropna(subset=REQUIRED_COLS).copy()
    # Fill missing lags with current value (reasonable cold-start assumption)
    clean["value_lag_1h"] = clean["value_lag_1h"].fillna(clean["value"])
    X = clean[FEATURE_COLS].astype(float)
    y = clean[TARGET_COL].astype(float)
    return X, y


# ---------- Baseline ----------

def evaluate_baseline(test: pd.DataFrame):
    """Naive baseline: next-hour value == current value."""
    if test.empty:
        return float("nan"), float("nan")
    clean = test.dropna(subset=["value", TARGET_COL])
    if len(clean) == 0:
        return float("nan"), float("nan")
    mae  = mean_absolute_error(clean[TARGET_COL], clean["value"])
    rmse = np.sqrt(mean_squared_error(clean[TARGET_COL], clean["value"]))
    return mae, rmse


# ---------- Train + evaluate ----------

def train_and_evaluate(train: pd.DataFrame, test: pd.DataFrame):
    X_train, y_train = prepare_xy(train)
    X_test,  y_test  = prepare_xy(test)

    print(f"\nTraining rows: {len(X_train)}")

    if len(X_train) < MIN_TRAIN_ROWS:
        print(f"\n⚠️  Only {len(X_train)} usable rows (need ≥{MIN_TRAIN_ROWS}).")
        print(f"    Try again after more data accumulates.")
        return None

    model = GradientBoostingRegressor(
        n_estimators=100,
        max_depth=3,
        learning_rate=0.05,
        random_state=42,
    )
    model.fit(X_train, y_train)
    print("✅ Model trained")

    baseline_mae, baseline_rmse = evaluate_baseline(test)

    if X_test is None or len(X_test) == 0:
        print("\n⚠️  No test rows — reporting train metrics only.")
        y_pred_train = model.predict(X_train)
        print(f"  Train MAE:  {mean_absolute_error(y_train, y_pred_train):.3f} µg/m³")
    else:
        y_pred = model.predict(X_test)
        model_mae  = mean_absolute_error(y_test, y_pred)
        model_rmse = np.sqrt(mean_squared_error(y_test, y_pred))

        print("\n--- Evaluation (held-out test set) ---")
        print(f"  Test rows:     {len(X_test)}")
        print(f"  Baseline MAE:  {baseline_mae:.3f}  RMSE: {baseline_rmse:.3f}  (naive: next = current)")
        print(f"  Model MAE:     {model_mae:.3f}  RMSE: {model_rmse:.3f}")

        if not np.isnan(baseline_mae) and baseline_mae > 0:
            improvement = (baseline_mae - model_mae) / baseline_mae * 100
            verdict = "✅ beats" if improvement > 0 else "❌ worse than"
            print(f"  → Model {verdict} baseline by {abs(improvement):.1f}% on MAE")

    print("\n--- Feature importance ---")
    for feat, imp in sorted(zip(FEATURE_COLS, model.feature_importances_), key=lambda x: -x[1]):
        print(f"  {feat:24s} {imp:.3f}  {'█' * int(imp * 40)}")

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
        sys.exit("❌ No features available.")

    train, test = chronological_split(df, TEST_FRACTION)
    print(f"\nSplit: {len(train)} train rows, {len(test)} test rows")

    model = train_and_evaluate(train, test)
    if model is not None:
        save_model(model)


if __name__ == "__main__":
    main()