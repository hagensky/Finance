"""Beträge und Datumsangaben in deutscher Schreibweise lesen."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

_DATE_FORMATS = ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%Y%m%d")


MAX_CENTS = 10**15  # zehn Billionen Euro; darüber ist es kein Betrag, sondern ein Lesefehler


def to_cents(value: Decimal | float | int | str) -> int:
    """Wirft ValueError, wenn der Wert keine Zahl ist."""
    try:
        cents = int((Decimal(str(value)) * 100).quantize(Decimal(1)))
    except (InvalidOperation, OverflowError, ValueError) as exc:
        raise ValueError(f"Kein gültiger Betrag: {str(value)!r}") from exc
    if abs(cents) > MAX_CENTS:
        raise ValueError(f"Kein gültiger Betrag: {str(value)!r}")
    return cents


def parse_amount(text: str) -> int:
    """'-1.234,56 €', '1,234.56', '12,5' oder '−3' → Cent. Wirft ValueError, wenn nicht lesbar."""
    raw = text.replace("−", "-").replace("\u00a0", " ")
    raw = re.sub(r"(?i)eur|€|\s|'", "", raw)
    negative = False
    if raw.endswith("-"):  # manche Banken stellen das Vorzeichen nach
        negative, raw = True, raw[:-1]
    if raw[:1] in "+-" and raw:
        negative, raw = negative or raw[0] == "-", raw[1:]
    comma, dot = raw.rfind(","), raw.rfind(".")
    if comma >= 0 and dot >= 0:
        raw = raw.replace(".", "").replace(",", ".") if comma > dot else raw.replace(",", "")
    elif comma >= 0:
        raw = raw.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):  # '1.234' ist im Deutschen eintausend…
        raw = raw.replace(".", "")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", raw):
        raise ValueError(f"Kein gültiger Betrag: {text!r}")
    cents = to_cents(raw)
    return -cents if negative else cents


def parse_date(text: str) -> date:
    text = text.strip()
    candidate = text.split("T")[0].split(" ")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(candidate, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Kein gültiges Datum: {text!r}")


def format_eur(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    euros, rest = divmod(abs(cents), 100)
    return f"{sign}{euros:,}".replace(",", ".") + f",{rest:02d} €"
