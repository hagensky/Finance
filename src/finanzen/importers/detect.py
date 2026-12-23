"""Dateiformat bestimmen."""

from __future__ import annotations

from . import camt, dkb, mt940
from .base import ParsedStatement, StatementError, decode


def parse_file(data: bytes, filename: str = "") -> ParsedStatement | None:
    """Bekanntes Format einlesen. None bedeutet: CSV mit eigener Spaltenzuordnung nötig."""
    if not data.strip():
        raise StatementError("Die Datei ist leer.")
    head = data.lstrip(b"\xef\xbb\xbf \r\n\t")[:200]
    if head.startswith(b"%PDF"):
        raise StatementError("PDF-Auszüge lassen sich nicht einlesen. Bitte im Banking den CSV-Export verwenden.")
    if head.startswith(b"PK"):
        raise StatementError("Bitte die ZIP- bzw. Excel-Datei erst entpacken oder als CSV speichern.")
    try:
        if head.startswith(b"<"):
            return camt.parse_bytes(data)
        text = decode(data)
        return mt940.parse(text) or dkb.parse(text)
    except StatementError:
        raise
    except Exception as exc:  # Bibliotheken melden kaputte Dateien auf viele Arten, die Oberfläche braucht einen Satz.
        raise StatementError("Die Datei ließ sich nicht einlesen. Sie ist beschädigt oder anders aufgebaut als erwartet. "
                             f"({type(exc).__name__})") from exc
