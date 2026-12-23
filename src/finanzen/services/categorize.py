"""Automatische Kategorisierung: eigene Regeln → Gelerntes → eingebaute Schlagworte.

Von Hand gesetzte Kategorien werden nie überschrieben.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlcipher3 import dbapi2 as sqlite3

from ..seed import INCOME_ONLY, KEYWORDS, PURPOSE_FIRST
from ..textnorm import normalize, normalize_iban


def _keyword_pattern(words: tuple[str, ...]) -> re.Pattern:
    # Kurze Schlagworte nur als ganzes Wort ("norma" ≠ "normal"), längere als Wortanfang.
    parts = [re.escape(w) + (r"\b" if len(w) <= 5 else "") for w in words]
    return re.compile(r"\b(?:" + "|".join(parts) + ")")


_COMPILED = [(slug, _keyword_pattern(words)) for slug, words in KEYWORDS]


def match_keywords(counterparty: str, details: str, amount_cents: int) -> str | None:
    """Slug der passenden Standardkategorie oder None. Der Empfänger zählt mehr als der Verwendungszweck."""
    name, details = normalize(counterparty), normalize(details)
    if amount_cents > 0:
        for slug, pattern in _COMPILED:
            if slug in INCOME_ONLY and (pattern.search(name) or pattern.search(details)):
                return slug
    for slug, pattern in _COMPILED:
        if slug in PURPOSE_FIRST and pattern.search(details):
            return slug
    for text in (name, details):
        for slug, pattern in _COMPILED:
            if slug not in INCOME_ONLY and pattern.search(text):
                return slug
    return None


@dataclass
class Rule:
    id: int
    field: str
    match_type: str
    pattern: str
    amount_min: int | None
    amount_max: int | None
    account_id: int | None
    category_id: int

    def matches(self, tx: dict) -> bool:
        if self.account_id and tx["account_id"] != self.account_id:
            return False
        if self.amount_min is not None and tx["amount_cents"] < self.amount_min:
            return False
        if self.amount_max is not None and tx["amount_cents"] > self.amount_max:
            return False
        if self.field == "iban":
            return normalize_iban(tx["counterparty_iban"]) == normalize_iban(self.pattern)
        if self.field == "creditor_id":
            return tx["creditor_id"].strip().upper() == self.pattern.strip().upper()
        if self.field == "any":
            text = f"{tx['counterparty']} {tx['purpose']} {tx['booking_type']}"
        else:
            text = tx[self.field]
        if self.match_type == "regex":
            try:
                return re.search(self.pattern, text, re.IGNORECASE) is not None
            except re.error:
                return False
        needle = normalize(self.pattern)
        if not needle:
            return False
        haystack = normalize(text)
        return haystack == needle if self.match_type == "equals" else needle in haystack


class Categorizer:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.rules = [
            Rule(**dict(r))
            for r in conn.execute(
                "SELECT id, field, match_type, pattern, amount_min, amount_max, account_id, category_id "
                "FROM rules WHERE active = 1 ORDER BY priority, id"
            )
        ]
        self.by_slug = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories WHERE slug IS NOT NULL")}
        votes: dict[tuple[str, bool], Counter] = defaultdict(Counter)
        for r in conn.execute(
            "SELECT counterparty_key, amount_cents > 0 AS incoming, category_id, COUNT(*) AS n FROM transactions "
            "WHERE category_source = 'manual' AND category_id IS NOT NULL AND counterparty_key <> '' "
            "GROUP BY 1, 2, 3"
        ):
            votes[(r["counterparty_key"], bool(r["incoming"]))][r["category_id"]] += r["n"]
        self.learned = {key: counter.most_common(1)[0][0] for key, counter in votes.items()}

    def by_rule(self, tx: dict) -> int | None:
        return next((rule.category_id for rule in self.rules if rule.matches(tx)), None)

    def categorize(self, tx: dict) -> tuple[int | None, str | None]:
        """(category_id, Herkunft) für einen Umsatz, sonst (None, None)."""
        category_id = self.by_rule(tx)
        if category_id is not None:
            return category_id, "rule"
        learned = self.learned.get((tx["counterparty_key"], tx["amount_cents"] > 0))
        if learned:
            return learned, "learned"
        slug = match_keywords(tx["counterparty"], f"{tx['booking_type']} {tx['purpose']}", tx["amount_cents"])
        if slug and slug in self.by_slug:
            return self.by_slug[slug], "keyword"
        return None, None


def recategorize(conn: sqlite3.Connection, tx_ids: list[int] | None = None) -> int:
    """Kategorien neu bestimmen (alle nicht von Hand gesetzten). Liefert die Zahl der Änderungen.

    Bei Umbuchungen gehen nur eigene Regeln vor, alles andere wäre ein Rückschritt.
    """
    categorizer = Categorizer(conn)
    changed = 0
    wanted = set(tx_ids) if tx_ids is not None else None
    for row in conn.execute(
        """SELECT t.*, (SELECT s.id FROM categories s WHERE s.slug = CASE WHEN 'credit_card' IN (a.type, pa.type)
                                                                       THEN 'card_settlement' ELSE 'transfer' END) AS transfer_id
             FROM transactions t JOIN accounts a ON a.id = t.account_id
             LEFT JOIN transactions p ON p.id = t.transfer_peer_id LEFT JOIN accounts pa ON pa.id = p.account_id
            WHERE COALESCE(t.category_source, '') <> 'manual'"""
    ).fetchall():
        if wanted is not None and row["id"] not in wanted:
            continue
        if row["category_source"] == "transfer" or row["transfer_peer_id"]:
            category_id, source = categorizer.by_rule(dict(row)), "rule"
            if category_id is None:
                if row["category_source"] == "transfer":
                    continue
                category_id, source = row["transfer_id"], "transfer"  # Die Regel dafür gibt es nicht mehr.
        else:
            category_id, source = categorizer.categorize(dict(row))
        if category_id != row["category_id"] or source != row["category_source"]:
            conn.execute(
                "UPDATE transactions SET category_id = ?, category_source = ? WHERE id = ?",
                (category_id, source, row["id"]),
            )
            changed += category_id != row["category_id"]
    return changed
