"""Ein Benutzer, ein Passwort, Sitzungen per Cookie."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

from .db import get_setting, now_iso, set_setting

COOKIE = "finanzen_session"
SESSION_DAYS = 14
MIN_PASSWORD_LENGTH = 10

_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(candidate.hex(), digest)


def has_password(conn: sqlite3.Connection) -> bool:
    return bool(get_setting(conn, "password_hash"))


def set_password(conn: sqlite3.Connection, password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein.")
    set_setting(conn, "password_hash", hash_password(password))
    conn.execute("DELETE FROM login_sessions")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn: sqlite3.Connection) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=SESSION_DAYS)
    conn.execute("DELETE FROM login_sessions WHERE expires_at < ?", (now_iso(),))
    conn.execute(
        "INSERT INTO login_sessions(token_hash, created_at, expires_at) VALUES (?, ?, ?)",
        (_token_hash(token), now_iso(), expires.isoformat(timespec="microseconds")),
    )
    return token


def session_valid(conn: sqlite3.Connection, token: str | None) -> bool:
    if not token:
        return False
    row = conn.execute(
        "SELECT 1 FROM login_sessions WHERE token_hash = ? AND expires_at > ?",
        (_token_hash(token), now_iso()),
    ).fetchone()
    return row is not None


def end_session(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM login_sessions WHERE token_hash = ?", (_token_hash(token),))


class LoginThrottle:
    """Bremst Ausprobieren: nach fünf Fehlversuchen steigt die Wartezeit bis auf fünf Minuten."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures = 0
        self._blocked_until = 0.0

    def seconds_blocked(self) -> int:
        with self._lock:
            return max(0, round(self._blocked_until - time.monotonic()))

    def failed(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= 5:
                self._blocked_until = time.monotonic() + min(300, 5 * 2 ** (self._failures - 5))

    def succeeded(self) -> None:
        with self._lock:
            self._failures = 0
            self._blocked_until = 0.0
