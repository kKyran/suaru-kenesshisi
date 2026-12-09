"""Checks that the service builds the same features and FAO-56 values as training.

Compares ndvi-service/soil_moisture.py with train.build_samples on cached data, for every
horizon, several sites and many forecast origins. Exits with 1 on any mismatch.

    .venv/Scripts/python check_parity.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent / "ndvi-service"))
import soil_moisture  # noqa: E402

from data import load_all  # noqa: E402
from train import FEATURES, build_samples, fao56, site_bounds  # noqa: E402

SITES = ("sairam", "kostanay", "kazaly")
YEAR = 2023


def main() -> int:
    data = load_all()
    bounds = site_bounds(data)
    worst = 0.0
    checked = 0
    for h in range(1, soil_moisture.meta()["max_horizon"] + 1):
        samples = build_samples(data, bounds, h)
        params = soil_moisture.meta()["fao56"][str(h)]
        for site in SITES:
            g = data[(data.site == site) & (data.index.year == YEAR)].sort_index()
            rows = samples[(samples.site == site) & (samples.index.year == YEAR)]
            for anchor in rows.index[::17]:
                expected = rows.loc[anchor]
                got = soil_moisture.features(
                    g, g, anchor, h, expected.lat, expected.lon, expected.elevation, expected.fc, expected.wp)
                diff = max(abs(float(got[f]) - float(expected[f])) for f in FEATURES)
                one = expected.to_frame().T
                diff = max(diff, abs(
                    soil_moisture.fao56(got, h, params["kc"], params["p"])
                    - float(fao56(one.astype({c: float for c in one.columns if c != "site"}), h,
                                  params["kc"], params["p"])[0])))
                worst = max(worst, diff)
                checked += 1
    print(f"{checked} тексерілді, ең үлкен айырма: {worst:.2e}")
    return 0 if worst < 1e-9 else 1


if __name__ == "__main__":
    raise SystemExit(main())
