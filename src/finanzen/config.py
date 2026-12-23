"""Laufzeitkonfiguration aus Umgebungsvariablen (Präfix FINANZEN_)."""

from __future__ import annotations

import ipaddress
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

LOCAL_HOSTS = ("localhost", "127.0.0.1")


def default_data_dir() -> Path:
    """Datenverzeichnis des Betriebssystems, bewusst außerhalb des Repositorys."""
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Finanzen"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "Finanzen"
    return Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share")) / "finanzen"


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass
class Config:
    data_dir: Path = field(default_factory=default_data_dir)
    host: str = "127.0.0.1"
    port: int = 8765
    # Weitere Hostnamen, unter denen die Anwendung erreichbar sein darf (Serverbetrieb).
    allowed_hosts: tuple[str, ...] = ()
    # Hinter einem HTTPS-Proxy einschalten: Session-Cookie wird nur verschlüsselt übertragen.
    https: bool = False
    # Ein vorgeschalteter Webserver reicht Anfragen von außen weiter, auch wenn hier nur 127.0.0.1 zu sehen ist.
    behind_proxy: bool = False
    # Demo-Modus: erfundene Daten in eigener Datenbank, simulierte Bank, kein Login.
    demo: bool = False
    # Per Doppelklick gestartet, ohne Konsole: Die Oberfläche braucht dann einen Knopf zum Beenden.
    desktop: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / ("demo.db" if self.demo else "finanzen.db")

    @property
    def key_path(self) -> Path:
        return self.db_path.with_suffix(".schluessel")

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def trusted_hosts(self) -> list[str]:
        return [*LOCAL_HOSTS, *self.allowed_hosts]

    @property
    def local_only(self) -> bool:
        """Nur auf diesem Rechner erreichbar. Dann lässt sich die Demo auch aus der Oberfläche öffnen, ganz ohne Anmeldung."""
        return is_loopback(self.host) and not (self.allowed_hosts or self.https or self.behind_proxy)

    def validate(self) -> None:
        if self.demo and not is_loopback(self.host) and not os.environ.get("FINANZEN_DEMO_PUBLIC"):
            raise SystemExit(
                "Der Demo-Modus hat keinen Login und läuft deshalb nur auf 127.0.0.1."
            )

    @classmethod
    def from_env(cls, **overrides) -> Config:
        env = os.environ
        values: dict = {
            "host": env.get("FINANZEN_HOST", "127.0.0.1"),
            "port": int(env.get("FINANZEN_PORT", "8765")),
            "allowed_hosts": tuple(
                h.strip() for h in env.get("FINANZEN_ALLOWED_HOSTS", "").split(",") if h.strip()
            ),
            "https": env.get("FINANZEN_HTTPS", "").lower() in ("1", "true", "ja", "yes"),
            "behind_proxy": bool(env.get("FINANZEN_BEHIND_PROXY")),
        }
        if env.get("FINANZEN_DATA_DIR"):
            values["data_dir"] = Path(env["FINANZEN_DATA_DIR"]).expanduser()
        values.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**values)
