"""Kommandozeile: `finanzen` startet die Anwendung."""

from __future__ import annotations

import argparse
import getpass
import os
import tempfile
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from . import __version__
from .config import Config, is_loopback
from .instance import Instance, local_url, open_socket
from .keyfile import PASSWORD, RECOVERY, WrongSecret
from .services.backup import create_backup, list_backups
from .services.restore import restore
from .vault import Vault, VaultError


def main() -> None:
    parser = argparse.ArgumentParser(prog="finanzen", description="Private Finanzverwaltung")
    parser.add_argument("command", nargs="?", default="start", choices=["start", "passwort", "sicherung", "wiederherstellen"],
                        help="start (Standard), passwort (neu setzen), sicherung (anlegen), wiederherstellen (Sicherung einspielen)")
    parser.add_argument("datei", nargs="?", type=Path, help="nur für wiederherstellen, ohne Angabe erscheint eine Auswahl")
    parser.add_argument("--demo", action="store_true", help="mit erfundenen Daten und simulierter Bank starten")
    parser.add_argument("--host", help="Adresse, Standard 127.0.0.1 (nur dieser Rechner)")
    parser.add_argument("--port", type=int, help="Port, Standard 8765")
    parser.add_argument("--kein-browser", action="store_true", help="Browser nicht automatisch öffnen")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    if args.datei and args.command != "wiederherstellen":
        parser.error("Eine Datei gehört nur zu „wiederherstellen“.")
    if args.demo:
        if args.command != "start":
            parser.error("--demo gilt nur für den Start.")
        # Eigenes Wegwerf-Verzeichnis, auch wenn FINANZEN_DATA_DIR gesetzt ist: die Demo berührt nie echte Daten.
        with tempfile.TemporaryDirectory(prefix="finanzen-demo-", ignore_cleanup_errors=True) as folder:
            _start(Config.from_env(host=args.host, port=args.port, demo=True, data_dir=Path(folder)), not args.kein_browser)
        return
    config = Config.from_env(host=args.host, port=args.port)
    if args.command == "start":
        _start(config, open_browser=not args.kein_browser)
        return
    try:
        if args.command == "passwort":
            _set_password(Vault(config))
        elif args.command == "sicherung":
            _backup(Vault(config))
        else:
            _restore(config, args.datei)
    except WrongSecret:
        raise SystemExit("Das Passwort oder der Wiederherstellungsschlüssel ist falsch.") from None
    except (VaultError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc


def _set_password(vault: Vault) -> None:
    """Erstes Passwort setzen oder ein vorhandenes ändern, auch mit dem Wiederherstellungsschlüssel."""
    first_time = not vault.exists or vault.is_plain
    secret = "" if first_time else getpass.getpass("Bisheriges Passwort oder Wiederherstellungsschlüssel: ")
    if not first_time:
        vault.unlock_with_any(secret)  # vor der Eingabe des neuen Passworts prüfen
    new = getpass.getpass("Neues Passwort: ")
    if new != getpass.getpass("Wiederholen: "):
        raise SystemExit("Die Eingaben stimmen nicht überein.")
    if first_time:
        _show_recovery_key(vault, vault.create(new))
        print("Passwort gesetzt.")
    else:
        vault.set_password(secret, new, PASSWORD, RECOVERY)
        print("Passwort geändert. Alle bestehenden Anmeldungen wurden beendet.")


def _backup(vault: Vault) -> None:
    if not vault.exists:
        raise SystemExit("Es gibt noch keine Datenbank.")
    _show_recovery_key(vault, vault.unlock_with_any(getpass.getpass("Passwort: ")))
    print(f"Gesichert: {create_backup(vault)}")


def _restore(config: Config, source: Path | None) -> None:
    with _only_instance(config, "Die Anwendung läuft noch. Bitte zuerst beenden, oder die Sicherung dort unter „Einstellungen“ einspielen."):
        if source is None:
            source = _choose_backup(config)
        if not source.is_file():
            raise SystemExit(f"Die Datei {source} gibt es nicht.")
        print("Der bisherige Stand wird unter „backups“ aufgehoben.")
        vault = Vault(config)
        result = restore(vault, source, getpass.getpass("Passwort dieser Sicherung oder Wiederherstellungsschlüssel: "))
        _show_recovery_key(vault, result.recovery_key)
    print("Wiederhergestellt. Es gilt wieder das Passwort vom Zeitpunkt der Sicherung.")
    if result.previous:
        print(f"Der bisherige Stand liegt in {result.previous}")


@contextmanager
def _only_instance(config: Config, message: str) -> Iterator[Instance]:
    instance = Instance(config.data_dir)
    if not instance.acquire():
        raise SystemExit(message)
    try:
        yield instance
    finally:
        instance.release()


def _choose_backup(config: Config) -> Path:
    backups = list_backups(config.backup_dir, config.db_path.stem)
    if not backups:
        raise SystemExit(f"Unter {config.backup_dir} liegt keine Sicherung.")
    for number, path in enumerate(backups, start=1):
        print(f"{number:3}  {path.name}")
    answer = input("Nummer der Sicherung: ").strip()
    if not answer.isdigit() or not 1 <= int(answer) <= len(backups):
        raise SystemExit("Abgebrochen.")
    return backups[int(answer) - 1]


def _show_recovery_key(vault: Vault, recovery_key: str | None) -> None:
    if not recovery_key:
        return
    print("\n  Die Datenbank ist jetzt verschlüsselt. Dein Wiederherstellungsschlüssel, er wird nur dieses eine Mal angezeigt:\n")
    print(f"      {recovery_key}\n")
    print("  Schreib ihn auf und bewahre ihn getrennt vom Rechner auf. Ohne Passwort und ohne diesen Schlüssel sind die Daten verloren.\n")
    vault.confirm_recovery_key()


def _start(config: Config, open_browser: bool) -> None:
    from .app import create_app
    from .server import Server

    running = Instance(config.data_dir).running_url()
    if running:
        if open_browser:
            webbrowser.open(running)
        raise SystemExit(f"Die Anwendung läuft schon unter {running}.")
    with _only_instance(config, "Die Anwendung läuft schon.") as instance:
        try:
            sock = open_socket(config.host, config.port)
        except OSError as exc:
            raise SystemExit(f"Port {config.port} ist belegt oder nicht erlaubt. Mit --port lässt sich ein anderer wählen.") from exc
        app = create_app(config)
        app.state.instance_id = instance.id
        port = sock.getsockname()[1]
        local = is_loopback(config.host) or config.host == "0.0.0.0"  # noqa: S104
        url = local_url(port) if local else f"http://{config.host}:{port}"
        print(f"\n  Finanzen {__version__}{' – DEMO mit erfundenen Daten' if config.demo else ''}")
        print(f"  Oberfläche: {url}")
        print(f"  Daten:      {config.data_dir}")
        print("  Beenden mit Strg+C\n")
        if not is_loopback(config.host) and not config.https and not os.environ.get("FINANZEN_BEHIND_PROXY"):
            print("  Achtung: ohne HTTPS im Netzwerk erreichbar. Siehe docs/server.md.\n")

        def ready() -> None:
            instance.announce(port)
            if open_browser and is_loopback(config.host) and not os.environ.get("CI"):
                webbrowser.open(url)

        with suppress(KeyboardInterrupt):  # Strg+C ist hier der normale Weg hinaus
            Server(app, ready).run(sockets=[sock])


if __name__ == "__main__":
    main()
