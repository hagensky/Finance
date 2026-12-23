"""CSV-Exporte der DKB: aktuelles Banking (seit 2023) und das frühere Format, jeweils Konto und Visa-Karte."""

from __future__ import annotations

import re

from ..money import parse_amount, parse_date
from .base import ParsedStatement, RawTransaction, StatementError, read_csv

INSTITUTION = "DKB"


def _key(cell: str) -> str:
    """Spaltenname ohne Währungszusatz und Gender-Stern, damit kleine Änderungen nicht stören."""
    return re.sub(r"\s*\((€|eur)\)", "", cell.lower()).replace("*", "").strip()


_LAYOUTS = {
    # Erkennungsspalten → Bedeutung der Spalten
    "account_new": {
        "booking_date": "buchungsdatum", "value_date": "wertstellung", "status": "status",
        "payer": "zahlungspflichtiger", "payee": "zahlungsempfängerin", "purpose": "verwendungszweck",
        "booking_type": "umsatztyp", "iban": "iban", "amount": "betrag", "creditor_id": "gläubiger-id",
        "mandate_ref": "mandatsreferenz", "end_to_end_ref": "kundenreferenz",
    },
    "card_new": {
        "booking_date": "belegdatum", "value_date": "wertstellung", "status": "status",
        "counterparty": "beschreibung", "booking_type": "umsatztyp", "amount": "betrag",
        "original_amount": "fremdwährungsbetrag",
    },
    "account_old": {
        "booking_date": "buchungstag", "value_date": "wertstellung", "booking_type": "buchungstext",
        "counterparty": "auftraggeber / begünstigter", "purpose": "verwendungszweck", "iban": "kontonummer",
        "amount": "betrag", "creditor_id": "gläubiger-id", "mandate_ref": "mandatsreferenz",
        "end_to_end_ref": "kundenreferenz",
    },
    "card_old": {
        "booking_date": "belegdatum", "value_date": "wertstellung", "counterparty": "beschreibung",
        "amount": "betrag", "original_amount": "ursprünglicher betrag",
    },
}
# Diese Spalten müssen vorhanden sein, der Rest ist optional.
_REQUIRED = {
    "account_new": ("booking_date", "status", "payer", "payee", "amount"),
    "card_new": ("booking_date", "status", "counterparty", "amount"),
    "account_old": ("booking_date", "booking_type", "counterparty", "amount"),
    "card_old": ("booking_date", "value_date", "counterparty", "amount"),
}


def _find_header(rows: list[list[str]]) -> tuple[int, str, dict[str, int]] | None:
    for index, row in enumerate(rows[:25]):
        keys = [_key(c) for c in row]
        for layout, columns in _LAYOUTS.items():
            positions = {name: keys.index(label) for name, label in columns.items() if label in keys}
            if all(name in positions for name in _REQUIRED[layout]):
                return index, layout, positions
    return None


def parse(text: str) -> ParsedStatement | None:
    """Liefert None, wenn die Datei kein DKB-Export ist."""
    for delimiter in (";", ","):
        try:
            rows = read_csv(text, delimiter)
        except StatementError:
            continue
        header = _find_header(rows)
        if header:
            return _parse_rows(rows, *header)
    return None


def _parse_rows(rows: list[list[str]], header_index: int, layout: str, positions: dict[str, int]) -> ParsedStatement:
    is_card = layout.startswith("card")
    statement = ParsedStatement(
        format=f"DKB {'Visa-Karte' if is_card else 'Konto'}{' (altes Format)' if layout.endswith('old') else ''}",
        account_type="credit_card" if is_card else "giro",
        institution=INSTITUTION,
    )
    _parse_preamble(rows[:header_index], statement, is_card)

    def cell(row: list[str], name: str) -> str:
        position = positions.get(name)
        return row[position] if position is not None and position < len(row) else ""

    for line, row in enumerate(rows[header_index + 1:], start=header_index + 2):
        if not any(row):
            continue
        if not cell(row, "amount") or not cell(row, "booking_date"):
            # Vorgemerkte Umsätze haben teils noch kein Datum.
            statement.pending_skipped += 1
            continue
        status = cell(row, "status").lower()
        if status and not status.startswith("gebucht"):
            statement.pending_skipped += 1
            continue
        try:
            amount = parse_amount(cell(row, "amount"))
            booking_date = parse_date(cell(row, "booking_date"))
            value_date = parse_date(cell(row, "value_date")) if cell(row, "value_date") else None
        except ValueError as exc:
            raise StatementError(f"Zeile {line}: {exc}") from exc
        if layout == "account_new":
            # Der Export nennt beide Seiten. Interessant ist die jeweils andere.
            counterparty = cell(row, "payer") if amount > 0 else cell(row, "payee")
        else:
            counterparty = cell(row, "counterparty")
        iban = cell(row, "iban")
        statement.transactions.append(
            RawTransaction(
                booking_date=booking_date,
                value_date=value_date,
                amount_cents=amount,
                counterparty=counterparty,
                counterparty_iban=iban if re.match(r"^[A-Z]{2}\d{2}", iban) else "",
                purpose=cell(row, "purpose"),
                booking_type=cell(row, "booking_type"),
                creditor_id=cell(row, "creditor_id"),
                mandate_ref=cell(row, "mandate_ref"),
                end_to_end_ref=cell(row, "end_to_end_ref"),
                original_amount=cell(row, "original_amount"),
            )
        )
    return statement


def _parse_preamble(rows: list[list[str]], statement: ParsedStatement, is_card: bool) -> None:
    for row in rows:
        if len(row) < 2 or not row[0]:
            continue
        label, value = row[0], row[1]
        balance = re.match(r"(?:Kontostand|Saldo)\s+vom\s+(\d{2}\.\d{2}\.\d{2,4})", label)
        if balance:
            try:
                statement.balance_cents = parse_amount(value)
                statement.balance_date = parse_date(balance.group(1))
                statement.balance_intraday = True
            except ValueError:
                statement.warnings.append("Der Kontostand im Dateikopf war nicht lesbar.")
            continue
        iban = re.search(r"\bDE\d{2}(?:\s?\d){18}\b", " ".join(row))
        if iban and not is_card:
            statement.iban = iban.group(0).replace(" ", "")
            if not label.lower().startswith("kontonummer"):
                statement.account_name = f"DKB {label}"
            if re.search(r"tagesgeld|spar|fest", " ".join(row), re.IGNORECASE):
                statement.account_type = "savings"
                statement.account_name = statement.account_name or "DKB Tagesgeld"
        if is_card and label.lower().startswith(("karte", "kreditkarte")):
            digits = re.search(r"(\d{4})\D*$", " ".join(row))
            if digits:
                statement.card_last4 = digits.group(1)
    if not statement.account_name:
        statement.account_name = "DKB Visa" if is_card else "DKB Girokonto"
