# 🌬️ AirCast — Near-Real-Time Air Quality Pipeline

> **Ingests live pollution data every minute from 5 global cities → transforms via dbt → forecasts PM2.5 → serves an interactive dashboard. Fully serverless on AWS.**

---

## 📸 Dashboard

![AirCast Dashboard](docs/screenshots/dashboard.png)

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        DATA PIPELINE                                │
│                                                                     │
│  OpenAQ v3 API                                                      │
│      │  REST · every 1 min                                          │
│      ▼                                                              │
│  AWS Lambda  ◄──── EventBridge (rate(1 minute))                     │
│  aircast-ingest · Python 3.12 · AWS SDK for Pandas layer            │
│      │  Parquet · partitioned by date                               │
│      ▼                                                              │
│  Amazon S3  ──  aircast-kalyan-9f2x                                 │
│  └── raw/dt=YYYY-MM-DD/HH-MM-SS.parquet   (1,442+ files · 4.9 MB)  │
│      │                                                              │
│      ▼                                                              │
│  AWS Glue Data Catalog  (4 databases)                               │
│      │                                                              │
│      ▼                                                              │
│  Amazon Athena  ◄──── dbt-athena-community                          │
│  ├── stg_readings           view                                    │
│  ├── int_readings_hourly    view                                    │
│  ├── mart_aqi_current       table  ──► Dashboard cards              │
│  └── mart_aqi_features      table  ──► ML training                  │
│      │                                                              │
│      ▼                                                              │
│  GradientBoostingRegressor (scikit-learn)                           │
│  └── ml/artifacts/forecaster_pm25.pkl                               │
│      │                                                              │
│      ▼                                                              │
│  Streamlit Dashboard                                                │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 🛠️ Stack

| Layer | Technology |
|---|---|
| **Ingestion** | AWS Lambda (Python 3.12), EventBridge rate rule, AWS SDK for Pandas |
| **Storage** | Amazon S3 — Parquet, date-partitioned |
| **Catalog** | AWS Glue Data Catalog — 4 databases |
| **Query** | Amazon Athena — workgroup `primary` |
| **Transform** | dbt-core 1.11.11 + dbt-athena-community 1.10.1 |
| **ML** | scikit-learn GradientBoostingRegressor |
| **Dashboard** | Streamlit + awswrangler |
| **IaC** | IAM least-privilege JSON policies, Athena DDL in `infra/` |

---

## 🌍 Cities Monitored

| City | Country | Parameters |
|---|---|---|
| Cincinnati | 🇺🇸 US | PM2.5, PM10, O3, SO2, NO2, CO |
| Delhi | 🇮🇳 IN | PM2.5, PM10, O3, SO2, NO2, CO |
| Mexico City | 🇲🇽 MX | PM2.5, PM10 |
| London | 🇬🇧 GB | O3, SO2, NO2, CO |
| Los Angeles | 🇺🇸 US | *(sensor refresh pending)* |

---

## 🔁 dbt Model DAG

```
stg_readings  (view)
      │
      └──► int_readings_hourly  (view)
                  │
                  ├──► mart_aqi_current    (table)
                  │         latest reading per city/parameter
                  │         AQI category + is_concerning flag
                  │
                  └──► mart_aqi_features   (table)
                            lag_1h / lag_2h / lag_3h
                            rolling_avg_6h / rolling_std_6h
                            hour_of_day / day_of_week
                            target_next_hour  ← ML label
```

**11 dbt tests · all passing · PASS=11 WARN=0 ERROR=0**

---

## 🤖 ML Forecaster

| Item | Value |
|---|---|
| Target | PM2.5 next-hour value (µg/m³) |
| Algorithm | GradientBoostingRegressor |
| Features | current value, 1h lag, hour of day, day of week |
| Train rows | ~63 (12h accumulation at time of training) |
| Baseline MAE | 5.82 µg/m³ (naive: next = current) |
| Note | Performance improves significantly with 7+ days of data |

---

## 📊 AWS Console Screenshots

### Lambda — Function Overview
![Lambda Overview](docs/screenshots/lambda_overview.png)

### Lambda — CloudWatch Metrics
> 77 invocations · avg duration 1.5s · **100% success rate · 0 errors**

![Lambda Metrics](docs/screenshots/lambda_metrics.png)

### Lambda — Async Events
> 77 events received · 0 dropped · 0 delivery failures

![Lambda Async](docs/screenshots/lambda_async.png)

### Lambda — Recent Invocations
![Lambda Logs](docs/screenshots/lambda_logs.png)

### S3 — Partitioned Parquet Files
> `raw/dt=2026-06-02/` — 999+ files, one per minute

![S3 Partitions](docs/screenshots/s3_partitions.png)

### EventBridge — Scheduled Rule
> `aircast-every-1min` · Status: **Enabled** · "Triggers AirCast ingestion Lambda every minute"

![EventBridge Rule](docs/screenshots/eventbridge_rule1.png)

### Glue — Data Catalog Databases
![Glue Databases](docs/screenshots/glue_databases.png)

### Athena — Live Query Results
![Athena Query](docs/screenshots/athena_query.png)

### CloudWatch — AirCast Monitoring Dashboard
![CloudWatch Dashboard](docs/screenshots/cloudwatch_dashboard.png)

---

## 📁 Repo Structure

```
aircast/
├── ingestion/
│   ├── pull_readings.py       # Lambda handler — fetches + writes Parquet
│   ├── discover_sensors.py    # one-time sensor ID discovery per city
│   └── athena_query.py        # local Athena query helper (dev only)
├── aircast_dbt/
│   ├── models/
│   │   ├── staging/           # stg_readings
│   │   ├── intermediate/      # int_readings_hourly
│   │   └── marts/             # mart_aqi_current, mart_aqi_features
│   ├── tests/                 # 11 schema + custom tests
│   └── dbt_project.yml
├── ml/
│   ├── train_forecaster.py    # train + evaluate + save pkl
│   └── artifacts/
│       └── forecaster_pm25.pkl
├── dashboard/
│   └── app.py                 # Streamlit app
├── infra/
│   ├── iam_policy.json        # least-privilege Lambda execution role
│   └── athena_ddl.sql         # raw_readings external table DDL
├── config/
│   └── sensors.json           # sensor IDs for 5 cities
├── docs/
│   └── screenshots/           # all AWS console + dashboard screenshots
├── .env.example               # template — copy to .env, fill values
├── requirements.txt           # main deps (awswrangler, streamlit, sklearn)
└── requirements-dbt.txt       # dbt deps (Python 3.12 venv required)
```

---

## ⚙️ Local Setup

### Prerequisites
- AWS account with IAM user (S3 + Lambda + Glue + Athena permissions)
- OpenAQ API key — free at [openaq.org](https://openaq.org)
- Python 3.12 for dbt (dbt-core does not support Python 3.14+)

### Steps

```bash
# 1. Clone
git clone https://github.com/Kalyanpatlolla/aircast
cd aircast

# 2. Environment
cp .env.example .env
# Edit .env: set AIRCAST_S3_BUCKET, OPENAQ_API_KEY, AWS_DEFAULT_REGION

# 3. Main deps
pip install -r requirements.txt

# 4. dbt venv (Python 3.12 only)
python3.12 -m venv .venv-dbt
source .venv-dbt/bin/activate
pip install -r requirements-dbt.txt

# 5. Build dbt models
cd aircast_dbt && dbt build

# 6. Train forecaster
cd .. && python3 ml/train_forecaster.py

# 7. Launch dashboard
streamlit run dashboard/app.py
```

---

## 🔑 Key Engineering Decisions

| Decision | Rationale |
|---|---|
| Parquet + date partitioning | Athena partition pruning keeps query cost near zero |
| Plain `timestamp` in marts | Glue rejects `timestamp with time zone` in materialized tables |
| Separate `.venv-dbt/` | dbt-core requires Python ≤3.12; Codespace system is 3.14 |
| AWS SDK for Pandas Lambda layer | Provides pyarrow without a custom build step |
| OpenAQ v3 `/locations/{id}/latest` | Correct endpoint; sensor IDs stable per location |

---

* Stack: Python · SQL · AWS · dbt · scikit-learn · Streamlit.*