"""Downloads the training data: daily weather and ERA5-Land soil moisture for sites in Kazakhstan.

Weather is the same Open-Meteo archive (best_match) the app uses. Soil moisture is requested
explicitly from ERA5-Land. One file per site and season is cached in ml/cache/, so the script
can be stopped and re-run; only missing seasons are downloaded.

    .venv/Scripts/python data.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd
import requests

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
CACHE = Path(__file__).parent / "cache"
YEARS = range(2019, 2025)
SEASON = ("03-01", "10-31")  # March gives 30 days of antecedent weather before April

# Irrigated south and the rain-fed grain belt, so the model sees both climates.
SITES = {
    "maktaaral": (40.85, 68.35),
    "shardara": (41.25, 67.97),
    "sairam": (42.30, 69.75),
    "otyrar": (42.85, 68.30),
    "kyzylorda": (44.85, 65.50),
    "zhalagash": (45.08, 64.67),
    "kazaly": (45.76, 62.10),
    "taraz": (42.90, 71.40),
    "shu": (43.60, 73.76),
    "esik": (43.35, 77.40),
    "karatal": (45.00, 78.00),
    "zharkent": (44.17, 80.00),
    "kostanay": (53.20, 63.60),
    "akmola": (51.60, 69.50),
    "petropavl": (54.80, 69.20),
    "pavlodar": (52.30, 76.90),
    "semey": (50.40, 80.20),
    "oskemen": (49.90, 82.60),
    "oral": (51.20, 51.40),
    "aktobe": (50.30, 57.20),
}

WEATHER_VARS = {
    "temperature_2m_max": "t_max",
    "temperature_2m_min": "t_min",
    "precipitation_sum": "precip_mm",
    "et0_fao_evapotranspiration": "et0_mm",
    "wind_speed_10m_mean": "wind10_ms",
    "relative_humidity_2m_min": "rh_min",
}
SOIL_VARS = {
    "soil_moisture_0_to_7cm_mean": "sm_0_7",
    "soil_moisture_7_to_28cm_mean": "sm_7_28",
    "soil_moisture_28_to_100cm_mean": "sm_28_100",
    "soil_moisture_0_to_100cm_mean": "sm_0_100",
}


def _get(params: dict) -> dict:
    for attempt in range(6):
        response = requests.get(ARCHIVE_URL, params=params, timeout=120)
        if response.status_code == 429:  # Open-Meteo minute/hour limit: wait and retry
            wait = 70 * (attempt + 1)
            print(f"  лимит, {wait} с күтемін", flush=True)
            time.sleep(wait)
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError("Open-Meteo rate limit did not clear")


def _daily(lat: float, lon: float, start: str, end: str, variables: dict, model: str | None) -> tuple[pd.DataFrame, float]:
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start,
        "end_date": end,
        "daily": ",".join(variables),
        "wind_speed_unit": "ms",
        "timezone": "Asia/Almaty",
    }
    if model:
        params["models"] = model
    body = _get(params)
    df = pd.DataFrame(body["daily"]).rename(columns=variables)
    df["date"] = pd.to_datetime(df.pop("time"))
    return df.set_index("date"), body["elevation"]


def fetch_season(site: str, year: int) -> pd.DataFrame:
    path = CACHE / f"{site}_{year}.csv"
    if path.exists():
        return pd.read_csv(path, parse_dates=["date"], index_col="date")
    lat, lon = SITES[site]
    start, end = f"{year}-{SEASON[0]}", f"{year}-{SEASON[1]}"
    weather, elevation = _daily(lat, lon, start, end, WEATHER_VARS, None)
    soil, _ = _daily(lat, lon, start, end, SOIL_VARS, "era5_land")
    df = weather.join(soil)
    df.insert(0, "site", site)
    df.insert(1, "lat", lat)
    df.insert(2, "lon", lon)
    df.insert(3, "elevation", elevation)
    missing = df.isna().sum()
    if missing.any():
        raise ValueError(f"{site} {year}: gaps {missing[missing > 0].to_dict()}")
    CACHE.mkdir(exist_ok=True)
    df.to_csv(path)
    return df


def load_all() -> pd.DataFrame:
    frames = []
    for site in SITES:
        for year in YEARS:
            fresh = not (CACHE / f"{site}_{year}.csv").exists()
            frames.append(fetch_season(site, year))
            if fresh:
                print(f"  {site} {year}: жүктелді", flush=True)
                time.sleep(1.0)
    return pd.concat(frames)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    data = load_all()
    print(f"{len(data)} жол, {data.site.nunique()} нүкте, {len(YEARS)} маусым")
