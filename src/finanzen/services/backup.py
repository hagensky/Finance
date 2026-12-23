"""Sicherungen: je eine Datei mit verschlüsselter Datenbank und Schlüsseldatei.

Eine Sicherung ist ein ZIP-Archiv mit der Endung `.sicherung`. Sie enthält alles, was zum Öffnen nötig ist, außer dem
Passwort. Es gilt das Passwort vom Zeitpunkt der Sicherung.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from itertools import accumulate
from pathlib import Path
from typing import TYPE_CHECKING

from sqlcipher3 import dbapi2 as sqlite3

from .. import db

if TYPE_CHECKING:
    from ..vault import Vault

log = logging.getLogger(__name__)
KEEP = 20
# Belege können Sicherungen groß machen. Darüber bleiben weniger übrig, die neuesten aber immer.
MAX_TOTAL_BYTES, KEEP_ALWAYS = 2 * 1024**3, 5
SUFFIX, OLD_SUFFIX = ".sicherung", ".db"
DATABASE, WAL, KEYFILE = "finanzen.db", "finanzen.db-wal", "finanzen.schluessel"
_README = """Sicherung der Anwendung „Finanzen“, verschlüsselt mit SQLCipher 4.

Einspielen: in der Anwendung unter „Einstellungen“ bei „Sicherungen“, auf einem neuen Rechner gleich beim ersten
Start über „Ich habe schon eine Sicherung“.

Gebraucht wird das Passwort vom Zeitpunkt der Sicherung oder der Wiederherstellungsschlüssel.
"""


def create_backup(vault: Vault, reason: str = "manuell") -> Path:
    """Konsistente Kopie im laufenden Betrieb; alte Sicherungen werden aufgeräumt."""
    key = vault.key
    target = _target(vault, reason)
    with vault.access(), work_folder(vault.backup_dir) as folder:
        source, destination = db.open_file(vault.path, key), db.open_file(folder / DATABASE, key)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        _pack(folder, target, {DATABASE: folder / DATABASE, KEYFILE: vault.key_path})
    for old in _surplus(list_backups(vault.backup_dir, vault.path.stem)):
        try:
            old.unlink(missing_ok=True)
        except OSError as exc:
            # Unter Windows gesperrt, solange sie etwa heruntergeladen wird. Die neue Sicherung gibt es trotzdem.
            log.warning("Alte Sicherung nicht gelöscht (%s)", type(exc).__name__)
    return target


def _surplus(backups: list[Path]) -> list[Path]:
    totals = accumulate(p.stat().st_size for p in backups)
    return [p for i, (p, total) in enumerate(zip(backups, totals, strict=True))
            if i >= KEEP or (i >= KEEP_ALWAYS and total > MAX_TOTAL_BYTES)]


def list_backups(backup_dir: Path, stem: str) -> list[Path]:
    """Neueste zuerst. Mit `.db` enden Sicherungen, die sich nicht nachträglich verschlüsseln ließen."""
    if not backup_dir.exists():
        return []
    return sorted((p for suffix in (SUFFIX, OLD_SUFFIX) for p in backup_dir.glob(f"{stem}-*{suffix}")),
                  key=lambda p: p.name, reverse=True)


def encrypt_old_backups(vault: Vault) -> None:
    """Sicherungen aus Programmversionen ohne Verschlüsselung umwandeln."""
    if not vault.backup_dir.exists():
        return
    for leftover in vault.backup_dir.glob(f"{vault.path.stem}-*{OLD_SUFFIX}.unvollstaendig*"):
        leftover.unlink()
    for old in vault.backup_dir.glob(f"{vault.path.stem}-*{OLD_SUFFIX}"):
        try:
            _pack_plain(vault, old, old.with_suffix(SUFFIX))
            db.remove(old)
        except (sqlite3.DatabaseError, db.CopyError, OSError) as exc:
            # Die Anmeldung soll daran nicht scheitern. Die Datei bleibt und steht als unverschlüsselt in der Liste.
            log.warning("Alte Sicherung nicht verschlüsselt (%s)", type(exc).__name__)


def archive_current(vault: Vault, other: Vault) -> Path | None:
    """Aktuellen Stand vor einer Wiederherstellung ablegen, auch ohne sein Passwort zu kennen.

    Eine noch unverschlüsselte Datenbank wird mit dem Schlüssel von `other` verschlüsselt.
    """
    if not vault.exists:
        return None
    target = _target(vault, "vor-wiederherstellung")
    if vault.is_plain:
        _pack_plain(other, vault.path, target)
        return target
    # Unverändert kopieren. Eine WAL-Datei gibt es nur nach einem Absturz, dann gehört sie dazu.
    members = {DATABASE: vault.path, WAL: vault.path.with_name(f"{vault.path.name}-wal"), KEYFILE: vault.key_path}
    with work_folder(vault.backup_dir) as folder:
        _pack(folder, target, {name: path for name, path in members.items() if path.exists()})
    return target


def unpack(source: Path, vault: Vault) -> bool:
    """Datenbank und Schlüsseldatei einer Sicherung an die Stelle von `vault` legen. False: keine Sicherung."""
    if db.is_plain(source):
        vault.path.touch(mode=0o600)
        shutil.copyfile(source, vault.path)
        return True
    if not zipfile.is_zipfile(source):
        return False
    with zipfile.ZipFile(source) as archive:
        if not {DATABASE, KEYFILE} <= set(archive.namelist()):
            return False
        targets = {DATABASE: vault.path, WAL: vault.path.with_name(f"{vault.path.name}-wal"), KEYFILE: vault.key_path}
        for name in targets.keys() & set(archive.namelist()):
            targets[name].touch(mode=0o600)
            with archive.open(name) as member, targets[name].open("wb") as file:
                shutil.copyfileobj(member, file)
    return True


@contextmanager
def work_folder(parent: Path) -> Iterator[Path]:
    """Nur für den Besitzer lesbarer Ordner, der in jedem Fall wieder verschwindet."""
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".unvollstaendig-", dir=parent, ignore_cleanup_errors=True) as folder:
        yield Path(folder)


def _target(vault: Vault, reason: str) -> Path:
    return vault.backup_dir / f"{vault.path.stem}-{datetime.now():%Y%m%d-%H%M%S-%f}-{reason}{SUFFIX}"


def _pack_plain(vault: Vault, plain: Path, target: Path) -> None:
    with work_folder(target.parent) as folder:
        db.encrypt_copy(plain, folder / DATABASE, vault.key)
        _pack(folder, target, {DATABASE: folder / DATABASE, KEYFILE: vault.key_path})


def _pack(folder: Path, target: Path, members: dict[str, Path]) -> None:
    # Erst im Arbeitsordner schreiben: Eine abgebrochene Kopie darf nie als Sicherung in der Liste stehen.
    package = folder / "paket"
    package.touch(mode=0o600)
    with zipfile.ZipFile(package, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("LIESMICH.txt", _README)
        for name, path in members.items():
            archive.write(path, name)
    package.replace(target)
