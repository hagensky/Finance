"""Kontostände aus bekannten Salden (Ankern) und Umsätzen berechnen.

Ein Anker ist der Stand am Ende eines Tages. Davor und danach wird mit den Umsätzen gerechnet,
deshalb stimmen auch Salden für Zeiträume vor dem ersten gemeldeten Kontostand.
"""

from __future__ import annotations

import sqlite3
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..db import now_iso


@dataclass
class AccountLedger:
    account_id: int
    dates: list[str] = field(default_factory=list)  # Tage mit Umsätzen, aufsteigend
    cumulative: list[int] = field(default_factory=list)  # laufende Summe bis einschließlich Tag
    anchor_dates: list[str] = field(default_factory=list)
    anchor_base: list[int] = field(default_factory=list)  # Saldo = base + laufende Summe
    anchor_amounts: list[int] = field(default_factory=list)

    def movement_until(self, day: str) -> int:
        index = bisect_right(self.dates, day)
        return self.cumulative[index - 1] if index else 0

    def balance(self, day: date | str) -> int:
        day = str(day)
        if not self.anchor_dates:
            return self.movement_until(day)
        index = max(bisect_right(self.anchor_dates, day) - 1, 0)
        return self.anchor_base[index] + self.movement_until(day)

    @property
    def first_date(self) -> str | None:
        candidates = self.dates[:1] + self.anchor_dates[:1]
        return min(candidates) if candidates else None

    def gaps(self) -> list[dict]:
        """Zeiträume, in denen gemeldete Salden und Umsätze nicht zusammenpassen."""
        result = []
        for i in range(1, len(self.anchor_dates)):
            # Beide Basen sind gleich, wenn zwischen den Ankern alle Umsätze vorhanden sind.
            difference = self.anchor_base[i] - self.anchor_base[i - 1]
            if difference:
                result.append(
                    {"from": self.anchor_dates[i - 1], "to": self.anchor_dates[i], "difference_cents": difference}
                )
        return result


def load_ledgers(conn: sqlite3.Connection, account_ids: list[int] | None = None) -> dict[int, AccountLedger]:
    ids = [r["id"] for r in conn.execute("SELECT id FROM accounts")]
    if account_ids is not None:
        wanted = set(account_ids)
        ids = [i for i in ids if i in wanted]
    ledgers = {i: AccountLedger(i) for i in ids}

    for row in conn.execute(
        "SELECT account_id, booking_date, SUM(amount_cents) AS total FROM transactions "
        "GROUP BY account_id, booking_date ORDER BY account_id, booking_date"
    ):
        ledger = ledgers.get(row["account_id"])
        if ledger:
            previous = ledger.cumulative[-1] if ledger.cumulative else 0
            ledger.dates.append(row["booking_date"])
            ledger.cumulative.append(previous + row["total"])

    # Von Hand erfasste Umsätze, die am Tag des Ankers, aber nach ihm eingetragen wurden,
    # sind im Ankerbetrag noch nicht enthalten.
    for row in conn.execute(
        """SELECT b.account_id, b.date, b.amount_cents,
                  (SELECT COALESCE(SUM(t.amount_cents), 0) FROM transactions t
                    WHERE t.account_id = b.account_id AND t.booking_date = b.date
                      AND t.source = 'manual' AND t.created_at > b.created_at) AS late
             FROM balance_anchors b ORDER BY b.account_id, b.date"""
    ):
        ledger = ledgers.get(row["account_id"])
        if ledger:
            ledger.anchor_dates.append(row["date"])
            ledger.anchor_amounts.append(row["amount_cents"])
            ledger.anchor_base.append(row["amount_cents"] + row["late"] - ledger.movement_until(row["date"]))
    return ledgers


def set_anchor(conn: sqlite3.Connection, account_id: int, day: date | str, amount_cents: int, source: str) -> None:
    conn.execute(
        """INSERT INTO balance_anchors(account_id, date, amount_cents, source, created_at) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(account_id, date) DO UPDATE
              SET amount_cents = excluded.amount_cents, source = excluded.source, created_at = excluded.created_at""",
        (account_id, str(day), amount_cents, source, now_iso()),
    )


def balance_series(
    ledgers: dict[int, AccountLedger], start: date, end: date, max_points: int = 370
) -> list[dict]:
    """Summe der Kontostände je Tag; lange Zeiträume werden ausgedünnt, der letzte Tag bleibt erhalten."""
    first = min((ledger.first_date for ledger in ledgers.values() if ledger.first_date), default=None)
    if first is None:
        return []
    start = max(start, date.fromisoformat(first))
    if start > end:
        return []
    step = max(1, ((end - start).days // max_points) + 1)
    days = [start + timedelta(days=offset) for offset in range(0, (end - start).days + 1, step)]
    if days[-1] != end:
        days.append(end)
    return [
        {"date": day.isoformat(), "balance_cents": sum(ledger.balance(day) for ledger in ledgers.values())}
        for day in days
    ]
