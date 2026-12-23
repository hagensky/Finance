"""Umsätze übernehmen: Dubletten erkennen, speichern, kategorisieren, Umbuchungen verknüpfen."""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..db import now_iso
from ..importers.base import ParsedStatement, RawTransaction
from ..textnorm import counterparty_key, token_similarity
from . import ledger
from .categorize import Categorizer, recategorize
from .transfers import link_transfers

NEW = "new"
DUPLICATE = "duplicate"  # exakt derselbe Umsatz ist schon da
MERGE = "merge"  # von Hand erfasster Umsatz wird durch die Bankbuchung ergänzt
SIMILAR = "similar"  # derselbe Umsatz aus anderer Quelle (z. B. CSV und FinTS)


@dataclass
class PlannedItem:
    tx: RawTransaction
    state: str
    existing_id: int | None = None


@dataclass
class IngestResult:
    import_id: int
    account_id: int
    new_count: int = 0
    duplicate_count: int = 0
    merged_count: int = 0
    transfers_found: int = 0
    new_ids: list[int] = field(default_factory=list)


def _similarity(row: sqlite3.Row, tx: RawTransaction) -> float:
    if tx.counterparty_iban and tx.counterparty_iban == row["counterparty_iban"]:
        return 1.0
    if tx.end_to_end_ref and tx.end_to_end_ref == row["end_to_end_ref"]:
        return 1.0
    return token_similarity(f"{row['counterparty']} {row['purpose']}", f"{tx.counterparty} {tx.purpose}")


def plan(conn: sqlite3.Connection, account_id: int, transactions: list[RawTransaction], source: str) -> list[PlannedItem]:
    """Jeden Umsatz einordnen, ohne etwas zu speichern.

    Identische Umsätze am selben Tag (zweimal 2,50 € beim Bäcker) sind erlaubt: verglichen wird die
    Anzahl gleicher Fingerabdrücke in der Datei mit der Anzahl in der Datenbank.
    """
    if not transactions:
        return []
    known = Counter()
    for table in ("transactions", "deleted_fingerprints"):
        for row in conn.execute(f"SELECT fingerprint, COUNT(*) AS n FROM {table} WHERE account_id = ? GROUP BY 1",
                                (account_id,)):
            known[row["fingerprint"]] += row["n"]

    start = min(t.booking_date for t in transactions) - timedelta(days=7)
    end = max(t.booking_date for t in transactions) + timedelta(days=7)
    in_file = Counter(t.fingerprint for t in transactions)
    others: dict[int, list[sqlite3.Row]] = {}
    for row in conn.execute(
        "SELECT * FROM transactions WHERE account_id = ? AND source <> ? AND booking_date BETWEEN ? AND ?",
        (account_id, source, start.isoformat(), end.isoformat()),
    ):
        # Exakte Treffer sind bereits über den Fingerabdruck abgedeckt.
        if in_file[row["fingerprint"]] == 0:
            others.setdefault(row["amount_cents"], []).append(row)

    items: list[PlannedItem] = []
    matched: set[int] = set()
    seen = Counter()
    for tx in transactions:
        seen[tx.fingerprint] += 1
        if seen[tx.fingerprint] <= known[tx.fingerprint]:
            items.append(PlannedItem(tx, DUPLICATE))
            continue
        best: tuple[float, sqlite3.Row] | None = None
        for row in others.get(tx.amount_cents, ()):
            if row["id"] in matched:
                continue
            days = abs((tx.booking_date - date.fromisoformat(row["booking_date"])).days)
            if row["source"] == "manual":
                if days > 5:
                    continue
                value = 2 - days / 10 + _similarity(row, tx)
            else:
                similarity = _similarity(row, tx)
                if days > 3 or similarity < 0.3:
                    continue
                value = similarity - days / 10
            if best is None or value > best[0]:
                best = (value, row)
        if best:
            matched.add(best[1]["id"])
            items.append(PlannedItem(tx, MERGE if best[1]["source"] == "manual" else SIMILAR, best[1]["id"]))
        else:
            items.append(PlannedItem(tx, NEW))
    return items




_COLUMNS = (
    "account_id", "booking_date", "value_date", "amount_cents", "original_amount", "counterparty",
    "counterparty_iban", "counterparty_key", "purpose", "booking_type", "creditor_id", "mandate_ref",
    "end_to_end_ref", "category_id", "category_source", "source", "import_id", "fingerprint", "created_at",
)


def _values(tx: RawTransaction, account_id: int, source: str, import_id: int | None) -> dict:
    return {
        "account_id": account_id,
        "booking_date": tx.booking_date.isoformat(),
        "value_date": tx.value_date.isoformat() if tx.value_date else None,
        "amount_cents": tx.amount_cents,
        "original_amount": tx.original_amount,
        "counterparty": tx.counterparty,
        "counterparty_iban": tx.counterparty_iban,
        "counterparty_key": counterparty_key(tx.counterparty),
        "purpose": tx.purpose,
        "booking_type": tx.booking_type,
        "creditor_id": tx.creditor_id,
        "mandate_ref": tx.mandate_ref,
        "end_to_end_ref": tx.end_to_end_ref,
        "category_id": None,
        "category_source": None,
        "source": source,
        "import_id": import_id,
        "fingerprint": tx.fingerprint,
        "created_at": now_iso(),
    }


def insert_transaction(
    conn: sqlite3.Connection, tx: RawTransaction, account_id: int, source: str, import_id: int | None = None,
    category_id: int | None = None, categorizer: Categorizer | None = None,
) -> int:
    values = _values(tx, account_id, source, import_id)
    if category_id is not None:
        values["category_id"], values["category_source"] = category_id, "manual"
    elif categorizer is not None:
        values["category_id"], values["category_source"] = categorizer.categorize(values)
    placeholders = ", ".join(f":{c}" for c in _COLUMNS)
    return conn.execute(
        f"INSERT INTO transactions({', '.join(_COLUMNS)}) VALUES ({placeholders})", values
    ).lastrowid


def ingest(
    conn: sqlite3.Connection, account_id: int, statement: ParsedStatement, source: str, label: str,
    force_new: set[int] | None = None, skip: set[int] | None = None,
) -> IngestResult:
    """Umsätze speichern. `force_new`/`skip` sind Positionen in der Liste, die die Vorschau überstimmen."""
    force_new, skip = force_new or set(), skip or set()
    items = plan(conn, account_id, statement.transactions, source)
    import_id = conn.execute(
        "INSERT INTO imports(account_id, source, label, created_at) VALUES (?, ?, ?, ?)",
        (account_id, source, label, now_iso()),
    ).lastrowid
    result = IngestResult(import_id=import_id, account_id=account_id)
    categorizer = Categorizer(conn)

    for index, item in enumerate(items):
        if index in skip:
            continue
        if item.state == NEW or index in force_new:
            result.new_ids.append(
                insert_transaction(conn, item.tx, account_id, source, import_id, categorizer=categorizer)
            )
            result.new_count += 1
        elif item.state == MERGE:
            _merge_into_manual(conn, item, source, import_id)
            result.merged_count += 1
        else:
            if item.state == SIMILAR:
                _enrich(conn, item)
            result.duplicate_count += 1

    if statement.balance_cents is not None and statement.balance_date is not None:
        ledger.set_anchor(conn, account_id, statement.balance_date, statement.balance_cents, source)
    conn.execute(
        "UPDATE imports SET new_count = ?, duplicate_count = ? WHERE id = ?",
        (result.new_count + result.merged_count, result.duplicate_count, import_id),
    )
    result.transfers_found = link_transfers(conn)
    return result


def _merge_into_manual(conn: sqlite3.Connection, item: PlannedItem, source: str, import_id: int) -> None:
    """Bankdaten übernehmen, eigene Kategorie, Notiz und Aufteilung behalten."""
    values = _values(item.tx, 0, source, import_id)
    keep = ("account_id", "category_id", "category_source", "created_at")
    columns = [c for c in _COLUMNS if c not in keep]
    row = conn.execute("SELECT counterparty, purpose, note FROM transactions WHERE id = ?", (item.existing_id,)).fetchone()
    if not values["counterparty"]:
        columns = [c for c in columns if c not in ("counterparty", "counterparty_key")]
    note = row["note"] or " ".join(p for p in (row["counterparty"], row["purpose"]) if p)
    conn.execute(
        f"UPDATE transactions SET {', '.join(f'{c} = :{c}' for c in columns)}, note = :note WHERE id = :id",
        {**values, "note": note, "id": item.existing_id},
    )


def _enrich(conn: sqlite3.Connection, item: PlannedItem) -> None:
    """Fehlende Angaben (IBAN, Gläubiger-ID …) aus der zweiten Quelle ergänzen."""
    tx = item.tx
    for column, value in (
        ("counterparty_iban", tx.counterparty_iban), ("creditor_id", tx.creditor_id),
        ("mandate_ref", tx.mandate_ref), ("end_to_end_ref", tx.end_to_end_ref), ("booking_type", tx.booking_type),
    ):
        if value:
            conn.execute(
                f"UPDATE transactions SET {column} = ? WHERE id = ? AND {column} = ''", (value, item.existing_id)
            )


def undo_import(conn: sqlite3.Connection, import_id: int) -> int:
    count = conn.execute("DELETE FROM transactions WHERE import_id = ?", (import_id,)).rowcount
    conn.execute("DELETE FROM imports WHERE id = ?", (import_id,))
    # Umbuchungen, deren Gegenseite gerade verschwunden ist, neu bewerten.
    conn.execute(
        "UPDATE transactions SET category_id = NULL, category_source = NULL "
        "WHERE category_source = 'transfer' AND transfer_peer_id IS NULL"
    )
    recategorize(conn)
    link_transfers(conn)
    return count


def find_account(conn: sqlite3.Connection, statement: ParsedStatement) -> int | None:
    """Passendes vorhandenes Konto über IBAN oder Kartennummer."""
    if statement.iban:
        row = conn.execute("SELECT id FROM accounts WHERE iban = ?", (statement.iban,)).fetchone()
        return row["id"] if row else None
    if statement.card_last4:
        row = conn.execute(
            "SELECT id FROM accounts WHERE card_last4 = ? AND type = 'credit_card'", (statement.card_last4,)
        ).fetchone()
        return row["id"] if row else None
    return None


def create_account(conn: sqlite3.Connection, statement: ParsedStatement, name: str | None = None) -> int:
    liquid = statement.account_type in ("giro", "savings", "credit_card", "cash")
    return conn.execute(
        """INSERT INTO accounts(name, type, institution, iban, card_last4, include_in_forecast, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (name or statement.account_name or "Neues Konto", statement.account_type, statement.institution,
         statement.iban, statement.card_last4, int(liquid), now_iso()),
    ).lastrowid
