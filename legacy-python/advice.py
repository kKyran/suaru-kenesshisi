"""Seven-day irrigation advice from the water balance and weather forecast."""
from __future__ import annotations

import numpy as np
import pandas as pd

from irrigation_prototype import ARCHIVE_URL, Crop, Soil, fetch_weather, simulate

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_SAFE_LAG_DAYS = 7
HORIZON_DAYS = 7
RAIN_WINDOW_DAYS = 3
MIN_POSTPONE_RAIN_MM = 10.0


def load_weather(
    lat: float, lon: float, start: pd.Timestamp, stop: pd.Timestamp, today: pd.Timestamp
) -> pd.DataFrame:
    """Reanalysis for settled days, forecast model for recent and future days."""
    archive_end = today - pd.Timedelta(days=ARCHIVE_SAFE_LAG_DAYS)
    parts = []
    if start <= archive_end:
        parts.append(fetch_weather(lat, lon, start, min(stop, archive_end), ARCHIVE_URL))
    if stop > archive_end:
        forecast_start = max(start, archive_end + pd.Timedelta(days=1))
        parts.append(fetch_weather(lat, lon, forecast_start, stop, FORECAST_URL))
    weather = pd.concat(parts).sort_index()
    expected = pd.date_range(start, stop, freq="D")
    if not weather.index.equals(expected):
        raise ValueError("Weather series is not continuous")
    return weather


def filled_season(weather: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Full-season frame for Kc adjustment; unseen wind and humidity use the observed mean."""
    season = weather.reindex(pd.date_range(start, end, freq="D"))
    for column in ("wind10_ms", "rh_min"):
        season[column] = season[column].fillna(weather[column].mean())
    return season


def _message(action: str, due: pd.Timestamp | None, days: int, rain_mm: float) -> tuple[str, str]:
    if action == "stop":
        return "Суару кезеңі аяқталды", "Жинауға жақын кезеңде суару ұсынылмайды."
    if action == "wait":
        return "Суарудың қажеті жоқ", "Алдағы 7 күнде топырақ ылғалы жеткілікті болады деп есептелді."
    if action == "postpone":
        return (
            "Суаруды кейінге қалдырыңыз",
            f"Жақын күндері шамамен {rain_mm:.0f} мм жауын күтіледі. Жауыннан кейін кеңесті қайта тексеріңіз.",
        )
    if action == "today":
        return "Бүгін суарыңыз", "Топырақтағы су тапшылығы суару шегіне жетті."
    if action == "tomorrow":
        return "Ертең суарыңыз", "Су тапшылығы ертең суару шегіне жетеді."
    return f"{days} күннен кейін суарыңыз", f"Су тапшылығы {due:%d.%m} күні суару шегіне жетеді."


def advise(
    weather: pd.DataFrame,
    season_kc: pd.Series,
    crop: Crop,
    soil: Soil,
    as_of: pd.Timestamp,
    irrigation_log: dict[pd.Timestamp, float | None] | None,
    efficiency: float,
    area_ha: float,
) -> dict:
    start = weather.index[0]
    last_day = min(as_of + pd.Timedelta(days=HORIZON_DAYS - 1), weather.index[-1])
    horizon = weather.loc[:last_day]
    today_index = horizon.index.get_loc(as_of)
    log = None
    if irrigation_log is not None:
        log = {day: amount for day, amount in irrigation_log.items() if day <= as_of}

    frame = simulate(
        horizon,
        crop,
        soil,
        kc=season_kc.loc[horizon.index].to_numpy(),
        auto_until=today_index - 1 if log is None else -1,
        irrigation_log=log,
    )
    upcoming = frame.iloc[today_index:]
    now = upcoming.iloc[0]
    last_allowed = start + pd.Timedelta(days=sum(crop.stages_days) - crop.irrigation_cutoff_days - 1)
    candidates = upcoming[(upcoming.depletion_mm >= upcoming.raw_mm) & (upcoming.index <= last_allowed)]

    due = None
    rain_mm = 0.0
    if as_of > last_allowed:
        action = "stop"
    elif candidates.empty:
        action = "wait"
    else:
        due = candidates.index[0]
        days = (due - as_of).days
        action = "today" if days == 0 else "tomorrow" if days == 1 else "in_days"
        window = upcoming.loc[due : due + pd.Timedelta(days=RAIN_WINDOW_DAYS - 1)]
        rain_mm = float(window.effective_rain_mm.sum())
        deficit = float(upcoming.loc[due, "depletion_mm"])
        stressed = float(upcoming.loc[due, "ks"]) < 0.8
        if days <= 2 and not stressed and rain_mm >= max(MIN_POSTPONE_RAIN_MM, 0.5 * deficit):
            action = "postpone"

    days_until = (due - as_of).days if due is not None else 0
    title, detail = _message(action, due, days_until, rain_mm)
    recommend = action in {"today", "tomorrow", "in_days"}
    net = float(upcoming.loc[due, "depletion_mm"]) if recommend else 0.0
    gross = net / efficiency * 10
    return {
        "action": action,
        "title": title,
        "detail": detail,
        "due_date": due.date().isoformat() if recommend else None,
        "net_mm": round(net),
        "gross_m3_ha": round(gross),
        "gross_m3_field": round(gross * area_ha),
        "depletion_mm": round(float(now.depletion_mm), 1),
        "raw_mm": round(float(now.raw_mm), 1),
        "taw_mm": round(float(now.taw_mm), 1),
        "water_used_pct": int(np.clip(round(float(now.depletion_mm) / float(now.raw_mm) * 100), 0, 999)),
        "days": [
            {
                "date": day.date().isoformat(),
                "rain_mm": round(float(row.precip_mm), 1),
                "et0_mm": round(float(row.et0_mm), 1),
                "etc_mm": round(float(row.etc_mm), 1),
                "depletion_mm": round(float(row.depletion_mm), 1),
                "raw_mm": round(float(row.raw_mm), 1),
            }
            for day, row in upcoming.iterrows()
        ],
    }
