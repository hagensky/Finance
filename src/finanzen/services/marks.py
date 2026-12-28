"""Schlagwörter und Steuer-Merker an Umsätzen, von Hand oder über Regeln vergeben.

Was von Hand gesetzt oder entfernt wurde, ändern Regeln nicht mehr.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso, rows
from ..textnorm import clean
from . import receipts, rules

TAX_TYPES = {
    "work": "Werbungskosten & Arbeitsmittel",
    "business": "Betriebsausgaben (Selbständigkeit)",
    "craftsmen": "Handwerkerleistungen",
    "household": "Haushaltsnahe Dienstleistungen",
    "donations": "Spenden & Mitgliedsbeiträge",
    "insurance": "Versicherungen & Vorsorge",
    "health": "Krankheitskosten",
    "childcare": "Kinderbetreuung",
    "rental": "Vermietung",
    "other": "Sonstiges",
}
MAX_TAG_LENGTH = 60


# --- Schlagwörter -----------------------------------------------------------------------------------


def list_tags(conn: sqlite3.Connection) -> list[dict]:
    return rows(conn.execute(
        """SELECT g.id, g.name, (SELECT COUNT(*) FROM current_tags c WHERE c.tag_id = g.id) AS transaction_count
             FROM tags g ORDER BY g.name_key"""))


def get_tag(conn: sqlite3.Connection, name: str) -> int:
    """ID des Schlagworts, bei Bedarf neu angelegt. Groß- und Kleinschreibung spielt keine Rolle."""
    name = clean(name)
    if not name:
        raise ValueError("Ein Schlagwort braucht einen Namen.")
    row = conn.execute("SELECT id FROM tags WHERE name_key = ?", (name.casefold(),)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO tags(name, name_key, created_at) VALUES (?, ?, ?)",
                        (name, name.casefold(), now_iso())).lastrowid


def _find_tags(conn: sqlite3.Connection, names: list[str]) -> set[int]:
    found = (conn.execute("SELECT id FROM tags WHERE name_key = ?", (clean(n).casefold(),)).fetchone() for n in names)
    return {row["id"] for row in found if row}


def add_tags(conn: sqlite3.Connection, transaction_ids: list[int], names: list[str]) -> None:
    tag_ids = {get_tag(conn, name) for name in names if clean(name)}
    conn.executemany(
        "INSERT INTO transaction_tags(transaction_id, tag_id, source) VALUES (?, ?, 'manual') "
        "ON CONFLICT DO UPDATE SET source = 'manual' WHERE source = 'removed'",
        [(tx_id, tag_id) for tx_id in transaction_ids for tag_id in tag_ids])


def remove_tags(conn: sqlite3.Connection, transaction_ids: list[int], names: list[str]) -> None:
    _remove(conn, transaction_ids, _find_tags(conn, names))


def _remove(conn: sqlite3.Connection, transaction_ids: list[int], tag_ids: set[int]) -> None:
    if not tag_ids:
        return
    pairs = [(tx_id, tag_id) for tx_id in transaction_ids for tag_id in tag_ids]
    conn.executemany("DELETE FROM transaction_tags WHERE transaction_id = ? AND tag_id = ?", pairs)
    # Vergibt eine Regel das Schlagwort, muss vermerkt sein, dass es hier nicht hingehört.
    tagging = [r for r in rules.load(conn) if r.tag_id in tag_ids]
    if tagging:
        conn.executemany(
            "INSERT INTO transaction_tags(transaction_id, tag_id, source) VALUES (?, ?, 'removed')",
            [(tx["id"], tag_id) for tx in _transactions(conn, transaction_ids)
             for tag_id in {r.tag_id for r in tagging if r.matches(tx)}])


def set_tags(conn: sqlite3.Connection, transaction_id: int, names: list[str]) -> None:
    """Genau diese Schlagwörter, alle anderen entfernen."""
    add_tags(conn, [transaction_id], names)
    current = {r["tag_id"] for r in conn.execute(
        "SELECT tag_id FROM current_tags WHERE transaction_id = ?", (transaction_id,))}
    _remove(conn, [transaction_id], current - _find_tags(conn, names))


# --- Regeln anwenden --------------------------------------------------------------------------------


def _transactions(conn: sqlite3.Connection, ids: list[int] | None) -> list[dict]:
    if ids is None:
        return rows(conn.execute("SELECT * FROM transactions"))
    return [dict(r) for i in ids for r in conn.execute("SELECT * FROM transactions WHERE id = ?", (i,))]


def apply_rules(conn: sqlite3.Connection, transaction_ids: list[int] | None = None) -> None:
    """Schlagwörter und Steuerarten aus Regeln neu bestimmen, für alle oder die genannten Umsätze."""
    marking = [r for r in rules.load(conn) if r.tag_id or r.tax_type]
    if not marking and not conn.execute(
            "SELECT EXISTS (SELECT 1 FROM transaction_tags WHERE source = 'rule') "
            "OR EXISTS (SELECT 1 FROM transactions WHERE tax_source = 'rule')").fetchone()[0]:
        return
    given: dict[int, set[int]] = defaultdict(set)
    for row in conn.execute("SELECT transaction_id, tag_id FROM transaction_tags WHERE source = 'rule'"):
        given[row["transaction_id"]].add(row["tag_id"])
    for tx in _transactions(conn, transaction_ids):
        hits = [r for r in marking if r.matches(tx)]
        wanted = {r.tag_id for r in hits if r.tag_id}
        conn.executemany("DELETE FROM transaction_tags WHERE transaction_id = ? AND tag_id = ?",
                         [(tx["id"], tag_id) for tag_id in given[tx["id"]] - wanted])
        conn.executemany("INSERT OR IGNORE INTO transaction_tags(transaction_id, tag_id, source) VALUES (?, ?, 'rule')",
                         [(tx["id"], tag_id) for tag_id in wanted - given[tx["id"]]])
        if tx["tax_source"] == "manual":
            continue
        tax_type = next((r.tax_type for r in hits if r.tax_type), None)
        if tax_type != tx["tax_type"]:
            conn.execute("UPDATE transactions SET tax_type = ?, tax_source = ?, tax_amount_cents = NULL WHERE id = ?",
                         (tax_type, "rule" if tax_type else None, tx["id"]))


# --- Steuer -----------------------------------------------------------------------------------------


def set_tax(conn: sqlite3.Connection, transaction_id: int, tax_type: str | None, amount_cents: int | None) -> None:
    """Steuerart von Hand setzen oder entfernen. `amount_cents`: nur dieser Teil des Betrags zählt.

    Wirft ValueError, wenn der Teilbetrag nicht zum Umsatz passt.
    """
    tx = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if tax_type is None or amount_cents == tx["amount_cents"]:
        amount_cents = None
    if (tax_type, amount_cents) == (tx["tax_type"], tx["tax_amount_cents"]):
        return  # Unverändert: Regeln sollen den Umsatz weiter bearbeiten dürfen.
    if amount_cents is not None and not _is_part(amount_cents, tx["amount_cents"]):
        raise ValueError("Der steuerlich relevante Teil darf nicht größer sein als der Umsatz.")
    conn.execute("UPDATE transactions SET tax_type = ?, tax_amount_cents = ?, tax_source = 'manual' WHERE id = ?",
                 (tax_type, amount_cents, transaction_id))


def _is_part(part: int, whole: int) -> bool:
    return part != 0 and (part > 0) == (whole > 0) and abs(part) <= abs(whole)


def drop_invalid_tax_amount(conn: sqlite3.Connection, transaction_id: int) -> None:
    """Nach einer Änderung des Betrags: Passt der Teilbetrag nicht mehr, zählt wieder der ganze Umsatz."""
    tx = conn.execute("SELECT amount_cents, tax_amount_cents FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if tx["tax_amount_cents"] is not None and not _is_part(tx["tax_amount_cents"], tx["amount_cents"]):
        conn.execute("UPDATE transactions SET tax_amount_cents = NULL WHERE id = ?", (transaction_id,))


def tax_report(conn: sqlite3.Connection, year: int | None, today: date) -> dict:
    """Alle markierten Umsätze eines Jahres mit Summe je Art. Ohne Jahr das jüngste mit Markierungen."""
    years = [int(r[0]) for r in conn.execute(
        "SELECT DISTINCT substr(booking_date, 1, 4) FROM transactions WHERE tax_type IS NOT NULL ORDER BY 1 DESC")]
    if year is None:
        year = years[0] if years else today.year
    marked = rows(conn.execute(
        """SELECT t.id, t.booking_date, t.amount_cents, COALESCE(t.tax_amount_cents, t.amount_cents) AS tax_amount_cents,
                  CASE WHEN t.merchant <> '' THEN t.merchant ELSE t.counterparty END AS counterparty, t.purpose,
                  t.merchant_items, t.note, t.tax_type, a.name AS account_name, c.name AS category_name
             FROM transactions t JOIN accounts a ON a.id = t.account_id LEFT JOIN categories c ON c.id = t.category_id
            WHERE t.tax_type IS NOT NULL AND t.booking_date BETWEEN ? AND ? ORDER BY t.booking_date, t.id""",
        (f"{year:04}-01-01", f"{year:04}-12-31")))
    attached = receipts.by_transaction(conn, [t["id"] for t in marked])
    groups = {key: {"type": key, "label": label, "total_cents": 0, "items": []} for key, label in TAX_TYPES.items()}
    for tx in marked:
        tx["receipts"] = attached[tx["id"]]
        group = groups[tx.pop("tax_type")]
        group["total_cents"] += tx["tax_amount_cents"]
        group["items"].append(tx)
    return {"year": year, "years": sorted({*years, year}, reverse=True),
            "groups": [g for g in groups.values() if g["items"]]}
