"""Kommandozeile: `finanzen` startet die Anwendung."""

from __future__ import annotations

import argparse
import getpass
import os
import tempfile
import threading
import webbrowser
from pathlib import Path

from . import __version__, auth, db
from .config import Config, is_loopback
from .services.backup import create_backup


def main() -> None:
    parser = argparse.ArgumentParser(prog="finanzen", description="Private Finanzverwaltung")
    parser.add_argument("command", nargs="?", default="start", choices=["start", "passwort", "sicherung"],
                        help="start (Standard), passwort (neu setzen), sicherung (Datenbank kopieren)")
    parser.add_argument("--demo", action="store_true", help="mit erfundenen Daten und simulierter Bank starten")
    parser.add_argument("--host", help="Adresse, Standard 127.0.0.1 (nur dieser Rechner)")
    parser.add_argument("--port", type=int, help="Port, Standard 8765")
    parser.add_argument("--kein-browser", action="store_true", help="Browser nicht automatisch öffnen")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    if args.demo:
        if args.command != "start":
            parser.error("--demo gilt nur für den Start.")
        # Eigenes Wegwerf-Verzeichnis, auch wenn FINANZEN_DATA_DIR gesetzt ist: die Demo berührt nie echte Daten.
        with tempfile.TemporaryDirectory(prefix="finanzen-demo-", ignore_cleanup_errors=True) as folder:
            _start(Config.from_env(host=args.host, port=args.port, demo=True, data_dir=Path(folder)), not args.kein_browser)
        return
    config = Config.from_env(host=args.host, port=args.port)

    if args.command == "passwort":
        _reset_password(config)
    elif args.command == "sicherung":
        if not config.db_path.exists():
            raise SystemExit("Es gibt noch keine Datenbank.")
        print(f"Gesichert: {create_backup(config.db_path, config.backup_dir)}")
    else:
        _start(config, open_browser=not args.kein_browser)


def _reset_password(config: Config) -> None:
    db.init_db(config.db_path)
    first = getpass.getpass("Neues Passwort: ")
    if first != getpass.getpass("Wiederholen: "):
        raise SystemExit("Die Eingaben stimmen nicht überein.")
    try:
        with db.session(config.db_path) as conn:
            auth.set_password(conn, first)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print("Passwort geändert. Alle bestehenden Anmeldungen wurden beendet.")


def _start(config: Config, open_browser: bool) -> None:
    import uvicorn

    from .app import create_app

    app = create_app(config)
    local_url = f"http://{'localhost' if is_loopback(config.host) or config.host == '0.0.0.0' else config.host}:{config.port}"  # noqa: S104
    print(f"\n  Finanzen {__version__}{' – DEMO mit erfundenen Daten' if config.demo else ''}")
    print(f"  Oberfläche: {local_url}")
    print(f"  Daten:      {config.data_dir}")
    print("  Beenden mit Strg+C\n")
    if not is_loopback(config.host) and not config.https and not os.environ.get("FINANZEN_BEHIND_PROXY"):
        print("  Achtung: ohne HTTPS im Netzwerk erreichbar. Siehe docs/server.md.\n")
    if open_browser and is_loopback(config.host) and not os.environ.get("CI"):
        threading.Timer(1.2, webbrowser.open, args=(local_url,)).start()
    # Zugriffsprotokoll aus: Suchbegriffe und Zeiträume gehören nicht in Logdateien.
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning", access_log=False,
                proxy_headers=False, server_header=False)


if __name__ == "__main__":
    main()
