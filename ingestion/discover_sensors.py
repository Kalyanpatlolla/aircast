"""
discover_sensors.py — one-time lookup of OpenAQ sensor IDs for each AirCast city.

Picks the closest station that has the most sensors measuring pollutants we want.
Freshness is enforced downstream in pull_readings.py (by inspecting measured_at_utc),
NOT here in discovery.
"""

import json
import os
import sys
from pathlib import Path

import requests

OPENAQ_API_KEY = os.environ.get("OPENAQ_API_KEY")
if not OPENAQ_API_KEY:
    sys.exit("ERROR: OPENAQ_API_KEY env var is empty.")

BASE_URL = "https://api.openaq.org/v3"
HEADERS = {"X-API-Key": OPENAQ_API_KEY}
MAX_RADIUS_METERS = 25_000   # OpenAQ caps; 25 km is a safe value

CITIES = [
    {"name": "Cincinnati",  "country": "US", "lat": 39.1031, "lng": -84.5120},
    {"name": "Los Angeles", "country": "US", "lat": 34.0522, "lng": -118.2437},
    {"name": "Delhi",       "country": "IN", "lat": 28.6139, "lng":   77.2090},
    {"name": "London",      "country": "GB", "lat": 51.5074, "lng":   -0.1278},
    {"name": "Mexico City", "country": "MX", "lat": 19.4326, "lng":  -99.1332},
]

WANTED_PARAMS = {"pm25", "pm10", "o3", "no2", "so2", "co"}


def fetch_locations_near(lat: float, lng: float) -> list[dict]:
    resp = requests.get(
        f"{BASE_URL}/locations",
        headers=HEADERS,
        params={
            "coordinates": f"{lat},{lng}",
            "radius": MAX_RADIUS_METERS,
            "limit": 50,
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json().get("results", [])


def relevant_sensors(station: dict) -> list[dict]:
    """Sensors at this station that measure pollutants we care about."""
    out = []
    for sensor in station.get("sensors", []):
        param = sensor.get("parameter", {})
        if param.get("name") in WANTED_PARAMS:
            out.append({
                "sensor_id": sensor["id"],
                "parameter": param["name"],
                "units":     param.get("units"),
            })
    return out


def pick_best_station(stations: list[dict]) -> tuple[dict, list[dict]] | None:
    """Pick the fixed-monitor station with the most relevant sensors."""
    best = None
    best_sensors: list[dict] = []
    for station in stations:
        if station.get("isMobile"):
            continue
        sensors = relevant_sensors(station)
        if len(sensors) > len(best_sensors):
            best, best_sensors = station, sensors
    return (best, best_sensors) if best else None


def discover():
    config = {"cities": []}

    for city in CITIES:
        print(f"--- {city['name']}, {city['country']} ---")
        stations = fetch_locations_near(city["lat"], city["lng"])
        print(f"  Found {len(stations)} stations within {MAX_RADIUS_METERS/1000:.0f} km")

        picked = pick_best_station(stations)
        if not picked:
            print(f"  ⚠️  No suitable station found, skipping.\n")
            continue

        station, sensors = picked
        print(f"  ✓ Picked: {station['name']} (location_id={station['id']}, "
              f"{len(sensors)} relevant sensors)")
        for s in sensors:
            print(f"     - sensor {s['sensor_id']}: {s['parameter']} ({s['units']})")

        config["cities"].append({
            "city":          city["name"],
            "country":       city["country"],
            "lat":           city["lat"],
            "lng":           city["lng"],
            "location_id":   station["id"],
            "location_name": station["name"],
            "sensors":       sensors,
        })
        print()

    out_path = Path("config/sensors.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(config, indent=2))
    print(f"✅ Wrote {out_path}  ({len(config['cities'])} cities)")


if __name__ == "__main__":
    discover()