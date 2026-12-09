"""Root-zone soil-moisture forecast (ERA5-Land, 0-100 cm) with the models trained in ml/.

ERA5-Land reaches Open-Meteo about a week late, so the forecast starts on the last day
that has ERA5-Land data (the anchor) and runs to six days after the advice date. Every
target day gets the model for its own horizon (days after the anchor). The features
must match ml/train.py build_samples exactly; ml/check_parity.py verifies that.

ERA5-Land models rain-fed soil: it does not know about irrigation. The result describes
the natural moisture of the area, not of an irrigated field.
"""
from __future__ import annotations

import json
import math
import os
import threading
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import requests

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_SAFE_LAG_DAYS = 7  # same split as the backend's WeatherClient
FORECAST_DAYS_AFTER = 6
HISTORY_DAYS = 21
MAX_ANCHOR_AGE_DAYS = 14
MODELS = Path(os.environ.get("SOIL_MODEL_DIR", Path(__file__).parent / "models"))
CACHE = Path(os.environ.get("SOIL_CACHE_DIR", Path(__file__).parent.parent / "data" / "soil_cache"))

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
_bounds_lock = threading.Lock()


@lru_cache(maxsize=1)
def meta() -> dict:
    return json.loads((MODELS / "soil_meta.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def model(h: int):
    return joblib.load(MODELS / f"soil_gbm_h{h}.joblib")


def _daily(url: str, lat: float, lon: float, start: date, end: date, variables: dict,
           model_name: str | None = None) -> tuple[pd.DataFrame, float]:
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": ",".join(variables),
        "wind_speed_unit": "ms",
        "timezone": "Asia/Almaty",
    }
    if model_name:
        params["models"] = model_name
    response = requests.get(url, params=params, timeout=60)
    response.raise_for_status()
    body = response.json()
    df = pd.DataFrame(body["daily"]).rename(columns=variables)
    df["date"] = pd.to_datetime(df.pop("time"))
    return df.set_index("date"), float(body["elevation"])


def _weather(lat: float, lon: float, start: date, end: date, today: date) -> tuple[pd.DataFrame, float]:
    """Reanalysis for settled days, forecast model for recent and future days."""
    archive_end = today - timedelta(days=ARCHIVE_SAFE_LAG_DAYS)
    parts, elevation = [], math.nan
    if start <= archive_end:
        frame, elevation = _daily(ARCHIVE_URL, lat, lon, start, min(end, archive_end), WEATHER_VARS)
        parts.append(frame)
    if end > archive_end:
        frame, elevation = _daily(FORECAST_URL, lat, lon, max(start, archive_end + timedelta(days=1)), end,
                                  WEATHER_VARS)
        parts.append(frame)
    weather = pd.concat(parts).sort_index()
    if not weather.index.equals(pd.date_range(start, end, freq="D")) or weather.isna().any().any():
        raise ValueError("Weather series has gaps")
    return weather, elevation


def _bounds(lat: float, lon: float) -> tuple[float, float]:
    """Field-capacity and wilting-point proxies: ERA5-Land percentiles of the training years."""
    key = f"{lat:.1f},{lon:.1f}"  # ERA5-Land grid is about 0.1 degree
    path = CACHE / "soil_bounds.json"
    with _bounds_lock:
        stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if key in stored:
            return stored[key]["fc"], stored[key]["wp"]
    m = meta()
    first, last = m["bounds_years"]
    month_to = m["season_months"][1]
    values = []
    for year in range(first, last + 1):
        # Same March-October window the training data used.
        frame, _ = _daily(ARCHIVE_URL, lat, lon, date(year, 3, 1), date(year, month_to, 31),
                          {"soil_moisture_0_to_100cm_mean": "sm_0_100"}, "era5_land")
        values.append(frame.sm_0_100)
    series = pd.concat(values).dropna()
    if len(series) < 300:
        raise ValueError("Not enough ERA5-Land history for this location")
    fc = float(series.quantile(m["bounds_quantiles"]["fc"]))
    wp = float(series.quantile(m["bounds_quantiles"]["wp"]))
    with _bounds_lock:
        stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        stored[key] = {"fc": fc, "wp": wp}
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(stored, indent=1), encoding="utf-8")
    return fc, wp


def features(soil: pd.DataFrame, weather: pd.DataFrame, anchor: pd.Timestamp, h: int, lat: float, lon: float,
             elevation: float, fc: float, wp: float) -> dict:
    """Feature row for a forecast from `anchor` to `anchor + h`, as in ml/train.py build_samples."""
    theta = soil.sm_0_100
    past = weather.loc[:anchor]
    ahead = weather.loc[anchor + pd.Timedelta(days=1): anchor + pd.Timedelta(days=h)]
    if len(past) < 30 or len(ahead) != h:
        raise ValueError("Weather window is incomplete")
    doy = anchor.day_of_year
    row = {
        "lat": lat, "lon": lon, "elevation": elevation, "fc": fc, "wp": wp,
        "sm_0_7": soil.sm_0_7[anchor], "sm_7_28": soil.sm_7_28[anchor], "sm_28_100": soil.sm_28_100[anchor],
        "sm_0_100": theta[anchor], "rel_wetness": (theta[anchor] - wp) / (fc - wp),
        "trend3": theta[anchor] - theta[anchor - pd.Timedelta(days=3)],
        "trend7": theta[anchor] - theta[anchor - pd.Timedelta(days=7)],
        "p_past7": past.precip_mm.iloc[-7:].sum(), "p_past30": past.precip_mm.iloc[-30:].sum(),
        "et0_past7": past.et0_mm.iloc[-7:].sum(), "et0_past30": past.et0_mm.iloc[-30:].sum(),
        "p_fut": ahead.precip_mm.sum(), "et0_fut": ahead.et0_mm.sum(), "pmax_fut": ahead.precip_mm.max(),
        "rain_days_fut": float((ahead.precip_mm >= 1.0).sum()),
        "tmax_fut": ahead.t_max.mean(), "tmin_fut": ahead.t_min.mean(),
        "rh_fut": ahead.rh_min.mean(), "wind_fut": ahead.wind10_ms.mean(),
        "doy_sin": math.sin(2 * math.pi * doy / 365.25), "doy_cos": math.cos(2 * math.pi * doy / 365.25),
    }
    for k, (_, day) in enumerate(ahead.iterrows(), start=1):  # daily values for the FAO-56 bucket
        row[f"p_{k}"], row[f"et0_{k}"] = day.precip_mm, day.et0_mm
    return row


def fao56(row: dict, h: int, kc: float, p: float, root_depth_m: float = 1.0) -> float:
    """FAO-56 bucket from ml/train.py: change in depletion added to the actual moisture."""
    taw = 1000 * (row["fc"] - row["wp"]) * root_depth_m
    depletion = min(max(1000 * (row["fc"] - row["sm_0_100"]) * root_depth_m, 0.0), taw)
    start = depletion
    for k in range(1, h + 1):
        rain, et0 = row[f"p_{k}"], row[f"et0_{k}"]
        rain = rain if rain >= 0.2 * et0 else 0.0
        depletion = max(depletion - rain, 0.0)
        ks = min(max((taw - depletion) / ((1 - p) * taw), 0.0), 1.0)
        depletion += min(ks * kc * et0, taw - depletion)
    return row["sm_0_100"] - (depletion - start) / (1000 * root_depth_m)


def forecast(lat: float, lon: float, as_of: date, today: date) -> dict:
    m = meta()
    month_from, month_to = m["season_months"]
    if not month_from <= as_of.month <= month_to:
        return {"status": "out_of_season", "months": [month_from, month_to]}

    latest = min(as_of + timedelta(days=FORECAST_DAYS_AFTER), today)
    loaded, _ = _daily(ARCHIVE_URL, lat, lon, as_of - timedelta(days=45), latest, SOIL_VARS, "era5_land")
    loaded = loaded.dropna()
    # Only data known on the advice date drives the forecast; later days (in a replay) are shown for checking.
    soil = loaded.loc[:pd.Timestamp(as_of)]
    if soil.empty:
        return {"status": "no_data"}
    anchor = soil.index.max()
    if (pd.Timestamp(as_of) - anchor).days > MAX_ANCHOR_AGE_DAYS:
        return {"status": "no_data"}
    if not soil.loc[anchor - pd.Timedelta(days=7):anchor].index.equals(
            pd.date_range(anchor - pd.Timedelta(days=7), anchor, freq="D")):
        return {"status": "no_data"}

    last_target = min(as_of + timedelta(days=FORECAST_DAYS_AFTER), today + timedelta(days=FORECAST_DAYS_AFTER),
                      (anchor + pd.Timedelta(days=m["max_horizon"])).date())
    weather, elevation = _weather(lat, lon, (anchor - pd.Timedelta(days=29)).date(), last_target, today)
    fc, wp = _bounds(lat, lon)

    rows = []
    for h in range(1, (pd.Timestamp(last_target) - anchor).days + 1):
        row = features(soil, weather, anchor, h, lat, lon, elevation, fc, wp)
        frame = pd.DataFrame([row])[m["features"]]
        ml = row["sm_0_100"] + float(model(h).predict(frame)[0])
        params = m["fao56"][str(h)]
        target = anchor + pd.Timedelta(days=h)
        rows.append({
            "date": target.date().isoformat(), "horizon_days": h,
            "ml_mm": round(float(ml) * 1000 * m["root_depth_m"], 1),
            "fao56_mm": round(float(fao56(row, h, params["kc"], params["p"], m["root_depth_m"]))
                              * 1000 * m["root_depth_m"], 1),
            "observed_weather": target.date() <= today,
            "era5_mm": round(float(loaded.sm_0_100[target]) * 1000 * m["root_depth_m"], 1)
            if target in loaded.index else None,
        })

    history = soil.sm_0_100.loc[anchor - pd.Timedelta(days=HISTORY_DAYS - 1):]
    as_of_key = as_of.isoformat()
    at_as_of = next((r["ml_mm"] for r in rows if r["date"] == as_of_key), None)
    if at_as_of is None and anchor.date() == as_of:
        at_as_of = round(float(soil.sm_0_100[anchor]) * 1000, 1)
    scale = 1000 * m["root_depth_m"]
    return {
        "status": "ok",
        "anchor": anchor.date().isoformat(),
        "fc_mm": round(fc * scale, 1),
        "wp_mm": round(wp * scale, 1),
        "as_of_mm": at_as_of,
        "as_of_relative": None if at_as_of is None else round(float(np.clip((at_as_of / scale - wp) / (fc - wp), 0, 1)), 3),
        "history": [{"date": d.date().isoformat(), "mm": round(float(v) * scale, 1)} for d, v in history.items()],
        "forecast": rows,
    }
