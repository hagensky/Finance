"""Sparziele. Der Stand ergibt sich aus dem Konto, auf dem gespart wird.

Mehrere Ziele auf einem Konto teilen sich das Geld: Es zählt zuerst für das oberste Ziel, dann für das nächste.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from ..db import rows
from .forecast import forecast
from .ledger import AccountLedger, load_ledgers
from .schedule import add_months
from .variable import forecast_accounts

HORIZON_MONTHS = 24
MAX_YEARS = 50


def overview(conn: sqlite3.Connection, today: date) -> dict:
    goals = rows(conn.execute(
        """SELECT g.id, g.name, g.amount_cents, g.target_date, g.account_id, a.name AS account_name
             FROM goals g JOIN accounts a ON a.id = g.account_id ORDER BY a.sort_order, a.id, g.position, g.id"""))
    by_account: dict[int, list[dict]] = defaultdict(list)
    for goal in goals:
        by_account[goal["account_id"]].append(goal)
    ledgers = load_ledgers(conn, list(by_account))
    accounts = []
    for account_id, group in by_account.items():
        balance = ledgers[account_id].balance(today)
        projection = _Projection(conn, ledgers[account_id], today)
        below = 0  # was die Ziele weiter oben schon beanspruchen
        for goal in group:
            _evaluate(goal, balance, below, projection, today)
            below += goal["amount_cents"]
        accounts.append({"account_id": account_id, "name": group[0]["account_name"], "balance_cents": balance,
                         "free_cents": max(0, balance - below), "monthly_cents": projection.monthly_cents})
    return {"goals": goals, "accounts": accounts}


class _Projection:
    """Voraussichtlicher Kontostand: zwei Jahre nach dem Forecast, danach mit gleichbleibender Rate."""

    def __init__(self, conn: sqlite3.Connection, ledger: AccountLedger, today: date) -> None:
        # Verträge ohne eingetragenes Konto gehen eher vom Girokonto ab, außer es gibt gar kein anderes.
        only_account = set(forecast_accounts(conn)) <= {ledger.account_id}
        points = forecast(conn, HORIZON_MONTHS, [ledger.account_id], today=today, unassigned=only_account)["points"]
        self.points = [(p["date"], p["balance_cents"]) for p in points]
        start, year = self.points[0][1], self.points[min(365, len(self.points) - 1)][1]
        self.monthly_cents = round((year - start) / 12)
        if not self.monthly_cents:
            # Von Hand gepflegtes Konto ohne Umsätze: nach der Entwicklung des letzten halben Jahres.
            before = today - timedelta(days=182)
            if ledger.first_date and ledger.first_date <= before.isoformat():
                self.monthly_cents = round((start - ledger.balance(before)) / 6)
            self.points = self.points[:1]

    def reaches(self, amount_cents: int) -> date | None:
        """Erster Tag mit diesem Kontostand oder None, wenn er so nicht erreicht wird."""
        for day, balance in self.points:
            if balance >= amount_cents:
                return date.fromisoformat(day)
        last_day, last_balance = self.points[-1]
        if self.monthly_cents <= 0:
            return None
        months = -(-(amount_cents - last_balance) // self.monthly_cents)
        return add_months(date.fromisoformat(last_day), months) if months <= MAX_YEARS * 12 else None


def _evaluate(goal: dict, balance: int, below: int, projection: _Projection, today: date) -> None:
    saved = min(max(0, balance - below), goal["amount_cents"])
    missing = goal["amount_cents"] - saved
    target = date.fromisoformat(goal["target_date"]) if goal["target_date"] else None
    expected = None if not missing else projection.reaches(below + goal["amount_cents"])
    needed = None
    if not missing:
        status = "reached"
    elif target is None:
        status = "open"
    elif target <= today:
        status, needed = "overdue", missing
    else:
        months = max(1, (target.year - today.year) * 12 + target.month - today.month)
        needed = -(-missing // months)
        status = "on_track" if expected and expected <= target else "behind"
    goal.update(saved_cents=saved, missing_cents=missing, needed_monthly_cents=needed, status=status,
                expected_date=expected.isoformat() if expected else None)
