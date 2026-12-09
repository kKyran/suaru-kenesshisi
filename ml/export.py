"""Trains the production soil-moisture models for the app and writes them to ndvi-service/models/.

ERA5-Land reaches Open-Meteo with a delay of about a week, so the app forecasts from the
last available day up to a week ahead of today: one Gradient Boosting model per horizon,
1..MAX_HORIZON days. Unlike train.py these models use all seasons (2019-2024); the
evaluation in train.py is what shows how well they generalise.

    .venv/Scripts/python export.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib

from data import load_all
from train import FEATURES, build_samples, calibrate_fao, make_models, site_bounds

MAX_HORIZON = 14
DEST = Path(__file__).parent.parent / "ndvi-service" / "models"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    DEST.mkdir(exist_ok=True)
    data = load_all()
    bounds = site_bounds(data)
    fao = {}
    for h in range(1, MAX_HORIZON + 1):
        samples = build_samples(data, bounds, h)
        kc, p = calibrate_fao(samples, h)
        fao[h] = {"kc": float(kc), "p": float(p)}
        model = make_models()["gbm"]
        model.fit(samples[FEATURES], samples.target - samples.sm_0_100)
        joblib.dump(model, DEST / f"soil_gbm_h{h}.joblib", compress=3)
        print(f"h={h}: {len(samples)} жол, FAO-56 Kc={kc}, p={p}", flush=True)
    (DEST / "soil_meta.json").write_text(json.dumps({
        "features": FEATURES, "max_horizon": MAX_HORIZON, "fao56": fao,
        "bounds_years": [2019, 2022], "bounds_quantiles": {"fc": 0.95, "wp": 0.02},
        "season_months": [4, 10], "root_depth_m": 1.0,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
