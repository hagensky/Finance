"""Ausgaben, die nur in bestimmten Monaten anfallen: Weihnachten, Urlaub, Jahresrechnungen.

Aus den letzten zwölf Monaten entstehen Vorschläge, soweit das Jahr davor nicht dagegen spricht. In den Forecast kommt nur, was der Benutzer annimmt.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from statistics import median

from sqlcipher3 import dbapi2 as sqlite3

from ..db import rows
from . import variable
from .schedule import add_months, month_end, month_start

# Auffällig ist ein Monat, der mindestens das Doppelte des üblichen kostet, und das um einen nennenswerten Betrag.
MIN_EXTRA_CENTS = 100_00
MAX_SUGGESTIONS = 12
# Verträge in diesen Abständen sind selbst jahreszeitlich.
_RARE = ("quarterly", "halfyearly", "yearly")


def suggestions(conn: sqlite3.Connection, today: date) -> dict:
    """Auffällige Monate des letzten Jahres je Kategorie, größte zuerst.

    `ready` ist False, solange noch kein volles Jahr an Umsätzen vorliegt.
    """
    account_ids = variable.forecast_accounts(conn)
    months = variable.full_months(conn, account_ids, today, 24) if account_ids else []
    if len(months) < 12:
        return {"ready": False, "months_available": len(months), "items": []}
    spent: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in variable.entries(conn, account_ids, months[0], month_start(today)):
        if row["kind"] == "expense" and row["category_id"] is not None:
            spent[row["category_id"]][row["booking_date"][:7]] -= row["amount_cents"]
    decided = {(r["category_id"], r["month"]): r for r in conn.execute("SELECT * FROM seasonal_items")}
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}
    items = []
    for category_id, values in spent.items():
        last_year = {m: values.get(m.isoformat()[:7], 0) for m in months[-12:]}
        typical = max(0, round(median(last_year.values())))
        for month, amount in last_year.items():
            extra = amount - typical
            if extra < max(MIN_EXTRA_CENTS, typical):
                continue
            known = decided.get((category_id, month.month))
            key = month.isoformat()[:7]
            # Einmal abgelehnt bleibt abgelehnt. Fällt der Monat im nächsten Jahr wieder auf, lohnt die Frage erneut.
            if known and (known["status"] == "accepted" or known["based_on"] >= key):
                continue
            before = add_months(month, -12)
            year_before = values.get(before.isoformat()[:7], 0) if before in months else None
            if year_before is not None and year_before - typical < MIN_EXTRA_CENTS // 2:
                continue  # Im Jahr davor war derselbe Monat unauffällig: eher ein Ausreißer als eine Gewohnheit.
            items.append({
                "category_id": category_id, "name": names[category_id], "month": month.month, "based_on": key,
                "amount_cents": -extra, "spent_cents": amount, "typical_cents": typical,
                "from": month.isoformat(), "to": month_end(month).isoformat(),
                "year_before_cents": year_before})
    items.sort(key=lambda i: i["amount_cents"])
    return {"ready": True, "months_available": len(months), "items": items[:MAX_SUGGESTIONS]}


def accepted(conn: sqlite3.Connection) -> list[dict]:
    return rows(conn.execute(
        """SELECT s.id, s.category_id, s.month, s.amount_cents, s.based_on, s.created_at, c.name FROM seasonal_items s
             JOIN categories c ON c.id = s.category_id WHERE s.status = 'accepted' ORDER BY s.month, c.name"""))


def for_accounts(conn: sqlite3.Connection, account_ids: list[int]) -> list[dict]:
    """Angenommene Posten, anteilig für die betrachteten Konten.

    Maßgeblich ist, wie viel der damaligen Ausgaben über diese Konten lief.
    """
    everything = set(variable.forecast_accounts(conn)) <= set(account_ids)
    result = []
    for item in accepted(conn):
        if not everything:
            chosen = set(account_ids)
            total = part = 0
            for row in conn.execute(
                "SELECT account_id, amount_cents FROM entries WHERE category_id = ? AND substr(booking_date, 1, 7) = ? "
                "AND excluded = 0", (item["category_id"], item["based_on"])):
                total += row["amount_cents"]
                part += row["amount_cents"] if row["account_id"] in chosen else 0
            share = min(1.0, max(0.0, part / total)) if total else 0.0
            item["amount_cents"] = round(item["amount_cents"] * share)
        if item["amount_cents"]:
            result.append(item)
    return result


def without_seasonal(items: list[dict], per_category: dict[int | None, dict[str, int]]) -> dict[str, int]:
    """Angenommene Posten aus vergangenen Monaten herausrechnen, damit sie nicht auch im typischen Monat stecken.

    Ändert `per_category` und liefert je Monat, was abgezogen wurde (negativ).
    """
    removed: dict[str, int] = defaultdict(int)
    for item in items:
        for month, spent in per_category.get(item["category_id"], {}).items():
            if int(month[5:]) == item["month"] and spent < 0:
                part = max(item["amount_cents"], spent)
                per_category[item["category_id"]][month] -= part
                removed[month] += part
    return removed


def upcoming(conn: sqlite3.Connection, items: list[dict], account_ids: list[int], events: list[dict],
             typical: dict[int | None, int], today: date, end: date) -> list[dict]:
    """Saisonale Posten je künftigem Monat, abzüglich dessen, was dort schon anderweitig vorkommt.

    `events`: feste Termine des Forecasts. `typical`: üblicher Monatswert je Kategorie (negativ).
    """
    result = []
    month = month_start(today) if today < month_end(today) else add_months(month_start(today), 1)
    while month <= end:
        key = month.isoformat()[:7]
        for item in items:
            if item["month"] != month.month:
                continue
            included = _included_contracts(conn, item)
            covered = sum(e["amount_cents"] for e in events
                          if e["category_id"] == item["category_id"] and e["date"][:7] == key
                          and (e["planned"] or e["recurring_id"] in included))
            if month <= today:
                covered += min(0, _spent(conn, item["category_id"], account_ids, included, month, today)
                               - typical.get(item["category_id"], 0))
            amount = min(0, item["amount_cents"] - min(0, covered))
            if amount:
                result.append({"id": item["id"], "month": key, "category_id": item["category_id"], "name": item["name"],
                               "amount_cents": amount})
        month = add_months(month, 1)
    return result


def _included_contracts(conn: sqlite3.Connection, item: dict) -> set[int]:
    """Verträge, deren Zahlungen im saisonalen Betrag stecken, weil sie erst nach der Zustimmung als Vertrag erkannt wurden.

    Ältere Verträge waren beim Vorschlag schon herausgerechnet und kommen zum saisonalen Posten hinzu.
    """
    return {r[0] for r in conn.execute(
        f"""SELECT r.id FROM recurring r WHERE r.interval IN ({','.join('?' * len(_RARE))}) AND r.created_at > ?
               AND EXISTS (SELECT 1 FROM entries e WHERE e.recurring_id = r.id AND e.category_id = ?
                                                     AND substr(e.booking_date, 1, 7) = ?)""",
        (*_RARE, item["created_at"], item["category_id"], item["based_on"]))}


def _spent(conn: sqlite3.Connection, category_id: int, account_ids: list[int], included: set[int], start: date, end: date) -> int:
    """Bisherige Ausgaben der Kategorie im laufenden Monat, ohne Verträge, die nicht im saisonalen Betrag stecken."""
    return conn.execute(
        f"""SELECT COALESCE(SUM(e.amount_cents), 0) FROM entries e LEFT JOIN recurring r ON r.id = e.recurring_id
             WHERE e.category_id = ? AND e.excluded = 0 AND e.booking_date BETWEEN ? AND ?
               AND e.account_id IN ({','.join('?' * len(account_ids))})
               AND (r.id IS NULL OR r.interval = 'once' OR (r.status = 'ended' AND r.ended_on IS NULL)
                    OR r.id IN ({','.join('?' * len(included))}))""",
        (category_id, start.isoformat(), end.isoformat(), *account_ids, *included)).fetchone()[0]
