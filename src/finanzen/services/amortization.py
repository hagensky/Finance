"""Tilgungsplan eines Annuitätendarlehens: gleiche Rate jeden Monat, der Zinsanteil sinkt, der Tilgungsanteil steigt.

Gerechnet wird wie bei Banken üblich mit einem Zwölftel des Jahreszinses je Monat, auf den Cent gerundet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from itertools import takewhile

from .schedule import add_months, month_start

MAX_MONTHS = 1200
_RATE_UNIT = 100_000 * 12  # tausendstel Prozent im Jahr → Anteil im Monat
YEARLY_EXTRA_MONTH = 12


@dataclass(frozen=True)
class Terms:
    rate_millis: int  # Sollzins in tausendstel Prozent: 3,45 % = 3450
    payment_cents: int
    payment_day: int = 1
    fixed_until: date | None = None

    @classmethod
    def from_row(cls, row) -> Terms:
        fixed_until = date.fromisoformat(row["fixed_until"]) if row["fixed_until"] else None
        return cls(row["rate_millis"], row["payment_cents"], row["payment_day"], fixed_until)


@dataclass(frozen=True)
class Changes:
    """Annahmen zum Durchspielen."""

    once_cents: int = 0  # einmalige Sondertilgung …
    once_date: date | None = None  # … mit der ersten Rate ab diesem Tag
    yearly_cents: int = 0  # Sondertilgung jedes Jahr mit der Dezemberrate
    follow_rate_millis: int | None = None  # Zins nach Ende der Zinsbindung
    follow_payment_cents: int | None = None  # Rate nach Ende der Zinsbindung


@dataclass(frozen=True)
class Row:
    date: date
    interest_cents: int
    principal_cents: int  # Tilgung einschließlich Sondertilgung
    extra_cents: int
    balance_cents: int  # Restschuld danach


@dataclass
class Schedule:
    rows: list[Row] = field(default_factory=list)
    paid_off: bool = False
    stuck_since: date | None = None  # Ab hier deckt die Rate nicht einmal mehr die Zinsen.

    @property
    def interest_cents(self) -> int:
        return sum(r.interest_cents for r in self.rows)


def monthly_interest(debt_cents: int, rate_millis: int) -> int:
    """Kaufmännisch auf den Cent gerundet."""
    return (2 * debt_cents * rate_millis + _RATE_UNIT) // (2 * _RATE_UNIT)


def payment_dates(after: date, until: date, day: int) -> list[date]:
    """Zahltage nach `after` bis einschließlich `until`."""
    return list(takewhile(lambda d: d <= until, _payment_dates(after, day)))


def _payment_dates(after: date, day: int):
    current = add_months(month_start(after), 0, day)
    offset = 0
    while True:
        if current > after:
            yield current
        offset += 1
        current = add_months(month_start(after), offset, day)


def schedule(debt_cents: int, terms: Terms, after: date, until: date | None = None, changes: Changes | None = None) -> Schedule:
    """Raten nach dem Tag `after`, bis nichts mehr offen ist oder bis `until`."""
    changes = changes or Changes()
    result = Schedule()
    once_open = changes.once_cents
    for index, day in enumerate(_payment_dates(after, terms.payment_day)):
        if debt_cents <= 0:
            result.paid_off = True
            break
        if index >= MAX_MONTHS or (until and day > until):
            break
        follow_up = terms.fixed_until is not None and day > terms.fixed_until
        rate = changes.follow_rate_millis if follow_up and changes.follow_rate_millis is not None else terms.rate_millis
        payment = changes.follow_payment_cents if follow_up and changes.follow_payment_cents else terms.payment_cents
        interest = monthly_interest(debt_cents, rate)
        if payment <= interest:
            result.stuck_since = day
            break
        regular = min(payment - interest, debt_cents)
        extra = changes.yearly_cents if day.month == YEARLY_EXTRA_MONTH else 0
        if once_open and day >= (changes.once_date or day):
            extra, once_open = extra + once_open, 0
        extra = min(extra, debt_cents - regular)
        debt_cents -= regular + extra
        result.rows.append(Row(day, interest, regular + extra, extra, debt_cents))
    return result
