"""Internal Sentinel-2 NDVI service used by the Spring Boot backend.

Run locally:
    python -m uvicorn main:app --host 127.0.0.1 --port 8001
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import soil_moisture
from satellite import fetch_ndvi

CACHE = Path(os.environ.get("NDVI_CACHE_DIR", Path(__file__).parent.parent / "data" / "ndvi_cache"))
app = FastAPI(title="NDVI service")


class NdviRequest(BaseModel):
    geometry: dict
    start: date
    end: date


class SoilMoistureRequest(BaseModel):
    lat: float = Field(ge=40, le=56)
    lon: float = Field(ge=46, le=88)
    as_of: date
    today: date


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/ndvi")
def ndvi(req: NdviRequest) -> dict:
    if req.geometry.get("type") != "Polygon" or req.end < req.start:
        raise HTTPException(422, "Polygon geometry and a valid date range are required")
    try:
        frame = fetch_ndvi(req.geometry, pd.Timestamp(req.start), pd.Timestamp(req.end), CACHE)
    except RuntimeError as exc:
        if "clear Sentinel-2" in str(exc):
            return {"insufficient": True, "observations": []}
        raise
    return {
        "insufficient": False,
        "observations": [
            {"date": day.date().isoformat(), "ndvi": float(value)} for day, value in frame["ndvi"].items()
        ],
    }


@app.post("/soil-moisture")
def soil_moisture_forecast(req: SoilMoistureRequest) -> dict:
    """ML forecast of root-zone soil moisture (ERA5-Land, rain-fed) around the advice date."""
    if req.as_of > req.today:
        raise HTTPException(422, "as_of must not be after today")
    return soil_moisture.forecast(req.lat, req.lon, req.as_of, req.today)
