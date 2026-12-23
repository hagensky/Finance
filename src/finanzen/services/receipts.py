"""Belege: PDF und Bilder an Umsätzen.

Sie liegen in der verschlüsselten Datenbank. Dadurch sind sie geschützt wie die Umsätze und in jeder Sicherung enthalten.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso

MAX_BYTES = 10 * 1024 * 1024
MAX_PER_TRANSACTION = 20
MAX_NAME_LENGTH = 120
# Nur Formate, in denen der Browser nichts im Namen der Anwendung ausführt. SVG und HTML gehören nicht dazu.
_EXTENSIONS = {"application/pdf": (".pdf",), "image/jpeg": (".jpg", ".jpeg"), "image/png": (".png",), "image/webp": (".webp",)}
_COLUMNS = "id, transaction_id, name, media_type, size, created_at"  # ohne den Inhalt


def store(conn: sqlite3.Connection, transaction_id: int, name: str, content: bytes) -> int:
    """Beleg speichern. Dieselbe Datei am selben Umsatz gibt es nur einmal. Wirft ValueError mit einer Meldung."""
    if len(content) > MAX_BYTES:
        raise ValueError("Der Beleg ist größer als 10 MB.")
    media_type = _media_type(content)
    digest = hashlib.sha256(content).hexdigest()
    known = conn.execute("SELECT id FROM receipts WHERE transaction_id = ? AND digest = ?", (transaction_id, digest)).fetchone()
    if known:
        return known["id"]
    if conn.execute("SELECT COUNT(*) FROM receipts WHERE transaction_id = ?", (transaction_id,)).fetchone()[0] >= MAX_PER_TRANSACTION:
        raise ValueError(f"Mehr als {MAX_PER_TRANSACTION} Belege passen nicht an einen Umsatz.")
    return conn.execute(
        "INSERT INTO receipts(transaction_id, name, media_type, size, digest, created_at, content) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (transaction_id, _safe_name(name, media_type), media_type, len(content), digest, now_iso(), content)).lastrowid


def by_transaction(conn: sqlite3.Connection, transaction_ids: Iterable[int]) -> dict[int, list[dict]]:
    """Angaben zu den Belegen je Umsatz, älteste zuerst."""
    ids = list(transaction_ids)
    result: dict[int, list[dict]] = defaultdict(list)
    for row in conn.execute(
        f"SELECT {_COLUMNS} FROM receipts WHERE transaction_id IN ({','.join('?' * len(ids))}) ORDER BY id", ids):
        result[row["transaction_id"]].append(dict(row))
    return result


def _media_type(content: bytes) -> str:
    """Am Inhalt erkannt. Dateiname und Angabe des Browsers können falsch sein."""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if b"%PDF-" in content[:1024]:
        return "application/pdf"
    if not content:
        raise ValueError("Die Datei ist leer.")
    raise ValueError("Als Beleg gehen PDF-Dateien und Bilder in den Formaten JPEG, PNG und WebP.")


def _safe_name(name: str, media_type: str) -> str:
    """Anzeigename ohne Pfad und Steuerzeichen, mit einer Endung, die zum Inhalt passt."""
    name = unicodedata.normalize("NFC", re.split(r"[/\\]", name)[-1])
    # Auch unsichtbare Zeichen, die etwa die Schreibrichtung umkehren und so eine andere Endung vortäuschen.
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C")
    name = re.sub(r'[<>:"|?*]', "_", name).strip(" .")
    extensions = _EXTENSIONS[media_type]
    extension = next((e for e in extensions if name.lower().endswith(e)), None)
    stem = name[:-len(extension)] if extension else name
    extension = extension or extensions[0]
    return (stem[:MAX_NAME_LENGTH - len(extension)].strip(" .") or "Beleg") + extension
