"""Irrigation scheduling prototype for one field (FAO-56 single-Kc water balance).

Weather comes from the Open-Meteo archive (no API key). Crop and soil values are
FAO-56 defaults and must be calibrated with local field data.

Example:
    python irrigation_prototype.py --lat 40.78 --lon 68.35 --sowing 2026-04-15
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"


@dataclass(frozen=True)
class Crop:
    """FAO-56 Tables 11, 12 and 22."""

    name: str = "cotton"
    stages_days: tuple[int, int, int, int] = (30, 50, 55, 45)
    kc_ini: float = 0.35
    kc_mid: float = 1.18
    kc_end: float = 0.50
    height_m: float = 1.3
    root_min_m: float = 0.30
    root_max_m: float = 1.20
    p_table: float = 0.65
    irrigation_cutoff_days: int = 30  # no irrigation this close to harvest


@dataclass(frozen=True)
class Soil:
    """Midpoints of the FAO-56 Table 19 range, in m3/m3."""

    name: str
    theta_fc: float
    theta_wp: float


SOILS = {
    "sandy_loam": Soil("sandy_loam", 0.18, 0.08),
    "loam": Soil("loam", 0.25, 0.12),
    "silt_loam": Soil("silt_loam", 0.29, 0.15),
    "clay_loam": Soil("clay_loam", 0.32, 0.20),
}

CROPS = {
    "cotton": Crop(),
    # Establishing alfalfa: FAO-56 Kc and p; late-season decline to dormancy is an assumption.
    "alfalfa": Crop(
        name="alfalfa",
        stages_days=(15, 105, 30, 60),
        kc_ini=0.40,
        kc_mid=1.20,
        kc_end=0.50,
        height_m=0.7,
        root_min_m=0.30,
        root_max_m=1.50,
        p_table=0.55,
    ),
}
CROP_LABELS = {"cotton": "Мақта", "alfalfa": "Жоңышқа"}

# Typical field application efficiencies.
EFFICIENCY = {"furrow": 0.55, "sprinkler": 0.75, "drip": 0.90}


def fetch_weather(
    lat: float, lon: float, start: pd.Timestamp, end: pd.Timestamp, url: str = ARCHIVE_URL
) -> pd.DataFrame:
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
        "daily": ",".join(
            [
                "temperature_2m_max",
                "temperature_2m_min",
                "precipitation_sum",
                "et0_fao_evapotranspiration",
                "wind_speed_10m_mean",
                "relative_humidity_2m_min",
            ]
        ),
        "wind_speed_unit": "ms",
        "timezone": "Asia/Almaty",
    }
    response = requests.get(url, params=params, timeout=60)
    response.raise_for_status()
    df = pd.DataFrame(response.json()["daily"])
    df["date"] = pd.to_datetime(df["time"])
    df = df.drop(columns="time").set_index("date").rename(
        columns={
            "temperature_2m_max": "t_max",
            "temperature_2m_min": "t_min",
            "precipitation_sum": "precip_mm",
            "et0_fao_evapotranspiration": "et0_mm",
            "wind_speed_10m_mean": "wind10_ms",
            "relative_humidity_2m_min": "rh_min",
        }
    )
    required = ["precip_mm", "et0_mm", "wind10_ms", "rh_min"]
    missing = df[required].isna().sum()
    if missing.any():
        raise ValueError(f"Weather data has gaps: {missing[missing > 0].to_dict()}")
    return df


def adjust_kc(kc: float, u2: float, rh_min: float, height: float) -> float:
    """FAO-56 Eq. 62: climate adjustment for arid, windy conditions."""
    u2 = np.clip(u2, 1.0, 6.0)
    rh_min = np.clip(rh_min, 20.0, 80.0)
    return kc + (0.04 * (u2 - 2) - 0.004 * (rh_min - 45)) * (height / 3) ** 0.3


def kc_curve(weather: pd.DataFrame, crop: Crop) -> np.ndarray:
    l1, l2, l3, l4 = crop.stages_days
    u2 = weather["wind10_ms"].to_numpy() * 0.748  # FAO-56 Eq. 47, 10 m to 2 m
    rh = weather["rh_min"].to_numpy()
    mid = (l1 + l2, l1 + l2 + l3)
    late = (mid[1], mid[1] + l4)
    kc_mid = adjust_kc(crop.kc_mid, u2[mid[0]:mid[1]].mean(), rh[mid[0]:mid[1]].mean(), crop.height_m)
    kc_end = adjust_kc(crop.kc_end, u2[late[0]:late[1]].mean(), rh[late[0]:late[1]].mean(), crop.height_m)
    return np.interp(
        np.arange(len(weather)),
        [0, l1, l1 + l2, l1 + l2 + l3, l1 + l2 + l3 + l4 - 1],
        [crop.kc_ini, crop.kc_ini, kc_mid, kc_mid, kc_end],
    )


def kc_curve_cuts(
    weather: pd.DataFrame, crop: Crop, cuts: list[pd.Timestamp], rise_days: int = 45, regrowth_days: int = 25
) -> np.ndarray:
    """Forage Kc: drops to kc_ini at each cut, then regrows to the adjusted mid value."""
    l1, l2, l3, _ = crop.stages_days
    late_start = l1 + l2 + l3
    u2 = weather["wind10_ms"].to_numpy() * 0.748
    rh = weather["rh_min"].to_numpy()
    kc_mid = adjust_kc(crop.kc_mid, u2[l1:late_start].mean(), rh[l1:late_start].mean(), crop.height_m)
    x, y = [0, l1, l1 + rise_days], [crop.kc_ini, crop.kc_ini, kc_mid]
    for cut in sorted(cuts):
        day = (cut - weather.index[0]).days
        if not x[-1] < day < late_start - 1:
            raise ValueError(f"Cut date {cut.date()} is outside the modelled growth period")
        x += [day, day + 1, day + 5, day + 5 + regrowth_days]
        y += [kc_mid, crop.kc_ini, crop.kc_ini, kc_mid]
    x += [max(late_start, x[-1] + 1), len(weather) - 1]
    y += [kc_mid, crop.kc_end]
    return np.interp(np.arange(len(weather)), x, y)


def simulate(
    weather: pd.DataFrame,
    crop: Crop,
    soil: Soil,
    irrigate: bool = True,
    kc: np.ndarray | None = None,
    auto_until: int | None = None,
    irrigation_log: dict[pd.Timestamp, float | None] | None = None,
) -> pd.DataFrame:
    """Daily root-zone balance. Assumes a full profile after pre-sowing irrigation.

    auto_until is the last day index with automatic irrigation. irrigation_log holds
    actual net depths in mm; None means the event refilled the root zone.
    """
    kc = kc_curve(weather, crop) if kc is None else kc
    l1, l2, *_ = crop.stages_days
    cutoff = sum(crop.stages_days) - crop.irrigation_cutoff_days
    rows = []
    depletion = 0.0

    for i, (date, day) in enumerate(weather.iterrows()):
        root_fraction = np.clip((i - l1 * 0.3) / (l1 + l2 - l1 * 0.3), 0, 1)
        root = crop.root_min_m + root_fraction * (crop.root_max_m - crop.root_min_m)
        taw = 1000 * (soil.theta_fc - soil.theta_wp) * root
        etc_potential = kc[i] * day.et0_mm
        p = np.clip(crop.p_table + 0.04 * (5 - etc_potential), 0.1, 0.8)  # FAO-56 Table 22 note
        raw = p * taw

        # FAO-56: daily rain below 20% of ET0 evaporates and is ignored.
        rain = day.precip_mm if day.precip_mm >= 0.2 * day.et0_mm else 0.0
        after_rain = depletion - rain
        percolation = max(-after_rain, 0.0)
        after_rain = max(after_rain, 0.0)

        ks = np.clip((taw - after_rain) / ((1 - p) * taw), 0, 1)
        etc = min(ks * etc_potential, max(taw - after_rain, 0.0))
        depletion_end = after_rain + etc

        irrigation = 0.0
        if irrigation_log is not None and date in irrigation_log:
            amount = irrigation_log[date]
            irrigation = depletion_end if amount is None else amount
            percolation += max(irrigation - depletion_end, 0.0)
            depletion_end = max(depletion_end - irrigation, 0.0)
        elif irrigate and i < cutoff and (auto_until is None or i <= auto_until) and depletion_end >= raw:
            irrigation = depletion_end
            depletion_end = 0.0

        rows.append(
            {
                "date": date,
                "kc": kc[i],
                "et0_mm": day.et0_mm,
                "precip_mm": day.precip_mm,
                "effective_rain_mm": rain,
                "etc_mm": etc,
                "etc_potential_mm": etc_potential,
                "ks": ks,
                "root_m": root,
                "taw_mm": taw,
                "raw_mm": raw,
                "deep_percolation_mm": percolation,
                "irrigation_net_mm": irrigation,
                "depletion_mm": depletion_end,
            }
        )
        depletion = depletion_end
    return pd.DataFrame(rows).set_index("date")


def plot(result: pd.DataFrame, path: Path, title: str) -> None:
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 7), sharex=True, height_ratios=[3, 2])
    ax1.plot(result.index, result.depletion_mm, color="#a8551f", lw=1.8, label="Су тапшылығы (Dr)")
    ax1.plot(result.index, result.raw_mm, color="#1d6fa5", ls="--", lw=1.5, label="Суару шегі (RAW)")
    ax1.plot(result.index, result.taw_mm, color="#777777", ls=":", lw=1.3, label="Қолжетімді су (TAW)")
    events = result[result.irrigation_net_mm > 0]
    ax1.scatter(events.index, events.raw_mm, color="#178a57", marker="v", s=55, zorder=3, label="Суару күні")
    ax1.invert_yaxis()
    ax1.set_ylabel("мм (төмен қарай — құрғақ)")
    ax1.set_title(title)
    ax1.legend(loc="lower left", ncols=2, frameon=False)
    ax1.grid(alpha=0.25)

    ax2.plot(result.index, result.etc_mm, color="#178a57", lw=1.5, label="Дақылдың су тұтынуы (ETc)")
    ax2.plot(result.index, result.et0_mm, color="#999999", lw=1, label="Эталондық булану (ET₀)")
    ax2.bar(result.index, result.precip_mm, color="#1d6fa5", width=1, label="Жауын-шашын")
    ax2.set_ylabel("мм/күн")
    ax2.legend(loc="upper right", ncols=3, frameon=False)
    ax2.grid(alpha=0.25)
    ax2.xaxis.set_major_locator(mdates.MonthLocator())
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m.%Y"))
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_comparison(
    table: pd.DataFrame, sat: pd.DataFrame, obs: pd.DataFrame, kept: pd.Series, ndvi: pd.Series, path: Path, title: str
) -> None:
    fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(11, 9), sharex=True)
    rejected = obs.index.difference(kept.index)
    ax1.plot(ndvi.index, ndvi, color="#178a57", lw=1.8, label="Тегістелген NDVI")
    ax1.scatter(kept.index, kept, color="#178a57", s=20, label="Sentinel-2 бақылауы")
    ax1.scatter(rejected, obs.loc[rejected, "ndvi"], color="#c23b3b", marker="x", s=30, label="Алынып тасталған")
    ax1.set_ylabel("NDVI")
    ax1.set_title(title)
    ax1.legend(loc="upper left", ncols=3, frameon=False)

    ax2.plot(table.index, table.kc, color="#777777", ls="--", lw=1.6, label="Кесте бойынша Kc (FAO-56)")
    ax2.plot(sat.index, sat.kc, color="#178a57", lw=1.8, label="NDVI бойынша Kc")
    ax2.set_ylabel("Kc")
    ax2.legend(loc="upper left", ncols=2, frameon=False)

    ax3.plot(table.index, table.irrigation_net_mm.cumsum(), color="#777777", ls="--", lw=1.6, label="Кесте бойынша")
    ax3.plot(sat.index, sat.irrigation_net_mm.cumsum(), color="#1d6fa5", lw=1.8, label="NDVI бойынша")
    ax3.set_ylabel("Жинақталған суару, мм")
    ax3.legend(loc="upper left", ncols=2, frameon=False)
    ax3.xaxis.set_major_locator(mdates.MonthLocator())
    ax3.xaxis.set_major_formatter(mdates.DateFormatter("%m.%Y"))
    for ax in (ax1, ax2, ax3):
        ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def run_ndvi(args, weather, crop, soil, efficiency, table, start, end) -> None:
    from satellite import daily_ndvi, fetch_ndvi, kc_from_ndvi, load_field

    geometry = load_field(args.field)
    obs = fetch_ndvi(geometry, start, end, args.out)
    ndvi, kept = daily_ndvi(obs, weather.index)
    kc = kc_from_ndvi(ndvi, crop.kc_ini, float(table.kc.max()))
    sat = simulate(weather, crop, soil, kc=kc)
    sat.insert(0, "ndvi", ndvi)
    sat["irrigation_gross_m3_ha"] = sat.irrigation_net_mm / efficiency * 10

    obs.round(4).to_csv(args.out / "ndvi_observations.csv")
    sat.round(3).to_csv(args.out / "water_balance_ndvi.csv")
    events = sat[sat.irrigation_net_mm > 0]
    schedule = events[["ndvi", "kc", "irrigation_net_mm", "irrigation_gross_m3_ha"]].round(2)
    schedule.to_csv(args.out / "irrigation_schedule_ndvi.csv")
    plot_comparison(table, sat, obs, kept, ndvi, args.out / "ndvi_comparison.png", f"Кесте Kc және NDVI Kc: {start.year} маусымы")

    print(f"\nSentinel-2: {len(obs)} ашық бақылау, {len(obs) - len(kept)} алынып тасталды | ең жоғары NDVI: {ndvi.max():.2f} ({ndvi.idxmax().date()})")
    print(f"NDVI бойынша ETc: {sat.etc_mm.sum():.0f} мм | суару саны: {len(events)} | таза: {events.irrigation_net_mm.sum():.0f} мм | "
          f"жалпы: {events.irrigation_gross_m3_ha.sum():.0f} м³/га")
    print("\nКүні         NDVI    Kc   таза, мм   жалпы, м³/га")
    for date, row in schedule.iterrows():
        print(f"{date.date()}   {row.ndvi:.2f}  {row.kc:.2f}   {row.irrigation_net_mm:7.0f}   {row.irrigation_gross_m3_ha:10.0f}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lat", type=float, help="default: field centroid, else 40.78")
    parser.add_argument("--lon", type=float, help="default: field centroid, else 68.35")
    parser.add_argument("--crop", choices=CROPS, default="cotton")
    parser.add_argument("--cuts", nargs="*", default=[], help="forage cut dates, YYYY-MM-DD")
    parser.add_argument("--sowing", default="2026-04-15")
    parser.add_argument("--soil", choices=SOILS, default="silt_loam")
    parser.add_argument("--method", choices=EFFICIENCY, default="furrow")
    parser.add_argument("--out", type=Path, default=Path("output"))
    parser.add_argument("--field", type=Path, help="GeoJSON polygon; enables Sentinel-2 NDVI Kc")
    args = parser.parse_args()

    if args.field and (args.lat is None or args.lon is None):
        from satellite import load_field

        ring = load_field(args.field)["coordinates"][0][:-1]
        args.lon = round(sum(p[0] for p in ring) / len(ring), 5) if args.lon is None else args.lon
        args.lat = round(sum(p[1] for p in ring) / len(ring), 5) if args.lat is None else args.lat
    args.lat = 40.78 if args.lat is None else args.lat
    args.lon = 68.35 if args.lon is None else args.lon

    crop = CROPS[args.crop]
    soil = SOILS[args.soil]
    efficiency = EFFICIENCY[args.method]
    start = pd.Timestamp(args.sowing)
    end = start + pd.Timedelta(days=sum(crop.stages_days) - 1)

    weather = fetch_weather(args.lat, args.lon, start, end)
    table_kc = None
    if args.crop == "alfalfa":
        table_kc = kc_curve_cuts(weather, crop, [pd.Timestamp(c) for c in args.cuts])
    result = simulate(weather, crop, soil, kc=table_kc)
    result["irrigation_gross_m3_ha"] = result.irrigation_net_mm / efficiency * 10

    args.out.mkdir(parents=True, exist_ok=True)
    result.round(3).to_csv(args.out / "water_balance.csv")
    events = result[result.irrigation_net_mm > 0]
    schedule = events[["irrigation_net_mm", "irrigation_gross_m3_ha"]].round(0)
    schedule.to_csv(args.out / "irrigation_schedule.csv")
    plot(result, args.out / "water_balance.png", f"{CROP_LABELS[crop.name]}, {args.lat}, {args.lon}: {start.year} маусымы")

    print(f"Маусым: {start.date()} – {end.date()} | топырақ: {soil.name} | тәсіл: {args.method}")
    print(f"ET0: {result.et0_mm.sum():.0f} мм | ETc: {result.etc_mm.sum():.0f} мм | жауын: {result.precip_mm.sum():.0f} мм")
    print(f"Суару саны: {len(events)} | таза: {events.irrigation_net_mm.sum():.0f} мм | "
          f"жалпы: {events.irrigation_gross_m3_ha.sum():.0f} м³/га")
    print("\nКүні         таза, мм   жалпы, м³/га")
    for date, row in schedule.iterrows():
        print(f"{date.date()}   {row.irrigation_net_mm:7.0f}   {row.irrigation_gross_m3_ha:10.0f}")
    if args.field:
        run_ndvi(args, weather, crop, soil, efficiency, result, start, end)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
