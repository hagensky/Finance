"""Eine Sicherung einspielen."""

from __future__ import annotations

import time
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path

from sqlcipher3 import dbapi2 as sqlite3

from .. import db
from ..keyfile import sync_folder
from ..vault import Vault, VaultError
from . import backup

TRIES = 20  # im Abstand von einer Zehntelsekunde


@dataclass
class Restored:
    recovery_key: str | None  # neu, wenn die Sicherung noch unverschlüsselt war
    previous: Path | None  # Sicherung des bisherigen Stands


def restore(current: Vault, source: Path, secret: str) -> Restored:
    """Sicherung prüfen, bisherigen Stand sichern, dann austauschen. Danach ist `current` mit dem neuen Stand entsperrt.

    `secret` ist das Passwort der Sicherung oder ihr Wiederherstellungsschlüssel (sonst WrongSecret). Solange die Sicherung
    nicht vollständig geöffnet und geprüft ist, bleibt der bisherige Stand unberührt.
    """
    db.prepare_folder(current.path.parent)
    with backup.work_folder(current.path.parent) as folder:
        staged = Vault(replace(current.config, data_dir=folder))
        try:
            known = backup.unpack(source, staged)
        except (zipfile.BadZipFile, EOFError) as exc:
            raise VaultError("Die Sicherung ist beschädigt.") from exc
        if not known:
            raise VaultError("Das ist keine Sicherung dieser Anwendung.")
        try:
            recovery_key = staged.unlock_with_any(secret)
            with staged.session() as conn:
                intact = db.is_intact(conn)
                conn.execute("DELETE FROM login_sessions")
            db.leave_wal_mode(staged.path, staged.key)
        except sqlite3.DatabaseError as exc:
            raise VaultError("Die Sicherung ist beschädigt.") from exc
        if not intact:
            raise VaultError("Die Sicherung ist beschädigt.")
        with current.replacing():
            previous = backup.archive_current(current, staged)
            try:
                _exchange(current, staged, folder)
            except PermissionError as exc:
                raise VaultError("Eine Datei ist gerade in Benutzung, deshalb bleibt alles beim Alten. Bitte versuche es gleich noch "
                                 "einmal. Läuft Finanzen noch an anderer Stelle, beende es dort zuerst.") from exc
            sync_folder(current.path.parent)
            # Erst wenn sich der neue Stand an seinem Platz öffnen lässt, ist die Wiederherstellung gelungen.
            current.unlock_with_any(secret)
    return Restored(recovery_key, previous)


def _exchange(current: Vault, staged: Vault, folder: Path) -> None:
    """Datenbank und Schlüsseldatei gehören zusammen: Entweder wechseln beide, oder es bleibt bei den bisherigen."""
    aside = folder / "bisher"
    aside.mkdir()
    first_one, moved = not current.path.exists(), []
    try:
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = current.path.with_name(f"{current.path.name}{suffix}")
            if path.exists():
                _move(path, aside / path.name)
                moved.append(path)
        _move(staged.path, current.path)
        _move(staged.key_path, current.key_path)
    except OSError:
        if first_one:
            current.path.unlink(missing_ok=True)  # Ohne ihre Schlüsseldatei ließe sie sich nicht öffnen.
        for path in moved:
            _move(aside / path.name, path)
        raise


def _move(source: Path, target: Path) -> None:
    """Unter Windows hält etwa ein Virenscanner eine Datei manchmal kurz offen, dann gelingt es gleich danach."""
    for _ in range(TRIES):
        try:
            source.replace(target)
            return
        except PermissionError:
            time.sleep(0.1)
    source.replace(target)
