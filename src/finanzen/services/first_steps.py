"""Checkliste „Erste Schritte“: Was die Anwendung selbst erkennt, ist abgehakt, den Rest bestätigt der Benutzer."""

from __future__ import annotations

from sqlcipher3 import dbapi2 as sqlite3

from .. import db

VISIBLE = "first_steps_visible"
_DONE = "first_steps_done"  # von Hand abgehakt, mit Komma getrennt

# Schritt → woran die Anwendung ihn erkennt. Ohne Bedingung kann ihn nur der Benutzer selbst abhaken.
_DETECTED: dict[str, str | None] = {
    "recovery": None,
    "account": "SELECT 1 FROM accounts",
    "transactions": "SELECT 1 FROM transactions WHERE import_id IS NOT NULL",
    # Ein Stand nach den ersten Umsätzen, von Hand bestätigt oder aus der Datei. Ein Anfangsbestand allein beweist nichts.
    "balance": """SELECT 1 WHERE EXISTS (SELECT 1 FROM transactions WHERE import_id IS NOT NULL) AND NOT EXISTS (
                    SELECT 1 FROM (SELECT t.account_id, MIN(t.booking_date) AS start FROM transactions t JOIN accounts a ON a.id = t.account_id
                                    WHERE t.import_id IS NOT NULL AND a.archived = 0 GROUP BY t.account_id) i
                     WHERE NOT EXISTS (SELECT 1 FROM balance_anchors b WHERE b.account_id = i.account_id AND b.date >= i.start))""",
    "categories": None,
    "contracts": """SELECT 1 WHERE EXISTS (SELECT 1 FROM recurring WHERE status = 'active')
                      AND NOT EXISTS (SELECT 1 FROM recurring WHERE status = 'suggested')""",
    "backup": None,  # hakt die Oberfläche beim Herunterladen ab
    "plan": "SELECT 1 FROM budgets UNION SELECT 1 FROM goals",
    "bank": "SELECT 1 FROM bank_connections WHERE last_sync_at IS NOT NULL",
}
STEPS = tuple(_DETECTED)
OPTIONAL = {"plan", "bank"}


def is_visible(conn: sqlite3.Connection) -> bool:
    return db.get_setting(conn, VISIBLE, "1") == "1"


def state(conn: sqlite3.Connection) -> list[dict]:
    by_hand = _by_hand(conn)
    result = []
    for step, query in _DETECTED.items():
        detected = bool(query and conn.execute(query).fetchone())
        result.append({"id": step, "done": detected or step in by_hand, "detected": detected, "optional": step in OPTIONAL})
    return result


def mark(conn: sqlite3.Connection, step: str, done: bool = True) -> None:
    by_hand = _by_hand(conn) - {step} | ({step} if done else set())
    db.set_setting(conn, _DONE, ",".join(sorted(by_hand)))


def _by_hand(conn: sqlite3.Connection) -> set[str]:
    return set(filter(None, db.get_setting(conn, _DONE).split(",")))
