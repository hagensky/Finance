"""Automatische Kategorisierung: eigene Regeln → Festlegungen je Empfänger → Gelerntes → mitgelieferte Stichwörter.

Reicht die Sicherheit nicht, bekommt ein neuer Umsatz den besten Vorschlag nur vorläufig und die Markierung „zu prüfen“
(`review = 1`). Von Hand gesetzte Kategorien werden nie überschrieben.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property

from sqlcipher3 import dbapi2 as sqlite3

from ..seed import EXPENSE, INCOME, INCOME_ONLY, KEYWORDS, PURPOSE_FIRST, PURPOSE_RELIABLE, TRANSFER
from ..textnorm import normalize
from ..usual import USUAL, keyword_pattern, own_match
from . import rules
from .learning import SURE, USABLE, Hint, Memory, Payee, payee_of

# Woran derselbe Händler wiedererkannt wird: aus der PayPal-Datei, sonst aus den Angaben der Bank.
KEY = "CASE WHEN merchant_key <> '' THEN merchant_key ELSE counterparty_key END"
# Alles, was eine automatische Zuordnung festhält. Wer die Kategorie anders setzt, räumt es mit auf.
CLEARED = "review = 0, category_reason = '', auto_signal = NULL, auto_category_id = NULL"

_Patterns = list[tuple[str, re.Pattern]]
_COMPILED: _Patterns = [(slug, keyword_pattern(words)) for slug, words in KEYWORDS]
_GROUP = {slug: main for main, _, children in INCOME + EXPENSE + TRANSFER for slug in (main, *(c[0] for c in children))}
_GROUP |= {entry.slug: entry.parent for entry in USUAL}


@dataclass
class _Keyword:
    slug: str
    word: str
    reliable: bool


def _keywords(counterparty: str, purpose: str, booking_type: str, amount_cents: int, patterns: _Patterns = _COMPILED) -> list[_Keyword]:
    """Passende mitgelieferte Stichwörter, das maßgebliche zuerst. Der Empfänger zählt mehr als der Verwendungszweck."""
    name, details = normalize(counterparty), normalize(f"{booking_type} {purpose}")

    def first(text: str, slugs=None) -> tuple[str, str] | None:
        for slug, pattern in patterns:
            if (slug in slugs if slugs else slug not in INCOME_ONLY) and (hit := pattern.search(text)):
                return slug, hit[0]
        return None

    if amount_cents > 0 and (hit := first(name, INCOME_ONLY) or first(details, INCOME_ONLY)):
        return [_Keyword(*hit, True)]
    by_name, special = _in_name(name, patterns), first(details, PURPOSE_FIRST)
    if special and by_name and _GROUP[special[0]] == _GROUP[by_name[0].slug]:
        # Der Zweck sagt es nur genauer: "Muster Versicherung" mit "Kfz-Versicherung".
        return [_Keyword(*special, True)]
    found = by_name
    by_details = special or first(details)
    if by_details and by_details[0] not in [k.slug for k in found]:
        found.append(_Keyword(*by_details, by_details[0] in PURPOSE_RELIABLE))
    return found


def _in_name(name: str, patterns: _Patterns) -> list[_Keyword]:
    """Stichwörter im Namen. Deuten zwei auf ganz Verschiedenes ("Kino Lichtblick"), ist keines davon verlässlich."""
    hits = [(slug, m) for slug, pattern in patterns if slug not in INCOME_ONLY and (m := pattern.search(name))]
    # "uber eats" sagt mehr als "uber".
    hits = [(slug, m) for slug, m in hits if not any(
        o.start() <= m.start() and m.end() <= o.end() and len(o[0]) > len(m[0]) for _, o in hits)]
    clear = len({_GROUP[slug] for slug, _ in hits}) == 1
    if not clear:
        hits.sort(key=lambda h: h[1].start())
    return [_Keyword(slug, m[0], clear) for slug, m in (hits[:1] if clear else hits)]


def match_keywords(counterparty: str, details: str, amount_cents: int) -> str | None:
    """Slug der passenden Standardkategorie oder None."""
    found = _keywords(counterparty, details, "", amount_cents)
    return found[0].slug if found else None


@dataclass
class Decision:
    category_id: int | None
    source: str | None
    reason: str = ""
    signal: str | None = None  # wonach ohne Rückfrage entschieden wurde

    @property
    def sure(self) -> bool:
        return self.source == "rule" or self.signal is not None

    def columns(self) -> dict:
        """Werte für die Spalten eines Umsatzes."""
        return {"category_id": self.category_id, "category_source": self.source, "category_reason": self.reason,
                "review": int(not self.sure), "auto_signal": self.signal,
                "auto_category_id": self.category_id if self.signal else None}


class Categorizer:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self.rules = [r for r in rules.load(conn) if r.category_id]
        self.by_slug = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories WHERE slug IS NOT NULL")}
        # Stichwörter der gebräuchlichen Kategorien gelten, sobald es die Kategorie gibt, auch unter einem eigenen Namen.
        present = conn.execute("SELECT id, slug, name, kind FROM categories").fetchall()
        for entry in USUAL:
            if entry.slug not in self.by_slug and (own := own_match(entry, present)):
                self.by_slug[entry.slug] = own
        self._patterns = _COMPILED + [(entry.slug, entry.pattern) for entry in USUAL if entry.slug in self.by_slug]

    @cached_property
    def memory(self) -> Memory:
        known = {word for _, words in KEYWORDS for word in words if " " not in word}
        return Memory(self._conn, known, self._keyword_hints)

    def _keyword_hints(self, tx: dict, payee: Payee) -> Iterator[tuple[str, int, str]]:
        for keyword in _keywords(payee.name, tx["purpose"], tx["booking_type"], tx["amount_cents"], self._patterns):
            if category_id := self.by_slug.get(keyword.slug):
                signal = "keyword" if keyword.reliable and not payee.vague else "keyword_purpose"
                yield signal, category_id, f"Bekanntes Stichwort „{keyword.word}“"

    def by_rule(self, tx: dict) -> int | None:
        return next((rule.category_id for rule in self.rules if rule.matches(tx)), None)

    def categorize(self, tx: dict) -> Decision:
        category_id = self.by_rule(tx)
        if category_id is not None:
            return Decision(category_id, "rule", "Deine Regel")
        return self.by_experience(tx)

    def by_experience(self, tx: dict) -> Decision:
        """Entscheidung ohne eigene Regeln."""
        payee = payee_of(tx)
        choice = self.memory.choices.get((payee.key, tx["amount_cents"] > 0)) if payee.key else None
        if choice and choice["mode"] == "always":
            return Decision(choice["category_id"], "learned", f"Von dir festgelegt: bei „{choice['name']}“ immer so", "choice")
        hints = self.memory.hints(tx)
        if not hints or hints[0].confidence < USABLE:
            return Decision(None, None)
        best = hints[0]
        source = "keyword" if best.signal.startswith("keyword") else "learned"
        sure = best.confidence >= SURE and choice is None  # „jedes Mal fragen“ hebt jede Sicherheit auf
        return Decision(best.category_id, source, best.reason, best.signal if sure else None)

    def suggestions(self, tx: dict, limit: int = 3) -> list[Hint]:
        """Die besten verschiedenen Kategorien für eine Rückfrage."""
        best: dict[int, Hint] = {}
        for hint in self.memory.hints(tx):
            best.setdefault(hint.category_id, hint)
        return list(best.values())[:limit]


_ROWS = """SELECT t.*, (SELECT s.id FROM categories s WHERE s.slug = CASE WHEN 'credit_card' IN (a.type, pa.type)
                                                                       THEN 'card_settlement' ELSE 'transfer' END) AS transfer_id
             FROM transactions t JOIN accounts a ON a.id = t.account_id
             LEFT JOIN transactions p ON p.id = t.transfer_peer_id LEFT JOIN accounts pa ON pa.id = p.account_id
            WHERE COALESCE(t.category_source, '') <> 'manual'"""


def save(conn: sqlite3.Connection, tx_id: int, decision: Decision) -> None:
    values = decision.columns()
    conn.execute(f"UPDATE transactions SET {', '.join(f'{c} = :{c}' for c in values)} WHERE id = :id", {**values, "id": tx_id})


def recategorize(conn: sqlite3.Connection, tx_ids: list[int] | None = None) -> int:
    """Kategorien neu bestimmen (alle nicht von Hand gesetzten). Liefert die Zahl der Änderungen.

    Eine vorhandene Zuordnung weicht nur einer sicheren. Bei Umbuchungen gehen nur eigene Regeln vor.
    """
    return _update(conn, conn.execute(_ROWS).fetchall(), None if tx_ids is None else set(tx_ids))


def after_rule_change(conn: sqlite3.Connection) -> int:
    """Nur das neu bestimmen, was an Regeln hängt. Alles Übrige, auch in früheren Monaten, bleibt, wie es ist."""
    categorizer = Categorizer(conn)
    rows = [row for row in conn.execute(_ROWS).fetchall()
            if row["category_source"] == "rule" or categorizer.by_rule(dict(row)) is not None]
    return _update(conn, rows, None, categorizer)


def reconsider(conn: sqlite3.Connection) -> list[int]:
    """Offene Rückfragen nach einer neuen Entscheidung des Benutzers noch einmal prüfen. Liefert die jetzt geklärten Umsätze."""
    open_ones = {r[0]: r[1] for r in conn.execute("SELECT id, review FROM transactions WHERE review <> 0")}
    if open_ones:
        _update(conn, conn.execute(_ROWS + " AND t.review <> 0").fetchall(), None)
    still_open = {r[0] for r in conn.execute("SELECT id FROM transactions WHERE review <> 0")}
    return [i for i in open_ones if i not in still_open]


def _update(conn: sqlite3.Connection, rows: list[sqlite3.Row], wanted: set[int] | None, categorizer: Categorizer | None = None) -> int:
    categorizer = categorizer or Categorizer(conn)
    changed = 0
    for row in rows:
        if wanted is not None and row["id"] not in wanted:
            continue
        tx = dict(row)
        if row["category_source"] == "transfer" or row["transfer_peer_id"]:
            category_id = categorizer.by_rule(tx)
            if category_id is not None:
                decision = Decision(category_id, "rule", "Deine Regel")
            elif row["category_source"] == "transfer":
                continue
            else:  # Die Regel dafür gibt es nicht mehr.
                conn.execute(f"UPDATE transactions SET category_id = ?, category_source = 'transfer', {CLEARED} WHERE id = ?",
                             (row["transfer_id"], row["id"]))
                changed += row["transfer_id"] != row["category_id"]
                continue
        else:
            decision = categorizer.categorize(tx)
        settled = row["category_id"] is not None and row["category_source"] != "rule" and row["review"] != 1
        if not decision.sure and (settled or row["review"] == 2):
            continue
        values = decision.columns()
        if any(values[c] != row[c] for c in values):
            save(conn, row["id"], decision)
            changed += decision.category_id != row["category_id"]
    return changed
