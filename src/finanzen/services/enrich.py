"""Was nach neuen Umsätzen oder geänderten Regeln neu zu bestimmen ist, in der richtigen Reihenfolge."""

from __future__ import annotations

from sqlcipher3 import dbapi2 as sqlite3

from . import categories, marks, orders
from .categorize import after_rule_change, recategorize
from .transfers import link_transfers, release_orphans, unlink


def new_transactions(conn: sqlite3.Connection, ids: list[int]) -> int:
    """Umbuchungen erkennen, Regeln für Schlagwörter und Steuer anwenden, wartende PayPal- und Amazon-Zahlungen zuordnen,
    fehlende gebräuchliche Kategorien anlegen.

    Liefert die Zahl neu erkannter Umbuchungen.
    """
    transfers = link_transfers(conn)
    marks.apply_rules(conn, ids)
    orders.match(conn)
    if ids:
        categories.create_obvious(conn)
    return transfers


def changed_transaction(conn: sqlite3.Connection, transaction_id: int, moved: bool) -> None:
    """Nach geänderten Angaben alles neu bestimmen, was daran hängt und nicht von Hand gesetzt ist.

    `moved`: Betrag oder Datum sind anders, eine Gegenbuchung passt dann womöglich nicht mehr.
    """
    if moved:
        unlink(conn, transaction_id)
    release_orphans(conn)
    recategorize(conn, [transaction_id])
    new_transactions(conn, [transaction_id])


def rules_changed(conn: sqlite3.Connection) -> int:
    """Nach geänderten Regeln oder zurückgenommenen Umsätzen. Liefert die Zahl der geänderten Kategorien."""
    changed = after_rule_change(conn)
    _follow_up(conn)
    return changed


def everything(conn: sqlite3.Connection) -> tuple[int, int]:
    """Auf Wunsch alles neu bestimmen, was nicht von Hand gesetzt ist. Liefert (geänderte Kategorien, neue Umbuchungen)."""
    changed = recategorize(conn)
    transfers = _follow_up(conn)
    categories.create_obvious(conn)
    return changed, transfers


def _follow_up(conn: sqlite3.Connection) -> int:
    transfers = link_transfers(conn)  # Ohne die alte Regel kann ein Umsatz wieder als Umbuchung gelten.
    marks.apply_rules(conn)
    orders.match(conn)
    orders.split_mixed(conn)
    return transfers
