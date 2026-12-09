"""Forecasts root-zone soil moisture (ERA5-Land, 0-100 cm) 1, 3 and 7 days ahead and compares
machine learning with the FAO-56 water balance and a no-change baseline.

Task: given today's moisture and the weather of the next h days (in the app this would be the
forecast), predict the moisture on day t+h.

Methods:
  persistence    moisture stays as it is today
  fao56          FAO-56 single-Kc bucket started from today's moisture; Kc and p fitted on train data
  random_forest  scikit-learn RandomForestRegressor
  gbm            scikit-learn HistGradientBoostingRegressor
  gbm_hybrid     gbm that also gets the FAO-56 prediction as a feature

Splits (models never see 2023-2024):
  new_years      train on all sites 2019-2022, test on all sites 2023-2024
  new_sites      5 folds by site: train on the other sites 2019-2022, test on unseen sites 2023-2024

Site wetness bounds (field capacity / wilting point proxies) are percentiles of each site's own
2019-2022 ERA5-Land record; for a new field that history is always available from the archive.

    .venv/Scripts/python train.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupKFold

from data import SITES, load_all

ROOT = Path(__file__).parent
OUT = ROOT / "output"
MODELS = ROOT / "models"
HORIZONS = (1, 3, 7)
TRAIN_YEARS = range(2019, 2023)
TEST_YEARS = range(2023, 2025)
ROOT_DEPTH_M = 1.0  # sm_0_100 is the mean over the top metre
SEED = 42

FEATURES = [
    "lat", "lon", "elevation", "fc", "wp",
    "sm_0_7", "sm_7_28", "sm_28_100", "sm_0_100", "rel_wetness", "trend3", "trend7",
    "p_past7", "p_past30", "et0_past7", "et0_past30",
    "p_fut", "et0_fut", "pmax_fut", "rain_days_fut", "tmax_fut", "tmin_fut", "rh_fut", "wind_fut",
    "doy_sin", "doy_cos",
]
HYBRID_FEATURES = FEATURES + ["fao_delta"]

LABELS = {
    "persistence": "Өзгеріссіз",
    "fao56": "FAO-56",
    "random_forest": "Random Forest",
    "gbm": "Gradient Boosting",
    "gbm_hybrid": "Гибрид (GB + FAO-56)",
}
FEATURE_LABELS = {
    "sm_0_100": "Бүгінгі ылғал 0–100 см", "sm_0_7": "Ылғал 0–7 см", "sm_7_28": "Ылғал 7–28 см",
    "sm_28_100": "Ылғал 28–100 см", "rel_wetness": "Салыстырмалы ылғал", "trend3": "3 күндік өзгеріс",
    "trend7": "7 күндік өзгеріс", "p_fut": "Алдағы жауын", "et0_fut": "Алдағы ET₀", "pmax_fut": "Ең көп тәуліктік жауын",
    "rain_days_fut": "Жауынды күндер", "tmax_fut": "Алдағы T max", "tmin_fut": "Алдағы T min", "rh_fut": "Алдағы RH min",
    "wind_fut": "Алдағы жел", "p_past7": "Өткен 7 күн жауыны", "p_past30": "Өткен 30 күн жауыны",
    "et0_past7": "Өткен 7 күн ET₀", "et0_past30": "Өткен 30 күн ET₀", "doy_sin": "Жыл мезгілі (sin)",
    "doy_cos": "Жыл мезгілі (cos)", "lat": "Ендік", "lon": "Бойлық", "elevation": "Биіктік", "fc": "Ылғал жоғарғы шегі",
    "wp": "Ылғал төменгі шегі", "fao_delta": "FAO-56 болжамы",
}


def site_bounds(data: pd.DataFrame) -> pd.DataFrame:
    """Field-capacity and wilting-point proxies from each site's training years only."""
    train = data[data.index.year.isin(TRAIN_YEARS)]
    grouped = train.groupby("site").sm_0_100
    return pd.DataFrame({"fc": grouped.quantile(0.95), "wp": grouped.quantile(0.02)})


def build_samples(data: pd.DataFrame, bounds: pd.DataFrame, h: int) -> pd.DataFrame:
    """One row per site and forecast origin day, April to October."""
    parts = []
    for (site, _), g in data.groupby(["site", data.index.year]):
        g = g.sort_index()
        f = pd.DataFrame(index=g.index)
        f["site"] = site
        for col in ("lat", "lon", "elevation", "sm_0_7", "sm_7_28", "sm_28_100", "sm_0_100"):
            f[col] = g[col]
        f["fc"], f["wp"] = bounds.loc[site, "fc"], bounds.loc[site, "wp"]
        theta = g.sm_0_100
        f["rel_wetness"] = (theta - f.wp) / (f.fc - f.wp)
        f["trend3"] = theta - theta.shift(3)
        f["trend7"] = theta - theta.shift(7)
        f["p_past7"] = g.precip_mm.rolling(7).sum()
        f["p_past30"] = g.precip_mm.rolling(30).sum()
        f["et0_past7"] = g.et0_mm.rolling(7).sum()
        f["et0_past30"] = g.et0_mm.rolling(30).sum()

        def ahead(series: pd.Series, how: str) -> pd.Series:
            # Aggregate over days t+1 .. t+h, aligned to day t.
            return getattr(series.rolling(h), how)().shift(-h)

        f["p_fut"] = ahead(g.precip_mm, "sum")
        f["et0_fut"] = ahead(g.et0_mm, "sum")
        f["pmax_fut"] = ahead(g.precip_mm, "max")
        f["rain_days_fut"] = ahead((g.precip_mm >= 1.0).astype(float), "sum")
        f["tmax_fut"] = ahead(g.t_max, "mean")
        f["tmin_fut"] = ahead(g.t_min, "mean")
        f["rh_fut"] = ahead(g.rh_min, "mean")
        f["wind_fut"] = ahead(g.wind10_ms, "mean")
        for k in range(1, h + 1):  # daily values for the FAO-56 bucket
            f[f"p_{k}"] = g.precip_mm.shift(-k)
            f[f"et0_{k}"] = g.et0_mm.shift(-k)
        doy = g.index.day_of_year
        f["doy_sin"], f["doy_cos"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)
        f["target"] = theta.shift(-h)
        parts.append(f[f.index.month.isin(range(4, 11))].dropna())
    return pd.concat(parts)


def fao56(samples: pd.DataFrame, h: int, kc: float, p: float) -> np.ndarray:
    """FAO-56 single-Kc bucket (same rules as the app) run h days from today's moisture.

    The bucket's change in depletion is added to today's actual moisture, so the moisture
    clipped to [wp, fc] at the start does not count as forecast error.
    """
    taw = 1000 * (samples.fc - samples.wp).to_numpy() * ROOT_DEPTH_M
    depletion = np.clip(1000 * (samples.fc - samples.sm_0_100).to_numpy() * ROOT_DEPTH_M, 0, taw)
    start = depletion.copy()
    for k in range(1, h + 1):
        rain = samples[f"p_{k}"].to_numpy()
        et0 = samples[f"et0_{k}"].to_numpy()
        rain = np.where(rain >= 0.2 * et0, rain, 0.0)  # FAO-56: small rain evaporates
        depletion = np.maximum(depletion - rain, 0.0)
        ks = np.clip((taw - depletion) / ((1 - p) * taw), 0, 1)
        depletion = depletion + np.minimum(ks * kc * et0, taw - depletion)
    return samples.sm_0_100.to_numpy() - (depletion - start) / (1000 * ROOT_DEPTH_M)


def calibrate_fao(train: pd.DataFrame, h: int) -> tuple[float, float]:
    best = (np.inf, 1.0, 0.5)
    for kc in np.arange(0.10, 1.31, 0.05):
        for p in np.arange(0.20, 0.81, 0.05):
            rmse = np.sqrt(np.mean((fao56(train, h, kc, p) - train.target.to_numpy()) ** 2))
            best = min(best, (rmse, round(kc, 2), round(p, 2)))
    return best[1], best[2]


def make_models() -> dict:
    return {
        "random_forest": RandomForestRegressor(n_estimators=300, min_samples_leaf=5, max_features=0.5, n_jobs=-1, random_state=SEED),
        "gbm": HistGradientBoostingRegressor(max_iter=600, learning_rate=0.05, max_leaf_nodes=31, l2_regularization=1.0, random_state=SEED),
        "gbm_hybrid": HistGradientBoostingRegressor(max_iter=600, learning_rate=0.05, max_leaf_nodes=31, l2_regularization=1.0, random_state=SEED),
    }


def fit_predict(train: pd.DataFrame, test: pd.DataFrame, h: int) -> tuple[dict, dict, dict]:
    """Returns predictions of moisture on day t+h for every method, the fitted models and FAO params."""
    kc, p = calibrate_fao(train, h)
    train, test = train.copy(), test.copy()
    train["fao_delta"] = fao56(train, h, kc, p) - train.sm_0_100
    test["fao_delta"] = fao56(test, h, kc, p) - test.sm_0_100
    preds = {"persistence": test.sm_0_100.to_numpy(), "fao56": test.sm_0_100.to_numpy() + test.fao_delta.to_numpy()}
    fitted = {}
    for name, model in make_models().items():
        cols = HYBRID_FEATURES if name == "gbm_hybrid" else FEATURES
        model.fit(train[cols], train.target - train.sm_0_100)  # learn the change, not the level
        preds[name] = test.sm_0_100.to_numpy() + model.predict(test[cols])
        fitted[name] = model
    return preds, fitted, {"kc": kc, "p": p}


def metrics(test: pd.DataFrame, preds: dict, split: str, h: int) -> list[dict]:
    actual = test.target.to_numpy()
    change = actual - test.sm_0_100.to_numpy()
    rows = []
    for name, pred in preds.items():
        rmse = float(np.sqrt(mean_squared_error(actual, pred)))
        rows.append({
            "split": split, "horizon_days": h, "method": name,
            "rmse_m3m3": rmse, "rmse_mm": rmse * 1000 * ROOT_DEPTH_M,
            "mae_mm": mean_absolute_error(actual, pred) * 1000 * ROOT_DEPTH_M,
            "r2": r2_score(actual, pred),
            "r2_change": r2_score(change, pred - test.sm_0_100.to_numpy()),
            "n": len(test),
        })
    return rows


def plot_rmse(table: pd.DataFrame, path: Path) -> None:
    splits = {"new_years": "Жаңа жылдар (2023–2024)", "new_sites": "Жаңа аймақтар + жаңа жылдар"}
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), sharey=True)
    methods = list(LABELS)
    colors = ["#9a9a9a", "#c47a2c", "#5b8fd1", "#2f9e6e", "#7a4fc2"]
    width = 0.16
    for ax, (split, title) in zip(axes, splits.items()):
        part = table[table.split == split]
        x = np.arange(len(HORIZONS))
        for i, method in enumerate(methods):
            values = [part[(part.method == method) & (part.horizon_days == h)].rmse_mm.iloc[0] for h in HORIZONS]
            ax.bar(x + (i - 2) * width, values, width, label=LABELS[method], color=colors[i])
        ax.set_xticks(x, [f"{h} күн" for h in HORIZONS])
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.25)
    axes[0].set_ylabel("RMSE, мм (0–100 см қабатындағы су)")
    axes[0].legend(frameon=False, fontsize=9)
    fig.suptitle("Топырақ ылғалдылығын болжау қателігі (аз болса — жақсы)")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_scatter(test: pd.DataFrame, preds: dict, path: Path, h: int) -> None:
    actual = (test.target - test.sm_0_100).to_numpy() * 1000
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.4), sharex=True, sharey=True)
    for ax, name in zip(axes, ("fao56", "gbm", "gbm_hybrid")):
        pred = (preds[name] - test.sm_0_100.to_numpy()) * 1000
        ax.scatter(actual, pred, s=3, alpha=0.25, color="#2f6fa5")
        lim = np.percentile(np.abs(actual), 99.5) * 1.1
        ax.plot([-lim, lim], [-lim, lim], color="#c23b3b", lw=1)
        ax.set_xlim(-lim, lim)
        ax.set_ylim(-lim, lim)
        ax.set_title(f"{LABELS[name]}: R² = {r2_score(actual, pred):.2f}")
        ax.set_xlabel("Нақты өзгеріс (ERA5-Land), мм")
        ax.grid(alpha=0.25)
    axes[0].set_ylabel("Болжанған өзгеріс, мм")
    fig.suptitle(f"{h} күнде ылғал қорының өзгерісі, 2023–2024 жылдар")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_timeseries(test: pd.DataFrame, preds: dict, path: Path, h: int, site: str, year: int) -> None:
    mask = (test.site == site).to_numpy() & (test.index.year == year)
    part = test[mask]
    target_dates = part.index + pd.Timedelta(days=h)
    fig, ax = plt.subplots(figsize=(11, 4.2))
    ax.plot(target_dates, part.target * 1000, color="#222222", lw=2, label="ERA5-Land (нақты)")
    ax.plot(target_dates, preds["fao56"][mask] * 1000, color="#c47a2c", lw=1.3, label="FAO-56 болжамы")
    ax.plot(target_dates, preds["gbm_hybrid"][mask] * 1000, color="#7a4fc2", lw=1.3, label="ML болжамы (гибрид)")
    ax.bar(part.index, test[mask].p_1 * 3, color="#5b8fd1", alpha=0.35, width=1, label="Жауын (×3, мм)")
    ax.set_ylabel("0–100 см қабатындағы су, мм")
    ax.set_title(f"{site.capitalize()}, {year}: {h} күн алдын ала болжам")
    ax.legend(frameon=False, ncols=4, fontsize=9)
    ax.grid(alpha=0.25)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_importance(model, test: pd.DataFrame, path: Path, h: int) -> None:
    sample = test.sample(min(len(test), 4000), random_state=SEED)
    result = permutation_importance(
        model, sample[HYBRID_FEATURES], sample.target - sample.sm_0_100, n_repeats=5, random_state=SEED, n_jobs=-1
    )
    order = np.argsort(result.importances_mean)[-12:]
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.barh([FEATURE_LABELS[HYBRID_FEATURES[i]] for i in order], result.importances_mean[order], color="#2f9e6e")
    ax.set_xlabel("R² төмендеуі (белгіні араластырғанда)")
    ax.set_title(f"Ең маңызды белгілер, {h} күндік гибрид модель")
    ax.grid(axis="x", alpha=0.25)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    OUT.mkdir(exist_ok=True)
    MODELS.mkdir(exist_ok=True)
    data = load_all()
    bounds = site_bounds(data)
    rows, fao_params = [], {}

    for h in HORIZONS:
        samples = build_samples(data, bounds, h)
        train_mask = samples.index.year.isin(TRAIN_YEARS)
        test_mask = samples.index.year.isin(TEST_YEARS)
        train, test = samples[train_mask], samples[test_mask]

        # Split 1: unseen years.
        preds, fitted, params = fit_predict(train, test, h)
        fao_params[h] = params
        rows += metrics(test, preds, "new_years", h)
        print(f"h={h}: {len(train)} үйрету, {len(test)} тест жолы; FAO-56 Kc={params['kc']}, p={params['p']}", flush=True)
        if h == 7:
            test_h = test.copy()
            test_h["fao_delta"] = preds["fao56"] - test.sm_0_100.to_numpy()
            plot_scatter(test, preds, OUT / "scatter_7d.png", h)
            plot_timeseries(test, preds, OUT / "timeseries_sairam_7d.png", h, "sairam", 2023)
            plot_timeseries(test, preds, OUT / "timeseries_kostanay_7d.png", h, "kostanay", 2023)
            plot_importance(fitted["gbm_hybrid"], test_h, OUT / "feature_importance_7d.png", h)
        for name in ("gbm", "gbm_hybrid"):  # random forests are ~65 MB each and no better
            joblib.dump(fitted[name], MODELS / f"{name}_h{h}.joblib")

        # Split 2: unseen sites in unseen years.
        pooled_preds, pooled_tests = {}, []
        for train_idx, test_idx in GroupKFold(n_splits=5).split(samples, groups=samples.site):
            fold_train = samples.iloc[train_idx]
            fold_test = samples.iloc[test_idx]
            fold_train = fold_train[fold_train.index.year.isin(TRAIN_YEARS)]
            fold_test = fold_test[fold_test.index.year.isin(TEST_YEARS)]
            fold_preds, _, _ = fit_predict(fold_train, fold_test, h)
            pooled_tests.append(fold_test)
            for name, pred in fold_preds.items():
                pooled_preds.setdefault(name, []).append(pred)
        rows += metrics(pd.concat(pooled_tests), {k: np.concatenate(v) for k, v in pooled_preds.items()}, "new_sites", h)

    table = pd.DataFrame(rows)
    table.round(4).to_csv(OUT / "metrics.csv", index=False)
    plot_rmse(table, OUT / "rmse_by_horizon.png")
    (MODELS / "meta.json").write_text(json.dumps({
        "features": FEATURES, "hybrid_features": HYBRID_FEATURES, "horizons": HORIZONS,
        "train_years": list(TRAIN_YEARS), "fao56": fao_params, "sites": SITES,
        "site_bounds": bounds.round(4).to_dict(orient="index"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    view = table.pivot_table(index=["split", "horizon_days"], columns="method", values="rmse_mm")[list(LABELS)]
    print("\nRMSE, мм (0–100 см):")
    print(view.round(2).to_string())
    print("\nR² (өзгеріс бойынша):")
    print(table.pivot_table(index=["split", "horizon_days"], columns="method", values="r2_change")[list(LABELS)].round(3).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
