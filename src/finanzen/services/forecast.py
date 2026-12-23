"""Vorausschau auf die verfügbaren Konten.

Der Forecast besteht aus drei Teilen:
  1. feste Termine: Verträge, Gehalt, Daueraufträge und einzelne geplante Zahlungen,
  2. variable Einnahmen und Ausgaben: typischer Monat der letzten Monate, gleichmäßig verteilt,
  3. Unsicherheit: Schwankung der bisherigen Monate, die mit der Zeit anwächst.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, median, pstdev

from sqlcipher3 import dbapi2 as sqlite3

from . import recurring
from .ledger import load_ledgers
from .schedule import add_months, month_end, month_start

BASELINE_MONTHS = 6
# 80 % der Fälle liegen bei Normalverteilung innerhalb von ±1,28 Standardabweichungen.
BAND_FACTOR = 1.28


@dataclass
class Scenario:
    """Was-wäre-wenn-Annahmen aus der Oberfläche."""

    variable_percent: int = 0  # variable Ausgaben um x % verändern
    monthly_extra_cents: int = 0  # zusätzlicher Betrag je Monat (+ Einnahme, − Ausgabe)


def _typical(values: list[int]) -> int:
    """Typischer Monatswert: bei genügend Daten ohne den höchsten und niedrigsten Monat."""
    if not values:
        return 0
    if len(values) >= 5:
        return round(mean(sorted(values)[1:-1]))
    if len(values) >= 3:
        return round(median(values))
    return round(mean(values))


def baseline(conn: sqlite3.Connection, account_ids: list[int], today: date) -> dict:
    """Variable Bewegungen (ohne Verträge und interne Umbuchungen) der letzten vollen Monate."""
    marks = ",".join("?" * len(account_ids))
    first = conn.execute(
        f"SELECT MIN(booking_date) FROM transactions WHERE account_id IN ({marks})", account_ids
    ).fetchone()[0]
    this_month = month_start(today)
    months = [add_months(this_month, -i) for i in range(BASELINE_MONTHS, 0, -1)]
    if first:
        # Angebrochene erste Monate würden den Durchschnitt drücken.
        months = [m for m in months if m >= date.fromisoformat(first) - timedelta(days=5)]
    if not first or not months:
        return {"months": [], "income_cents": 0, "expense_cents": 0, "saving_cents": 0, "sigma_cents": 0,
                "categories": []}

    totals = {kind: defaultdict(int) for kind in ("income", "expense", "transfer")}
    per_category: dict[int | None, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    rows = conn.execute(
        f"""SELECT e.booking_date, e.amount_cents, e.category_id, c.slug,
                   COALESCE(c.kind, CASE WHEN e.amount_cents > 0 THEN 'income' ELSE 'expense' END) AS kind,
                   p.account_id AS peer_account_id
              FROM entries e
              LEFT JOIN categories c ON c.id = e.category_id
              LEFT JOIN transactions p ON p.id = e.transfer_peer_id
             WHERE e.account_id IN ({marks}) AND e.excluded = 0
               AND e.booking_date >= ? AND e.booking_date < ?
               AND (e.recurring_id IS NULL OR e.recurring_id IN
                    (SELECT id FROM recurring WHERE status = 'ended' AND ended_on IS NULL))""",
        (*account_ids, months[0].isoformat(), this_month.isoformat()),
    )
    liquid = set(account_ids)
    has_card = conn.execute(
        f"SELECT 1 FROM accounts WHERE type = 'credit_card' AND id IN ({marks})", account_ids
    ).fetchone()
    for row in rows:
        if row["kind"] == "transfer" and row["peer_account_id"] in liquid:
            continue
        if row["slug"] == "card_settlement" and has_card:
            continue  # Die einzelnen Kartenumsätze zählen bereits.
        month = row["booking_date"][:7]
        totals[row["kind"]][month] += row["amount_cents"]
        if row["kind"] == "expense":
            per_category[row["category_id"]][month] += row["amount_cents"]

    keys = [m.isoformat()[:7] for m in months]
    series = {kind: [values.get(k, 0) for k in keys] for kind, values in totals.items()}
    net = [i + e for i, e in zip(series["income"], series["expense"], strict=True)]
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}
    categories = [
        {"category_id": cid, "name": names.get(cid, "Ohne Kategorie"),
         "typical_cents": _typical([values.get(k, 0) for k in keys])}
        for cid, values in per_category.items()
    ]
    return {
        "months": keys,
        # Unregelmäßige Einnahmen bewusst vorsichtig: Median statt Mittelwert.
        "income_cents": max(0, round(median(series["income"]))),
        "expense_cents": min(0, _typical(series["expense"])),
        "saving_cents": round(median(series["transfer"])),
        "sigma_cents": round(pstdev(net)) if len(net) > 1 else 0,
        "categories": sorted((c for c in categories if c["typical_cents"]), key=lambda c: c["typical_cents"]),
    }


def _scheduled_events(conn: sqlite3.Connection, account_ids: list[int], today: date, end: date) -> list[dict]:
    liquid = set(account_ids)
    events = []
    for contract in recurring.list_contracts(conn, today):
        if contract["status"] not in ("active", "suggested"):
            continue
        if contract["account_id"] is not None and contract["account_id"] not in liquid:
            continue
        if contract["counter_account_id"] in liquid:
            continue  # Umbuchung innerhalb der betrachteten Konten
        kind = contract["category_kind"] or ("income" if contract["amount_cents"] > 0 else "expense")
        for day in recurring.upcoming(contract, today, end):
            events.append({
                "date": day.isoformat(), "name": contract["name"], "amount_cents": contract["amount_cents"],
                "kind": kind, "recurring_id": contract["id"], "category_name": contract["category_name"],
                "planned": contract["interval"] == "once",
            })
    marks = ",".join("?" * len(account_ids))
    for tx in conn.execute(
        f"""SELECT t.id, t.booking_date, t.amount_cents, t.counterparty, t.purpose, c.name AS category_name, c.kind,
                   p.account_id AS peer
              FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
              LEFT JOIN transactions p ON p.id = t.transfer_peer_id
             WHERE t.account_id IN ({marks}) AND t.booking_date > ? AND t.booking_date <= ?""",
        (*account_ids, today.isoformat(), end.isoformat()),
    ):
        if tx["peer"] in liquid:
            continue
        events.append({
            "date": tx["booking_date"], "name": tx["counterparty"] or tx["purpose"] or "Geplanter Umsatz",
            "amount_cents": tx["amount_cents"], "kind": tx["kind"] or ("income" if tx["amount_cents"] > 0 else "expense"),
            "recurring_id": None, "category_name": tx["category_name"], "planned": True,
        })
    return sorted(events, key=lambda e: (e["date"], e["amount_cents"]))


def forecast(conn: sqlite3.Connection, months: int = 6, account_ids: list[int] | None = None,
             scenario: Scenario | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    scenario = scenario or Scenario()
    if not account_ids:
        account_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM accounts WHERE include_in_forecast = 1 AND archived = 0")]
    if not account_ids:
        return {"accounts": [], "points": [], "months": [], "events": [], "baseline": None, "lowest": None,
                "start_balance_cents": 0, "end_balance_cents": 0}

    end = month_end(add_months(month_start(today), months))
    ledgers = load_ledgers(conn, account_ids)
    start_balance = sum(ledger.balance(today) for ledger in ledgers.values())
    base = baseline(conn, account_ids, today)
    events = _scheduled_events(conn, account_ids, today, end)
    by_day: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        by_day[event["date"]].append(event)

    variable_expense = round(base["expense_cents"] * (100 + scenario.variable_percent) / 100)
    monthly_variable = (
        base["income_cents"] + variable_expense + base["saving_cents"] + scenario.monthly_extra_cents
    )

    points = [{"date": today.isoformat(), "balance_cents": start_balance, "low_cents": start_balance,
               "high_cents": start_balance}]
    table: list[dict] = []
    balance = float(start_balance)
    current: dict | None = None
    day = today
    while day < end:
        day += timedelta(days=1)
        key = day.isoformat()
        share = 1 / month_end(day).day
        if current is None or current["month"] != key[:7]:
            current = {"month": key[:7], "partial": day.day != 1, "income_cents": 0, "fixed_cents": 0,
                       "variable_cents": 0.0, "planned_cents": 0, "saving_cents": 0.0}
            table.append(current)
        for event in by_day.get(key, ()):
            balance += event["amount_cents"]
            if event["planned"]:
                current["planned_cents"] += event["amount_cents"]
            elif event["kind"] == "transfer":
                current["saving_cents"] += event["amount_cents"]
            elif event["amount_cents"] > 0:
                current["income_cents"] += event["amount_cents"]
            else:
                current["fixed_cents"] += event["amount_cents"]
        balance += monthly_variable * share
        current["variable_cents"] += (monthly_variable - base["saving_cents"]) * share
        current["saving_cents"] += base["saving_cents"] * share
        band = BAND_FACTOR * base["sigma_cents"] * ((day - today).days / 30.44) ** 0.5
        points.append({"date": key, "balance_cents": round(balance), "low_cents": round(balance - band),
                       "high_cents": round(balance + band)})
        current["end_balance_cents"] = round(balance)

    for row in table:
        row["variable_cents"] = round(row["variable_cents"])
        row["saving_cents"] = round(row["saving_cents"])
        row["net_cents"] = (row["income_cents"] + row["fixed_cents"] + row["variable_cents"]
                            + row["planned_cents"] + row["saving_cents"])
    lowest = min(points, key=lambda p: p["balance_cents"])
    return {
        "accounts": account_ids,
        "start_balance_cents": start_balance,
        "end_balance_cents": points[-1]["balance_cents"],
        "points": points,
        "months": table,
        "events": events,
        "baseline": {**base, "scenario_expense_cents": variable_expense},
        "lowest": lowest,
    }
