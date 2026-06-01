"""
pull_readings.py — fetch latest OpenAQ readings and write Parquet to S3 (or local disk).

Dual-mode design:
  - If env var AIRCAST_S3_BUCKET is set → writes to s3://$BUCKET/raw/dt=.../HH-MM-SS.parquet
  - If unset                            → writes to data/raw/dt=.../HH-MM-SS.parquet (local)

Same code runs locally (for fast iteration) and in Lambda (production).

Drops readings older than FRESHNESS_HOURS — OpenAQ "latest" can be years stale.
"""

import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import pyarrow as pa
import pyarrow.parquet as pq

OPENAQ_API_KEY = os.environ.get("OPENAQ_API_KEY")
if not OPENAQ_API_KEY:
    sys.exit("ERROR: OPENAQ_API_KEY env var is empty.")

S3_BUCKET = os.environ.get("AIRCAST_S3_BUCKET")  # if set, write to S3; else local
S3_PREFIX = "raw"

BASE_URL = "https://api.openaq.org/v3"
HEADERS = {"X-API-Key": OPENAQ_API_KEY}
CONFIG_PATH = Path("config/sensors.json")
LOCAL_OUTPUT_ROOT = Path("data/raw")
FRESHNESS_HOURS = 24


# ---------------------------------------------------------------------------
# Config + API helpers (unchanged from last version)
# ---------------------------------------------------------------------------

def load_config() -> dict:
    """Load sensors.json. From S3 if running in Lambda, otherwise from local disk."""
    if S3_BUCKET and os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        # We're inside a Lambda — fetch config from S3
        import boto3
        s3 = boto3.client("s3")
        obj = s3.get_object(Bucket=S3_BUCKET, Key="config/sensors.json")
        return json.loads(obj["Body"].read())
    # Local dev mode — read from disk
    if not CONFIG_PATH.exists():
        sys.exit(f"ERROR: {CONFIG_PATH} not found. Run discover_sensors.py first.")
    return json.loads(CONFIG_PATH.read_text())


def build_sensor_lookup(config: dict) -> dict[int, dict]:
    lookup = {}
    for city in config["cities"]:
        for sensor in city["sensors"]:
            lookup[sensor["sensor_id"]] = {
                "city":          city["city"],
                "country":       city["country"],
                "location_id":   city["location_id"],
                "location_name": city["location_name"],
                "parameter":     sensor["parameter"],
                "units":         sensor["units"],
            }
    return lookup


def fetch_location_latest(location_id: int) -> list[dict]:
    try:
        resp = requests.get(
            f"{BASE_URL}/locations/{location_id}/latest",
            headers=HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json().get("results", [])
    except requests.RequestException as e:
        print(f"  ⚠️  location {location_id}: {e}")
        return []


def is_fresh(measured_at_iso: str | None, now: datetime, max_hours: int) -> bool:
    if not measured_at_iso:
        return False
    try:
        measured = datetime.fromisoformat(measured_at_iso.replace("Z", "+00:00"))
    except ValueError:
        return False
    return (now - measured) <= timedelta(hours=max_hours)


def collect_readings(config: dict, ingested_at: datetime) -> list[dict]:
    sensor_meta = build_sensor_lookup(config)
    rows = []
    dropped_stale = 0

    for city in config["cities"]:
        readings = fetch_location_latest(city["location_id"])
        kept_for_city = 0

        for r in readings:
            sensor_id = r.get("sensorsId")
            meta = sensor_meta.get(sensor_id)
            if not meta:
                continue

            measured_at = r.get("datetime", {}).get("utc")
            if not is_fresh(measured_at, ingested_at, FRESHNESS_HOURS):
                dropped_stale += 1
                continue

            rows.append({
                "city":            meta["city"],
                "country":         meta["country"],
                "location_id":     meta["location_id"],
                "location_name":   meta["location_name"],
                "sensor_id":       sensor_id,
                "parameter":       meta["parameter"],
                "units":           meta["units"],
                "value":           r.get("value"),
                "measured_at_utc": measured_at,
                "ingested_at_utc": ingested_at.isoformat(),
            })
            kept_for_city += 1

        print(f"  {city['city']:13s} → {kept_for_city} fresh readings ({len(readings)} total returned)")

    if dropped_stale:
        print(f"  (dropped {dropped_stale} stale readings older than {FRESHNESS_HOURS}h)")
    return rows


# ---------------------------------------------------------------------------
# Writers — local OR S3, chosen by env var
# ---------------------------------------------------------------------------

def table_to_parquet_bytes(table: pa.Table) -> bytes:
    """Serialize a PyArrow Table to Parquet bytes in memory (no disk involved)."""
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="snappy")
    return buf.getvalue()


def write_local(table: pa.Table, ingested_at: datetime) -> str:
    date_part = ingested_at.strftime("%Y-%m-%d")
    time_part = ingested_at.strftime("%H-%M-%S")
    out_dir = LOCAL_OUTPUT_ROOT / f"dt={date_part}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{time_part}.parquet"
    pq.write_table(table, out_path, compression="snappy")
    return f"{out_path}  ({out_path.stat().st_size:,} bytes)"


def write_s3(table: pa.Table, ingested_at: datetime, bucket: str) -> str:
    # Lazy import — only needed when we actually go to S3
    import boto3

    date_part = ingested_at.strftime("%Y-%m-%d")
    time_part = ingested_at.strftime("%H-%M-%S")
    key = f"{S3_PREFIX}/dt={date_part}/{time_part}.parquet"
    body = table_to_parquet_bytes(table)

    s3 = boto3.client("s3")
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType="application/octet-stream",
    )
    return f"s3://{bucket}/{key}  ({len(body):,} bytes)"


def write_output(rows: list[dict], ingested_at: datetime) -> str | None:
    if not rows:
        print("⚠️  No fresh rows this run — skipping file write.")
        return None

    table = pa.Table.from_pylist(rows)

    if S3_BUCKET:
        return write_s3(table, ingested_at, S3_BUCKET)
    else:
        return write_local(table, ingested_at)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main():
    ingested_at = datetime.now(timezone.utc)
    mode = f"S3 ({S3_BUCKET})" if S3_BUCKET else "local disk"
    print(f"Ingestion run @ {ingested_at.isoformat()}  [mode: {mode}]")

    config = load_config()
    print(f"Polling {len(config['cities'])} locations...\n")

    rows = collect_readings(config, ingested_at)
    print(f"\nCollected {len(rows)} fresh readings")

    location = write_output(rows, ingested_at)
    if location:
        print(f"✅ Wrote {location}")
        
def lambda_handler(event, context):
    """AWS Lambda entry point. Called by EventBridge on a schedule.

    Reuses main() — same code runs locally and in Lambda.
    """
    main()
    return {"statusCode": 200, "body": "ingestion complete"}


if __name__ == "__main__":
    main()