"""Sitzungen per Cookie und Bremse gegen Ausprobieren. Das Passwort selbst prüft `vault.py`."""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from .db import now_iso

COOKIE = "finanzen_session"
SESSION_DAYS = 14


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
