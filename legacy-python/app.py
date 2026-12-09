"""Web MVP: draw a field, run the season water balance, compare Kc methods.

Run locally:
    python -m uvicorn app:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pyproj import Geod

import auth
from advice import advise, filled_season, load_weather
from irrigation_prototype import CROPS, EFFICIENCY, SOILS, Crop, kc_curve, kc_curve_cuts, simulate
from satellite import daily_ndvi, fetch_ndvi, kc_from_ndvi

ROOT = Path(__file__).parent
DATA = Path(os.environ.get("APP_DATA_DIR", ROOT / "data"))
DB_PATH = DATA / "app.db"
CACHE = DATA / "ndvi_cache"
SAMPLE_FIELD = ROOT / "field_sample.geojson"  # shared demo parcel, never a user's field
SESSION_COOKIE = "session"
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
LOGIN_WINDOW, LOGIN_LIMIT, LOGIN_IP_LIMIT = 900, 5, 30
REGISTER_WINDOW, REGISTER_LIMIT = 3600, 10
MAX_RUNNING_JOBS = 2
MIN_AREA_HA, MAX_AREA_HA = 0.5, 1000.0
MIN_ADVICE_OBS = 3

log = logging.getLogger("irrigation")
executor = ThreadPoolExecutor(max_workers=2)
app = FastAPI(title="Суару кеңесшісі")


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(max_length=32)
    password: str = Field(max_length=256)


class LoginRequest(BaseModel):
    phone: str = Field(max_length=32)
    password: str = Field(max_length=256)


class IrrigationEntry(BaseModel):
    date: date
    gross_m3_ha: float | None = Field(default=None, gt=0, le=5000)


class AnalysisRequest(BaseModel):
    name: str = Field(default="Егістік", min_length=1, max_length=80)
    geometry: dict
    crop: Literal["cotton", "alfalfa"]
    sowing: date
    soil: Literal["sandy_loam", "loam", "silt_loam", "clay_loam"]
    method: Literal["furrow", "sprinkler", "drip"]
    cuts: list[date] = Field(default_factory=list, max_length=6)
    as_of: date | None = None
    irrigation_log: list[IrrigationEntry] = Field(default_factory=list, max_length=60)


def db() -> sqlite3.Connection:
    DATA.mkdir(exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    with db() as con:
        con.execute(
            """CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
                status TEXT NOT NULL, params TEXT NOT NULL, result TEXT, error TEXT)"""
        )
        con.execute(
            "UPDATE analyses SET status='failed', error=? WHERE status='running'",
            ("Сервер қайта қосылды. Есептеуді қайталаңыз.",),
        )
        auth.init_auth(con)


def public_user(user: dict) -> dict:
    return {"name": user["name"], "phone": user["phone"]}


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=auth.SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE,
        path="/",
    )


def current_user(request: Request) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    user = None
    if token:
        with db() as con:
            user = auth.session_user(con, token)
    if user is None:
        raise HTTPException(401, "Жүйеге кіріңіз.")
    return user


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def validated_geometry(geometry: dict) -> tuple[dict, float, float, float]:
    coords = geometry.get("coordinates")
    if geometry.get("type") != "Polygon" or not isinstance(coords, list) or len(coords) != 1:
        raise HTTPException(422, "Егістік бір тұтас полигон болуы керек.")
    try:
        ring = [[float(p[0]), float(p[1])] for p in coords[0]]
    except (TypeError, ValueError, IndexError):
        raise HTTPException(422, "Полигон координаталары қате.") from None
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    if len(ring) < 4:
        raise HTTPException(422, "Полигонда кемінде 3 нүкте болуы керек.")
    if not all(46 <= lon <= 88 and 40 <= lat <= 56 for lon, lat in ring):
        raise HTTPException(422, "Егістік Қазақстан аумағында болуы керек.")
    lons, lats = zip(*ring[:-1])
    area_ha = abs(Geod(ellps="WGS84").polygon_area_perimeter(lons, lats)[0]) / 10_000
    if not MIN_AREA_HA <= area_ha <= MAX_AREA_HA:
        raise HTTPException(422, f"Егістік ауданы {MIN_AREA_HA:g}–{MAX_AREA_HA:g} га болуы керек.")
    return {"type": "Polygon", "coordinates": [ring]}, area_ha, sum(lons) / len(lons), sum(lats) / len(lats)


def validate_season(req: AnalysisRequest, crop: Crop) -> None:
    today = date.today()
    as_of = req.as_of or today
    if req.sowing.year < 2019:
        raise HTTPException(422, "Егу күні 2019 жылдан кейін болуы керек.")
    if req.sowing >= today:
        raise HTTPException(422, "Егу күні бүгіннен бұрын болуы керек.")
    if not req.sowing <= as_of <= today:
        raise HTTPException(422, "Кеңес күні егу күні мен бүгін аралығында болуы керек.")
    logged = [entry.date for entry in req.irrigation_log]
    if len(set(logged)) != len(logged):
        raise HTTPException(422, "Бір күн үшін бір ғана суару енгізіңіз.")
    if any(not req.sowing <= day <= as_of for day in logged):
        raise HTTPException(422, "Нақты суару күндері егу күні мен кеңес күні аралығында болуы керек.")
    if req.cuts and req.crop != "alfalfa":
        raise HTTPException(422, "Ору күндері тек жоңышқаға енгізіледі.")
    previous = 60
    late_start = sum(crop.stages_days[:3])
    for cut in sorted(req.cuts):
        day = (cut - req.sowing).days
        if not previous < day < late_start - 1:
            raise HTTPException(
                422,
                "Ору күндері егуден кемінде 61 күн кейін, өзара кемінде 31 күн аралықпен "
                f"және {(req.sowing + timedelta(days=late_start - 2)).strftime('%d.%m.%Y')} дейін болуы керек.",
            )
        previous = day + 30


def method_payload(frame: pd.DataFrame, efficiency: float, area_ha: float) -> dict:
    gross = frame.irrigation_net_mm / efficiency * 10
    events = frame[frame.irrigation_net_mm > 0]
    return {
        "summary": {
            "etc_mm": round(float(frame.etc_mm.sum())),
            "irrigations": len(events),
            "net_mm": round(float(events.irrigation_net_mm.sum())),
            "gross_m3_ha": round(float(gross.sum())),
            "gross_m3_field": round(float(gross.sum()) * area_ha),
        },
        "schedule": [
            {
                "date": day.date().isoformat(),
                "kc": round(float(row.kc), 2),
                "net_mm": round(float(row.irrigation_net_mm)),
                "gross_m3_ha": round(float(row.irrigation_net_mm) / efficiency * 10),
            }
            for day, row in events.iterrows()
        ],
        "daily": {
            "kc": frame.kc.round(3).tolist(),
            "depletion": frame.depletion_mm.round(1).tolist(),
            "raw": frame.raw_mm.round(1).tolist(),
            "taw": frame.taw_mm.round(1).tolist(),
            "cumulative": frame.irrigation_net_mm.cumsum().round(1).tolist(),
        },
    }


def compute(params: dict) -> dict:
    crop = CROPS[params["crop"]]
    soil = SOILS[params["soil"]]
    efficiency = EFFICIENCY[params["method"]]
    geometry = params["geometry"]
    area_ha = params["area_ha"]
    start = pd.Timestamp(params["sowing"])
    end = start + pd.Timedelta(days=sum(crop.stages_days) - 1)
    today = pd.Timestamp(date.today())
    as_of = pd.Timestamp(params.get("as_of") or today)

    weather = load_weather(params["lat"], params["lon"], start, min(end, today + pd.Timedelta(days=6)), today)
    season = filled_season(weather, start, end)
    if crop.name == "alfalfa":
        season_kc = kc_curve_cuts(season, crop, [pd.Timestamp(c) for c in params["cuts"]])
    else:
        season_kc = kc_curve(season, crop)
    table_kc = pd.Series(season_kc, index=season.index)
    kc_max = float(table_kc.max())

    # Season charts show observed days only; forecast days appear in the advice.
    history = weather.loc[: min(end, today - pd.Timedelta(days=1))]
    table = simulate(history, crop, soil, kc=table_kc.loc[history.index].to_numpy())

    try:
        observations = fetch_ndvi(geometry, start, min(end, today), CACHE)
    except RuntimeError:
        observations = None

    ndvi_method = None
    ndvi_daily: list[float] = []
    ndvi_obs: list[dict] = []
    if observations is not None:
        ndvi, kept = daily_ndvi(observations, history.index)
        satellite = simulate(history, crop, soil, kc=kc_from_ndvi(ndvi, crop.kc_ini, kc_max))
        ndvi_method = method_payload(satellite, efficiency, area_ha)
        by_date = ndvi.round(2)
        for event in ndvi_method["schedule"]:
            event["ndvi"] = float(by_date.loc[pd.Timestamp(event["date"])])
        ndvi_daily = ndvi.round(3).tolist()
        ndvi_obs = [
            {"date": d.date().isoformat(), "ndvi": round(float(v), 3), "used": d in kept.index}
            for d, v in observations["ndvi"].items()
        ]

    advice: dict = {"status": "season_over", "as_of": as_of.date().isoformat()}
    if as_of <= end:
        log = None
        if params.get("irrigation_log"):
            log = {
                pd.Timestamp(entry["date"]): (
                    None if entry["gross_m3_ha"] is None else entry["gross_m3_ha"] / 10 * efficiency
                )
                for entry in params["irrigation_log"]
            }
        known_obs = None if observations is None else observations.loc[:as_of]
        ndvi_advice = None
        last_obs = None
        if known_obs is not None and len(known_obs) >= MIN_ADVICE_OBS:
            ndvi_as_of, _ = daily_ndvi(known_obs, season.index)
            kc_as_of = pd.Series(kc_from_ndvi(ndvi_as_of, crop.kc_ini, kc_max), index=season.index)
            ndvi_advice = advise(weather, kc_as_of, crop, soil, as_of, log, efficiency, area_ha)
            last_obs = known_obs.index[-1].date().isoformat()
        advice = {
            "status": "ok",
            "as_of": as_of.date().isoformat(),
            "replay": as_of < today,
            "last_ndvi_date": last_obs,
            "uses_log": log is not None,
            "methods": {
                "ndvi": ndvi_advice,
                "table": advise(weather, table_kc, crop, soil, as_of, log, efficiency, area_ha),
            },
        }

    return {
        "field": {"area_ha": round(area_ha, 2), "lat": round(params["lat"], 5), "lon": round(params["lon"], 5)},
        "season": {"start": start.date().isoformat(), "end": end.date().isoformat()},
        "weather": {
            "et0_mm": round(float(history.et0_mm.sum())),
            "precip_mm": round(float(history.precip_mm.sum())),
        },
        "dates": [d.date().isoformat() for d in history.index],
        "ndvi_daily": ndvi_daily,
        "ndvi_obs": ndvi_obs,
        "advice": advice,
        "methods": {"ndvi": ndvi_method, "table": method_payload(table, efficiency, area_ha)},
    }


def run_job(job_id: str, params: dict) -> None:
    try:
        result = compute(params)
        with db() as con:
            con.execute("UPDATE analyses SET status='done', result=? WHERE id=?", (json.dumps(result), job_id))
    except Exception as exc:  # the job must always reach a terminal state
        log.exception("Analysis %s failed", job_id)
        message = "Деректерді алу немесе есептеу сәтсіз аяқталды. Біраздан кейін қайталаңыз."
        if isinstance(exc, RuntimeError) and "clear Sentinel-2" in str(exc):
            message = "Бұл егістік үшін бұлтсыз спутниктік суреттер жеткіліксіз."
        with db() as con:
            con.execute("UPDATE analyses SET status='failed', error=? WHERE id=?", (message, job_id))


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.post("/api/auth/register", status_code=201)
def register(req: RegisterRequest, request: Request, response: Response) -> dict:
    name = req.name.strip()
    phone = auth.normalize_phone(req.phone)
    if not name:
        raise HTTPException(422, "Атыңызды енгізіңіз.")
    if phone is None:
        raise HTTPException(422, "Телефон нөмірін +7 7XX XXX XX XX пішімінде енгізіңіз.")
    if not auth.MIN_PASSWORD <= len(req.password) <= auth.MAX_PASSWORD:
        raise HTTPException(422, f"Құпиясөз {auth.MIN_PASSWORD}–{auth.MAX_PASSWORD} таңба болуы керек.")
    key = f"register:{client_ip(request)}"
    with db() as con:
        if auth.is_limited(con, key, REGISTER_LIMIT, REGISTER_WINDOW):
            raise HTTPException(429, "Тіркелу әрекеті тым көп. Кейінірек қайталаңыз.")
        auth.record_attempt(con, key, REGISTER_WINDOW)

    password_hash = auth.hash_password(req.password)
    user_id = uuid.uuid4().hex
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        is_first = con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        con.execute(
            "INSERT INTO users (id, phone, name, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, phone, name, password_hash, datetime.now(timezone.utc).timestamp()),
        )
        if is_first:  # analyses saved before accounts existed belong to the first owner
            con.execute("UPDATE analyses SET user_id = ? WHERE user_id IS NULL", (user_id,))
        token = auth.create_session(con, user_id)
        con.commit()
    except sqlite3.IntegrityError:
        con.rollback()
        raise HTTPException(409, "Бұл нөмір тіркелген. Жүйеге кіріңіз.") from None
    finally:
        con.close()
    set_session_cookie(response, token)
    return {"user": {"name": name, "phone": phone}}


@app.post("/api/auth/login")
def login(req: LoginRequest, request: Request, response: Response) -> dict:
    invalid = HTTPException(401, "Телефон немесе құпиясөз қате.")
    phone = auth.normalize_phone(req.phone)
    ip = client_ip(request)
    ip_key = f"login-ip:{ip}"
    pair_key = f"login:{phone or 'invalid'}:{ip}"
    with db() as con:
        limited = auth.is_limited(con, pair_key, LOGIN_LIMIT, LOGIN_WINDOW) or auth.is_limited(
            con, ip_key, LOGIN_IP_LIMIT, LOGIN_WINDOW
        )
        row = None
        if phone:
            row = con.execute("SELECT id, name, phone, password_hash FROM users WHERE phone = ?", (phone,)).fetchone()
    if limited:
        raise HTTPException(429, "Кіру әрекеті тым көп. 15 минуттан кейін қайталаңыз.")

    valid = len(req.password) <= auth.MAX_PASSWORD and auth.verify_password(
        req.password[: auth.MAX_PASSWORD], row["password_hash"] if row else auth.DUMMY_HASH
    )
    with db() as con:
        if not valid or row is None:
            auth.record_attempt(con, pair_key, LOGIN_WINDOW)
            auth.record_attempt(con, ip_key, LOGIN_WINDOW)
            failed = True
        else:
            auth.clear_attempts(con, pair_key)
            token = auth.create_session(con, row["id"])
            failed = False
    if failed:
        raise invalid
    set_session_cookie(response, token)
    return {"user": {"name": row["name"], "phone": row["phone"]}}


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with db() as con:
            auth.delete_session(con, token)
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=COOKIE_SECURE)


@app.get("/api/auth/me")
def me(request: Request) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return {"user": None}
    with db() as con:
        user = auth.session_user(con, token)
    return {"user": public_user(user) if user else None}


@app.post("/api/analyses", status_code=202)
def create_analysis(req: AnalysisRequest, user: dict = Depends(current_user)) -> dict:
    crop = CROPS[req.crop]
    geometry, area_ha, lon, lat = validated_geometry(req.geometry)
    validate_season(req, crop)
    params = {
        "geometry": geometry,
        "area_ha": area_ha,
        "lat": lat,
        "lon": lon,
        "crop": req.crop,
        "sowing": req.sowing.isoformat(),
        "soil": req.soil,
        "method": req.method,
        "cuts": [c.isoformat() for c in sorted(req.cuts)],
        "as_of": req.as_of.isoformat() if req.as_of else None,
        "irrigation_log": [
            {"date": e.date.isoformat(), "gross_m3_ha": e.gross_m3_ha}
            for e in sorted(req.irrigation_log, key=lambda entry: entry.date)
        ],
    }
    job_id = uuid.uuid4().hex
    with db() as con:
        running = con.execute(
            "SELECT COUNT(*) FROM analyses WHERE user_id = ? AND status = 'running'", (user["id"],)
        ).fetchone()[0]
        if running >= MAX_RUNNING_JOBS:
            raise HTTPException(429, "Алдыңғы есептеулер аяқталғанын күтіңіз.")
        con.execute(
            "INSERT INTO analyses (id, user_id, name, created_at, status, params) VALUES (?, ?, ?, ?, 'running', ?)",
            (job_id, user["id"], req.name.strip(), datetime.now(timezone.utc).isoformat(), json.dumps(params)),
        )
    executor.submit(run_job, job_id, params)
    return {"id": job_id}


@app.get("/api/analyses")
def list_analyses(user: dict = Depends(current_user)) -> list[dict]:
    with db() as con:
        rows = con.execute(
            "SELECT id, name, created_at, status, params FROM analyses WHERE user_id = ? "
            "ORDER BY created_at DESC LIMIT 30",
            (user["id"],),
        ).fetchall()
    items = []
    for row in rows:
        params = json.loads(row["params"])
        items.append(
            {
                "id": row["id"],
                "name": row["name"],
                "status": row["status"],
                "crop": params["crop"],
                "sowing": params["sowing"],
                "area_ha": round(params["area_ha"], 2),
            }
        )
    return items


@app.get("/api/analyses/{job_id}")
def get_analysis(job_id: str, user: dict = Depends(current_user)) -> dict:
    with db() as con:
        row = con.execute("SELECT * FROM analyses WHERE id=? AND user_id=?", (job_id, user["id"])).fetchone()
    if row is None:
        raise HTTPException(404, "Талдау табылмады.")
    return {
        "id": row["id"],
        "name": row["name"],
        "status": row["status"],
        "error": row["error"],
        "params": json.loads(row["params"]),
        "result": json.loads(row["result"]) if row["result"] else None,
    }


@app.get("/api/sample-field")
def sample_field(_: dict = Depends(current_user)) -> dict:
    if not SAMPLE_FIELD.exists():
        raise HTTPException(404, "Үлгі егістік жоқ.")
    return json.loads(SAMPLE_FIELD.read_text(encoding="utf-8"))["geometry"]


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
