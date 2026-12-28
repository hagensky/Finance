"""Gemeinsames Zwischenformat aller Importwege (CSV, CAMT, MT940, FinTS)."""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..textnorm import clean, normalize, normalize_iban


class StatementError(ValueError):
    """Datei nicht lesbar; die Meldung ist für die Oberfläche gedacht."""


@dataclass
class RawTransaction:
    booking_date: date
    amount_cents: int
    value_date: date | None = None
    counterparty: str = ""
    counterparty_iban: str = ""
    purpose: str = ""
    booking_type: str = ""
    creditor_id: str = ""
    mandate_ref: str = ""
    end_to_end_ref: str = ""
    original_amount: str = ""

    def __post_init__(self) -> None:
        for name in ("counterparty", "purpose", "booking_type", "creditor_id", "mandate_ref", "end_to_end_ref",
                     "original_amount"):
            setattr(self, name, clean(getattr(self, name)))
        self.counterparty_iban = normalize_iban(self.counterparty_iban)
        if self.end_to_end_ref.upper() in ("NOTPROVIDED", "NICHT ANGEGEBEN"):
            self.end_to_end_ref = ""

    @property
    def fingerprint(self) -> str:
        parts = (self.booking_date.isoformat(), str(self.amount_cents), normalize(self.counterparty),
                 normalize(self.purpose), self.end_to_end_ref)
        return hashlib.sha256("|".join(parts).encode()).hexdigest()


@dataclass
class Position:
    """Eine Depotposition."""

    name: str
    isin: str
    quantity: Decimal
    price: Decimal  # Kurs in Euro
    value_cents: int
    cost_cents: int | None = None  # gezahlter Kaufpreis der ganzen Position


@dataclass
class ParsedStatement:
    format: str
    transactions: list[RawTransaction] = field(default_factory=list)
    account_type: str = "giro"
    account_name: str = ""
    institution: str = ""
    iban: str = ""
    card_last4: str = ""
    balance_cents: int | None = None
    balance_date: date | None = None
    balance_intraday: bool = False  # Stand beim Export, nicht zum Tagesende
    pending_skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    positions: list[Position] | None = None  # nur bei Depots: der vollständige Bestand


def check_one_account(accounts: set[str]) -> None:
    if len(accounts) > 1:
        raise StatementError("Die Datei enthält mehrere Konten. Bitte je Konto eine Datei exportieren.")


def check_euro(currencies: set[str]) -> None:
    foreign = sorted(currencies - {"EUR", ""})
    if foreign:
        raise StatementError(f"Die Datei enthält Beträge in {' und '.join(foreign)}. Finanzen rechnet nur in Euro, "
                             "Fremdwährungskonten werden noch nicht unterstützt.")


def decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("iso-8859-1")


def read_csv(text: str, delimiter: str) -> list[list[str]]:
    # newline=None: auch einzelne Wagenrückläufe (alte Mac-Dateien) sind Zeilenenden.
    lines = io.StringIO(text, newline=None)
    try:
        return [[cell.strip() for cell in row] for row in csv.reader(lines, delimiter=delimiter)]
    except csv.Error as exc:
        raise StatementError("Die CSV-Datei ist beschädigt, vermutlich fehlt ein Anführungszeichen.") from exc
