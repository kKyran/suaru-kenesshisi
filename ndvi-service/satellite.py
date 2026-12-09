"""Field-average Sentinel-2 L2A NDVI from the public Earth Search catalog (no API key)."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
import requests
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.windows import from_bounds

STAC_URL = "https://earth-search.aws.element84.com/v1/search"
CLEAR_SCL = (4, 5)  # vegetation, bare soil
MIN_CLEAR_FRACTION = 0.8
MAX_SCENE_CLOUD = 80
BOA_OFFSET_DN = 1000  # baseline >= 04.00 scenes whose offset was not removed

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "4")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "2")


def search_scenes(geometry: dict, start: pd.Timestamp, end: pd.Timestamp) -> list[dict]:
    body = {
        "collections": ["sentinel-2-l2a"],
        "intersects": geometry,
        "datetime": f"{start.date()}T00:00:00Z/{end.date()}T23:59:59Z",
        "query": {"eo:cloud_cover": {"lt": MAX_SCENE_CLOUD}},
        "limit": 100,
    }
    scenes: list[dict] = []
    while True:
        response = requests.post(STAC_URL, json=body, timeout=60)
        response.raise_for_status()
        page = response.json()
        scenes.extend(page["features"])
        next_link = next((l for l in page.get("links", []) if l.get("rel") == "next"), None)
        if not next_link:
            return scenes
        body = {**body, **next_link.get("body", {})}


def _project(geometry: dict, crs) -> dict:
    transform = Transformer.from_crs(4326, crs, always_xy=True).transform
    rings = [[list(transform(x, y)) for x, y, *_ in ring] for ring in geometry["coordinates"]]
    return {"type": "Polygon", "coordinates": rings}


def _read_scene(scene: dict, geometry: dict) -> dict | None:
    assets = scene["assets"]
    with rasterio.open(assets["red"]["href"]) as src:
        projected = _project(geometry, src.crs)
        xs, ys = zip(*projected["coordinates"][0])
        window = from_bounds(min(xs), min(ys), max(xs), max(ys), src.transform).round_offsets(
            op="floor"
        ).round_lengths(op="ceil")
        red = src.read(1, window=window).astype("float64")
        transform = src.window_transform(window)
        window_bounds = rasterio.windows.bounds(window, src.transform)
    with rasterio.open(assets["nir"]["href"]) as src:
        nir = src.read(1, window=window).astype("float64")
    with rasterio.open(assets["scl"]["href"]) as src:
        scl_window = from_bounds(*window_bounds, src.transform)
        scl = src.read(1, window=scl_window, out_shape=red.shape, resampling=Resampling.nearest, boundless=True, fill_value=0)

    inside = ~geometry_mask([projected], red.shape, transform)
    has_data = (red > 0) & (nir > 0)
    if not (inside & has_data).any() or (inside & has_data).sum() < 0.95 * inside.sum():
        return None  # field is outside this swath

    if not scene["properties"].get("earthsearch:boa_offset_applied", False):
        baseline = float(scene["properties"].get("s2:processing_baseline", "0"))
        if baseline >= 4.0:
            red, nir = red - BOA_OFFSET_DN, nir - BOA_OFFSET_DN

    clear = inside & has_data & np.isin(scl, CLEAR_SCL) & (red > 0) & (nir > 0)
    fraction = clear.sum() / inside.sum()
    if fraction < MIN_CLEAR_FRACTION:
        return None
    ndvi = (nir[clear] - red[clear]) / (nir[clear] + red[clear])
    return {
        "scene": scene["id"],
        "date": pd.Timestamp(scene["properties"]["datetime"]).tz_localize(None).normalize(),
        "ndvi": float(np.mean(ndvi)),
        "ndvi_p10": float(np.percentile(ndvi, 10)),
        "ndvi_p90": float(np.percentile(ndvi, 90)),
        "clear_fraction": float(fraction),
        "pixels": int(clear.sum()),
    }


SCENE_COLUMNS = ["scene", "date", "ndvi", "ndvi_p10", "ndvi_p90", "clear_fraction", "pixels"]
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _field_lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _load_scene_cache(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=SCENE_COLUMNS)
    return pd.read_csv(path, parse_dates=["date"])


def fetch_ndvi(geometry: dict, start: pd.Timestamp, end: pd.Timestamp, cache_dir: Path) -> pd.DataFrame:
    """Per-scene cache: each field keeps every scene it has read, so a new day only reads new scenes.

    Scenes that were cloudy or outside the swath are cached as empty rows so they are not read again.
    """
    key = hashlib.sha256(json.dumps(geometry, sort_keys=True).encode()).hexdigest()[:12]
    cache = cache_dir / f"ndvi_scenes_{key}.csv"

    scenes = search_scenes(geometry, start, end)
    wanted = {s["id"] for s in scenes}
    with _field_lock(key):
        known = _load_scene_cache(cache)
        missing = [s for s in scenes if s["id"] not in set(known["scene"])]
        if missing:
            with ThreadPoolExecutor(max_workers=6) as pool:
                read = list(pool.map(lambda s: _read_scene(s, geometry), missing))
            new_rows = [
                r if r else {"scene": s["id"], "date": pd.Timestamp(s["properties"]["datetime"]).tz_localize(None).normalize()}
                for s, r in zip(missing, read)
            ]
            fresh = pd.DataFrame(new_rows, columns=SCENE_COLUMNS)
            known = fresh if known.empty else pd.concat([known, fresh], ignore_index=True)
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(".tmp")
            known.to_csv(tmp, index=False)
            os.replace(tmp, cache)

    rows = known[known["scene"].isin(wanted) & known["ndvi"].notna()]
    if len(rows) < 5:
        raise RuntimeError(f"Only {len(rows)} clear Sentinel-2 observations for this field")
    return (
        rows.drop(columns="scene")
        .sort_values(["date", "clear_fraction"])
        .drop_duplicates("date", keep="last")
        .set_index("date")
    )


