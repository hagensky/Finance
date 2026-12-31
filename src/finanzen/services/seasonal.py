"""Was nur in bestimmten Monaten anfällt: Weihnachten, Urlaub, Jahresrechnungen, aber auch Weihnachtsgeld oder Steuererstattung.

Aus den letzten zwölf Monaten entstehen Vorschläge, soweit das Jahr davor nicht dagegen spricht. Ausgaben kommen nur in den
Forecast, wenn der Benutzer sie annimmt. Einnahmen zählen von selbst, sobald es sie zwei Jahre in Folge im selben Monat gab:
Sonst ginge es im Forecast grundlos bergab.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import median

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso, rows
from . import variable
from .schedule import INTERVALS, add_months, month_end, month_start

# Auffällig ist ein Monat, der mindestens das Doppelte des üblichen kostet, und das um einen nennenswerten Betrag.
MIN_EXTRA_CENTS = 100_00
MAX_SUGGESTIONS = 12
# So viele Tage vor dem Monatswechsel gebucht, gehört eine große Ausgabe schon zum neuen Monat (Feiertage, Wochenende).
_EARLY_DAYS = 5
# Verträge in diesen Abständen sind selbst jahreszeitlich.
_RARE = ("quarterly", "halfyearly", "yearly")
# Eine Sonderzahlung steckt meist im Vertrag: gleicher Arbeitgeber, oft dieselbe Überweisung wie das Gehalt.
_FREQUENT = tuple(i for i in INTERVALS if i not in _RARE)


def suggestions(conn: sqlite3.Connection, today: date) -> dict:
    """Auffällige Monate des letzten Jahres je Kategorie, größte zuerst.

    `ready` ist False, solange noch kein volles Jahr an Umsätzen vorliegt. `automatic`: Einnahmen, die schon ohne Zustimmung zählen.
    """
    account_ids = variable.forecast_accounts(conn)
    months = variable.full_months(conn, account_ids, today, 24) if account_ids else []
    if len(months) < 12:
        return {"ready": False, "months_available": len(months), "items": [], "automatic": []}
    spent: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in variable.entries(conn, account_ids, months[0], month_start(today)):
        if row["kind"] == "expense" and row["category_id"] is not None:
            spent[row["category_id"]][row["booking_date"][:7]] -= row["amount_cents"]
    decided = {(r["category_id"], r["month"]): r for r in conn.execute("SELECT * FROM seasonal_items")}

    def settled(category_id: int, month: date) -> bool:
        # Einmal abgelehnt bleibt abgelehnt. Fällt der Monat im nächsten Jahr wieder auf, lohnt die Frage erneut.
        known = decided.get((category_id, month.month))
        return known is not None and (known["status"] == "accepted" or known["based_on"] >= month.isoformat()[:7])

    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}
    items = []
    for category_id, values in spent.items():
        last_year = {m: values.get(m.isoformat()[:7], 0) for m in months[-12:]}
        typical = max(0, round(median(last_year.values())))
        for month, amount in last_year.items():
            extra = amount - typical
            if extra < max(MIN_EXTRA_CENTS, typical):
                continue
            key = month.isoformat()[:7]
            if settled(category_id, month):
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
    income = [i | {"name": names[i["category_id"]]} for i in _extra_income(conn, account_ids, months, today)
              if not settled(i["category_id"], date.fromisoformat(i["from"]))]
    items += [i for i in income if not i["repeated"]]
    items.sort(key=lambda i: -abs(i["amount_cents"]))
    return {"ready": True, "months_available": len(months), "items": items[:MAX_SUGGESTIONS],
            "automatic": sorted((i for i in income if i["repeated"]), key=lambda i: i["month"])}


def _extra_income(conn: sqlite3.Connection, account_ids: list[int], months: list[date], today: date) -> list[dict]:
    """Monate des letzten Jahres mit deutlich mehr Einnahmen als in den Monaten ringsum, auch neben einem laufenden Gehalt.

    Dazu gehören Erstattungen in Ausgabenkategorien, etwa vom Finanzamt.
    """
    received: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    kinds: dict[int, str] = {}
    for kind, contracts in (("income", _FREQUENT), ("expense", ())):
        for row in variable.entries(conn, account_ids, months[0], month_start(today), contracts):
            if row["kind"] == kind and row["category_id"] is not None:
                received[row["category_id"]][row["booking_date"][:7]] += row["amount_cents"]
                kinds[row["category_id"]] = kind

    def extra(values: dict[str, int], month: date) -> tuple[int, int]:
        """Zusätzliche und übliche Einnahmen. Der Vergleich mit den Nachbarmonaten verkraftet auch eine Gehaltserhöhung."""
        around = [values.get(m.isoformat()[:7], 0) for m in (add_months(month, i) for i in range(-2, 3)) if months[0] <= m <= months[-1]]
        typical = max(0, round(median(around)))
        return values.get(month.isoformat()[:7], 0) - typical, typical

    result = []
    for category_id, values in received.items():
        for month in months[-12:]:
            amount, typical = extra(values, month)
            enough = max(MIN_EXTRA_CENTS, typical // 10)
            if amount < enough or (kinds[category_id] == "expense" and values[month.isoformat()[:7]] < MIN_EXTRA_CENTS):
                continue
            before = add_months(month, -12)
            earlier = extra(values, before)[0] if before in months else None
            if earlier is not None and earlier < MIN_EXTRA_CENTS // 2:
                continue  # Im Jahr davor gab es nichts Besonderes: eher einmalig.
            repeated = earlier is not None and earlier >= enough
            result.append({
                "category_id": category_id, "month": month.month, "based_on": month.isoformat()[:7],
                # Vorsichtig: Von zwei Jahren zählt das schlechtere.
                "amount_cents": min(amount, earlier) if repeated else amount,
                "spent_cents": values[month.isoformat()[:7]], "typical_cents": typical, "repeated": repeated,
                "from": month.isoformat(), "to": month_end(month).isoformat(),
                "year_before_cents": None if earlier is None else values.get(before.isoformat()[:7], 0)})
    return result


def accepted(conn: sqlite3.Connection) -> list[dict]:
    return rows(conn.execute(
        """SELECT s.id, s.category_id, s.month, s.amount_cents, s.based_on, s.created_at, c.name FROM seasonal_items s
             JOIN categories c ON c.id = s.category_id WHERE s.status = 'accepted' ORDER BY s.month, c.name"""))


def for_accounts(conn: sqlite3.Connection, account_ids: list[int], today: date) -> list[dict]:
    """Was im Forecast zählt: angenommene Posten und wiederkehrende Einnahmen, anteilig für die betrachteten Konten.

    Maßgeblich ist, wie viel der damaligen Umsätze über diese Konten lief.
    """
    everything = set(variable.forecast_accounts(conn)) <= set(account_ids)
    result = []
    for item in accepted(conn) + [{"id": None, "created_at": now_iso(), **i} for i in suggestions(conn, today)["automatic"]]:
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
            result.append(item | {"day": _pay_day(conn, item) if item["amount_cents"] > 0 else None})
    return result


def _pay_day(conn: sqlite3.Connection, item: dict) -> int:
    """Tag im Monat, an dem damals die größte Zahlung kam. Einnahmen gleichmäßig zu verteilen, wäre zu optimistisch."""
    row = conn.execute(
        "SELECT substr(booking_date, 9, 2) FROM entries WHERE category_id = ? AND substr(booking_date, 1, 7) = ? AND excluded = 0 "
        "ORDER BY amount_cents DESC, booking_date DESC", (item["category_id"], item["based_on"])).fetchone()
    return int(row[0]) if row else 31


def without_seasonal(items: list[dict], per_category: dict[int | None, dict[str, int]]) -> dict[str, int]:
    """Angenommene Posten aus vergangenen Monaten herausrechnen, damit sie nicht auch im typischen Monat stecken.

    Ändert `per_category` und liefert je Monat, was abgezogen wurde (Ausgaben negativ).
    """
    removed: dict[str, int] = defaultdict(int)
    for item in items:
        for month, spent in per_category.get(item["category_id"], {}).items():
            if int(month[5:]) == item["month"] and spent * item["amount_cents"] > 0:
                part = max(item["amount_cents"], spent) if spent < 0 else min(item["amount_cents"], spent)
                per_category[item["category_id"]][month] -= part
                removed[month] += part
    return removed


def upcoming(conn: sqlite3.Connection, items: list[dict], account_ids: list[int], events: list[dict],
             typical: dict[int | None, int], today: date, end: date) -> list[dict]:
    """Saisonale Posten je künftigem Monat, abzüglich dessen, was dort schon anderweitig vorkommt.

    `events`: feste Termine des Forecasts. `typical`: üblicher Monatswert je Kategorie (negativ).
    """
    result = []
    months = {(item["category_id"], item["month"]) for item in items}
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
            income = item["amount_cents"] > 0
            if month <= today:
                if income:
                    covered += max(0, _received(conn, item["category_id"], account_ids, month, today)
                                   + _regular(events, item["category_id"], included, key)
                                   - _regular(events, item["category_id"], included, add_months(month, 1).isoformat()[:7])
                                   - typical.get(item["category_id"], 0))
                else:
                    covered += min(0, _spent(conn, item["category_id"], account_ids, included, month, today)
                                   - typical.get(item["category_id"], 0))
            early = month - timedelta(days=_EARLY_DAYS)
            if not income and early <= today and (item["category_id"], early.month) not in months:
                # Am Monatsende vorgezogen, etwa eine Versicherung zum 1. Januar. Kleineres gehört noch zum alten Monat.
                covered += _spent(conn, item["category_id"], account_ids, included, early, month - timedelta(days=1), item["amount_cents"] // 2)
            amount = max(0, item["amount_cents"] - max(0, covered)) if income else min(0, item["amount_cents"] - min(0, covered))
            if amount:
                last = month_end(month)
                paid_on = last.replace(day=min(item["day"], last.day)) if income else None
                result.append({"id": item["id"], "month": key, "category_id": item["category_id"], "name": item["name"],
                               "amount_cents": amount,
                               # Verspätetes kommt voraussichtlich noch bis Monatsende.
                               "date": (paid_on if paid_on > today else last).isoformat() if income else None})
        month = add_months(month, 1)
    return result


def _regular(events: list[dict], category_id: int, included: set[int], month: str) -> int:
    """Laufende Verträge der Kategorie in diesem Monat, etwa das Gehalt."""
    return sum(e["amount_cents"] for e in events if e["category_id"] == category_id and e["date"][:7] == month
               and not e["planned"] and e["recurring_id"] not in included and e["interval"] in _FREQUENT)


def _received(conn: sqlite3.Connection, category_id: int, account_ids: list[int], start: date, end: date) -> int:
    """Bisherige Einnahmen der Kategorie im laufenden Monat, einschließlich Gehalt."""
    return sum(row["amount_cents"] for row in variable.entries(conn, account_ids, start, end + timedelta(days=1), (*_FREQUENT, "once"))
               if row["category_id"] == category_id)


def _included_contracts(conn: sqlite3.Connection, item: dict) -> set[int]:
    """Verträge, deren Zahlungen im saisonalen Betrag stecken, weil sie erst nach der Zustimmung als Vertrag erkannt wurden.

    Ältere Verträge waren beim Vorschlag schon herausgerechnet und kommen zum saisonalen Posten hinzu.
    """
    return {r[0] for r in conn.execute(
        f"""SELECT r.id FROM recurring r WHERE r.interval IN ({','.join('?' * len(_RARE))}) AND r.created_at > ?
               AND EXISTS (SELECT 1 FROM entries e WHERE e.recurring_id = r.id AND e.category_id = ?
                                                     AND substr(e.booking_date, 1, 7) = ?)""",
        (*_RARE, item["created_at"], item["category_id"], item["based_on"]))}


def _spent(conn: sqlite3.Connection, category_id: int, account_ids: list[int], included: set[int], start: date, end: date,
           at_most: int | None = None) -> int:
    """Bisherige Ausgaben der Kategorie im Zeitraum, ohne Verträge, die nicht im saisonalen Betrag stecken.

    `at_most`: nur Buchungen bis zu diesem (negativen) Betrag, also mindestens so große Ausgaben.
    """
    return conn.execute(
        f"""SELECT COALESCE(SUM(e.amount_cents), 0) FROM entries e LEFT JOIN recurring r ON r.id = e.recurring_id
             WHERE e.category_id = ? AND e.excluded = 0 AND e.booking_date BETWEEN ? AND ?
               AND e.account_id IN ({','.join('?' * len(account_ids))}) AND (? IS NULL OR e.amount_cents <= ?)
               AND (r.id IS NULL OR r.interval = 'once' OR (r.status = 'ended' AND r.ended_on IS NULL)
                    OR r.id IN ({','.join('?' * len(included))}))""",
        (category_id, start.isoformat(), end.isoformat(), *account_ids, at_most, at_most, *included)).fetchone()[0]
