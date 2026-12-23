"""Sicherungskopien der Datenbank."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

KEEP = 20


def create_backup(db_path: Path, backup_dir: Path, reason: str = "manuell") -> Path:
    """Konsistente Kopie im laufenden Betrieb; alte Sicherungen werden aufgeräumt."""
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = backup_dir / f"{db_path.stem}-{datetime.now():%Y%m%d-%H%M%S-%f}-{reason}.db"
    # Erst unter anderem Namen schreiben: Eine abgebrochene Kopie darf nie als Sicherung in der Liste stehen.
    partial = target.with_name(f"{target.name}.unvollstaendig")
    partial.touch(mode=0o600)
    try:
        source = sqlite3.connect(db_path)
        destination = sqlite3.connect(partial)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        partial.with_name(f"{partial.name}-journal").unlink(missing_ok=True)
        raise
    for old in list_backups(backup_dir, db_path.stem)[KEEP:]:
        old.unlink()
    return target


def list_backups(backup_dir: Path, stem: str) -> list[Path]:
    if not backup_dir.exists():
        return []
    return sorted(backup_dir.glob(f"{stem}-*.db"), key=lambda p: p.name, reverse=True)
