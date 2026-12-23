"""Auswertungen für Dashboard und Analyse. Umbuchungen zwischen eigenen Konten zählen nirgends mit."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from ..db import rows
from . import recurring, variable
from .ledger import balance_series, load_ledgers
from .schedule import add_months, month_end, month_start


def _entries(conn: sqlite3.Connection, start: date, end: date, account_ids: list[int] | None) -> list[sqlite3.Row]:
    """Einnahmen und Ausgaben im Zeitraum. Erstattungen in Ausgabenkategorien mindern die Ausgaben."""
    query = """SELECT e.*, c.name AS category_name, c.parent_id,
                      COALESCE(c.kind, CASE WHEN e.amount_cents > 0 THEN 'income' ELSE 'expense' END) AS kind
                 FROM entries e
                 JOIN accounts a ON a.id = e.account_id
                 LEFT JOIN categories c ON c.id = e.category_id
                WHERE e.booking_date BETWEEN ? AND ? AND e.excluded = 0
                  AND COALESCE(c.kind, '') <> 'transfer'"""
    parameters: list = [start.isoformat(), end.isoformat()]
    if account_ids:
        query += f" AND e.account_id IN ({','.join('?' * len(account_ids))})"
        parameters += account_ids
    return conn.execute(query, parameters).fetchall()


def _totals(entries: list[sqlite3.Row]) -> dict:
    income = sum(e["amount_cents"] for e in entries if e["kind"] == "income")
    expense = -sum(e["amount_cents"] for e in entries if e["kind"] == "expense")
    net = income - expense
    return {"income_cents": income, "expense_cents": expense, "net_cents": net,
            "savings_rate": round(net / income, 4) if income > 0 else None}


def _months_between(start: date, end: date) -> list[str]:
    result, current = [], month_start(start)
    while current <= end:
        result.append(current.isoformat()[:7])
        current = add_months(current, 1)
    return result


def previous_period(start: date, end: date) -> tuple[date, date]:
    """Vergleichszeitraum direkt davor: ganze Monate mit ganzen Monaten, sonst gleich viele Tage."""
    if start.day == 1 and end == month_end(end):
        count = (end.year - start.year) * 12 + end.month - start.month + 1
        return add_months(start, -count), start - timedelta(days=1)
    if start.day == 1:
        # Laufender Zeitraum: gegen denselben Abschnitt der Vorperiode vergleichen.
        count = (end.year - start.year) * 12 + end.month - start.month + 1
        return add_months(start, -count), add_months(end, -count, end.day)
    length = (end - start).days + 1
    return start - timedelta(days=length), start - timedelta(days=1)


def _kept(conn: sqlite3.Connection, start: date, end: date) -> int | None:
    """Um wie viel Einnahmen, Ausgaben und Umbuchungen die Alltagskonten verändert haben. Der Rest des Überschusses liegt woanders.

    Ohne Kreditkartenkonto lässt sich das nicht sagen: Die Abrechnung sähe aus wie Gespartes.
    """
    accounts = variable.forecast_accounts(conn)
    if not accounts:
        return None
    entries = list(variable.entries(conn, accounts, start, end + timedelta(days=1), variable.ALL_CONTRACTS))
    if any(e["slug"] == "card_settlement" for e in entries):
        return None
    return sum(e["amount_cents"] for e in entries)


def _pending_income(conn: sqlite3.Connection, today: date) -> int:
    """Einnahmen aus Verträgen, die diesen Monat noch kommen. Vor dem Gehalt sieht der Überschuss sonst zu schlecht aus."""
    return sum(c["amount_cents"] * len(recurring.upcoming(c, today, month_end(today))) for c in recurring.list_contracts(conn, today)
               if c["status"] in ("active", "suggested") and c["amount_cents"] > 0 and c["category_kind"] != "transfer"
               and c["counter_account_id"] is None)


def summary(conn: sqlite3.Connection, start: date, end: date, account_ids: list[int] | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    entries = _entries(conn, start, end, account_ids)
    before_start, before_end = previous_period(start, end)
    earliest = conn.execute("SELECT MIN(booking_date) FROM transactions").fetchone()[0]
    has_history = earliest is not None and earliest <= before_start.isoformat()
    previous = _totals(_entries(conn, before_start, before_end, account_ids)) if has_history else None

    months = {m: {"month": m, "income_cents": 0, "expense_cents": 0} for m in _months_between(start, end)}
    payees: dict[str, dict] = {}
    for e in entries:
        month = months[e["booking_date"][:7]]
        if e["kind"] == "income":
            month["income_cents"] += e["amount_cents"]
        else:
            month["expense_cents"] -= e["amount_cents"]
            key = e["counterparty_key"] or "?"
            payee = payees.setdefault(key, {"name": e["counterparty"] or "Ohne Empfänger", "count": 0, "amount_cents": 0})
            payee["count"] += 1
            payee["amount_cents"] -= e["amount_cents"]
    return {
        "from": start.isoformat(), "to": end.isoformat(),
        "totals": _totals(entries),
        "kept_cents": None if account_ids else _kept(conn, start, end),
        "pending_income_cents": _pending_income(conn, today) if not account_ids and start <= today <= end else 0,
        "previous": previous,
        "previous_from": before_start.isoformat(), "previous_to": before_end.isoformat(),
        "months": list(months.values()),
        "expense_categories": category_tree(conn, entries, "expense"),
        "income_categories": category_tree(conn, entries, "income"),
        "top_payees": sorted(payees.values(), key=lambda p: -p["amount_cents"])[:10],
        "uncategorized_count": len({e["tx_id"] for e in entries if e["category_id"] is None}),
    }


def category_tree(conn: sqlite3.Connection, entries: list[sqlite3.Row], kind: str) -> list[dict]:
    """Summen je Hauptkategorie mit Unterkategorien, größte zuerst."""
    sign = 1 if kind == "income" else -1
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}
    groups: dict[int | None, dict] = {}
    for e in entries:
        if e["kind"] != kind:
            continue
        top = e["parent_id"] or e["category_id"]
        group = groups.setdefault(top, {
            "category_id": top, "name": names.get(top, "Ohne Kategorie"), "amount_cents": 0, "count": 0, "children": {},
        })
        group["amount_cents"] += sign * e["amount_cents"]
        group["count"] += 1
        child = group["children"].setdefault(e["category_id"], {
            "category_id": e["category_id"],
            "name": "Direkt zugeordnet" if e["category_id"] == top else names.get(e["category_id"], "Ohne Kategorie"),
            "amount_cents": 0, "count": 0,
        })
        child["amount_cents"] += sign * e["amount_cents"]
        child["count"] += 1
    result = sorted(groups.values(), key=lambda g: -g["amount_cents"])
    for group in result:
        children = sorted(group["children"].values(), key=lambda c: -c["amount_cents"])
        only_direct = len(children) == 1 and children[0]["category_id"] == group["category_id"]
        group["children"] = [] if only_direct else children
    # Einnahmen haben nur eine Hauptkategorie. Dort sind die Unterkategorien die interessante Ebene.
    if kind == "income" and len(result) == 1 and result[0]["children"]:
        return [{**c, "children": []} for c in result[0]["children"]]
    return result


def matrix(conn: sqlite3.Connection, start: date, end: date, account_ids: list[int] | None = None) -> dict:
    """Kategorien × Monate für die Detailauswertung."""
    entries = _entries(conn, start, end, account_ids)
    months = _months_between(start, end)
    info = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, parent_id, sort_order FROM categories")}
    cells: dict[str, dict[int | None, dict[str, int]]] = {
        "income": defaultdict(lambda: defaultdict(int)), "expense": defaultdict(lambda: defaultdict(int))}
    for e in entries:
        value = e["amount_cents"] if e["kind"] == "income" else -e["amount_cents"]
        cells[e["kind"]][e["category_id"]][e["booking_date"][:7]] += value

    def section(kind: str) -> list[dict]:
        groups: dict[int | None, dict] = {}
        for category_id, values in cells[kind].items():
            category = info.get(category_id)
            top = (category["parent_id"] or category_id) if category else None
            group = groups.setdefault(top, {
                "category_id": top, "name": info[top]["name"] if top else "Ohne Kategorie",
                "values": [0] * len(months), "children": [], "sort": info[top]["sort_order"] if top else 10**6})
            line = [values.get(m, 0) for m in months]
            group["values"] = [a + b for a, b in zip(group["values"], line, strict=True)]
            if category and category["parent_id"]:
                group["children"].append({"category_id": category_id, "name": category["name"], "values": line,
                                          "sort": category["sort_order"]})
        result = sorted(groups.values(), key=lambda g: g["sort"])
        for group in result:
            group["children"].sort(key=lambda c: c["sort"])
        # Bei Einnahmen gibt es meist nur eine Hauptkategorie: gleich deren Unterkategorien zeigen.
        if kind == "income" and len(result) == 1 and result[0]["values"] == [
            sum(c["values"][i] for c in result[0]["children"]) for i in range(len(months))]:
            return [{**c, "children": []} for c in result[0]["children"]]
        return result

    return {"months": months, "income": section("income"), "expense": section("expense")}


def year_comparison(conn: sqlite3.Connection, year: int, account_ids: list[int] | None, today: date) -> dict:
    """Ein Jahr gegen das Vorjahr. Das laufende Jahr zählt bis heute und wird nur mit demselben Zeitraum verglichen."""
    start, end = date(year, 1, 1), min(date(year, 12, 31), today)
    before_start, before_end = date(year - 1, 1, 1), add_months(end, -12)
    if end == month_end(end):
        before_end = month_end(before_end)  # Ende Februar im Schaltjahr
    current, previous = _entries(conn, start, end, account_ids), _entries(conn, before_start, before_end, account_ids)

    def monthly(entries: list[sqlite3.Row]) -> list[dict]:
        months = [{"month": f"{year}-{m:02}", "income_cents": 0, "expense_cents": 0} for m in range(1, end.month + 1)]
        for e in entries:
            month = months[int(e["booking_date"][5:7]) - 1]
            if e["kind"] == "income":
                month["income_cents"] += e["amount_cents"]
            else:
                month["expense_cents"] -= e["amount_cents"]
        return months

    expense, income = (_compare(conn, current, previous, kind) for kind in ("expense", "income"))
    changes = [{"kind": kind, "category_id": c["category_id"], "name": g["name"] if c["category_id"] == g["category_id"] else c["name"],
                "difference_cents": c["current_cents"] - c["previous_cents"]}
               for kind, groups in (("expense", expense), ("income", income)) for g in groups for c in g["children"] or [g]]
    first = {r["account_id"]: r["day"] for r in conn.execute(
        "SELECT account_id, MIN(booking_date) AS day FROM transactions GROUP BY account_id")}
    earliest = min(first.values(), default=None)
    chosen = min((day for account_id, day in first.items() if not account_ids or account_id in account_ids), default=None)
    return {
        "year": year, "from": start.isoformat(), "to": end.isoformat(), "partial": end < date(year, 12, 31),
        "previous_from": before_start.isoformat(), "previous_to": before_end.isoformat(),
        "years": list(range(today.year, int(earliest[:4]) - 1, -1)) if earliest else [today.year],
        # Beginnen die Umsätze erst im Vorjahr, fehlt dort ein Stück, und der Vergleich hinkt.
        "previous_since": chosen if chosen and chosen > (before_start + timedelta(days=5)).isoformat() else None,
        "totals": _totals(current), "previous_totals": _totals(previous),
        "months": monthly(current), "previous_months": monthly(previous),
        "expense": expense, "income": income,
        "changes": sorted((c for c in changes if c["difference_cents"]), key=lambda c: -abs(c["difference_cents"]))[:6],
    }


def _compare(conn: sqlite3.Connection, current: list[sqlite3.Row], previous: list[sqlite3.Row], kind: str) -> list[dict]:
    """Hauptkategorien mit Unterkategorien, jeweils mit den Summen beider Zeiträume, größte zuerst."""
    sign = 1 if kind == "income" else -1
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}

    def line(category_id: int | None, name: str) -> dict:
        return {"category_id": category_id, "name": name, "current_cents": 0, "previous_cents": 0}

    groups: dict[int | None, dict] = {}
    children: dict[int | None, dict[int | None, dict]] = defaultdict(dict)
    for side, entries in (("current_cents", current), ("previous_cents", previous)):
        for e in entries:
            if e["kind"] != kind:
                continue
            own, top = e["category_id"], e["parent_id"] or e["category_id"]
            group = groups.setdefault(top, line(top, names.get(top, "Ohne Kategorie")))
            child = children[top].setdefault(own, line(own, "Direkt zugeordnet" if own == top else names[own]))
            group[side] += sign * e["amount_cents"]
            child[side] += sign * e["amount_cents"]

    def ordered(lines) -> list[dict]:
        return sorted(lines, key=lambda g: -max(g["current_cents"], g["previous_cents"]))

    result = ordered(groups.values())
    for group in result:
        parts = children[group["category_id"]]
        group["children"] = [] if set(parts) == {group["category_id"]} else ordered(parts.values())
    # Einnahmen haben nur eine Hauptkategorie. Dort sind die Unterkategorien die interessante Ebene.
    if kind == "income" and len(result) == 1 and result[0]["children"]:
        return [{**c, "children": []} for c in result[0]["children"]]
    return result


def tags(conn: sqlite3.Connection, start: date, end: date, account_ids: list[int] | None = None) -> list[dict]:
    """Einnahmen und Ausgaben je Schlagwort. Umsätze mit mehreren Schlagwörtern zählen bei jedem."""
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM tags")}
    tagged: dict[int, list[int]] = defaultdict(list)
    for row in conn.execute("SELECT transaction_id, tag_id FROM current_tags"):
        tagged[row["transaction_id"]].append(row["tag_id"])
    groups: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for e in _entries(conn, start, end, account_ids):
        for tag_id in tagged.get(e["tx_id"], ()):
            groups[tag_id].append(e)
    result = []
    for tag_id, entries in groups.items():
        days = sorted(e["booking_date"] for e in entries)
        result.append({"tag_id": tag_id, "name": names[tag_id], **_totals(entries), "count": len({e["tx_id"] for e in entries}),
                       "first": days[0], "last": days[-1], "categories": category_tree(conn, entries, "expense")[:5]})
    return sorted(result, key=lambda t: t["net_cents"])


def net_worth(conn: sqlite3.Connection, start: date, end: date, account_ids: list[int] | None = None) -> dict:
    if not account_ids:
        account_ids = [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE include_in_total = 1")]
    ledgers = load_ledgers(conn, account_ids)
    return {"points": balance_series(ledgers, start, min(end, date.today()))}


def _comparison_months(conn: sqlite3.Connection, today: date) -> list[date]:
    """Bis zu drei volle Vormonate mit Umsätzen. Ein angebrochener erster Monat zählt nur, wenn es keinen vollen gibt."""
    earliest = conn.execute("SELECT MIN(booking_date) FROM transactions").fetchone()[0]
    if earliest is None:
        return []
    first = month_start(today)
    months = [add_months(first, -i) for i in (1, 2, 3)]
    full = [m for m in months if m >= date.fromisoformat(earliest) - timedelta(days=5)]
    return full or [m for m in months if month_end(m).isoformat() >= earliest]


def month_pace(conn: sqlite3.Connection, today: date, account_ids: list[int] | None = None) -> dict:
    """Aufgelaufene Ausgaben des Monats im Vergleich zum Durchschnitt der drei Vormonate."""
    first = month_start(today)
    comparison_months = _comparison_months(conn, today)

    def cumulative(start: date, last: date) -> list[int]:
        per_day = [0] * month_end(start).day
        for e in _entries(conn, start, last, account_ids):
            if e["kind"] == "expense":
                per_day[int(e["booking_date"][8:]) - 1] -= e["amount_cents"]
        total, result = 0, []
        for value in per_day:
            total += value
            result.append(total)
        return result

    current = cumulative(first, today)[: today.day]
    length = month_end(today).day
    averages: list[int] = []
    if comparison_months:
        curves = [cumulative(m, month_end(m)) for m in comparison_months]
        averages = [
            round(sum(c[min(i, len(c) - 1)] if i < length - 1 else c[-1] for c in curves) / len(curves))
            for i in range(length)
        ]
    return {"month": first.isoformat()[:7], "days": length, "current": current, "average": averages}


def category_averages(conn: sqlite3.Connection, today: date) -> dict:
    """Durchschnittliche Ausgaben je Kategorie und Monat; Hauptkategorien einschließlich ihrer Unterkategorien."""
    months = _comparison_months(conn, today)
    totals: dict[int, int] = defaultdict(int)
    for month in months:
        for e in _entries(conn, month, month_end(month), None):
            if e["kind"] == "expense":
                for category_id in {e["category_id"], e["parent_id"]} - {None}:
                    totals[category_id] -= e["amount_cents"]
    return {"months": len(months), "categories": {k: round(v / len(months)) for k, v in totals.items()}}


def budget_status(conn: sqlite3.Connection, today: date) -> list[dict]:
    first = month_start(today)
    spent: dict[int, int] = defaultdict(int)
    for e in _entries(conn, first, month_end(today), None):
        if e["category_id"] is None or e["booking_date"] > today.isoformat():
            continue
        spent[e["category_id"]] -= e["amount_cents"]
        if e["parent_id"]:
            spent[e["parent_id"]] -= e["amount_cents"]
    average = category_averages(conn, today)
    result = rows(conn.execute(
        """SELECT b.category_id, b.amount_cents, c.name, p.name AS parent_name FROM budgets b
             JOIN categories c ON c.id = b.category_id LEFT JOIN categories p ON p.id = c.parent_id
            ORDER BY c.sort_order"""))
    for budget in result:
        budget["spent_cents"] = spent.get(budget["category_id"], 0)
        budget["average_cents"] = average["categories"].get(budget["category_id"], 0) if average["months"] else None
        budget["month_progress"] = round(today.day / month_end(today).day, 4)
    return result
