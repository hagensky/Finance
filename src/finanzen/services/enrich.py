"""Was nach neuen Umsätzen oder geänderten Regeln neu zu bestimmen ist, in der richtigen Reihenfolge."""

from __future__ import annotations

from sqlcipher3 import dbapi2 as sqlite3

from . import marks, orders
from .categorize import recategorize
from .transfers import link_transfers


def new_transactions(conn: sqlite3.Connection, ids: list[int]) -> int:
    """Umbuchungen erkennen, Regeln für Schlagwörter und Steuer anwenden, wartende PayPal- und Amazon-Zahlungen zuordnen.

    Liefert die Zahl neu erkannter Umbuchungen.
    """
    transfers = link_transfers(conn)
    marks.apply_rules(conn, ids)
    orders.match(conn)
    return transfers


def everything(conn: sqlite3.Connection) -> tuple[int, int]:
    """Alles neu bestimmen, was nicht von Hand gesetzt ist. Liefert (geänderte Kategorien, neue Umbuchungen)."""
    changed = recategorize(conn)
    transfers = link_transfers(conn)  # Ohne die alte Regel kann ein Umsatz wieder als Umbuchung gelten.
    marks.apply_rules(conn)
    orders.match(conn)
    orders.split_mixed(conn)
    return changed, transfers
