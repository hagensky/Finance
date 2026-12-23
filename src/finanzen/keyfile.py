"""Schlüsseldatei: der Datenschlüssel, eingepackt mit Passwort und Wiederherstellungsschlüssel.

Datenbank und Sicherungen sind mit einem zufälligen Datenschlüssel verschlüsselt. Auf der Platte liegt er nur
eingepackt: Aus dem Passwort entsteht mit scrypt ein Schlüssel, der den Datenschlüssel verschließt (libsodium
SecretBox). Dasselbe noch einmal mit dem Wiederherstellungsschlüssel. Ein neues Passwort packt den Datenschlüssel
nur neu ein, die Datenbank selbst muss dafür nicht umgeschrieben werden.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

VERSION = 1
PASSWORD, RECOVERY = "password", "recovery"
_SCRYPT = {"n": 2**17, "r": 8, "p": 1}
_MAX_MEMORY = 256 * 1024 * 1024


class WrongSecret(Exception):
    """Passwort oder Wiederherstellungsschlüssel passt nicht."""


class KeyFileError(Exception):
    """Schlüsseldatei fehlt oder ist unbrauchbar."""


@dataclass
class KeyFile:
    id: str  # Kennung des Datenschlüssels, verrät nichts über ihn
    slots: dict[str, dict]

    @classmethod
    def create(cls, password: str) -> tuple[KeyFile, str, str]:
        """Neuer Datenschlüssel. Liefert Schlüsseldatei, Datenschlüssel und Wiederherstellungsschlüssel."""
        key, recovery = secrets.token_hex(32), new_recovery_key()
        keyfile = cls(secrets.token_hex(8), {})
        keyfile.wrap(PASSWORD, password, key)
        keyfile.wrap(RECOVERY, recovery, key)
        return keyfile, key, recovery

    @classmethod
    def load(cls, path: Path) -> KeyFile:
        try:
            data = json.loads(path.read_text("utf-8"))
            version, keyfile = data["version"], cls(str(data["id"]), {PASSWORD: data[PASSWORD], RECOVERY: data[RECOVERY]})
        except FileNotFoundError as exc:
            raise KeyFileError(f"Die Schlüsseldatei {path.name} fehlt. Ohne sie lässt sich die Datenbank nicht öffnen. "
                               "Jede Sicherung enthält eine Kopie, siehe README, „Wiederherstellen“.") from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise KeyFileError(f"Die Schlüsseldatei {path.name} ist beschädigt. "
                               "Jede Sicherung enthält eine Kopie, siehe README, „Wiederherstellen“.") from exc
        if version != VERSION:
            raise KeyFileError("Die Schlüsseldatei stammt aus einer neueren Programmversion. Bitte aktualisieren.")
        return keyfile

    def save(self, path: Path) -> None:
        """Ganz oder gar nicht schreiben, und erst zurückkehren, wenn es auf der Platte steht."""
        partial = path.with_name(f"{path.name}.neu")
        partial.unlink(missing_ok=True)
        with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            json.dump({"version": VERSION, "id": self.id, **self.slots}, file, indent=1)
            file.flush()
            os.fsync(file.fileno())
        partial.replace(path)
        sync_folder(path.parent)

    def wrap(self, slot: str, secret: str, key: str) -> None:
        salt = secrets.token_bytes(16)
        box = SecretBox(_derive(secret, salt, **_SCRYPT)).encrypt(bytes.fromhex(key))
        self.slots[slot] = {**_SCRYPT, "salt": salt.hex(), "box": box.hex()}

    def unwrap(self, slot: str, secret: str) -> str:
        """Datenschlüssel auspacken oder WrongSecret."""
        if slot == RECOVERY:
            secret = normalize_recovery_key(secret)
        try:
            entry = self.slots[slot]
            wrapping_key = _derive(secret, bytes.fromhex(entry["salt"]), entry["n"], entry["r"], entry["p"])
            key = SecretBox(wrapping_key).decrypt(bytes.fromhex(entry["box"])).hex()
        except CryptoError as exc:
            raise WrongSecret from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise KeyFileError("Die Schlüsseldatei ist beschädigt.") from exc
        if len(key) != 64:
            raise KeyFileError("Die Schlüsseldatei ist beschädigt.")
        return key


def _derive(secret: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    # NFC: „ä“ soll auf jedem System dasselbe Passwort ergeben.
    return hashlib.scrypt(unicodedata.normalize("NFC", secret).encode(), salt=salt, n=n, r=r, p=p, maxmem=_MAX_MEMORY, dklen=32)


def new_recovery_key() -> str:
    """160 zufällige Bit als acht Vierergruppen, ohne die leicht verwechselbaren Ziffern 0, 1, 8 und 9."""
    text = base64.b32encode(secrets.token_bytes(20)).decode()
    return "-".join(text[i:i + 4] for i in range(0, len(text), 4))


def normalize_recovery_key(text: str) -> str:
    """Abgetippt zählt weder Groß-/Kleinschreibung noch die Gliederung."""
    plain = re.sub(r"[^A-Z0-9]", "", text.upper()).translate(str.maketrans("018", "OIB"))
    return "-".join(plain[i:i + 4] for i in range(0, len(plain), 4))


def sync_folder(folder: Path) -> None:
    """Umbenennungen dauerhaft machen. Unter Windows nicht möglich und nicht nötig."""
    if os.name != "posix":
        return
    handle = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)
