"""Zu einem Datenverzeichnis läuft höchstens eine Anwendung.

Ein zweiter Doppelklick auf das Symbol soll die laufende Anwendung zeigen, statt eine weitere zu starten. Eine Sperre
des Betriebssystems verhindert den doppelten Start, `laeuft.json` verrät, unter welchem Port die laufende antwortet.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import time
import urllib.request
from contextlib import suppress
from pathlib import Path

from . import db

PORTS_TO_TRY = 20


class Instance:
    def __init__(self, data_dir: Path) -> None:
        self.id = secrets.token_hex(8)
        self._folder = data_dir
        self._file = data_dir / "laeuft.json"
        self._lock: int | None = None

    def acquire(self) -> bool:
        """False: Für dieses Datenverzeichnis läuft schon eine Anwendung."""
        db.prepare_folder(self._folder)
        handle = os.open(self._folder / "laeuft.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            _lock_file(handle)
        except OSError:
            os.close(handle)
            return False
        self._lock = handle  # Endet das Programm, auch durch Absturz, gibt das Betriebssystem die Sperre frei.
        return True

    def announce(self, port: int) -> None:
        self._file.write_text(json.dumps({"port": port, "id": self.id}), "utf-8")

    def release(self) -> None:
        if self._lock is not None:
            self._file.unlink(missing_ok=True)
            os.close(self._lock)
            self._lock = None

    def running_url(self) -> str | None:
        """Adresse der laufenden Anwendung, wenn sie antwortet."""
        port = self._running_port()
        return None if port is None else local_url(port)

    def acquire_or_find(self, wait: float) -> str | None:
        """Adresse der laufenden Anwendung. None: Es läuft keine, die Sperre gehört jetzt uns.

        Die andere kann gerade erst starten und noch nicht antworten, oder sie beendet sich gerade und gibt gleich frei.
        """
        deadline = time.monotonic() + wait
        while not self.acquire():
            if url := self.running_url():
                return url
            if time.monotonic() >= deadline:
                raise RuntimeError("Finanzen läuft schon, antwortet aber nicht. Starte den Rechner neu und versuche es noch einmal.")
            time.sleep(0.25)
        return None

    def stop_running(self, wait: float = 20) -> bool:
        """Die laufende Anwendung beenden. False, wenn sie nicht darauf hört."""
        if not self._folder.is_dir():
            return True
        deadline = time.monotonic() + wait
        while not self.acquire():
            if time.monotonic() >= deadline:
                return False
            if (port := self._running_port()) is not None:
                with suppress(OSError, ValueError):
                    _ask(port, "/api/quit", post=True)
            time.sleep(0.25)
        self.release()
        return True

    def _running_port(self) -> int | None:
        try:
            data = json.loads(self._file.read_text("utf-8"))
            port = int(data["port"])
            return port if _ask(port).get("instance") == data["id"] else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None


def _lock_file(handle: int) -> None:
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def local_url(port: int) -> str:
    # Nicht „localhost“: Windows versucht es dort zuerst über IPv6, und jede neue Verbindung wartet erst einmal ab.
    return f"http://127.0.0.1:{port}"


def _ask(port: int, path: str = "/api/session", post: bool = False) -> dict:
    request = urllib.request.Request(local_url(port) + path, headers={"X-Finanzen": "1"}, method="POST" if post else "GET")  # noqa: S310
    # Ohne Proxy: Die Anfrage bleibt auf diesem Rechner.
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as response:
        return json.load(response)


def open_socket(host: str, port: int, attempts: int = 1) -> socket.socket:
    """Port belegen, bei mehreren Versuchen den nächsten freien. Zuletzt einen beliebigen."""
    candidates = [port] if attempts == 1 else [*range(port, port + attempts), 0]
    for candidate in candidates:
        sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
        # Unter Windows könnte sich sonst ein zweites Programm auf denselben Port setzen.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, candidate))
            sock.listen(128)  # Erst damit gehört der Port unter Linux wirklich uns.
            return sock
        except OSError:
            sock.close()
            if candidate == candidates[-1]:
                raise
    raise AssertionError("unerreichbar")
