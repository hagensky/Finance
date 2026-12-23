"""Webserver im eigenen Prozess: startet, meldet sich bereit und lässt sich aus der Oberfläche beenden."""

from __future__ import annotations

import logging
import socket
import threading
from collections.abc import Callable

import uvicorn
from fastapi import FastAPI

log = logging.getLogger(__name__)
IDLE_MINUTES = 30


class Server(uvicorn.Server):
    def __init__(self, app: FastAPI, on_ready: Callable[[], None] = lambda: None) -> None:
        # Zugriffsprotokoll aus: Suchbegriffe und Zeiträume gehören nicht in Logdateien.
        super().__init__(uvicorn.Config(app, log_level="warning", access_log=False, proxy_headers=False,
                                        server_header=False, timeout_graceful_shutdown=3))
        self._on_ready = on_ready

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            # Eigener Thread: Den Browser zu öffnen kann dauern, und er will sofort bedient werden.
            threading.Thread(target=self._on_ready, name="bereit", daemon=True).start()

    def quit(self) -> None:
        self.should_exit = True


class IdleWatch:
    """Beendet das Programm, wenn länger keine Seite mehr offen ist.

    Ohne Konsole wäre sonst nicht zu sehen, dass es noch läuft und die Datenbank entsperrt ist. Eine offene Seite meldet
    sich jede Minute. Gezählt werden wache Minuten: Nach dem Ruhezustand des Rechners geht es weiter, wo es aufhörte.
    """

    def __init__(self, quit_: Callable[[], None], busy: Callable[[], bool], minute: float = 60) -> None:
        self._quit, self._busy, self._minute = quit_, busy, minute
        self._silent = 0
        self._stopped = threading.Event()

    def touch(self) -> None:
        self._silent = 0

    def start(self) -> None:
        threading.Thread(target=self._run, name="leerlauf", daemon=True).start()

    def stop(self) -> None:
        self._stopped.set()

    def _run(self) -> None:
        while not self._stopped.wait(self._minute):
            if self._busy():
                self.touch()
            self._silent += 1
            if self._silent > IDLE_MINUTES:
                self._quit()
                return
