"""Umsätze übernehmen: Dubletten erkennen, speichern, kategorisieren, Umbuchungen verknüpfen."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso
from ..importers.base import ParsedStatement, RawTransaction
from ..textnorm import counterparty_key, token_similarity
from . import enrich, ledger
from .categorize import Categorizer, Decision
from .transfers import release_orphans

NEW = "new"
DUPLICATE = "duplicate"  # exakt derselbe Umsatz ist schon da
MERGE = "merge"  # von Hand erfasster Umsatz wird durch die Bankbuchung ergänzt
SIMILAR = "similar"  # derselbe Umsatz aus anderer Quelle (z. B. CSV und FinTS oder CSV und MT940)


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


@dataclass
class UndoResult:
    deleted: int  # entfernte Umsätze
    restored: int  # von Hand erfasste Umsätze, die wieder im ursprünglichen Zustand sind


def _other_source(row: sqlite3.Row, source: str, origin: str) -> bool:
    """Stammt der gespeicherte Umsatz aus einer anderen Quelle oder einem anderen Dateiformat?

    Innerhalb desselben Formats genügt der Fingerabdruck. Ähnliche Umsätze sind dort verschiedene Buchungen.
    """
    if row["source"] != source:
        return True
    if not row["origin"]:  # vor Einführung des Merkmals importiert, Format nur bei XML und MT940 bekannt
        return origin in ("CAMT", "MT940")
    return row["origin"] != origin


def _similarity(row: sqlite3.Row, tx: RawTransaction) -> float:
    if tx.counterparty_iban and tx.counterparty_iban == row["counterparty_iban"]:
        return 1.0
    if tx.end_to_end_ref and tx.end_to_end_ref == row["end_to_end_ref"]:
        return 1.0
    return token_similarity(f"{row['counterparty']} {row['purpose']}", f"{tx.counterparty} {tx.purpose}")


def plan(conn: sqlite3.Connection, account_id: int, transactions: list[RawTransaction], source: str,
         origin: str = "") -> list[PlannedItem]:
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
    fields = "fingerprint, booking_date, amount_cents, counterparty, counterparty_iban, purpose, end_to_end_ref, source, origin"
    for row in conn.execute(
        f"""SELECT id, 0 AS deleted, {fields} FROM transactions
             WHERE account_id = :account AND booking_date BETWEEN :start AND :end
            UNION ALL
            SELECT id, 1, {fields} FROM deleted_fingerprints
             WHERE account_id = :account AND booking_date BETWEEN :start AND :end""",
        {"account": account_id, "start": start.isoformat(), "end": end.isoformat()},
    ):
        # Exakte Treffer sind bereits über den Fingerabdruck abgedeckt.
        if in_file[row["fingerprint"]] == 0 and _other_source(row, source, origin):
            others.setdefault(row["amount_cents"], []).append(row)

    items: list[PlannedItem] = []
    matched: set[tuple[int, int]] = set()
    seen = Counter()
    for tx in transactions:
        seen[tx.fingerprint] += 1
        if seen[tx.fingerprint] <= known[tx.fingerprint]:
            items.append(PlannedItem(tx, DUPLICATE))
            continue
        best: tuple[float, sqlite3.Row] | None = None
        for row in others.get(tx.amount_cents, ()):
            if (row["deleted"], row["id"]) in matched:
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
        if best is None:
            items.append(PlannedItem(tx, NEW))
            continue
        row = best[1]
        matched.add((row["deleted"], row["id"]))
        if row["deleted"]:
            items.append(PlannedItem(tx, DUPLICATE))
        else:
            items.append(PlannedItem(tx, MERGE if row["source"] == "manual" else SIMILAR, row["id"]))
    return items


_COLUMNS = (
    "account_id", "booking_date", "value_date", "amount_cents", "original_amount", "counterparty",
    "counterparty_iban", "counterparty_key", "purpose", "booking_type", "creditor_id", "mandate_ref",
    "end_to_end_ref", "category_id", "category_source", "category_reason", "review", "auto_signal", "auto_category_id",
    "confirmed_at", "source", "origin", "import_id", "fingerprint", "created_at",
)


def _values(tx: RawTransaction, account_id: int, source: str, import_id: int | None, origin: str = "") -> dict:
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
        **Decision(None, None).columns(),
        "review": 0,
        "confirmed_at": None,
        "source": source,
        "origin": origin,
        "import_id": import_id,
        "fingerprint": tx.fingerprint,
        "created_at": now_iso(),
    }


def insert_transaction(
    conn: sqlite3.Connection, tx: RawTransaction, account_id: int, source: str, import_id: int | None = None,
    category_id: int | None = None, categorizer: Categorizer | None = None, origin: str = "",
) -> int:
    values = _values(tx, account_id, source, import_id, origin)
    if category_id is not None:
        values |= {"category_id": category_id, "category_source": "manual", "confirmed_at": now_iso()}
    elif categorizer is not None:
        values |= categorizer.categorize(values).columns()
    placeholders = ", ".join(f":{c}" for c in _COLUMNS)
    return conn.execute(
        f"INSERT INTO transactions({', '.join(_COLUMNS)}) VALUES ({placeholders})", values
    ).lastrowid


def ingest(
    conn: sqlite3.Connection, account_id: int, statement: ParsedStatement, source: str, label: str,
    force_new: set[int] | None = None, skip: set[int] | None = None,
) -> IngestResult:
    """Umsätze speichern. `force_new`/`skip` sind Positionen in der Liste, die die Vorschau überstimmen.

    Was in `skip` steht, wird nie gespeichert. Schon vorhandene Umsätze darf es trotzdem ergänzen.
    """
    force_new, skip = force_new or set(), skip or set()
    items = plan(conn, account_id, statement.transactions, source, statement.format)
    import_id = conn.execute(
        "INSERT INTO imports(account_id, source, label, iban, card_last4, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (account_id, source, label, statement.iban, statement.card_last4, now_iso()),
    ).lastrowid
    _adopt_number(conn, account_id, statement, import_id)
    result = IngestResult(import_id=import_id, account_id=account_id)
    categorizer = Categorizer(conn)

    for index, item in enumerate(items):
        if index in skip and item.state in (NEW, MERGE):
            continue
        if item.state == NEW or (index in force_new and index not in skip):
            result.new_ids.append(
                insert_transaction(conn, item.tx, account_id, source, import_id, categorizer=categorizer,
                                   origin=statement.format)
            )
            result.new_count += 1
        elif item.state == MERGE:
            _merge_into_manual(conn, item, source, import_id, statement.format)
            result.merged_count += 1
        else:
            if item.state == SIMILAR:
                _enrich(conn, item)
            result.duplicate_count += 1

    if statement.balance_cents is not None and statement.balance_date is not None:
        ledger.set_anchor(conn, account_id, statement.balance_date, statement.balance_cents, source, import_id,
                          intraday=statement.balance_intraday or statement.balance_date >= date.today())
    conn.execute(
        "UPDATE imports SET new_count = ?, duplicate_count = ? WHERE id = ?",
        (result.new_count + result.merged_count, result.duplicate_count, import_id),
    )
    touched = result.new_ids + [i.existing_id for i in items if i.state in (MERGE, SIMILAR)]
    result.transfers_found = enrich.new_transactions(conn, touched)
    return result


def _adopt_number(conn: sqlite3.Connection, account_id: int, statement: ParsedStatement, import_id: int) -> None:
    """IBAN oder Kartennummer aus der Datei übernehmen, damit das Konto künftig automatisch erkannt wird."""
    account = conn.execute("SELECT iban, card_last4 FROM accounts WHERE id = ?", (account_id,)).fetchone()
    for column in ("iban", "card_last4"):
        number = getattr(statement, column)
        if number and not account[column] and find_account(conn, statement) is None:
            conn.execute(f"UPDATE accounts SET {column} = ? WHERE id = ?", (number, account_id))
            conn.execute("UPDATE imports SET assigned = 1 WHERE id = ?", (import_id,))
            return


def _withdraw_number(conn: sqlite3.Connection, import_id: int) -> None:
    """Gegenstück zu `_adopt_number`: Die Nummer verschwindet, wenn sie nur von diesem Import stammt."""
    row = conn.execute("SELECT * FROM imports WHERE id = ?", (import_id,)).fetchone()
    if row is None or not row["assigned"]:
        return
    column = "iban" if row["iban"] else "card_last4"
    successor = conn.execute(
        f"SELECT id FROM imports WHERE account_id = ? AND id <> ? AND {column} = ? ORDER BY id LIMIT 1",
        (row["account_id"], import_id, row[column]),
    ).fetchone()
    if successor:
        conn.execute("UPDATE imports SET assigned = 1 WHERE id = ?", (successor["id"],))
    else:
        # Bei abgerufenen Konten hat die Bank die Nummer bestätigt.
        conn.execute(f"UPDATE accounts SET {column} = '' WHERE id = ? AND {column} = ? AND connection_id IS NULL",
                     (row["account_id"], row[column]))


# Diese Angaben ersetzt eine Bankbuchung, wenn sie zu einem von Hand erfassten Umsatz gehört.
_KEPT_ON_MERGE = ("account_id", "category_id", "category_source", "category_reason", "review", "auto_signal", "auto_category_id",
                  "confirmed_at", "created_at")
_MERGED = tuple(c for c in _COLUMNS if c not in _KEPT_ON_MERGE)


def _merge_into_manual(conn: sqlite3.Connection, item: PlannedItem, source: str, import_id: int, origin: str) -> None:
    """Bankdaten übernehmen, eigene Kategorie, Notiz und Aufteilung behalten."""
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (item.existing_id,)).fetchone()
    values = _values(item.tx, row["account_id"], source, import_id, origin)
    if not values["counterparty"]:
        values |= {c: row[c] for c in ("counterparty", "counterparty_key")}
    note = row["note"] or " ".join(p for p in (row["counterparty"], row["purpose"]) if p)
    original = {**{c: row[c] for c in _MERGED}, "note": row["note"], "merged_note": note}
    conn.execute(
        f"UPDATE transactions SET {', '.join(f'{c} = :{c}' for c in _MERGED)}, note = :note, merged_original = :original "
        "WHERE id = :id",
        {**values, "note": note, "original": json.dumps(original, ensure_ascii=False), "id": item.existing_id},
    )


def _restore_merged(conn: sqlite3.Connection, import_id: int) -> int:
    """Von Hand erfasste Umsätze wieder so herstellen, wie sie vor dem Import waren."""
    restored = 0
    for row in conn.execute(
        "SELECT id, note, merged_original FROM transactions WHERE import_id = ? AND merged_original IS NOT NULL",
        (import_id,),
    ).fetchall():
        original = json.loads(row["merged_original"])
        # Eine seit dem Import geänderte Notiz gehört dem Benutzer.
        note = original["note"] if row["note"] == original["merged_note"] else row["note"]
        conn.execute(
            f"UPDATE transactions SET {', '.join(f'{c} = :{c}' for c in _MERGED)}, note = :note, merged_original = NULL "
            "WHERE id = :id",
            {**{c: original[c] for c in _MERGED}, "note": note, "id": row["id"]},
        )
        restored += 1
    # Mit älteren Programmversionen ergänzte Einträge: erkennbar daran, dass sie älter sind als der Import.
    # Die ursprünglichen Texte sind nicht mehr bekannt, der Umsatz selbst bleibt aber erhalten.
    return restored + conn.execute(
        "UPDATE transactions SET source = 'manual', origin = '', import_id = NULL "
        "WHERE import_id = :id AND created_at < (SELECT created_at FROM imports WHERE id = :id)", {"id": import_id},
    ).rowcount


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


def undo_import(conn: sqlite3.Connection, import_id: int) -> UndoResult:
    """Alles zurücknehmen, was der Import geändert hat: Umsätze, ergänzte Einträge, Kontostand, Kontonummer."""
    restored = _restore_merged(conn, import_id)
    deleted = conn.execute("DELETE FROM transactions WHERE import_id = ?", (import_id,)).rowcount
    conn.execute("DELETE FROM balance_anchors WHERE import_id = ?", (import_id,))
    _withdraw_number(conn, import_id)
    conn.execute("DELETE FROM imports WHERE id = ?", (import_id,))
    release_orphans(conn)
    enrich.rules_changed(conn)
    return UndoResult(deleted=deleted, restored=restored)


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
