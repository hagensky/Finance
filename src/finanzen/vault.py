"""Die verschlüsselte Datenbank: anlegen, entsperren, Passwort ändern, ältere Datenbanken umwandeln.

Nach dem Start ist die Datenbank gesperrt. Die erste Anmeldung entsperrt sie, der Datenschlüssel bleibt dann bis zum
Beenden im Arbeitsspeicher. Alle Zugriffe laufen über `Vault.session()`.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

from sqlcipher3 import dbapi2 as sqlite3

from . import db, seed
from .config import Config
from .keyfile import PASSWORD, RECOVERY, KeyFile, KeyFileError, WrongSecret, new_recovery_key, sync_folder
from .services import backup

log = logging.getLogger(__name__)
MIN_PASSWORD_LENGTH = 10


class Locked(Exception):
    """Die Datenbank ist noch nicht entsperrt."""


class VaultError(Exception):
    """Die Datenbank lässt sich nicht öffnen. Der Text ist für die Oberfläche gedacht."""


GIVE_WAY_SECONDS = 0.5


class _Gate:
    """Beliebig viele dürfen gleichzeitig zugreifen, aber niemand, während die Datenbank ausgetauscht wird."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._users = 0
        self._waiting = 0  # so viele wollen gerade alleinigen Zugriff
        self._closed = False

    @contextmanager
    def shared(self) -> Iterator[None]:
        with self._changed:
            # Wer alleinigen Zugriff braucht, geht vor. Sonst käme er bei vielen Anfragen nie an die Reihe. Gewartet wird nur
            # kurz, denn ein verschachtelter Zugriff muss weiterlaufen, damit der äußere fertig wird.
            self._changed.wait_for(lambda: not self._waiting, GIVE_WAY_SECONDS)
            self._changed.wait_for(lambda: not self._closed)
            self._users += 1
        try:
            yield
        finally:
            with self._changed:
                self._users -= 1
                self._changed.notify_all()

    @contextmanager
    def exclusive(self, timeout: float) -> Iterator[None]:
        with self._changed:
            # Erst schließen, wenn niemand mehr zugreift. So kann auch ein verschachtelter Zugriff nicht hängen bleiben.
            self._waiting += 1
            try:
                if not self._changed.wait_for(lambda: not self._closed and self._users == 0, timeout):
                    raise VaultError("Die Datenbank ist gerade in Benutzung. Bitte gleich noch einmal versuchen.")
                self._closed = True
            finally:
                self._waiting -= 1
                self._changed.notify_all()
        try:
            yield
        finally:
            with self._changed:
                self._closed = False
                self._changed.notify_all()


class Vault:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.path = config.db_path
        self.key_path = config.key_path
        self.backup_dir = config.backup_dir
        self._lock = threading.RLock()  # Entsperren, Umwandeln und Passwortwechsel nie gleichzeitig
        self._opened: tuple[str, str] | None = None  # (Kennung, Datenschlüssel)
        self._gate = _Gate()
        self._mismatch = False  # Passwort richtig, Datenbank trotzdem nicht zu öffnen

    # --- Zustand ---------------------------------------------------------------------------------

    @property
    def exists(self) -> bool:
        return self.path.exists() and self.path.stat().st_size > 0

    @property
    def is_plain(self) -> bool:
        """Datenbank aus einer Programmversion ohne Verschlüsselung."""
        return db.is_plain(self.path)

    @property
    def needs_setup(self) -> bool:
        # Mit Sperre: Ein Lesezugriff während des Umwandelns könnte eine unverschlüsselte WAL-Datei hinterlassen.
        with self._lock:
            return not self.exists or (self.is_plain and not self._old_password_hash())

    @property
    def is_damaged(self) -> bool:
        """Niemand kommt mehr an die Daten, auch nicht mit dem richtigen Passwort. Dann hilft nur eine Sicherung."""
        if self.needs_setup or self.is_plain:
            return False
        try:
            KeyFile.load(self.key_path)
        except KeyFileError:
            return True
        return self._mismatch

    @property
    def key(self) -> str:
        """Datenschlüssel, oder Locked."""
        opened = self._opened
        if opened is None:
            raise Locked
        try:
            # Wurde von außen eine andere Datenbank eingespielt, gilt der gemerkte Schlüssel nicht mehr.
            current = KeyFile.load(self.key_path).id
        except KeyFileError as exc:
            raise Locked from exc
        if current != opened[0]:
            raise Locked
        return opened[1]

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        with self.access(), db.session(self.path, self.key) as conn:
            yield conn

    def access(self) -> AbstractContextManager[None]:
        """Solange dieser Block läuft, wird die Datenbank nicht ausgetauscht. In `session()` schon enthalten."""
        return self._gate.shared()

    @contextmanager
    def replacing(self) -> Iterator[None]:
        """Alleiniger Zugriff, um die Dateien auszutauschen. Danach ist die Datenbank gesperrt."""
        with self._lock, self._gate.exclusive(timeout=10):
            self._opened = None
            yield

    # --- Anlegen und entsperren ------------------------------------------------------------------

    def create(self, password: str) -> str:
        """Erstes Passwort setzen. Liefert den Wiederherstellungsschlüssel.

        Eine unverschlüsselte Datenbank wird übernommen, auch wenn ihr altes Passwort vergessen ist: Wer die Datei hat,
        kann sie ohnehin lesen. Ob das erlaubt ist, entscheidet der Aufrufer über `needs_setup`.
        """
        check_length(password)
        with self._lock:
            if self.exists and not self.is_plain:
                raise VaultError("Es ist bereits ein Passwort eingerichtet.")
            if self.exists:
                return self._convert(password)
            db.remove(self.path)
            keyfile, key, recovery = KeyFile.create(password)
            db.prepare_folder(self.path.parent)
            keyfile.save(self.key_path)
            self._open(keyfile, key)
            return recovery

    def unlock(self, password: str) -> str | None:
        """Passwort prüfen und die Datenbank entsperren, sonst WrongSecret.

        Liefert einen Wiederherstellungsschlüssel, wenn dabei eine ältere Datenbank verschlüsselt wurde.
        """
        with self._lock:
            if self.is_plain:
                if not _verify_old_password(password, self._old_password_hash()):
                    raise WrongSecret
                return self._convert(password)
            self._open(*self._unwrap(password, PASSWORD))
            return None

    def unlock_with_any(self, secret: str) -> str | None:
        """Wie `unlock`, nimmt aber auch den Wiederherstellungsschlüssel."""
        with self._lock:
            if self.is_plain:
                return self.unlock(secret)
            self._open(*self._unwrap(secret, PASSWORD, RECOVERY))
            return None

    def _unwrap(self, secret: str, *slots: str) -> tuple[KeyFile, str]:
        try:
            keyfile = KeyFile.load(self.key_path)
            for slot in slots:
                try:
                    return keyfile, keyfile.unwrap(slot, secret)
                except WrongSecret:
                    continue
        except KeyFileError as exc:
            raise VaultError(str(exc)) from exc
        raise WrongSecret

    def _open(self, keyfile: KeyFile, key: str) -> None:
        if self._opened == (keyfile.id, key):
            return
        try:
            db.init_db(self.path, key)
            with db.session(self.path, key) as conn:
                seed.seed_categories(conn)
        except db.NewerDatabase as exc:
            raise VaultError(str(exc)) from exc
        except sqlite3.DatabaseError as exc:
            if "not a database" not in str(exc):
                raise
            self._mismatch = True
            raise VaultError("Schlüsseldatei und Datenbank passen nicht zusammen, oder die Datenbank ist beschädigt. "
                             "Spiele eine Sicherung ein, siehe README, „Wiederherstellen“.") from exc
        self._opened, self._mismatch = (keyfile.id, key), False
        backup.encrypt_old_backups(self)

    # --- Passwort und Wiederherstellungsschlüssel --------------------------------------------------

    def set_password(self, secret: str, new: str, *slots: str) -> None:
        """Neues Passwort. `slots` legt fest, was als `secret` zählt, ohne Angabe nur das bisherige Passwort."""
        check_length(new)
        with self._lock:
            keyfile, key = self._unwrap(secret, *(slots or (PASSWORD,)))
            self._open(keyfile, key)
            keyfile.wrap(PASSWORD, new, key)
            keyfile.save(self.key_path)
            with self.session() as conn:
                conn.execute("DELETE FROM login_sessions")

    def replace_recovery_key(self, password: str) -> str:
        """Neuer Wiederherstellungsschlüssel, der alte gilt nur noch für ältere Sicherungen."""
        with self._lock:
            keyfile, key = self._unwrap(password, PASSWORD)
            recovery = new_recovery_key()
            keyfile.wrap(RECOVERY, recovery, key)
            with self.session() as conn:
                db.set_setting(conn, "recovery_confirmed", "0")
            keyfile.save(self.key_path)
            return recovery

    def confirm_recovery_key(self) -> None:
        """Der Wiederherstellungsschlüssel ist notiert, die Oberfläche fragt nicht mehr danach."""
        with self.session() as conn:
            db.set_setting(conn, "recovery_confirmed", "1")

    # --- Ältere, unverschlüsselte Datenbanken ------------------------------------------------------

    def _old_password_hash(self) -> str:
        conn = db.open_file(self.path)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = 'password_hash'").fetchone()
            return row[0] if row else ""
        except sqlite3.OperationalError:  # noch ohne Tabellen
            return ""
        finally:
            conn.close()

    def _convert(self, password: str) -> str:
        """Unverschlüsselte Datenbank durch eine verschlüsselte ersetzen.

        Das Original bleibt, bis die Kopie verglichen und die Schlüsseldatei sicher gespeichert ist. Bricht es vorher ab,
        beginnt die nächste Anmeldung von vorn.
        """
        encrypted = self.path.with_name(f"{self.path.name}.neu")
        db.remove(encrypted)
        try:
            # Ohne eigene WAL-Datei: Sie würde sonst nach dem Tausch neben der verschlüsselten Datenbank liegen.
            db.leave_wal_mode(self.path)
            keyfile, key, recovery = KeyFile.create(password)
            db.encrypt_copy(self.path, encrypted, key)
            keyfile.save(self.key_path)
            db.remove(self.path, only_side_files=True)
            encrypted.replace(self.path)
        except (sqlite3.DatabaseError, db.CopyError, OSError) as exc:
            db.remove(encrypted)
            log.warning("Verschlüsseln fehlgeschlagen (%s)", type(exc).__name__)
            raise VaultError("Die Datenbank konnte nicht verschlüsselt werden und ist unverändert. Läuft die Anwendung noch "
                             "ein zweites Mal, oder ist die Festplatte voll?") from exc
        sync_folder(self.path.parent)
        self._open(keyfile, key)
        with self.session() as conn:
            conn.execute("DELETE FROM settings WHERE key = 'password_hash'")
        return recovery


def check_length(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein.")


def _verify_old_password(password: str, stored: str) -> bool:
    """Prüfsumme aus Programmversionen ohne Verschlüsselung."""
    try:
        scheme, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)
    return scheme == "scrypt" and hmac.compare_digest(candidate.hex(), digest)
