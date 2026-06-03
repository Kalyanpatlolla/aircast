"""app.py — AirCast Streamlit dashboard.

Reads mart_aqi_current and mart_aqi_features from Athena.
Loads the PM2.5 forecaster pkl for next-hour predictions.

Run:
    set -a; source .env; set +a
    streamlit run dashboard/app.py
"""

import os
from pathlib import Path

import awswrangler as wr
import joblib
import numpy as np
import pandas as pd
import streamlit as st

# ── Page config ────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="AirCast — Air Quality Monitor",
    page_icon="🌬️",
    layout="wide",
)

# ── Config ─────────────────────────────────────────────────────────────────────
BUCKET   = os.environ["AIRCAST_S3_BUCKET"]
REGION   = os.environ.get("AWS_DEFAULT_REGION", "us-east-2")
DB_MARTS = "aircast_dbt_marts"
S3_OUT   = f"s3://{BUCKET}/athena-results/"
MODEL_PATH = Path("ml/artifacts/forecaster_pm25.pkl")

AQI_COLORS = {
    "Good":                    "#00e400",
    "Moderate":                "#ffff00",
    "Unhealthy for Sensitive": "#ff7e00",
    "Unhealthy":               "#ff0000",
    "Very Unhealthy":          "#8f3f97",
    "Hazardous":               "#7e0023",
    "N/A":                     "#aaaaaa",
}

# ── Data loaders ───────────────────────────────────────────────────────────────
@st.cache_data(ttl=60)
def load_current() -> pd.DataFrame:
    sql = f"""
        SELECT city, country, parameter, units,
               last_measured_at, value, aqi_category, is_concerning
        FROM {DB_MARTS}.mart_aqi_current
        ORDER BY city, parameter
    """
    return wr.athena.read_sql_query(
        sql=sql, database=DB_MARTS,
        s3_output=S3_OUT, ctas_approach=False,
    )

@st.cache_data(ttl=60)
def load_trend() -> pd.DataFrame:
    sql = f"""
        SELECT city, parameter, hour_utc, value,
               value_lag_1h, hour_of_day, day_of_week
        FROM {DB_MARTS}.mart_aqi_features
        WHERE parameter = 'pm25'
        ORDER BY city, hour_utc
    """
    return wr.athena.read_sql_query(
        sql=sql, database=DB_MARTS,
        s3_output=S3_OUT, ctas_approach=False,
    )

@st.cache_resource
def load_model():
    if MODEL_PATH.exists():
        return joblib.load(MODEL_PATH)
    return None

# ── Helpers ────────────────────────────────────────────────────────────────────
def aqi_badge(category: str) -> str:
    color = AQI_COLORS.get(category, "#aaaaaa")
    return f'<span style="background:{color};padding:2px 10px;border-radius:4px;color:#000;font-weight:bold">{category}</span>'

def forecast_next_hour(model, df_trend: pd.DataFrame, city: str) -> float | None:
    city_df = df_trend[df_trend["city"] == city].sort_values("hour_utc")
    if city_df.empty:
        return None
    last = city_df.iloc[-1]
    features = pd.DataFrame([{
        "value":       last["value"],
        "value_lag_1h": last["value_lag_1h"] if pd.notna(last["value_lag_1h"]) else last["value"],
        "hour_of_day": (last["hour_of_day"] + 1) % 24,
        "day_of_week": last["day_of_week"],
    }])
    return float(model.predict(features)[0])

# ── Main ───────────────────────────────────────────────────────────────────────
st.title("🌬️ AirCast — Near-Real-Time Air Quality Monitor")
st.caption(
    "Data ingested every minute via AWS Lambda + EventBridge → S3 (Parquet) → "
    "dbt (Athena/Glue) → Streamlit. PM2.5 forecast: GradientBoostingRegressor."
)

with st.spinner("Loading data from Athena…"):
    df_current = load_current()
    df_trend   = load_trend()
    model      = load_model()

last_built = df_current["last_measured_at"].max() if not df_current.empty else "—"
st.info(f"📡 Last pipeline run: **{last_built} UTC** · {len(df_current)} sensor readings across {df_current['city'].nunique()} cities")

st.divider()

# ── Section 1: Current AQI cards ───────────────────────────────────────────────
st.subheader("📍 Current Readings by City")

cities = sorted(df_current["city"].unique())
cols = st.columns(len(cities)) if cities else []

for col, city in zip(cols, cities):
    city_df = df_current[df_current["city"] == city]
    pm_row  = city_df[city_df["parameter"] == "pm25"]

    with col:
        st.markdown(f"### {city}")
        if not pm_row.empty:
            row = pm_row.iloc[0]
            val = row["value"]
            cat = row["aqi_category"]
            color = AQI_COLORS.get(cat, "#aaaaaa")
            st.markdown(
                f'<div style="background:{color}22;border-left:4px solid {color};'
                f'padding:12px;border-radius:6px">'
                f'<div style="font-size:2rem;font-weight:bold">{val:.1f} µg/m³</div>'
                f'<div>PM2.5 · {cat}</div></div>',
                unsafe_allow_html=True,
            )
            # Forecast
            if model is not None:
                pred = forecast_next_hour(model, df_trend, city)
                if pred is not None:
                    delta = pred - val
                    arrow = "↑" if delta > 0.5 else ("↓" if delta < -0.5 else "→")
                    st.markdown(
                        f"**Next-hour forecast:** {pred:.1f} µg/m³ {arrow}",
                        unsafe_allow_html=True,
                    )
        else:
            # Show non-PM25 parameters
            for _, row in city_df.iterrows():
                st.markdown(f"**{row['parameter'].upper()}:** {row['value']:.2f} {row['units']}")

st.divider()

# ── Section 2: PM2.5 trend chart ───────────────────────────────────────────────
st.subheader("📈 PM2.5 Hourly Trend")

if df_trend.empty:
    st.warning("No PM2.5 trend data available yet.")
else:
    selected_cities = st.multiselect(
        "Select cities to display:",
        options=sorted(df_trend["city"].unique()),
        default=sorted(df_trend["city"].unique()),
    )
    if selected_cities:
        plot_df = (
            df_trend[df_trend["city"].isin(selected_cities)]
            .pivot_table(index="hour_utc", columns="city", values="value", aggfunc="mean")
            .sort_index()
        )
        st.line_chart(plot_df, height=300)
    else:
        st.info("Select at least one city above.")

st.divider()

# ── Section 3: Raw table ────────────────────────────────────────────────────────
st.subheader("🗃️ All Current Readings")
display_df = df_current[["city", "country", "parameter", "value", "units",
                          "aqi_category", "is_concerning", "last_measured_at"]].copy()
display_df = display_df.sort_values(["city", "parameter"]).reset_index(drop=True)
st.dataframe(display_df, use_container_width=True)

st.divider()
st.caption(
    "AirCast · Built by Kalyan Patlolla · "
    "Stack: OpenAQ v3 → AWS Lambda → S3 (Parquet) → Glue/Athena → dbt → Streamlit"
)