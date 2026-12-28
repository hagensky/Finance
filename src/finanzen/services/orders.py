"""Zahlungen aus PayPal- und Amazon-Dateien den Bankumsätzen zuordnen.

Es entstehen nie neue Umsätze. Ein Bankumsatz bekommt nur den eigentlichen Händler oder die Artikel dazu.
Automatisch zugeordnet wird nur, was in beide Richtungen eindeutig ist, alles andere entscheidet der Benutzer.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import groupby

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso, rows
from ..importers.orders import OrderFile
from ..textnorm import counterparty_key, normalize
from . import marks
from .categorize import Categorizer, recategorize

# Bis zur Abbuchung vergehen ein paar Tage; die Datei nennt den Tag der Zahlung oder des Versands.
DAYS_BEFORE, DAYS_AFTER = 2, 10
SEARCH_DAYS = 45  # so weit reicht die Auswahl von Hand
_HINTS = {"paypal": ("paypal",), "amazon": ("amazon", "amzn")}
_TEXT = "fold(t.counterparty || ' ' || t.purpose)"


@dataclass
class ImportResult:
    import_id: int | None
    new_count: int
    known_count: int
    linked_count: int


@dataclass
class _Bundle:
    """Zahlungen, die zusammen einen Bankumsatz ergeben können: eine Lieferung oder die ganze Bestellung."""

    orders: list[dict]
    candidates: list[dict] = field(default_factory=list)

    @property
    def ids(self) -> frozenset[int]:
        return frozenset(o["id"] for o in self.orders)

    @property
    def amount_cents(self) -> int:
        return sum(o["amount_cents"] for o in self.orders)

    def accepts(self, day: str) -> bool:
        first, last = self.orders[0]["date"], self.orders[-1]["date"]
        return _shift(first, -DAYS_BEFORE) <= day <= _shift(last, DAYS_AFTER)


def _shift(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def provider_of(tx: dict | sqlite3.Row) -> str | None:
    text = f"{tx['counterparty']} {tx['purpose']}".casefold()
    return next((p for p, hints in _HINTS.items() if any(h in text for h in hints)), None)


# --- Einlesen ---------------------------------------------------------------------------------------


def store(conn: sqlite3.Connection, file: OrderFile, label: str) -> ImportResult:
    """Zahlungen übernehmen und zuordnen. Schon bekannte bleiben, wie sie sind."""
    import_id = conn.execute("INSERT INTO order_imports(provider, label, created_at) VALUES (?, ?, ?)",
                             (file.provider, label, now_iso())).lastrowid
    known: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in conn.execute("SELECT * FROM orders WHERE provider = ?", (file.provider,)):
        known[row["order_ref"]].append(row)
    rejected = {r[0] for r in conn.execute("SELECT order_id FROM order_rejections WHERE combination = CAST(order_id AS TEXT)")}
    new_count = 0
    for order_ref, group in groupby(sorted(file.orders, key=lambda o: o.order_ref), key=lambda o: o.order_ref):
        group = list(group)
        references = {o.reference for o in group}
        # Eine Bestellung bekommt nachträglich Versanddaten: Alte, noch offene Angaben ersetzen.
        outdated = [r for r in known[order_ref] if r["reference"] not in references]
        decided = [r for r in outdated if r["transaction_id"] or r["ignored"] or r["id"] in rejected]
        settled = [r["amount_cents"] for r in decided]
        conn.executemany("DELETE FROM orders WHERE id = ?", [(r["id"],) for r in outdated if r not in decided])
        if settled and sum(settled) == sum(o.amount_cents for o in group):
            continue  # Dieselbe Bestellung, nur anders auf Lieferungen verteilt.
        existing = {r["reference"] for r in known[order_ref]}
        for order in group:
            if order.reference in existing:
                continue
            if order.amount_cents in settled:
                settled.remove(order.amount_cents)
                continue
            items = json.dumps([{"name": i.name, "amount_cents": i.amount_cents} for i in order.items], ensure_ascii=False)
            conn.execute(
                "INSERT INTO orders(provider, import_id, reference, order_ref, date, amount_cents, merchant, items) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (file.provider, import_id, order.reference, order_ref, order.date.isoformat(), order.amount_cents,
                 order.merchant, items))
            new_count += 1
    if not new_count:
        conn.execute("DELETE FROM order_imports WHERE id = ?", (import_id,))
        import_id = None
    linked = match(conn)
    return ImportResult(import_id, new_count, len(file.orders) - new_count, linked)


def undo(conn: sqlite3.Connection, import_id: int) -> None:
    affected = [r[0] for r in conn.execute(
        "SELECT DISTINCT transaction_id FROM orders WHERE import_id = ? AND transaction_id IS NOT NULL", (import_id,))]
    conn.execute("DELETE FROM order_imports WHERE id = ?", (import_id,))
    refresh(conn, affected)


def list_imports(conn: sqlite3.Connection) -> list[dict]:
    return rows(conn.execute(
        """SELECT i.*, COUNT(o.id) AS order_count, COUNT(o.transaction_id) AS linked_count,
                  MIN(o.date) AS first_date, MAX(o.date) AS last_date
             FROM order_imports i LEFT JOIN orders o ON o.import_id = i.id GROUP BY i.id ORDER BY i.id DESC"""))


# --- Zuordnen ---------------------------------------------------------------------------------------


def _plain(order: dict | sqlite3.Row) -> dict:
    return {**dict(order), "items": json.loads(order["items"])}


def _candidates(conn: sqlite3.Connection) -> list[_Bundle]:
    """Noch offene Zahlungen mit allen Bankumsätzen, die nach Betrag und Datum passen."""
    pending: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in conn.execute("SELECT * FROM orders WHERE transaction_id IS NULL AND ignored = 0 ORDER BY date, id"):
        pending[row["provider"], row["order_ref"]].append(_plain(row))
    if not pending:
        return []
    first = min(group[0]["date"] for group in pending.values())
    by_amount: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for provider in {provider for provider, _ in pending}:
        hints = _HINTS[provider]
        for tx in conn.execute(
            f"""SELECT t.id, t.booking_date, t.amount_cents, t.counterparty, t.purpose, a.name AS account_name
                  FROM transactions t JOIN accounts a ON a.id = t.account_id
                 WHERE t.booking_date >= ? AND ({' OR '.join(f'instr({_TEXT}, ?) > 0' for _ in hints)})
                   AND t.transfer_peer_id IS NULL AND COALESCE(t.category_source, '') <> 'transfer'
                   AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.transaction_id = t.id)
                 ORDER BY t.booking_date, t.id""", (_shift(first, -DAYS_BEFORE), *hints)):
            by_amount[provider, tx["amount_cents"]].append(dict(tx))
    rejections: dict[str, set[int]] = defaultdict(set)
    for row in conn.execute("SELECT * FROM order_rejections"):
        rejections[row["combination"]].add(row["order_id"])
    bundles = []
    for (provider, _), group in pending.items():
        same_day = [list(g) for _, g in groupby(group, key=lambda o: o["date"])]
        distinct = {b.ids: b for b in (_Bundle(g) for g in ([o] for o in group))}
        distinct |= {b.ids: b for b in (_Bundle(g) for g in [*same_day, group])}
        for bundle in distinct.values():
            if rejections.get(_combination(bundle.ids)) == bundle.ids:
                continue
            bundle.candidates = [t for t in by_amount[provider, bundle.amount_cents] if bundle.accepts(t["booking_date"])]
            bundles.append(bundle)
    _prefer_named(bundles)
    return [b for b in bundles if b.candidates]


def _prefer_named(bundles: list[_Bundle]) -> None:
    """PayPal nennt den Händler oft im Verwendungszweck. Solche Umsätze gehören nur zu Zahlungen an ihn."""
    named: dict[int, set[frozenset[int]]] = defaultdict(set)
    for bundle in bundles:
        merchants = {counterparty_key(o["merchant"]) for o in bundle.orders if o["provider"] == "paypal"} - {""}
        for tx in bundle.candidates:
            text = f" {normalize(tx['counterparty'] + ' ' + tx['purpose'])} "
            if any(f" {merchant} " in text for merchant in merchants):
                named[tx["id"]].add(bundle.ids)
    for bundle in bundles:
        bundle.candidates = [t for t in bundle.candidates if t["id"] not in named or bundle.ids in named[t["id"]]]
        certain = [t for t in bundle.candidates if t["id"] in named]
        bundle.candidates = certain or bundle.candidates


def match(conn: sqlite3.Connection) -> int:
    """Eindeutige Paare verknüpfen. Liefert die Zahl der zugeordneten Bankumsätze."""
    linked: list[int] = []
    bundles = _candidates(conn)
    per_order: dict[int, int] = defaultdict(int)
    per_tx: dict[int, int] = defaultdict(int)
    for bundle in bundles:
        for order_id in bundle.ids:
            per_order[order_id] += 1
        for tx in bundle.candidates:
            per_tx[tx["id"]] += 1
    for bundle in bundles:
        if len(bundle.candidates) == 1 and all(per_order[i] == 1 for i in bundle.ids):
            tx_id = bundle.candidates[0]["id"]
            if per_tx[tx_id] == 1:
                conn.executemany("UPDATE orders SET transaction_id = ? WHERE id = ?",
                                 [(tx_id, i) for i in bundle.ids])
                linked.append(tx_id)
    refresh(conn, linked)
    return len(linked)


def unclear(conn: sqlite3.Connection) -> list[dict]:
    """Zahlungen mit mehreren möglichen Bankumsätzen oder umgekehrt, zur Auswahl durch den Benutzer."""
    return [
        {"order_ids": sorted(b.ids), "provider": b.orders[0]["provider"], "date": b.orders[0]["date"],
         "amount_cents": b.amount_cents, "merchant": b.orders[0]["merchant"],
         "items": [i["name"] for o in b.orders for i in o["items"]], "candidates": b.candidates}
        for b in _candidates(conn)
    ]


def link(conn: sqlite3.Connection, transaction_id: int, order_ids: list[int]) -> None:
    """Zuordnung von Hand: genau diese Zahlungen gehören zu dem Bankumsatz.

    Was dadurch frei wird, ordnet `match` nicht von selbst wieder zu.
    """
    chosen = ",".join("?" * len(order_ids))
    affected = {transaction_id} | {r[0] for r in conn.execute(
        f"SELECT transaction_id FROM orders WHERE id IN ({chosen}) AND transaction_id IS NOT NULL", order_ids)}
    conn.execute(f"UPDATE orders SET transaction_id = NULL, ignored = 1 "
                 f"WHERE transaction_id = ? AND id NOT IN ({chosen})", (transaction_id, *order_ids))
    conn.execute(f"UPDATE orders SET transaction_id = ?, ignored = 0 WHERE id IN ({chosen})",
                 (transaction_id, *order_ids))
    refresh(conn, list(affected))
    match(conn)  # Vielleicht ist dadurch anderes eindeutig geworden.


def _combination(order_ids: Iterable[int]) -> str:
    return ",".join(map(str, sorted(order_ids)))


def ignore(conn: sqlite3.Connection, order_ids: list[int]) -> None:
    """Genau diese Kombination ablehnen. Die einzelnen Lieferungen einer Bestellung bleiben für sich im Rennen."""
    conn.executemany("INSERT OR IGNORE INTO order_rejections(order_id, combination) VALUES (?, ?)",
                     [(i, _combination(set(order_ids))) for i in set(order_ids)])
    match(conn)


def for_transaction(conn: sqlite3.Connection, transaction_id: int) -> dict:
    """Zugeordnete Zahlungen und weitere, die von Hand in Frage kommen (die nächstliegenden zuerst)."""
    tx = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    linked = [_plain(r) for r in conn.execute("SELECT * FROM orders WHERE transaction_id = ? ORDER BY date, id",
                                              (transaction_id,))]
    provider = linked[0]["provider"] if linked else provider_of(tx)
    others = [_plain(r) for r in conn.execute(
        """SELECT * FROM orders WHERE provider = ? AND transaction_id IS NULL AND date BETWEEN ? AND ?
            ORDER BY amount_cents = ? DESC, ABS(julianday(date) - julianday(?)), id LIMIT 40""",
        (provider, _shift(tx["booking_date"], -SEARCH_DAYS), _shift(tx["booking_date"], DAYS_BEFORE),
         tx["amount_cents"], tx["booking_date"]))] if provider else []
    return {"provider": provider, "linked": linked, "others": others}


# --- Auswirkung auf den Bankumsatz ------------------------------------------------------------------


def refresh(conn: sqlite3.Connection, transaction_ids: list[int]) -> None:
    """Händler, Artikel, Kategorie und Aufteilung nach einer geänderten Zuordnung neu bestimmen."""
    if not transaction_ids:
        return
    for tx_id in transaction_ids:
        linked = [_plain(r) for r in conn.execute("SELECT * FROM orders WHERE transaction_id = ? ORDER BY date, id", (tx_id,))]
        # Bei Amazon bleibt Amazon der Händler, neu sind nur die Artikel.
        merchants = list(dict.fromkeys(o["merchant"] for o in linked if o["provider"] == "paypal"))
        names = list(dict.fromkeys(i["name"] for o in linked for i in o["items"]))
        # Worauf sich die bisherige Kategorie stützte, gilt nicht mehr.
        conn.execute("UPDATE transactions SET category_id = NULL, category_source = NULL WHERE id = ? AND merchant <> '' AND merchant <> ? "
                     "AND category_source IN ('learned', 'keyword')", (tx_id, ", ".join(merchants)))
        conn.execute("UPDATE transactions SET merchant = ?, merchant_key = ?, merchant_items = ? WHERE id = ?",
                     (", ".join(merchants), counterparty_key(merchants[0]) if len(merchants) == 1 else "",
                      " · ".join(names), tx_id))
    recategorize(conn, transaction_ids)
    marks.apply_rules(conn, transaction_ids)
    split_mixed(conn, transaction_ids)


def split_mixed(conn: sqlite3.Connection, transaction_ids: list[int] | None = None) -> None:
    """Sammelbuchungen auf Kategorien verteilen, soweit Händler oder Regeln die Kategorie je Teil verraten.

    Von Hand gesetzte Kategorien und Aufteilungen bleiben unangetastet.
    """
    if transaction_ids is None:
        transaction_ids = [r[0] for r in conn.execute("SELECT DISTINCT transaction_id FROM orders WHERE transaction_id IS NOT NULL")]
    if not transaction_ids:
        return
    categorizer = Categorizer(conn)
    for tx_id in transaction_ids:
        tx = dict(conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone())
        if tx["split_by_hand"]:
            continue
        conn.execute("DELETE FROM transaction_splits WHERE transaction_id = ?", (tx_id,))
        if tx["category_source"] in ("manual", "transfer"):
            continue
        parts = _parts(conn, tx)
        if sum(p["amount_cents"] for p in parts) != tx["amount_cents"]:
            continue
        totals: dict[int | None, list] = {}
        for part in parts:
            decision = categorizer.categorize({**tx, **part})
            total = totals.setdefault(decision.category_id if decision.sure else tx["category_id"], [0, []])
            total[0] += part["amount_cents"]
            total[1].append(part["label"])
        if len(totals) > 1:
            conn.executemany(
                "INSERT INTO transaction_splits(transaction_id, category_id, amount_cents, note) VALUES (?, ?, ?, ?)",
                [(tx_id, category_id, amount, " · ".join(names)[:200]) for category_id, (amount, names) in totals.items()])
            conn.execute("UPDATE transactions SET review = 0 WHERE id = ?", (tx_id,))


def _parts(conn: sqlite3.Connection, tx: dict) -> list[dict]:
    """Bestandteile eines Bankumsatzes: bei PayPal die Zahlungen, bei Amazon die Artikel."""
    parts = []
    for order in map(_plain, conn.execute("SELECT * FROM orders WHERE transaction_id = ? ORDER BY date, id", (tx["id"],))):
        if order["provider"] == "amazon":
            parts += [{"merchant_items": i["name"], "label": i["name"], "amount_cents": i["amount_cents"]} for i in order["items"]]
        else:
            parts.append({"merchant": order["merchant"], "merchant_key": counterparty_key(order["merchant"]),
                          "merchant_items": " · ".join(i["name"] for i in order["items"]), "label": order["merchant"],
                          "amount_cents": order["amount_cents"]})
    return parts
