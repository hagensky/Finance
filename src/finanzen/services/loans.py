"""Kredite: Konditionen, Tilgungsplan und Vergleich mit Sondertilgung oder anderem Anschlusszins."""

from __future__ import annotations

from datetime import date

from sqlcipher3 import dbapi2 as sqlite3

from . import amortization
from .amortization import Changes, Schedule, Terms
from .ledger import load_ledgers


def _summary(plan: Schedule, terms: Terms, debt_cents: int) -> dict:
    fixed_until = terms.fixed_until
    before = [r for r in plan.rows if fixed_until and r.date <= fixed_until]
    return {
        "rows": [{"date": r.date.isoformat(), "interest_cents": r.interest_cents, "principal_cents": r.principal_cents,
                  "extra_cents": r.extra_cents, "balance_cents": r.balance_cents} for r in plan.rows],
        "interest_cents": plan.interest_cents,
        "paid_off_on": plan.rows[-1].date.isoformat() if plan.paid_off and plan.rows else None,
        "stuck_since": plan.stuck_since.isoformat() if plan.stuck_since else None,
        "balance_at_fixed_end_cents": (before[-1].balance_cents if before else debt_cents) if fixed_until else None,
    }


def overview(conn: sqlite3.Connection, account_id: int, today: date, changes: Changes) -> dict:
    """Restschuld heute, Plan bis zum Ende und derselbe Plan mit den durchgespielten Annahmen."""
    ledger = load_ledgers(conn, [account_id])[account_id]
    debt = max(0, -ledger.balance(today))
    row = conn.execute("SELECT * FROM loans WHERE account_id = ?", (account_id,)).fetchone()
    result = {"debt_cents": debt, "terms": None, "plan": None, "scenario": None,
              "reported": {"date": ledger.anchor_dates[-1], "debt_cents": -ledger.anchor_amounts[-1]} if ledger.anchor_dates else None,
              "estimated": any(day > ledger.anchor_dates[-1] for day, _ in ledger.repayments)}
    if row is None:
        return result
    terms = Terms.from_row(row)
    result["terms"] = {k: row[k] for k in ("rate_millis", "payment_cents", "payment_day", "fixed_until")}
    result["plan"] = _summary(amortization.schedule(debt, terms, today), terms, debt)
    if changes != Changes():
        result["scenario"] = _summary(amortization.schedule(debt, terms, today, changes=changes), terms, debt)
    return result
