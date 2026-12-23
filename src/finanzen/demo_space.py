"""Die Demo neben den echten Daten: unter /demo/, mit eigener Datenbank in einem Wegwerf-Verzeichnis.

Sie ist eine vollständige zweite Anwendung im selben Programm. Von den echten Daten kennt sie nichts, sie bekommt nur
ihr eigenes Verzeichnis. So lässt sich alles ausprobieren, auch vor der Einrichtung und ohne Bankverbindung.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
import weakref
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

PREFIX = "/demo"


class DemoBusy(Exception):
    """In der Demo läuft gerade ein Abruf."""


class DemoSpace:
    def __init__(self, build: Callable[[Path], FastAPI]) -> None:
        self._build = build
        self._lock = threading.Lock()
        self.app: FastAPI | None = None

    def open(self, fresh: bool = False) -> None:
        """Demo anlegen. Eine vorhandene bleibt, wie sie ist, außer mit `fresh`."""
        with self._lock:
            previous = self.app
            if previous and not fresh:
                return
            if previous and previous.state.sync.busy():
                raise DemoBusy
            folder = Path(tempfile.mkdtemp(prefix="finanzen-demo-"))
            # Spätestens beim Beenden des Programms. Unter Windows scheitert das Löschen, solange noch etwas offen ist.
            weakref.finalize(self, shutil.rmtree, folder, ignore_errors=True)
            self.app = self._build(folder)
            if previous:
                shutil.rmtree(previous.state.config.data_dir, ignore_errors=True)


class DemoMiddleware:
    """Leitet alles unter /demo/ an die Demo weiter. Sie prüft dort jede Anfrage selbst, wie die eigentliche Anwendung."""

    def __init__(self, app: ASGIApp, space: DemoSpace) -> None:
        self._app, self._space = app, space

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(f"{PREFIX}/"):
            await self._app(scope, receive, send)
            return
        path = scope["path"].removeprefix(PREFIX)
        if self._space.app is not None:
            await self._space.app({**scope, "path": path, "raw_path": path.encode(), "root_path": ""}, receive, send)
        elif path.startswith("/api/"):
            await JSONResponse({"detail": "Die Demo ist beendet."}, 410)(scope, receive, send)
        else:
            await RedirectResponse("/")(scope, receive, send)  # Lesezeichen oder alte Seite nach einem Neustart
