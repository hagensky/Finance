"""Variable Bewegungen: alles, was weder Vertrag noch Umbuchung zwischen den betrachteten Konten ist."""

from __future__ import annotations

from collections.abc import Collection, Iterator
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from .schedule import INTERVALS, add_months, month_start

ALL_CONTRACTS = (*INTERVALS, "once")


def forecast_accounts(conn: sqlite3.Connection) -> list[int]:
    return [r["id"] for r in conn.execute("SELECT id FROM accounts WHERE include_in_forecast = 1 AND archived = 0")]


def full_months(conn: sqlite3.Connection, account_ids: list[int], today: date, count: int) -> list[date]:
    """Bis zu `count` volle Monate vor dem laufenden, für die es schon Umsätze gibt."""
    first = conn.execute(
        f"SELECT MIN(booking_date) FROM transactions WHERE account_id IN ({','.join('?' * len(account_ids))})", account_ids
    ).fetchone()[0]
    if not first:
        return []
    # Angebrochene erste Monate würden den Durchschnitt drücken.
    earliest = date.fromisoformat(first) - timedelta(days=5)
    months = (add_months(month_start(today), -i) for i in range(count, 0, -1))
    return [m for m in months if m >= earliest]


def entries(conn: sqlite3.Connection, account_ids: list[int], start: date, end: date,
            contracts: Collection[str] = ()) -> Iterator[sqlite3.Row]:
    """Zeilen mit booking_date, amount_cents, category_id, slug, kind, Konto, Vertrag und Empfänger ab `start` und vor `end`.

    `contracts`: Verträge mit diesen Abständen ausnahmsweise mitzählen.
    """
    marks = ",".join("?" * len(account_ids))
    liquid = set(account_ids)
    has_card = conn.execute(f"SELECT 1 FROM accounts WHERE type = 'credit_card' AND id IN ({marks})", account_ids).fetchone()
    for row in conn.execute(
        f"""SELECT e.tx_id, e.account_id, e.booking_date, e.amount_cents, e.category_id, e.recurring_id, c.slug,
                   e.counterparty, e.counterparty_key, t.counterparty_key AS bank_key,
                   COALESCE(c.kind, CASE WHEN e.amount_cents > 0 THEN 'income' ELSE 'expense' END) AS kind,
                   p.account_id AS peer_account_id
              FROM entries e
              JOIN transactions t ON t.id = e.tx_id
              LEFT JOIN categories c ON c.id = e.category_id
              LEFT JOIN transactions p ON p.id = e.transfer_peer_id
             WHERE e.account_id IN ({marks}) AND e.excluded = 0
               AND e.booking_date >= ? AND e.booking_date < ?
               AND (e.recurring_id IS NULL OR e.recurring_id IN
                    (SELECT id FROM recurring WHERE (status = 'ended' AND ended_on IS NULL)
                                                 OR interval IN ({','.join('?' * len(contracts))})))""",
        (*account_ids, start.isoformat(), end.isoformat(), *contracts),
    ):
        if row["kind"] == "transfer" and row["peer_account_id"] in liquid:
            continue
        if row["slug"] == "card_settlement" and has_card:
            continue  # Die einzelnen Kartenumsätze zählen bereits.
        yield row
