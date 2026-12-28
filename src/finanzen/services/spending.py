"""Was über die eigenen Ausgaben bekannt ist. Darauf bauen „Sparpotenzial“ und „Mein Plan“ auf."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from functools import cached_property

from sqlcipher3 import dbapi2 as sqlite3

from ..seed import NEEDS
from . import recurring, trends, variable
from .schedule import PER_MONTH, add_months, month_start

MIN_MONTHS = 6


class Facts:
    """Ausgaben, Verträge und wie weit sie zurückreichen."""

    def __init__(self, conn: sqlite3.Connection, today: date) -> None:
        self.conn, self.today, self.this_month = conn, today, month_start(today)
        self.categories = {r["id"]: r for r in conn.execute("SELECT id, slug, name, parent_id, need FROM categories")}
        self.contracts = recurring.list_contracts(conn, today)
        self._by_id = {c["id"]: c for c in self.contracts}
        costly = [c for c in self.contracts if c["interval"] != "once" and c["amount_cents"] < 0
                  and c["category_kind"] != "transfer" and c["counter_account_id"] is None]
        self.running = [c for c in costly if c["status"] in ("active", "suggested")]
        planned = {r[0] for r in conn.execute("SELECT recurring_id FROM savings_plans")}
        # Was ohnehin ausläuft oder schon vorgemerkt ist, braucht keinen Hinweis mehr.
        self.lasting = [c for c in self.running if not c["end_date"] and c["id"] not in planned]

        self.covered = covered_months(conn, today)
        accounts = list(self.covered)
        # Zahlungen beendeter Verträge sind keine Gewohnheit und fallen von allein weg.
        entries = [e for e in variable.entries(conn, accounts, self.ago(24), today + timedelta(days=1))
                   if e["kind"] == "expense" and e["recurring_id"] is None] if accounts else []
        self.spending = purchases_of(entries)
        # Ein Tagesgeldkonto ohne Ausgaben sagt nichts darüber, wie weit die Ausgaben zurückreichen.
        self.accounts = {e["account_id"] for e in self.spending} | {c["account_id"] for c in self.running if c["account_id"]}
        months = max((self.covered.get(a, 0) for a in self.accounts), default=0)
        self.months = [self.ago(n) for n in range(months, 0, -1)]
        self.window = min(12, months)  # Monate, aus denen Jahreswerte entstehen

    def ago(self, months: int) -> date:
        return add_months(self.this_month, -months)

    def contract(self, recurring_id: int | None) -> dict | None:
        return self._by_id.get(recurring_id)

    def slugs(self, category_id: int | None) -> set[str]:
        """Kennung der Kategorie und ihrer Hauptkategorie."""
        category = self.categories.get(category_id)
        parent = self.categories.get(category["parent_id"]) if category else None
        return {c["slug"] for c in (category, parent) if c and c["slug"]}

    def recent(self, purchases: list[dict], months: int = 12) -> list[dict]:
        """Käufe der letzten vollen Monate, je Konto nur aus Monaten, die seine Umsätze ganz abdecken."""
        start = {a: self.ago(min(months, covered)).isoformat() for a, covered in self.covered.items()}
        return [p for p in purchases if start[p["account_id"]] <= p["booking_date"] < self.this_month.isoformat()]

    def yearly(self, purchases: list[dict], months: int = 12) -> int:
        """Kosten im Jahr aus den letzten vollen Monaten.

        Hochgerechnet wird je Konto. Ein erst kürzlich verbundenes zählte sonst viel zu wenig.
        """
        return sum(per_year(spent(group), min(months, self.covered[account]))
                   for account, group in by(self.recent(purchases, months), "account_id").items())

    def compared(self, account_id: int) -> int:
        """So viele Monate werden bei einem Konto mit ebenso vielen davor verglichen. 0: Dafür ist es zu neu."""
        covered = self.covered[account_id]
        return min(12, covered // 2) if covered >= MIN_MONTHS else 0

    def history(self, purchases: list[dict]) -> tuple[list[date], list[dict]]:
        """Volle Monate und die Käufe darin, so weit das Konto mit den meisten dieser Ausgaben zurückreicht.

        Konten mit kürzerer Vorgeschichte bleiben außen vor, sonst sähe ihr Beginn wie eine Veränderung aus.
        """
        covered = self.covered.get(main_value(purchases, "account_id"), 0)
        start, end = self.ago(covered).isoformat(), self.this_month.isoformat()
        return ([self.ago(n) for n in range(covered, 0, -1)],
                [p for p in purchases if self.covered[p["account_id"]] >= covered and start <= p["booking_date"] < end])

    @cached_property
    def trends(self) -> dict[int | None, list[trends.Change]]:
        """Belegbare Veränderungen je Kategorie, die größte zuerst."""
        return {category_id: self._changes(purchases) for category_id, purchases in by(self.spending, "category_id").items()}

    def _changes(self, purchases: list[dict]) -> list[trends.Change]:
        months, known = self.history(purchases)
        return trends.changes(known, months)

    def level(self, purchases: list[dict]) -> int:
        """Kosten im Jahr, so wie es zurzeit läuft: seit der letzten belegbaren Veränderung, sonst im Schnitt des letzten Jahres."""
        found = self._changes(purchases)
        return self.yearly(purchases, min(12, len(self.history(purchases)[0]) - found[0].start) if found else 12)


def covered_months(conn: sqlite3.Connection, today: date) -> dict[int, int]:
    """Volle Monate je Konto, für die es Umsätze gibt, höchstens 24.

    Löst ein Konto ein stillgelegtes derselben Art ab, etwa bei einer neuen Karte, übernimmt es dessen Vorgeschichte.
    Sonst zählten die Ausgaben aus der Zeit vor dem Wechsel doppelt.
    """
    spans = conn.execute("""SELECT t.account_id AS id, a.type, MIN(t.booking_date) AS first, MAX(t.booking_date) AS last
                              FROM transactions t JOIN accounts a ON a.id = t.account_id GROUP BY t.account_id""").fetchall()
    unused_since = add_months(month_start(today), -1).isoformat()
    covered = {}
    for span in spans:
        switched = min(unused_since, (date.fromisoformat(span["first"]) + timedelta(days=31)).isoformat())
        replaced = [s["id"] for s in spans if s["id"] != span["id"] and s["type"] == span["type"]
                    and s["first"] < span["first"] and s["last"] < switched]
        covered[span["id"]] = len(variable.full_months(conn, [span["id"], *replaced], today, 24))
    return covered


def purchases_of(entries: list[sqlite3.Row]) -> list[dict]:
    """Käufe mit ihren Kosten in `cents`, älteste zuerst. Erstattungen mindern den Kauf, zu dem sie gehören.

    Als eigene Bewegung würden sie das Bild verzerren: Kauf und Rückgabe können in verschiedene Zeiträume fallen, und ein
    zurückgegebener Kauf ist keine Ausgabe. Findet sich kein Kauf mehr, liegt er zu weit zurück und die Erstattung zählt nicht.
    """
    by_category: dict[int | None, list[dict]] = defaultdict(list)
    for entry in sorted(entries, key=lambda e: (e["booking_date"], e["amount_cents"] > 0, e["tx_id"])):
        earlier, left = by_category[entry["category_id"]], entry["amount_cents"]
        if left < 0:
            earlier.append(dict(entry) | {"cents": -left})
            continue
        # Am ehesten gehört sie zum jüngsten Kauf beim selben Empfänger, sonst zu einem über denselben Betrag.
        for purchase in sorted(reversed(earlier), reverse=True, key=lambda p, e=entry: (
                p["counterparty_key"] == e["counterparty_key"], p["cents"] == e["amount_cents"], p["cents"] > e["amount_cents"])):
            part = min(left, purchase["cents"])
            purchase["cents"] -= part
            left -= part
            if not left:
                break
    return sorted((p for group in by_category.values() for p in group if p["cents"] > 0), key=lambda p: (p["booking_date"], p["tx_id"]))


def by(purchases: list[dict], column: str) -> dict:
    groups = defaultdict(list)
    for purchase in purchases:
        groups[purchase[column]].append(purchase)
    return groups


def spent(purchases: list[dict]) -> int:
    return sum(p["cents"] for p in purchases)


def main_value(purchases: list[dict], column: str):
    """Wohin das meiste Geld ging, etwa die Kategorie mit den höchsten Ausgaben."""
    groups = by(purchases, column)
    return max(groups, key=lambda value: spent(groups[value]), default=None)


def per_year(cents: int, months: int) -> int:
    return (cents * 12 + months // 2) // months


def yearly_cost(contract: dict) -> int:
    return round(abs(contract["amount_cents"]) * PER_MONTH[contract["interval"]] * 12)


def need_of(facts: Facts, category_id: int | None) -> str:
    """Festlegung des Benutzers, sonst die der Hauptkategorie, sonst die Vorauswahl."""
    category = facts.categories.get(category_id)
    if category is None:
        return "open"
    line = [category, *([facts.categories[category["parent_id"]]] if category["parent_id"] else [])]
    chosen = next((c["need"] for c in line if c["need"]), None)
    preset = next((NEEDS[c["slug"]] for c in line if c["slug"] in NEEDS), None)
    return chosen or preset or ("needed" if any(c["slug"] for c in line) else "open")
