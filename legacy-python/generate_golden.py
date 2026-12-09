"""Writes reference results from the Python engine for the Java parity test."""
import json
import sys
from datetime import date as real_date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import app
from irrigation_prototype import fetch_weather
from satellite import fetch_ndvi

ROOT = Path(__file__).parent.parent


def geom(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))["geometry"]


fields = {
    "user": (geom("field_user.geojson"), "2026-04-05", "2026-10-31", ROOT / "data" / "ndvi_cache"),
    "sample": (geom("field_sample.geojson"), "2026-04-15", "2026-10-11", ROOT / "output"),
}
W, O, meta = {}, {}, {}
for key, (geometry, first, last, cache) in fields.items():
    clean, area, lon, lat = app.validated_geometry(geometry)
    meta[key] = dict(geometry=clean, area_ha=area, lat=lat, lon=lon)
    W[key] = fetch_weather(lat, lon, pd.Timestamp("2026-04-01"), pd.Timestamp("2026-11-15"))
    O[key] = fetch_ndvi(geometry, pd.Timestamp(first), pd.Timestamp(last), cache)

base = dict(crop="alfalfa", sowing="2026-04-05", soil="silt_loam", method="furrow",
            cuts=["2026-06-22"], as_of=None, irrigation_log=[])
cotton = {**base, "crop": "cotton", "sowing": "2026-04-15", "cuts": []}
FINISHED = "2026-11-23"
log = [{"date": "2026-06-10", "gross_m3_ha": 1200.0}, {"date": "2026-07-01", "gross_m3_ha": None}]
days = ["2026-04-05", "2026-05-20", "2026-06-08", "2026-06-10", "2026-07-15", "2026-08-26",
        "2026-09-29", "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-31", "2026-11-20"]
cases = [("user", day, {**base, "as_of": day}, FINISHED) for day in days]
cases += [
    ("user", "log", {**base, "as_of": "2026-07-15", "irrigation_log": log}, FINISHED),
    ("user", "large-log", {**base, "as_of": "2026-05-01",
                           "irrigation_log": [{"date": "2026-04-20", "gross_m3_ha": 4000.0}]}, FINISHED),
    ("user", "two-cuts", {**base, "cuts": ["2026-06-15", "2026-08-01"], "as_of": "2026-08-10"}, FINISHED),
    ("user", "no-cuts", {**base, "cuts": [], "as_of": "2026-07-15"}, FINISHED),
    ("user", "in-progress", dict(base), "2026-08-01"),
    ("user", "few-observations", dict(base), "2026-04-20"),
    ("sample", "cotton", {**cotton, "as_of": "2026-07-15"}, FINISHED),
]
for soil in ("sandy_loam", "loam", "clay_loam"):
    cases.append(("user", soil, {**base, "soil": soil, "as_of": "2026-07-15"}, FINISHED))
for method in ("sprinkler", "drip"):
    cases.append(("sample", f"cotton-{method}", {**cotton, "method": method, "as_of": "2026-08-20"}, FINISHED))

current = {}


class FakeDate(real_date):
    @classmethod
    def today(cls):
        return real_date.fromisoformat(current["today"])


def fake_ndvi(_geometry, start, end, _cache):
    observations = O[current["field"]].loc[start:end]
    if len(observations) < 5:
        raise RuntimeError("Only few clear Sentinel-2 observations")
    return observations


app.date = FakeDate
app.load_weather = lambda _lat, _lon, start, stop, _today: W[current["field"]].loc[start:stop]
app.fetch_ndvi = fake_ndvi

results = []
for field, name, params, today in cases:
    current.update(field=field, today=today)
    full = {**meta[field], **params}
    results.append(dict(name=name, field=field, today=today, params=full, expected=app.compute(full)))

data = dict(
    weather={
        key: [dict(date=d.date().isoformat(), precip=float(r.precip_mm), et0=float(r.et0_mm),
                   wind=float(r.wind10_ms), rh=float(r.rh_min)) for d, r in frame.iterrows()]
        for key, frame in W.items()
    },
    observations={
        key: [dict(date=d.date().isoformat(), ndvi=float(v)) for d, v in frame["ndvi"].items()]
        for key, frame in O.items()
    },
    cases=results,
)
target = ROOT / "backend" / "src" / "test" / "resources" / "golden" / "cases.json"
target.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(len(results), "cases", target.stat().st_size // 1024, "KB")
