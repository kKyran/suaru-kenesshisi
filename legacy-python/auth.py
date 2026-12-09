"""Phone-and-password accounts with server-side sessions (standard library only)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import time

SESSION_SECONDS = 30 * 24 * 3600
MIN_PASSWORD = 8
MAX_PASSWORD = 128
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1


def init_auth(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, phone TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
            password_hash TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
            expires_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS throttle (
            key TEXT PRIMARY KEY, count INTEGER NOT NULL, window_start REAL NOT NULL);
        """
    )
    columns = {row[1] for row in con.execute("PRAGMA table_info(analyses)")}
    if "user_id" not in columns:
        con.execute("ALTER TABLE analyses ADD COLUMN user_id TEXT")
    con.execute("CREATE INDEX IF NOT EXISTS idx_analyses_user ON analyses(user_id, created_at)")
    con.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))


def normalize_phone(raw: str) -> str | None:
    """Return a Kazakhstan mobile number as +77XXXXXXXXX, or None."""
    value = re.sub(r"[\s()\-]", "", raw)
    if value.startswith("+7"):
        national = value[2:]
    elif len(value) == 11 and value[0] in "78":
        national = value[1:]
    else:
        return None
    if len(national) != 10 or not national.isascii() or not national.isdigit() or national[0] != "7":
        return None
    return f"+7{national}"


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=64 * 1024 * 1024)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _derive(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    encoded = [base64.b64encode(part).decode() for part in (salt, digest)]
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${encoded[0]}${encoded[1]}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, digest = stored.split("$")
    actual = _derive(password, base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, base64.b64decode(digest))


# Verified when the phone is unknown, so both login failures take similar time.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(con: sqlite3.Connection, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    con.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (_token_hash(token), user_id, time.time() + SESSION_SECONDS),
    )
    return token


def session_user(con: sqlite3.Connection, token: str) -> dict | None:
    row = con.execute(
        """SELECT u.id, u.name, u.phone FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = ? AND s.expires_at > ?""",
        (_token_hash(token), time.time()),
    ).fetchone()
    return dict(row) if row else None


def delete_session(con: sqlite3.Connection, token: str) -> None:
    con.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def is_limited(con: sqlite3.Connection, key: str, limit: int, window: int) -> bool:
    row = con.execute("SELECT count, window_start FROM throttle WHERE key = ?", (key,)).fetchone()
    return bool(row) and time.time() - row[1] < window and row[0] >= limit


def record_attempt(con: sqlite3.Connection, key: str, window: int) -> None:
    now = time.time()
    row = con.execute("SELECT count, window_start FROM throttle WHERE key = ?", (key,)).fetchone()
    count = row[0] + 1 if row and now - row[1] < window else 1
    start = row[1] if row and now - row[1] < window else now
    con.execute(
        "INSERT INTO throttle (key, count, window_start) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET count = excluded.count, window_start = excluded.window_start",
        (key, count, start),
    )


def clear_attempts(con: sqlite3.Connection, key: str) -> None:
    con.execute("DELETE FROM throttle WHERE key = ?", (key,))
