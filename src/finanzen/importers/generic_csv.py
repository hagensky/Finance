"""Beliebige CSV-Dateien anderer Banken und Dienste, über eine Spaltenzuordnung."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass

from ..money import parse_amount, parse_date
from ..textnorm import normalize
from .base import ParsedStatement, RawTransaction, StatementError, read_csv

DELIMITERS = (";", ",", "\t", "|")

# Feld → typische Spaltennamen (normalisiert), beste Treffer zuerst.
_GUESSES: dict[str, tuple[str, ...]] = {
    "booking_date": ("buchungsdatum", "buchungstag", "buchung", "datum", "date", "booking date", "transaktionsdatum",
                     "completed date", "belegdatum"),
    "value_date": ("wertstellung", "valuta", "valutadatum", "wertstellungsdatum", "value date"),
    "amount": ("betrag", "umsatz", "amount", "betrag eur", "umsatz in eur", "netto", "net", "wert"),
    "debit": ("soll", "belastung", "ausgang", "debit", "lastschrift"),
    "credit": ("haben", "gutschrift", "eingang", "credit"),
    "counterparty": ("empfaenger", "beguenstigter zahlungspflichtiger", "auftraggeber empfaenger",
                     "auftraggeber beguenstigter", "name zahlungsbeteiligter", "zahlungsempfaenger", "name", "payee",
                     "partner name", "haendler", "description", "beschreibung"),
    "purpose": ("verwendungszweck", "buchungsdetails", "reference", "payment reference", "zweck", "betreff", "notiz",
                "buchungstext", "memo"),
    "booking_type": ("umsatzart", "umsatztyp", "vorgang", "typ", "type", "buchungstext"),
    "counterparty_iban": ("iban", "kontonummer iban", "iban zahlungsbeteiligter", "partner iban", "kontonummer"),
}


@dataclass
class CsvMapping:
    """Spaltenpositionen (0-basiert) je Feld; None = Spalte nicht vorhanden."""

    delimiter: str
    header_row: int
    booking_date: int | None = None
    value_date: int | None = None
    amount: int | None = None
    debit: int | None = None
    credit: int | None = None
    counterparty: int | None = None
    purpose: int | None = None
    booking_type: int | None = None
    counterparty_iban: int | None = None
    invert_sign: bool = False

    @property
    def usable(self) -> bool:
        return self.booking_date is not None and (
            self.amount is not None or self.debit is not None or self.credit is not None
        )

    def as_dict(self) -> dict:
        return asdict(self)

    def check(self) -> None:
        """Von außen gelieferte Zuordnung prüfen, wirft ValueError."""
        positions = {k: v for k, v in asdict(self).items() if k not in ("delimiter", "invert_sign")}
        if self.delimiter not in DELIMITERS or positions["header_row"] is None or any(
                v is not None and (type(v) is not int or v < 0) for v in positions.values()):
            raise ValueError("Ungültige Spaltenzuordnung")


def sniff(text: str) -> tuple[str, int]:
    """Trennzeichen und Kopfzeile: die erste Zeile mit der im Rest der Datei üblichen Spaltenzahl."""
    best: tuple[int, str, int] | None = None
    for delimiter in DELIMITERS:
        try:
            rows = read_csv(text, delimiter)
        except StatementError:
            continue
        widths = Counter(len(r) for r in rows if len(r) > 1 and any(r))
        if not widths:
            continue
        width, count = max(widths.items(), key=lambda item: (item[1], item[0]))
        if width < 2:
            continue
        header = next((i for i, r in enumerate(rows) if len(r) == width and sum(bool(c) for c in r) >= 2), None)
        if header is None:
            continue
        score = count * min(width, 12)
        if best is None or score > best[0]:
            best = (score, delimiter, header)
    if best is None:
        raise StatementError("Die Datei wurde nicht als CSV-Tabelle erkannt.")
    return best[1], best[2]


def guess_mapping(text: str) -> CsvMapping:
    delimiter, header_row = sniff(text)
    header = [normalize(c) for c in read_csv(text, delimiter)[header_row]]
    mapping = CsvMapping(delimiter=delimiter, header_row=header_row)
    used: set[int] = set()
    for name, labels in _GUESSES.items():
        position = next((header.index(label) for label in labels if label in header), None)
        if position is None:
            position = next(
                (i for label in labels if len(label) > 4 for i, cell in enumerate(header) if cell.startswith(label)), None
            )
        if position is not None and position not in used:
            setattr(mapping, name, position)
            used.add(position)
    if mapping.amount is not None:
        mapping.debit = mapping.credit = None
    return mapping


def _table(text: str, mapping: CsvMapping) -> list[list[str]]:
    """Kopfzeile und alle Zeilen darunter."""
    rows = read_csv(text, mapping.delimiter)[mapping.header_row:]
    if not rows:
        raise StatementError("Die Datei passt nicht zur gewählten Spaltenzuordnung.")
    return rows


def header_key(text: str, mapping: CsvMapping) -> str:
    """Wiedererkennung desselben Exportformats für gespeicherte Zuordnungen."""
    return "|".join(normalize(c) for c in _table(text, mapping)[0])


def table_preview(text: str, mapping: CsvMapping, limit: int = 6) -> dict:
    header, *body = _table(text, mapping)
    return {"header": header, "rows": [r for r in body if any(r)][:limit]}


def parse(text: str, mapping: CsvMapping) -> ParsedStatement:
    if not mapping.usable:
        raise StatementError("Bitte mindestens die Spalten für Datum und Betrag zuordnen.")
    _, *body = _table(text, mapping)
    statement = ParsedStatement(format="CSV", account_type="other")
    unreadable: list[int] = []

    def cell(row: list[str], position: int | None) -> str:
        return row[position] if position is not None and position < len(row) else ""

    for line, row in enumerate(body, start=mapping.header_row + 2):
        if not any(row):
            continue
        try:
            booking = parse_date(cell(row, mapping.booking_date))
            if mapping.amount is not None:
                amount = parse_amount(cell(row, mapping.amount))
            else:
                debit, credit = cell(row, mapping.debit), cell(row, mapping.credit)
                amount = (parse_amount(credit) if credit else 0) - (abs(parse_amount(debit)) if debit else 0)
        except ValueError:
            unreadable.append(line)
            continue
        value_text = cell(row, mapping.value_date)
        try:
            value_date = parse_date(value_text) if value_text else None
        except ValueError:
            value_date = None
        iban = cell(row, mapping.counterparty_iban).replace(" ", "")
        statement.transactions.append(
            RawTransaction(
                booking_date=booking,
                value_date=value_date,
                amount_cents=-amount if mapping.invert_sign else amount,
                counterparty=cell(row, mapping.counterparty),
                counterparty_iban=iban if re.match(r"^[A-Z]{2}\d{2}", iban) else "",
                purpose=cell(row, mapping.purpose),
                booking_type=cell(row, mapping.booking_type),
            )
        )
    if unreadable:
        shown = ", ".join(map(str, unreadable[:8])) + (" …" if len(unreadable) > 8 else "")
        statement.warnings.append(
            f"{len(unreadable)} Zeile(n) ohne lesbares Datum oder Betrag übersprungen (Zeile {shown})."
        )
    return statement
