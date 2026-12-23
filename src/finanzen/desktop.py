"""Start per Doppelklick: das installierte Programm ohne Konsole.

Es gibt kein eigenes Fenster, die Oberfläche öffnet sich im Browser. Beendet wird sie dort über „Beenden“ oder von
selbst, wenn länger keine Seite offen ist. Was sonst auf der Konsole stünde, erscheint als Meldung.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
import traceback
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import Config
from .instance import PORTS_TO_TRY, Instance, local_url, open_socket

TITLE = "Finanzen"


def main() -> None:
    # Ohne Konsole sind beide None, daran scheitern Bibliotheken, die etwas ausgeben wollen.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
    parser = argparse.ArgumentParser(prog="Finanzen")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--kein-browser", action="store_true")
    parser.add_argument("--beenden", action="store_true", help="laufende Anwendung beenden, für das Installationsprogramm")
    args = parser.parse_args()
    if args.beenden:
        raise SystemExit(0 if Instance(Config.from_env().data_dir).stop_running() else 1)
    browser = (lambda _: None) if args.kein_browser else webbrowser.open
    try:
        if args.demo:
            with tempfile.TemporaryDirectory(prefix="finanzen-demo-", ignore_cleanup_errors=True) as folder:
                run(Config.from_env(host="127.0.0.1", demo=True, desktop=True, data_dir=Path(folder)), browser)
        else:
            run(Config.from_env(host="127.0.0.1", desktop=True), browser)
    except Exception as exc:  # noqa: BLE001 – ohne Konsole sähe sonst niemand, warum nichts passiert
        logging.getLogger("finanzen").error("Start fehlgeschlagen", exc_info=exc)
        show_error(f"Finanzen konnte nicht gestartet werden.\n\n{exc or type(exc).__name__}")
        raise SystemExit(1) from exc


def run(config: Config, browser) -> None:
    instance = Instance(config.data_dir)
    if not instance.acquire():
        url = instance.running_url(wait=30)
        if url is None:
            raise RuntimeError("Finanzen läuft schon, antwortet aber nicht. Starte den Rechner neu und versuche es noch einmal.")
        _open(browser, url)
        return
    try:
        from .app import create_app
        from .server import IdleWatch, Server

        _log_to_file(config.data_dir / "fehler.log")
        sock = open_socket(config.host, config.port, attempts=PORTS_TO_TRY)
        port = sock.getsockname()[1]
        app = create_app(config)
        app.state.instance_id = instance.id

        def ready() -> None:
            instance.announce(port)
            _open(browser, local_url(port))

        server = Server(app, ready)
        app.state.quit = server.quit
        app.state.idle = IdleWatch(server.quit, busy=app.state.sync.busy)
        app.state.idle.start()
        server.run(sockets=[sock])
        app.state.idle.stop()
    finally:
        instance.release()


def _open(browser, url: str) -> None:
    if browser(url) is False:
        show_error(f"Der Browser ließ sich nicht öffnen. Gib dort diese Adresse ein:\n\n{url}")


class _PlacesOnly(logging.Formatter):
    """Nur Art und Ort eines Fehlers. Meldungstexte könnten Umsätze enthalten und gehören nicht lesbar auf die Platte."""

    def format(self, record: logging.LogRecord) -> str:
        lines = [f"{self.formatTime(record)} {record.name} {record.levelname}"]
        if record.name.startswith("finanzen"):
            lines[0] += f" {record.getMessage()}"
        exc = record.exc_info[1] if record.exc_info else None
        while exc is not None:
            lines.append(f"  {type(exc).__name__}")
            lines += [f"    {Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_tb(exc.__traceback__)[-12:]]
            exc = exc.__cause__ or exc.__context__
        return "\n".join(lines)


def _log_to_file(path: Path) -> None:
    handler = RotatingFileHandler(path, maxBytes=200_000, backupCount=1, encoding="utf-8", delay=True)
    handler.setFormatter(_PlacesOnly())
    handler.setLevel(logging.WARNING)
    for name in ("finanzen", "uvicorn.error"):
        logging.getLogger(name).addHandler(handler)


def show_error(text: str) -> None:
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10 | 0x10000)  # Fehlersymbol, im Vordergrund
    else:
        print(f"{TITLE}: {text}", file=sys.stderr)
