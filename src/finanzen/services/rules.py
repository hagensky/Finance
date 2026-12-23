"""Eigene Regeln: Bedingung auf einen Umsatz, dazu Kategorie, Schlagwort und Steuerart, jeweils wahlweise."""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlcipher3 import dbapi2 as sqlite3

from ..textnorm import normalize, normalize_iban


@dataclass
class Rule:
    id: int
    field: str
    match_type: str
    pattern: str
    amount_min: int | None
    amount_max: int | None
    account_id: int | None
    category_id: int | None = None
    tag_id: int | None = None
    tax_type: str | None = None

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
        return any(self._matches_text(text) for text in self._texts(tx))

    def _texts(self, tx: dict) -> list[str]:
        """Angaben der Bank, dazu Händler und Artikel aus PayPal- und Amazon-Dateien."""
        merchant, items = tx.get("merchant") or "", tx.get("merchant_items") or ""
        if self.field == "any":
            texts = [f"{tx['counterparty']} {tx['purpose']} {tx['booking_type']}", f"{merchant} {items}".strip()]
        elif self.field == "counterparty":
            texts = [tx["counterparty"], merchant]
        else:
            texts = [tx["purpose"], items]
        return texts if texts[1] else texts[:1]

    def _matches_text(self, text: str) -> bool:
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


def load(conn: sqlite3.Connection) -> list[Rule]:
    """Eingeschaltete Regeln, die wichtigste zuerst."""
    return [
        Rule(**dict(r))
        for r in conn.execute(
            "SELECT id, field, match_type, pattern, amount_min, amount_max, account_id, category_id, tag_id, tax_type "
            "FROM rules WHERE active = 1 ORDER BY priority, id"
        )
    ]


def remove_empty(conn: sqlite3.Connection) -> None:
    """Regeln löschen, die nach dem Löschen einer Kategorie oder eines Schlagworts nichts mehr bewirken."""
    conn.execute("DELETE FROM rules WHERE category_id IS NULL AND tag_id IS NULL AND tax_type IS NULL")
