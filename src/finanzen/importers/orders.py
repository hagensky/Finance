"""Exportdateien von PayPal und Amazon. Sie enthalten keine Kontobewegungen, sondern erklären welche.

Die Spaltennamen unterscheiden sich je nach Sprache und Berichtsart. Bekannte Namen erkennt `guess_mapping`,
sonst ordnet der Benutzer die Spalten zu.
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
import zlib
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date

from ..money import parse_amount, parse_date
from ..textnorm import clean, normalize
from .base import StatementError, decode, read_csv
from .generic_csv import DELIMITERS, sniff

PROVIDERS = {"paypal": "PayPal", "amazon": "Amazon"}
MAX_UNPACKED = 50 * 1024 * 1024  # schützt vor Archiven, die sich riesig entpacken

# Feld → Spaltennamen (normalisiert), beste Treffer zuerst.
_COLUMNS: dict[str, dict[str, tuple[str, ...]]] = {
    "paypal": {
        "date": ("datum", "date"),
        "time": ("uhrzeit", "time"),
        "name": ("name",),
        "amount": ("brutto", "gross", "betrag", "amount"),
        "currency": ("waehrung", "currency"),
        "kind": ("typ", "type", "beschreibung", "description"),
        "status": ("status",),
        "reference": ("transaktionscode", "transaction id"),
        "related": ("zugehoeriger transaktionscode", "reference txn id"),
        "impact": ("auswirkung auf guthaben", "balance impact"),
        "item": ("artikelbezeichnung", "item title", "betreff", "subject"),
    },
    "amazon": {
        "date": ("order date", "bestelldatum", "date", "datum"),
        "shipped": ("ship date", "versanddatum"),
        "name": ("product name", "produktname", "artikelname", "title", "titel", "items", "artikel"),
        "amount": ("total owed", "total amount", "item total", "gesamtbetrag", "total", "gesamt"),
        "currency": ("currency", "waehrung"),
        "status": ("order status", "bestellstatus"),
        "reference": ("order id", "bestellnummer"),
        "parcel": ("carrier name tracking number", "tracking number", "sendungsnummer"),
    },
}
_REQUIRED = ("date", "name", "amount")

# PayPal: Zeilen, die nur zeigen, woher das Geld für eine Zahlung kam.
_CONVERSION = re.compile(r"waehrungsumrechnung|currency conversion")
_FUNDING = re.compile(r"bankgutschrift|abbuchung|bankkonto|bank deposit|withdrawal|to bank|kartengutschrift|"
                      r"kreditkartenkonto|card deposit|einzahlung")
# PayPal: noch keine Zahlung oder keine mehr.
_NOT_FINAL = re.compile(r"autorisierung|authorization|einbehalt|zurueckbehalt|\bhold\b|reserv|^bestellung$|^order$")
_NOT_DONE = re.compile(r"ausstehend|pending|abgelehnt|denied|declined|storniert|cancell?ed|fehlgeschlagen|failed|"
                       r"nicht eingezogen|unclaimed|abgelaufen|expired|aufgehoben|voided")


@dataclass
class OrderItem:
    name: str
    amount_cents: int | None = None


@dataclass
class RawOrder:
    """Eine Zahlung, wie sie auf dem Bankkonto erscheinen sollte. Ausgaben sind negativ."""

    reference: str
    order_ref: str
    date: date
    amount_cents: int
    merchant: str
    items: list[OrderItem] = field(default_factory=list)


@dataclass
class OrderFile:
    provider: str
    orders: list[RawOrder]
    unreadable: int = 0  # Zeilen ohne lesbares Datum oder ohne lesbaren Betrag
    foreign: int = 0  # Zahlungen in fremder Währung ohne Betrag in Euro


@dataclass
class OrderMapping:
    provider: str
    delimiter: str
    header_row: int
    columns: dict[str, int | None]  # Feld → Position der Spalte

    @property
    def usable(self) -> bool:
        return all(self.columns.get(name) is not None for name in _REQUIRED)

    def as_dict(self) -> dict:
        return asdict(self)

    def check(self) -> None:
        """Von außen gelieferte Zuordnung prüfen, wirft ValueError."""
        positions = [self.header_row, *(v for v in self.columns.values() if v is not None)]
        if (self.provider not in PROVIDERS or self.delimiter not in DELIMITERS
                or not set(self.columns) <= set(_COLUMNS[self.provider])
                or any(type(v) is not int or v < 0 for v in positions)):
            raise ValueError("Ungültige Spaltenzuordnung")


def guess_mapping(text: str, provider: str = "") -> OrderMapping | None:
    """Spalten anhand ihrer Namen zuordnen. None: weder als PayPal- noch als Amazon-Datei zu erkennen."""
    delimiter, header_row = sniff(text)
    header = [normalize(c) for c in read_csv(text, delimiter)[header_row]]
    provider = provider or _detect(header)
    if not provider:
        return None
    columns = {
        name: next((header.index(label) for label in labels if label in header), None)
        for name, labels in _COLUMNS[provider].items()
    }
    return OrderMapping(provider, delimiter, header_row, columns)


def _detect(header: list[str]) -> str:
    known = {name: set(header) & set(labels) for name, labels in _COLUMNS["paypal"].items()}
    if known["reference"] and known["amount"] and known["name"]:
        return "paypal"
    known = {name: set(header) & set(labels) for name, labels in _COLUMNS["amazon"].items()}
    return "amazon" if known["reference"] and known["name"] else ""


def read_text(data: bytes) -> str:
    """Inhalt der Datei. Amazon liefert ein ZIP-Archiv, darin zählen die Tabellen mit den Bestellungen."""
    if not data.startswith(b"PK"):
        return decode(data)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            texts = [decode(_unpack(archive, info)) for info in archive.infolist()
                     if info.filename.lower().endswith(".csv") and "__MACOSX" not in info.filename]
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError) as exc:
        raise StatementError("Das ZIP-Archiv ist beschädigt oder mit einem Passwort geschützt.") from exc
    texts = [t for t in texts if t.strip() and _provider(t)]
    if not texts:
        raise StatementError("Im ZIP-Archiv ist keine Datei mit Bestellungen von Amazon oder Zahlungen von PayPal.")
    # Lange Listen sind auf mehrere Tabellen mit denselben Spalten verteilt.
    first, *others = texts
    header = first.lstrip().splitlines()[0]
    parts = [first.rstrip("\r\n")]
    parts += [t.strip().split("\n", 1)[1] for t in others if t.lstrip().splitlines()[0] == header and "\n" in t.strip()]
    return "\n".join(parts)


def _unpack(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    with archive.open(info) as packed:
        data = packed.read(MAX_UNPACKED + 1)
    if len(data) > MAX_UNPACKED:
        raise StatementError("Eine Tabelle im ZIP-Archiv ist zu groß.")
    return data


def detect(data: bytes) -> str:
    """'paypal', 'amazon' oder leer."""
    try:
        return _provider(read_text(data)) if data.strip() else ""
    except StatementError:
        return ""


def _provider(text: str) -> str:
    try:
        mapping = guess_mapping(text)
    except StatementError:
        return ""
    return mapping.provider if mapping and mapping.usable else ""


def _table(text: str, mapping: OrderMapping) -> list[list[str]]:
    table = read_csv(text, mapping.delimiter)[mapping.header_row:]
    if not table:
        raise StatementError("Die Datei passt nicht zur gewählten Spaltenzuordnung.")
    return table


def header_key(text: str, mapping: OrderMapping) -> str:
    return f"{mapping.provider}:" + "|".join(normalize(c) for c in _table(text, mapping)[0])


def table_preview(text: str, mapping: OrderMapping, limit: int = 4) -> dict:
    header, *body = _table(text, mapping)
    return {"header": header, "rows": [r for r in body if any(r)][:limit]}


def parse(text: str, mapping: OrderMapping) -> OrderFile:
    if not mapping.usable:
        raise StatementError("Bitte die Spalten für Datum, Betrag und Name zuordnen.")
    _, *body = _table(text, mapping)
    result = OrderFile(mapping.provider, [])

    def cell(row: list[str], name: str) -> str:
        position = mapping.columns.get(name)
        value = clean(row[position]) if position is not None and position < len(row) else ""
        return "" if normalize(value) in ("not available", "not applicable") else value

    lines = [r for r in body if any(r)]
    (_paypal if mapping.provider == "paypal" else _amazon)(lines, cell, result)
    return result


Cell = Callable[[list[str], str], str]


def _in_euro(currency: str) -> bool:
    return currency.upper() in ("", "EUR", "€")


# --- PayPal -----------------------------------------------------------------------------------------


@dataclass
class _Line:
    day: date
    moment: str
    name: str
    kind: str
    amount_cents: int
    euro: bool
    code: str
    related: str
    item: str
    helpers: list[_Line] = field(default_factory=list)

    @property
    def is_helper(self) -> bool:
        return not self.name or bool(_CONVERSION.search(self.kind) or _FUNDING.search(self.kind))


def _paypal(rows: list[list[str]], cell: Cell, result: OrderFile) -> None:
    lines: list[_Line] = []
    for row in rows:
        kind = normalize(cell(row, "kind"))
        if (_NOT_DONE.search(normalize(cell(row, "status"))) or _NOT_FINAL.search(kind)
                or normalize(cell(row, "impact")) == "memo"):
            continue
        try:
            day, amount = parse_date(cell(row, "date")), parse_amount(cell(row, "amount"))
        except ValueError:
            result.unreadable += 1
            continue
        if amount:
            lines.append(_Line(day, f"{day} {cell(row, 'time')}", cell(row, "name"), kind, amount,
                               _in_euro(cell(row, "currency")), cell(row, "reference"), cell(row, "related"),
                               cell(row, "item")))
    payments = _without_reservations([line for line in lines if not line.is_helper])
    by_code = {p.code: p for p in payments if p.code}
    by_moment: dict[str, list[_Line]] = defaultdict(list)
    for payment in payments:
        by_moment[payment.moment].append(payment)
    for helper in (line for line in lines if line.is_helper):
        # Ohne Verweis gehört die Zeile zur einzigen Zahlung in derselben Sekunde.
        together = by_moment[helper.moment] if ":" in helper.moment else []
        parent = by_code.get(helper.related) or (together[0] if len(together) == 1 else None)
        if parent:
            parent.helpers.append(helper)
    seen: dict[str, int] = defaultdict(int)
    for payment in payments:
        amount = _charged(payment)
        if amount is None:
            result.foreign += 1
            continue
        reference = payment.code or _digest(payment.moment, payment.name, str(payment.amount_cents))
        seen[reference] += 1
        if seen[reference] > 1:
            reference = f"{reference}#{seen[reference]}"
        items = [OrderItem(payment.item)] if payment.item else []
        result.orders.append(RawOrder(reference, reference, payment.day, amount, payment.name, items))


def _without_reservations(payments: list[_Line]) -> list[_Line]:
    """Verweist eine Zahlung auf eine andere über denselben Betrag, war die andere nur die Genehmigung dafür."""
    confirmed = {(p.related, p.amount_cents) for p in payments if p.related and p.related != p.code}
    return [p for p in payments if (p.code, p.amount_cents) not in confirmed]


def _charged(payment: _Line) -> int | None:
    """Was die Bank gebucht hat: bei Teilzahlung aus dem Guthaben weniger, bei fremder Währung der Gegenwert in Euro."""
    sign = 1 if payment.amount_cents > 0 else -1
    funding = sum(h.amount_cents for h in payment.helpers if h.euro and not _CONVERSION.search(h.kind))
    if funding * sign < 0:
        return -funding
    if payment.euro:
        return payment.amount_cents
    converted = sum(h.amount_cents for h in payment.helpers if h.euro and _CONVERSION.search(h.kind))
    return converted if converted * sign > 0 else None


# --- Amazon -----------------------------------------------------------------------------------------


def _amazon(rows: list[list[str]], cell: Cell, result: OrderFile) -> None:
    """Je Zeile ein Artikel. Amazon bucht beim Versand ab, deshalb zählt jede Lieferung als eigene Zahlung."""
    parcels: dict[tuple[str, str], RawOrder] = {}
    for row in rows:
        if re.search(r"storniert|cancell?ed", normalize(cell(row, "status"))):
            continue
        try:
            ordered, amount = parse_date(cell(row, "date")), parse_amount(cell(row, "amount"))
        except ValueError:
            result.unreadable += 1
            continue
        if not amount:
            continue
        if not _in_euro(cell(row, "currency")):
            result.foreign += 1
            continue
        shipped = cell(row, "shipped")
        try:
            day = parse_date(shipped) if shipped else ordered
        except ValueError:
            day, shipped = ordered, ""
        name = cell(row, "name")
        order_ref = cell(row, "reference") or _digest(str(ordered), name, str(amount))
        parcel = f"{shipped} {cell(row, 'parcel')}".strip()
        order = parcels.get((order_ref, parcel))
        if order is None:
            reference = f"{order_ref}/{_digest(parcel)}" if parcel else order_ref
            order = parcels[order_ref, parcel] = RawOrder(reference, order_ref, day, 0, "Amazon")
            result.orders.append(order)
        order.amount_cents -= amount
        order.items.append(OrderItem(name or "Artikel ohne Namen", -amount))


def _digest(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]
