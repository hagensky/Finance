"""Vorausschau auf die Alltagskonten oder das ganze Vermögen.

Der Forecast besteht aus vier Teilen:
  1. feste Termine: Verträge, Gehalt, Daueraufträge und einzelne geplante Zahlungen,
  2. variable Einnahmen und Ausgaben: typischer Monat der letzten Monate, gleichmäßig verteilt,
  3. Saisonales: Ausgaben wie Weihnachtsgeschenke, über ihren Monat verteilt, und Einnahmen wie Weihnachtsgeld am üblichen Tag,
  4. Unsicherheit: Schwankung der bisherigen Monate, die mit der Zeit anwächst.

Auf den Alltagskonten geht Gespartes ab. Beim Vermögen bleibt es erhalten, dafür kommen Tilgung und auf Wunsch eine angenommene
Wertentwicklung des Depots hinzu.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, median, pstdev

from sqlcipher3 import dbapi2 as sqlite3

from . import amortization, recurring, seasonal, variable
from .ledger import AccountLedger, load_ledgers
from .schedule import add_months, month_end, month_start

BASELINE_MONTHS = 6
# 80 % der Fälle liegen bei Normalverteilung innerhalb von ±1,28 Standardabweichungen.
BAND_FACTOR = 1.28


@dataclass
class Scenario:
    """Was-wäre-wenn-Annahmen aus der Oberfläche."""

    variable_percent: int = 0  # variable Ausgaben um x % verändern
    monthly_extra_cents: int = 0  # zusätzlicher Betrag je Monat (+ Einnahme, − Ausgabe)
    growth_permille: int = 0  # Wertentwicklung der Depots im Jahr, 65 = 6,5 %


def _typical(values: list[int]) -> int:
    """Typischer Monatswert: bei genügend Daten ohne den höchsten und niedrigsten Monat."""
    if not values:
        return 0
    if len(values) >= 5:
        return round(mean(sorted(values)[1:-1]))
    if len(values) >= 3:
        return round(median(values))
    return round(mean(values))


def baseline(conn: sqlite3.Connection, account_ids: list[int], today: date, seasonal_items: list[dict] | None = None) -> dict:
    """Variable Bewegungen der letzten vollen Monate, ohne angenommene saisonale Posten."""
    months = variable.full_months(conn, account_ids, today, BASELINE_MONTHS)
    if not months:
        return {"months": [], "income_cents": 0, "expense_cents": 0, "saving_cents": 0, "sigma_cents": 0,
                "categories": [], "typical": {}}

    totals = {kind: defaultdict(int) for kind in ("income", "expense", "transfer")}
    per_category: dict[str, dict[int | None, dict[str, int]]] = {kind: defaultdict(lambda: defaultdict(int)) for kind in totals}
    for row in variable.entries(conn, account_ids, months[0], month_start(today)):
        month = row["booking_date"][:7]
        totals[row["kind"]][month] += row["amount_cents"]
        per_category[row["kind"]][row["category_id"]][month] += row["amount_cents"]
    for kind in ("income", "expense"):
        for month, amount in seasonal.without_seasonal(seasonal_items or [], per_category[kind]).items():
            totals[kind][month] -= amount

    keys = [m.isoformat()[:7] for m in months]
    series = {kind: [values.get(k, 0) for k in keys] for kind, values in totals.items()}
    net = [i + e for i, e in zip(series["income"], series["expense"], strict=True)]
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}
    typical = {kind: {cid: _typical([values.get(k, 0) for k in keys]) for cid, values in per_category[kind].items()}
               for kind in ("income", "expense")}
    categories = [{"category_id": cid, "name": names.get(cid, "Ohne Kategorie"), "typical_cents": amount}
                  for cid, amount in typical["expense"].items()]
    return {
        "months": keys,
        # Unregelmäßige Einnahmen bewusst vorsichtig: Median statt Mittelwert.
        "income_cents": max(0, round(median(series["income"]))),
        "expense_cents": min(0, _typical(series["expense"])),
        "saving_cents": round(median(series["transfer"])),
        "sigma_cents": round(pstdev(net)) if len(net) > 1 else 0,
        "categories": sorted((c for c in categories if c["typical_cents"]), key=lambda c: c["typical_cents"]),
        "typical": typical["income"] | typical["expense"],
    }


def _wealth_accounts(conn: sqlite3.Connection) -> list[int]:
    return [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE include_in_total = 1 AND archived = 0")]


def _principal(conn: sqlite3.Connection, ledgers: dict[int, AccountLedger], today: date, end: date) -> tuple[dict[str, int], set[int]]:
    """Tilgung je Tag laut Tilgungsplan und die zugehörigen Raten.

    Liefert die Bank selbst Umsätze zum Kredit, ist die Rate eine Umbuchung und die Zinsen stehen schon dort.
    """
    recent = (today - timedelta(days=100)).isoformat()
    result: dict[str, int] = defaultdict(int)
    payments = set()
    for loan in conn.execute(
        "SELECT * FROM loans l WHERE NOT EXISTS (SELECT 1 FROM transactions t WHERE t.account_id = l.account_id "
        "AND t.source <> 'manual' AND t.booking_date >= ?)", (recent,)):
        if loan["account_id"] in ledgers:
            debt = -ledgers[loan["account_id"]].balance(today)
            payments.add(-loan["payment_cents"])
            for row in amortization.schedule(debt, amortization.Terms.from_row(loan), today, until=end).rows:
                result[row.date.isoformat()] += row.principal_cents
    return result, payments


def _deposits(conn: sqlite3.Connection, depots: set[int], account_ids: list[int], today: date, end: date) -> dict[str, int]:
    """Einzahlungen ins Depot je Tag, etwa ein Sparplan. Ohne eigene Umsätze im Depot genügt die Kategorie „Sparen & Anlegen“."""
    result: dict[str, int] = defaultdict(int)
    if not depots:
        return result
    saving = conn.execute("SELECT id FROM categories WHERE slug = 'saving'").fetchone()
    for contract in recurring.list_contracts(conn, today):
        target = contract["counter_account_id"]
        if (contract["status"] in ("active", "suggested") and contract["amount_cents"] < 0 and contract["account_id"] in account_ids
                and (target in depots or (target is None and saving and contract["category_id"] == saving["id"]))):
            for day in recurring.upcoming(contract, today, end):
                result[day.isoformat()] -= contract["amount_cents"]
    return result


def _already_paid(conn: sqlite3.Connection, today: date) -> list[dict]:
    """Geplante Zahlungen, die im letzten Monat gebucht wurden. Sie zählen nicht mehr, sollen aber nicht wortlos verschwinden."""
    return [dict(r) for r in conn.execute(
        "SELECT id, name, last_seen AS date FROM recurring WHERE interval = 'once' AND status = 'active' AND last_seen BETWEEN ? AND ? "
        "ORDER BY last_seen, id", ((today - timedelta(days=31)).isoformat(), today.isoformat()))]


def _scheduled_events(conn: sqlite3.Connection, account_ids: list[int], today: date, end: date, unassigned: bool) -> list[dict]:
    liquid = set(account_ids)
    events = []
    for contract in recurring.list_contracts(conn, today):
        if contract["status"] not in ("active", "suggested"):
            continue
        if contract["account_id"] not in liquid and not (unassigned and contract["account_id"] is None):
            continue
        if contract["counter_account_id"] in liquid:
            continue  # Umbuchung innerhalb der betrachteten Konten
        kind = contract["category_kind"] or ("income" if contract["amount_cents"] > 0 else "expense")
        for day in recurring.upcoming(contract, today, end):
            events.append({
                "date": day.isoformat(), "name": contract["name"], "amount_cents": contract["amount_cents"],
                "kind": kind, "recurring_id": contract["id"], "category_id": contract["category_id"],
                "category_name": contract["category_name"], "planned": contract["interval"] == "once",
                "interval": contract["interval"],
            })
    marks = ",".join("?" * len(account_ids))
    for tx in conn.execute(
        f"""SELECT t.id, t.booking_date, t.amount_cents, t.counterparty, t.purpose, t.category_id,
                   c.name AS category_name, c.kind,
                   p.account_id AS peer
              FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
              LEFT JOIN transactions p ON p.id = t.transfer_peer_id
             WHERE t.account_id IN ({marks}) AND t.excluded = 0 AND t.booking_date > ? AND t.booking_date <= ?""",
        (*account_ids, today.isoformat(), end.isoformat()),
    ):
        if tx["peer"] in liquid:
            continue
        events.append({
            "date": tx["booking_date"], "name": tx["counterparty"] or tx["purpose"] or "Geplanter Umsatz",
            "amount_cents": tx["amount_cents"], "kind": tx["kind"] or ("income" if tx["amount_cents"] > 0 else "expense"),
            "recurring_id": None, "category_id": tx["category_id"], "category_name": tx["category_name"], "planned": True,
            "interval": "once",
        })
    return sorted(events, key=lambda e: (e["date"], e["amount_cents"]))


def forecast(conn: sqlite3.Connection, months: int = 6, account_ids: list[int] | None = None,
             scenario: Scenario | None = None, today: date | None = None, unassigned: bool = True, wealth: bool = False) -> dict:
    """`unassigned`: Verträge ohne eingetragenes Konto mitzählen. `wealth`: alle Konten, die zum Vermögen zählen."""
    today = today or date.today()
    scenario = scenario or Scenario()
    if wealth:
        account_ids = _wealth_accounts(conn)
    elif not account_ids:
        account_ids = variable.forecast_accounts(conn)
    if not account_ids:
        return {"wealth": wealth, "accounts": [], "points": [], "months": [], "events": [], "paid": [], "seasonal": [], "baseline": None, "lowest": None,
                "start_balance_cents": 0, "end_balance_cents": 0, "depot_cents": None}

    end = month_end(add_months(month_start(today), months))
    ledgers = load_ledgers(conn, account_ids)
    start_balance = sum(ledger.balance(today) for ledger in ledgers.values())
    seasonal_items = seasonal.for_accounts(conn, account_ids, today)
    base = baseline(conn, account_ids, today, seasonal_items)
    events = _scheduled_events(conn, account_ids, today, end, unassigned)
    seasonal_months = seasonal.upcoming(conn, seasonal_items, account_ids, events, base.pop("typical"), today, end)
    seasonal_per_day: dict[str, float] = defaultdict(float)
    seasonal_on: dict[str, int] = defaultdict(int)
    for item in seasonal_months:
        if item["date"]:
            seasonal_on[item["date"]] += item["amount_cents"]
            continue
        last = month_end(date.fromisoformat(f"{item['month']}-01"))
        seasonal_per_day[item["month"]] += item["amount_cents"] / min(last.day, (last - today).days)
    principal, loan_payments = _principal(conn, ledgers, today, end) if wealth else ({}, set())
    depots = {r["id"] for r in conn.execute("SELECT id FROM accounts WHERE type = 'depot'")} & set(account_ids)
    depot_start = sum(ledgers[i].balance(today) for i in depots)
    invested = float(max(0, depot_start))
    deposits = _deposits(conn, depots, account_ids, today, end)
    growth_per_day = max(0, 1 + scenario.growth_permille / 1000) ** (1 / 365.25) - 1
    by_day: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        by_day[event["date"]].append(event)

    variable_expense = round(base["expense_cents"] * (100 + scenario.variable_percent) / 100)
    monthly_variable = base["income_cents"] + variable_expense + scenario.monthly_extra_cents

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
                       "variable_cents": 0.0, "seasonal_cents": 0.0, "planned_cents": 0, "saving_cents": 0.0,
                       "principal_cents": 0, "growth_cents": 0.0}
            table.append(current)
        for event in by_day.get(key, ()):
            if event["kind"] == "transfer" and event["amount_cents"] not in loan_payments:
                current["saving_cents"] += event["amount_cents"]
                balance += 0 if wealth else event["amount_cents"]
                continue
            balance += event["amount_cents"]
            if event["planned"]:
                current["planned_cents"] += event["amount_cents"]
            elif event["amount_cents"] > 0:
                current["income_cents"] += event["amount_cents"]
            else:
                current["fixed_cents"] += event["amount_cents"]
        growth = invested * growth_per_day
        invested += growth + deposits.get(key, 0)
        season = seasonal_per_day[key[:7]] + seasonal_on.get(key, 0)
        balance += monthly_variable * share + season + principal.get(key, 0) + growth
        if not wealth:
            balance += base["saving_cents"] * share
        current["growth_cents"] += growth
        current["principal_cents"] += principal.get(key, 0)
        current["seasonal_cents"] += season
        current["variable_cents"] += monthly_variable * share
        current["saving_cents"] += base["saving_cents"] * share
        band = BAND_FACTOR * base["sigma_cents"] * ((day - today).days / 30.44) ** 0.5
        points.append({"date": key, "balance_cents": round(balance), "low_cents": round(balance - band),
                       "high_cents": round(balance + band)})
        current["end_balance_cents"] = round(balance)

    for row in table:
        row["variable_cents"] = round(row["variable_cents"])
        row["saving_cents"] = round(row["saving_cents"])
        row["seasonal_cents"] = round(row["seasonal_cents"])
        row["growth_cents"] = round(row["growth_cents"])
        # Einnahmen minus Ausgaben, wie der Überschuss in der Übersicht. Gespartes ist keine Ausgabe.
        row["surplus_cents"] = (row["income_cents"] + row["fixed_cents"] + row["variable_cents"]
                                + row["seasonal_cents"] + row["planned_cents"])
        row["net_cents"] = (row["surplus_cents"] + row["principal_cents"] + row["growth_cents"]
                            + (0 if wealth else row["saving_cents"]))
    lowest = min(points, key=lambda p: p["balance_cents"])
    return {
        "wealth": wealth,
        "accounts": account_ids,
        "depot_cents": depot_start if depots else None,
        "start_balance_cents": start_balance,
        "end_balance_cents": points[-1]["balance_cents"],
        "points": points,
        "months": table,
        "events": events,
        "paid": _already_paid(conn, today),
        "seasonal": seasonal_months,
        "baseline": {**base, "scenario_expense_cents": variable_expense},
        "lowest": lowest,
    }
