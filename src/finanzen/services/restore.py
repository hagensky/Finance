"""Eine Sicherung einspielen."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, replace
from pathlib import Path

from sqlcipher3 import dbapi2 as sqlite3

from .. import db
from ..keyfile import sync_folder
from ..vault import Vault, VaultError
from . import backup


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
                db.remove(current.path, only_side_files=True)
                # Die Datenbank zuerst: Ist sie noch in Benutzung, scheitert es hier, bevor sich etwas geändert hat.
                staged.path.replace(current.path)
                staged.key_path.replace(current.key_path)
            except PermissionError as exc:
                raise VaultError("Die Datenbank ist noch in Benutzung. Bitte zuerst die Anwendung beenden.") from exc
            sync_folder(current.path.parent)
            # Erst wenn sich der neue Stand an seinem Platz öffnen lässt, ist die Wiederherstellung gelungen.
            current.unlock_with_any(secret)
    return Restored(recovery_key, previous)
