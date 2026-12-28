"""Was sich zwischen zwei Zeiträumen geändert hat und warum: im Ganzen, je Kategorie und je Vierteljahr."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from statistics import quantiles

from sqlcipher3 import dbapi2 as sqlite3

from . import reports, trends
from .schedule import PER_MONTH
from .spending import MIN_MONTHS, Facts, by, main_value, spent
from .trends import per_month

SHOWN_PAYEES = 4
MAX_ROWS = 7
# Unterschiede im Monat, ab denen eine Kategorie eine eigene Zeile verdient, und ab wann ein einzelner Kauf sie erklärt.
MIN_ROW_CENTS = 5_00
MIN_SINGLE_CENTS = 25_00


class _Comparison:
    """Die letzten vollen Monate und ebenso viele davor, für alle Konten, deren Umsätze beides abdecken."""

    def __init__(self, facts: Facts) -> None:
        self.facts = facts
        main = main_value(facts.spending, "account_id")
        self.months = facts.compared(main) if main is not None else 0
        self.accounts = [a for a, covered in facts.covered.items() if self.months and covered >= 2 * self.months]
        self.middle = facts.ago(self.months).isoformat()
        last = facts.this_month - timedelta(days=1)
        self.entries = reports.booked(facts.conn, facts.ago(2 * self.months), last, self.accounts) if self.months else []

    def side(self, entry: dict | sqlite3.Row) -> int:
        """0: davor, 1: zuletzt."""
        return int(entry["booking_date"] >= self.middle)

    def monthly(self, before: int, now: int) -> int:
        return per_month(now - before, self.months)

    def purchases(self) -> list[dict]:
        start, end = self.facts.ago(2 * self.months).isoformat(), self.facts.this_month.isoformat()
        return [p for p in self.facts.spending if p["account_id"] in self.accounts and start <= p["booking_date"] < end]

    def parts(self, entries: list[sqlite3.Row], column: str, names: dict, sign: int) -> list[dict]:
        """Einnahmen je Kategorie oder Ausgaben je Vertrag: vorher, jetzt und was sich daran geändert hat."""
        groups: dict = defaultdict(lambda: ([], []))
        for entry in entries:
            groups[entry[column]][self.side(entry)].append(entry)
        result = []
        for value, (old, new) in groups.items():
            before, now = (sign * sum(e["amount_cents"] for e in side) for side in (old, new))
            contracts = {e["recurring_id"]: _regular(self.facts, e) for e in old + new}
            how, since = self._how(old, new, before, now, [c for c in contracts.values() if c])
            result.append({"name": names.get(value, "Ohne Kategorie"), "before_cents": per_month(before, self.months),
                           "now_cents": per_month(now, self.months), "how": how, "since": since,
                           "recurring_id": value if column == "recurring_id" else None})
        return sorted(result, key=lambda p: -abs(p["now_cents"] - p["before_cents"]))

    def _how(self, old: list, new: list, before: int, now: int, contracts: list[dict]) -> tuple[str, str | None]:
        # Was seltener kommt als der verglichene Zeitraum lang ist, fehlt auf einer Seite, ohne dass sich etwas geändert hätte.
        if any(PER_MONTH[c["interval"]] * self.months < 1 for c in contracts):
            return "timing", None
        if not old or not new:
            return ("new", new[0]["booking_date"]) if new else ("ended", old[-1]["booking_date"])
        average = [before / len(old), now / len(new)]
        if abs(average[1] - average[0]) * 100 < average[0] or (average[1] > average[0]) != (now > before):
            return "timing", None
        up = now > before
        dates = [c["price_change"]["date"] for c in contracts if c["price_change"]
                 and (abs(c["price_change"]["to_cents"]) > abs(c["price_change"]["from_cents"])) is up]
        return "up" if up else "down", max(dates, default=None)


def _regular(facts: Facts, entry: sqlite3.Row) -> dict | None:
    contract = facts.contract(entry["recurring_id"])
    return contract if contract and contract["interval"] != "once" else None


def _largest(purchases: list[dict]) -> dict | None:
    return max(purchases, key=lambda p: p["cents"], default=None)


def _why(facts: Facts, category_id: int | None, extra: int, months: int, sides: tuple[list[dict], list[dict]]) -> dict | None:
    """Belegter Trend, sonst ein einzelner großer Kauf, sonst nichts."""
    group = [p for p in facts.spending if p["category_id"] == category_id]
    if facts.trends[category_id]:
        change = facts.trends[category_id][0]
        return {"type": "trend"} | _described(facts, group, change) | {"against": (change.cents > 0) != (extra > 0)}
    single = _largest(sides[extra > 0])
    if single and abs(extra) >= MIN_SINGLE_CENTS and single["cents"] * 100 >= abs(extra) * months * 60:
        return {"type": "single", "payee": single["counterparty"], "cents": single["cents"], "date": single["booking_date"]}
    return None


def _described(facts: Facts, group: list[dict], change: trends.Change) -> dict:
    months, known = facts.history(group)
    payee = next((p["counterparty"] for p in reversed(known) if p["counterparty_key"] == change.payee), None) if change.payee else None
    return {"kind": change.kind, "since": months[change.start].isoformat(), "up": change.cents > 0, "payee": payee}


def balance(facts: Facts) -> dict | None:
    """Was vor einem Jahr im Monat übrig blieb, was jetzt übrig bleibt und was dazwischen liegt."""
    compared = _Comparison(facts)
    if not compared.months:
        return None
    totals = [0, 0]
    income, contracts = [], []
    for entry in compared.entries:
        totals[compared.side(entry)] += entry["amount_cents"]
        if entry["kind"] == "income":
            income.append(entry)
        elif _regular(facts, entry):
            contracts.append(entry)
    names = {c: r["name"] for c, r in facts.categories.items()}
    rows = []
    for kind, entries, column, own_names, sign in (
            ("income", income, "category_id", names, 1),
            ("contracts", contracts, "recurring_id", {c["id"]: c["name"] for c in facts.contracts}, -1)):
        parts = compared.parts(entries, column, own_names, sign)
        if parts:
            cents = compared.monthly(*(sum(e["amount_cents"] for e in entries if compared.side(e) == side) for side in (0, 1)))
            shown = [p for p in parts if p["how"] != "timing" and (p["now_cents"] > p["before_cents"]) is (cents * sign > 0)
                     and abs(p["now_cents"] - p["before_cents"]) * 5 >= abs(cents)]
            rows.append({"kind": kind, "cents": cents, "parts": parts, "reason": {"type": "parts", "items": shown[:3]}})
    lines, others = [], []
    for category_id, group in by(compared.purchases(), "category_id").items():
        sides = tuple([p for p in group if compared.side(p) == side] for side in (0, 1))
        extra = compared.monthly(spent(sides[0]), spent(sides[1]))
        why = _why(facts, category_id, extra, compared.months, sides)
        line = {"category_id": category_id, "name": names.get(category_id, "Ohne Kategorie")}
        if why and abs(extra) >= MIN_ROW_CENTS:
            lines.append(line | {"kind": "category", "cents": -extra, "reason": why})
        else:
            before, now = (per_month(spent(side), compared.months) for side in sides)
            others.append(line | {"before_cents": before, "now_cents": now, "how": "timing", "since": None, "recurring_id": None})
    lines.sort(key=lambda r: -abs(r["cents"]))
    others.sort(key=lambda p: -abs(p["now_cents"] - p["before_cents"]))
    rows[1:1] = sorted(lines[:MAX_ROWS], key=lambda r: r["cents"])
    rest = compared.monthly(*totals) - sum(r["cents"] for r in rows)
    rows.append({"kind": "rest", "cents": rest, "parts": others, "reason": {"type": "steady", "more": len(lines) > MAX_ROWS}})
    recent = {p["account_id"] for p in facts.recent(facts.spending)}
    return {"months": compared.months, "from": compared.middle, "before_cents": per_month(totals[0], compared.months),
            "now_cents": per_month(totals[0], compared.months) + compared.monthly(*totals), "rows": rows,
            "left_out": sorted(r["name"] for r in facts.conn.execute("SELECT id, name FROM accounts") if r["id"] in recent - set(compared.accounts))}


def detail(facts: Facts, purchases: list[dict], change: trends.Change | None) -> dict:
    """Eine Kategorie Monat für Monat, mit dem üblichen Bereich und den Empfängern, an denen der Unterschied liegt."""
    months, known = facts.history(purchases)
    compared = min(12, len(months) // 2) if len(months) >= MIN_MONTHS else 0
    start = change.start if change else len(months) - compared
    old = trends.before(start) if change else range(start - compared, start)
    items, per = trends.indexed(known, months), [0] * len(months)
    groups: dict[str, list[list[dict]]] = defaultdict(lambda: [[], []])
    for i, p in items:
        per[i] += p["cents"]
        if i in old or i >= start:
            groups[p["counterparty_key"]][i >= start].append(p)
    lengths = len(old), len(months) - start
    payees = []
    if compared:
        for sides in groups.values():
            costs = [per_month(spent(side), n) for side, n in zip(sides, lengths, strict=True)]
            payees.append({"name": (sides[1] or sides[0])[-1]["counterparty"] or "Ohne Empfänger", "before_cents": costs[0], "now_cents": costs[1],
                           "before_count": len(sides[0]), "now_count": len(sides[1]), "before_spent_cents": spent(sides[0]), "now_spent_cents": spent(sides[1])})
        payees.sort(key=lambda p: -abs(p["now_cents"] - p["before_cents"]))
    rest = payees[SHOWN_PAYEES:]
    if len(rest) > 1:
        columns = ("before_cents", "now_cents", "before_count", "now_count", "before_spent_cents", "now_spent_cents")
        payees[SHOWN_PAYEES:] = [{"name": f"{len(rest)} weitere", **{c: sum(p[c] for p in rest) for c in columns}}]
    usual = [per[i] for i in old]
    band = [max(0, round(q)) for q in (quantiles(usual, n=10)[i] for i in (0, 8))] if len(usual) >= MIN_MONTHS else None
    return {"months": [m.isoformat()[:7] for m in months], "values": per, "start": start if compared else None, "band": band,
            "trend": _described(facts, purchases, change) if change else None,
            "before_months": lengths[0], "now_months": lengths[1],
            "before_cents": per_month(sum(usual), len(usual)) if usual else 0,
            "now_cents": per_month(sum(per[start:]), lengths[1]) if lengths[1] else 0, "payees": payees}


def quarters(facts: Facts) -> dict | None:
    """Je drei Monate gegen dieselben drei Monate im Vorjahr, damit Urlaub und Weihnachten den Vergleich nicht stören."""
    months, _ = facts.history(facts.spending)
    count = min(4, (len(months) - 12) // 3)
    if count < 1:
        return None
    needed = 12 + 3 * count
    accounts = {a for a, covered in facts.covered.items() if covered >= needed}
    position = {facts.ago(n).isoformat()[:7]: needed - n for n in range(needed, 0, -1)}

    def line(items: list[tuple[str, int]]) -> list[int]:
        per = [0] * needed
        for day, cents in items:
            if day[:7] in position:
                per[position[day[:7]]] += cents
        return [per_month(sum(per[i:i + 3]) - sum(per[i - 12:i - 9]), 3) for i in range(12, needed, 3)]

    rows = []
    for category_id, group in by([p for p in facts.spending if p["account_id"] in accounts], "category_id").items():
        found = facts.trends[category_id]
        rows.append({"kind": "category", "category_id": category_id,
                     "name": facts.categories[category_id]["name"] if category_id else "Ohne Kategorie",
                     "values": line([(p["booking_date"], p["cents"]) for p in group]),
                     "trend": _described(facts, [p for p in facts.spending if p["category_id"] == category_id], found[0]) if found else None})
    paid = [e for e in reports.booked(facts.conn, facts.ago(needed), facts.this_month - timedelta(days=1), sorted(accounts))
            if e["kind"] == "expense" and _regular(facts, e)]
    if paid:
        rows.append({"kind": "contracts", "name": "Verträge", "trend": None,
                     "values": line([(e["booking_date"], -e["amount_cents"]) for e in paid])})
    rows.sort(key=lambda r: (r["trend"] is None, -sum(abs(v) for v in r["values"])))
    return {"periods": [[facts.ago(needed - i).isoformat()[:7], facts.ago(needed - i - 2).isoformat()[:7]] for i in range(12, needed, 3)],
            "rows": rows}
