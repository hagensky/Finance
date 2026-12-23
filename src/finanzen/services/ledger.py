"""Kontostände aus bekannten Salden (Ankern) und Umsätzen berechnen.

Ein Anker ist der Stand am Ende eines Tages. Davor und danach wird mit den Umsätzen gerechnet,
deshalb stimmen auch Salden für Zeiträume vor dem ersten gemeldeten Kontostand.

Bei Krediten liefert die Bank oft keine Umsätze. Dann sinkt die Schuld nach dem letzten Anker nach ihrem Tilgungsplan.

Banken melden den Stand allerdings oft mitten am Tag. Was am selben Tag noch gebucht wird, fehlt dann
im Anker und kommt erst mit einem späteren Import dazu (`intraday`).
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso
from . import amortization


@dataclass
class AccountLedger:
    account_id: int
    dates: list[str] = field(default_factory=list)  # Tage mit Umsätzen, aufsteigend
    cumulative: list[int] = field(default_factory=list)  # laufende Summe bis einschließlich Tag
    anchor_dates: list[str] = field(default_factory=list)
    anchor_base: list[int] = field(default_factory=list)  # Saldo = base + laufende Summe
    anchor_amounts: list[int] = field(default_factory=list)
    repayments: list[tuple[str, int]] = field(default_factory=list)  # Tilgung bei Krediten, die nicht als Umsatz vorliegt

    def movement_until(self, day: str) -> int:
        index = bisect_right(self.dates, day)
        return self.cumulative[index - 1] if index else 0

    def balance(self, day: date | str) -> int:
        day = str(day)
        if not self.anchor_dates:
            return self.movement_until(day)
        index = max(bisect_right(self.anchor_dates, day) - 1, 0)
        since = self.anchor_dates[index]
        planned = sum(amount for paid_on, amount in self.repayments if since < paid_on <= day)
        return self.anchor_base[index] + self.movement_until(day) + planned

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

    # Umsätze vom Tag des Ankers, die erst nach ihm dazukamen. Von Hand erfasste sind im Ankerbetrag nie
    # enthalten, importierte nur dann nicht, wenn die Bank den Stand während des Tages gemeldet hat.
    anchors: dict[int, list[sqlite3.Row]] = {}
    for row in conn.execute(
        """SELECT b.account_id, b.date, b.amount_cents, b.intraday,
                  COALESCE(SUM(CASE WHEN t.source = 'manual' THEN t.amount_cents END), 0) AS late_manual,
                  COALESCE(SUM(CASE WHEN t.source <> 'manual' THEN t.amount_cents END), 0) AS late_imported
             FROM current_anchors b
             LEFT JOIN transactions t ON t.account_id = b.account_id AND t.booking_date = b.date
                                     AND t.created_at > b.created_at
            GROUP BY b.id ORDER BY b.account_id, b.date"""
    ):
        anchors.setdefault(row["account_id"], []).append(row)
    for account_id, reported in anchors.items():
        if account_id in ledgers:
            _add_anchors(ledgers[account_id], reported)
    for row in conn.execute("SELECT * FROM loans"):
        if row["account_id"] in ledgers:
            _add_repayments(conn, ledgers[row["account_id"]], amortization.Terms.from_row(row))
    return ledgers


def _add_repayments(conn: sqlite3.Connection, ledger: AccountLedger, terms: amortization.Terms) -> None:
    """Tilgung ergänzen, wo Umsätze fehlen: zwischen zwei Ankern gleichmäßig, nach dem letzten nach Plan.

    Von Hand erfasste Umsätze, etwa eine Sondertilgung, kommen zum Plan hinzu. Sobald die Bank selbst Umsätze liefert,
    zählen nur noch die.
    """
    if not ledger.anchor_dates:
        return
    anchors = [date.fromisoformat(d) for d in ledger.anchor_dates]
    for i, (start, end) in enumerate(zip(anchors, anchors[1:], strict=False)):
        missing = ledger.anchor_base[i + 1] - ledger.anchor_base[i]
        days = amortization.payment_dates(start, end, terms.payment_day)
        if missing > 0 and days:
            share = missing // len(days)
            ledger.repayments += [(d.isoformat(), share) for d in days[:-1]]
            ledger.repayments.append((days[-1].isoformat(), missing - share * (len(days) - 1)))

    since, today = anchors[-1], date.today()
    debt = -ledger.balance(since)
    movements = conn.execute(
        "SELECT booking_date, SUM(amount_cents) AS amount, MAX(source <> 'manual') AS from_bank FROM transactions "
        "WHERE account_id = ? AND booking_date > ? GROUP BY booking_date ORDER BY booking_date",
        (ledger.account_id, since.isoformat())).fetchall()
    for day, amount, from_bank in [*((date.fromisoformat(m["booking_date"]), m["amount"], m["from_bank"]) for m in movements),
                                   (today, 0, False)]:
        until = min(today, day - timedelta(days=1) if from_bank else day)
        planned = amortization.schedule(debt, terms, since, until=until).rows
        ledger.repayments += [(row.date.isoformat(), row.principal_cents) for row in planned]
        if from_bank or day >= today:
            break
        debt = (planned[-1].balance_cents if planned else debt) - amount
        since = day


def _add_anchors(ledger: AccountLedger, reported: list[sqlite3.Row]) -> None:
    bases: list[int] = []
    for row in reversed(reported):
        base = row["amount_cents"] + row["late_manual"] - ledger.movement_until(row["date"])
        if late := row["late_imported"]:
            # Der nächste gemeldete Stand verrät, ob die nachgereichten Umsätze schon enthalten waren.
            following = bases[-1] if bases else None
            if following == base + late or (following != base and row["intraday"]):
                base += late
        bases.append(base)
    ledger.anchor_dates = [row["date"] for row in reported]
    ledger.anchor_amounts = [row["amount_cents"] for row in reported]
    ledger.anchor_base = bases[::-1]


def set_anchor(conn: sqlite3.Connection, account_id: int, day: date | str, amount_cents: int, source: str,
               import_id: int | None = None, intraday: bool = False) -> None:
    """Kontostand eintragen. Mit `import_id` bleibt ein früherer Stand desselben Tages für die Rücknahme erhalten."""
    if import_id is None:
        conn.execute("DELETE FROM balance_anchors WHERE account_id = ? AND date = ?", (account_id, str(day)))
    conn.execute(
        "INSERT INTO balance_anchors(account_id, date, amount_cents, source, import_id, intraday, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (account_id, str(day), amount_cents, source, import_id, int(intraday), now_iso()),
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
