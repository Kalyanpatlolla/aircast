"""
pull_readings.py — fetch latest readings for every location in config/sensors.json
using /v3/locations/{id}/latest (one call per city instead of per sensor),
and write them as a Parquet file under data/raw/dt=YYYY-MM-DD/HH-MM-SS.parquet

Drops readings older than FRESHNESS_HOURS — OpenAQ's "latest" can be years stale.

Phase 1B: runs LOCALLY. Phase 1C: same logic, writes to S3. Phase 1D: deployed as Lambda.
"""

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

BASE_URL = "https://api.openaq.org/v3"
HEADERS = {"X-API-Key": OPENAQ_API_KEY}
CONFIG_PATH = Path("config/sensors.json")
OUTPUT_ROOT = Path("data/raw")
FRESHNESS_HOURS = 24  # drop readings older than this; OpenAQ "latest" can be years stale


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        sys.exit(f"ERROR: {CONFIG_PATH} not found. Run discover_sensors.py first.")
    return json.loads(CONFIG_PATH.read_text())


def build_sensor_lookup(config: dict) -> dict[int, dict]:
    """Flatten config into sensor_id -> metadata for fast enrichment."""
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
    """One API call: returns latest reading for every sensor at this location."""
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
    """True if the reading is recent enough to keep."""
    if not measured_at_iso:
        return False
    try:
        measured = datetime.fromisoformat(measured_at_iso.replace("Z", "+00:00"))
    except ValueError:
        return False
    return (now - measured) <= timedelta(hours=max_hours)


def collect_readings(config: dict, ingested_at: datetime) -> list[dict]:
    """Walk every city's location, expand into one row per sensor reading.
    Drops readings whose measured_at_utc is older than FRESHNESS_HOURS."""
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


def write_parquet(rows: list[dict], ingested_at: datetime) -> Path | None:
    """Write rows as Parquet under data/raw/dt=YYYY-MM-DD/HH-MM-SS.parquet.
    Returns None (no crash) if there are no rows."""
    if not rows:
        print("⚠️  No fresh rows this run — skipping file write.")
        return None

    table = pa.Table.from_pylist(rows)

    date_part = ingested_at.strftime("%Y-%m-%d")
    time_part = ingested_at.strftime("%H-%M-%S")
    out_dir = OUTPUT_ROOT / f"dt={date_part}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{time_part}.parquet"

    pq.write_table(table, out_path, compression="snappy")
    return out_path


def main():
    ingested_at = datetime.now(timezone.utc)
    print(f"Ingestion run @ {ingested_at.isoformat()}")

    config = load_config()
    print(f"Polling {len(config['cities'])} locations...\n")

    rows = collect_readings(config, ingested_at)
    print(f"\nCollected {len(rows)} fresh readings")

    out_path = write_parquet(rows, ingested_at)
    if out_path:
        print(f"✅ Wrote {out_path}  ({out_path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()