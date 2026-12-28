"""Was nach neuen Umsätzen oder geänderten Regeln neu zu bestimmen ist, in der richtigen Reihenfolge."""

from __future__ import annotations

from sqlcipher3 import dbapi2 as sqlite3

from . import categories, marks, orders
from .categorize import after_rule_change, recategorize
from .transfers import link_transfers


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
