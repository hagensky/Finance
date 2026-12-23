"""Depotpositionen mit Stückzahl, Kurs und Wert.

Jeder gespeicherte Tag ist ein vollständiger Bestand. Seine Summe ist zugleich der Kontostand (Anker) des Depots,
deshalb passen Positionen und Depotwert immer zusammen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso, rows
from ..importers.base import Position
from ..textnorm import clean, normalize_iban
from . import ledger


@dataclass
class _Merged:
    name: str
    isin: str
    quantity: Decimal
    value_cents: int
    cost_cents: int | None
    price: Decimal


def value_cents(quantity: Decimal, price: Decimal) -> int:
    return int((quantity * price * 100).quantize(Decimal(1), ROUND_HALF_UP))


def _plain(number: Decimal) -> str:
    """'12.5' statt '1.25E+1' oder '12.500'."""
    text = f"{number:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _merge(positions: list[Position]) -> list[_Merged]:
    """Dieselbe Wertpapierposition kann mehrfach gemeldet werden, etwa bei getrennten Beständen."""
    merged: dict[str, _Merged] = {}
    for p in positions:
        isin, name = normalize_iban(p.isin), clean(p.name)
        key = isin or name.casefold()
        found = merged.get(key)
        if found is None:
            merged[key] = _Merged(name or isin, isin, p.quantity, p.value_cents, p.cost_cents, p.price)
            continue
        found.quantity += p.quantity
        found.value_cents += p.value_cents
        both = found.cost_cents is not None and p.cost_cents is not None
        found.cost_cents = found.cost_cents + p.cost_cents if both else None
    return list(merged.values())


def store(conn: sqlite3.Connection, account_id: int, day: date, positions: list[Position], keep_cost: bool = False) -> int:
    """Bestand eines Tages speichern und einen vorhandenen ersetzen. Liefert die Summe in Cent.

    `keep_cost`: Fehlt der Kaufpreis und ist die Stückzahl gleich geblieben, gilt der zuletzt eingetragene weiter.
    """
    last_costs = {(h["holding_id"], h["quantity"]): h["cost_cents"] for h in _positions(
        conn, account_id, _latest_day(conn, account_id, until=day))} if keep_cost else {}
    known = rows(conn.execute("SELECT id, isin, name FROM holdings WHERE account_id = ?", (account_id,)))
    by_isin = {h["isin"]: h["id"] for h in known if h["isin"]}
    by_name = {h["name"].casefold(): h["id"] for h in known if not h["isin"]}
    current = []
    for p in _merge(positions):
        holding_id = by_isin.get(p.isin) if p.isin else None
        if holding_id is None and (not p.isin or p.name):
            # Auch eine Position, die erst jetzt ihre ISIN bekommt, bleibt dieselbe.
            holding_id = by_name.pop(p.name.casefold(), None)
        if holding_id is None:
            holding_id = conn.execute("INSERT INTO holdings(account_id, isin, name, created_at) VALUES (?, ?, ?, ?)",
                                      (account_id, p.isin, p.name, now_iso())).lastrowid
        else:
            conn.execute("UPDATE holdings SET name = ?, isin = ? WHERE id = ?", (p.name, p.isin, holding_id))
        quantity = _plain(p.quantity)
        cost = p.cost_cents if p.cost_cents is not None else last_costs.get((holding_id, quantity))
        current.append((holding_id, day.isoformat(), quantity, _plain(p.price), p.value_cents, cost))
    # Verkaufte Positionen mit 0 festhalten. So ist auch ein leer verkauftes Depot ein gespeicherter Bestand.
    held = {h["holding_id"] for h in _positions(conn, account_id, _latest_day(conn, account_id, until=day - timedelta(days=1)))}
    current += [(i, day.isoformat(), "0", "0", 0, None) for i in held - {c[0] for c in current}]
    delete_day(conn, account_id, day)
    conn.executemany(
        "INSERT INTO holding_values(holding_id, date, quantity, price, value_cents, cost_cents) VALUES (?, ?, ?, ?, ?, ?)",
        current)
    _remove_unused(conn, account_id)
    return sum(c[4] for c in current)


def delete_day(conn: sqlite3.Connection, account_id: int, day: date | str) -> None:
    conn.execute("DELETE FROM holding_values WHERE date = ? AND holding_id IN (SELECT id FROM holdings WHERE account_id = ?)",
                 (str(day), account_id))


def _remove_unused(conn: sqlite3.Connection, account_id: int) -> None:
    conn.execute("DELETE FROM holdings WHERE account_id = ? AND NOT EXISTS "
                 "(SELECT 1 FROM holding_values v WHERE v.holding_id = holdings.id AND v.quantity <> '0')", (account_id,))


def remove_day(conn: sqlite3.Connection, account_id: int, day: str) -> None:
    delete_day(conn, account_id, day)
    _remove_unused(conn, account_id)


def has_day(conn: sqlite3.Connection, account_id: int, day: date | str) -> bool:
    return conn.execute("SELECT 1 FROM holding_values v JOIN holdings h ON h.id = v.holding_id "
                        "WHERE h.account_id = ? AND v.date = ?", (account_id, str(day))).fetchone() is not None


def _latest_day(conn: sqlite3.Connection, account_id: int, until: date | None = None) -> str | None:
    return conn.execute(
        "SELECT MAX(v.date) FROM holding_values v JOIN holdings h ON h.id = v.holding_id "
        "WHERE h.account_id = ? AND v.date <= ?", (account_id, until.isoformat() if until else "9999")).fetchone()[0]


def _positions(conn: sqlite3.Connection, account_id: int, day: str | None) -> list[dict]:
    return rows(conn.execute(
        """SELECT v.holding_id, h.name, h.isin, v.quantity, v.price, v.value_cents, v.cost_cents
             FROM holding_values v JOIN holdings h ON h.id = v.holding_id
            WHERE h.account_id = ? AND v.date = ? AND v.quantity <> '0' ORDER BY v.value_cents DESC, h.name""",
        (account_id, day)))


def overview(conn: sqlite3.Connection, account_id: int, today: date) -> dict:
    """Letzter Bestand, Depotwert heute und der Verlauf je Position."""
    day = _latest_day(conn, account_id)
    positions = _positions(conn, account_id, day)
    values: dict[int, dict[str, int]] = {}
    names: dict[int, str] = {}
    for row in conn.execute(
        """SELECT v.holding_id, h.name, v.date, v.value_cents FROM holding_values v JOIN holdings h ON h.id = v.holding_id
            WHERE h.account_id = ? ORDER BY v.date""", (account_id,)):
        values.setdefault(row["holding_id"], {})[row["date"]] = row["value_cents"]
        names[row["holding_id"]] = row["name"]
    days = sorted({d for series in values.values() for d in series})
    return {
        "date": day, "positions": positions, "sum_cents": sum(p["value_cents"] for p in positions),
        "balance_cents": ledger.load_ledgers(conn, [account_id])[account_id].balance(today),
        "dates": days,
        "history": [{"holding_id": i, "name": names[i], "values": [series.get(d, 0) for d in days]}
                    for i, series in values.items()],
    }
