"""Umbuchungen zwischen eigenen Konten erkennen, damit sie nicht als Einnahme und Ausgabe zählen."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlcipher3 import dbapi2 as sqlite3

from ..textnorm import normalize
from .categorize import CLEARED, recategorize

MAX_DAYS = 5
_HINTS = (
    "umbuchung", "uebertrag", "kreditkarte", "ausgleich", "visa abrechnung", "tagesgeld", "sparen", "sparplan",
    "eigenes konto", "einzahlung", "aufladung", "abrechnung karte",
)
_CARD_HINTS = ("kreditkarte", "visa abrechnung", "ausgleich", "abrechnung karte")


def _has_hint(tx: sqlite3.Row, hints: tuple[str, ...] = _HINTS) -> bool:
    text = normalize(f"{tx['counterparty']} {tx['purpose']} {tx['booking_type']}")
    return any(h in text for h in hints)


def link_transfers(conn: sqlite3.Connection) -> int:
    """Gegenbuchungen verknüpfen. Liefert die Zahl neu erkannter Umbuchungen (Paare und Einzelbuchungen)."""
    slugs = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories WHERE slug IS NOT NULL")}
    transfer_id, settlement_id = slugs.get("transfer"), slugs.get("card_settlement")
    if transfer_id is None:
        return 0
    accounts = {r["id"]: r for r in conn.execute("SELECT * FROM accounts")}
    own_ibans = {r["iban"]: r["id"] for r in accounts.values() if r["iban"]}

    candidates = conn.execute(
        "SELECT * FROM transactions WHERE transfer_peer_id IS NULL AND amount_cents <> 0 "
        "AND NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = transactions.id) "
        # Von Hand als Einnahme/Ausgabe eingeordnet: der Benutzer weiß es besser.
        "AND NOT (COALESCE(category_source, '') = 'manual' AND category_id IN "
        "(SELECT id FROM categories WHERE kind <> 'transfer')) "
        "ORDER BY booking_date, id"
    ).fetchall()
    incoming: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for tx in candidates:
        if tx["amount_cents"] > 0:
            incoming[tx["amount_cents"]].append(tx)

    def score(out: sqlite3.Row, into: sqlite3.Row) -> float:
        """0 = kein Paar. Ein bloß gleicher Betrag reicht nicht, es braucht IBAN oder Stichwort."""
        days = abs((date.fromisoformat(out["booking_date"]) - date.fromisoformat(into["booking_date"])).days)
        if out["account_id"] == into["account_id"] or days > MAX_DAYS:
            return 0
        evidence = 0.0
        if own_ibans.get(out["counterparty_iban"]) == into["account_id"]:
            evidence += 4
        if own_ibans.get(into["counterparty_iban"]) == out["account_id"]:
            evidence += 4
        types = {accounts[out["account_id"]]["type"], accounts[into["account_id"]]["type"]}
        if "credit_card" in types and (_has_hint(out, _CARD_HINTS) or _has_hint(into, _CARD_HINTS)):
            evidence += 3
        elif _has_hint(out) and _has_hint(into) or "cash" in types and _has_hint(out, ("bargeld", "geldautomat", "auszahlung")):
            evidence += 2
        return evidence and evidence - days / 10

    found = 0
    used: set[int] = set()
    pairs = []
    for out in candidates:
        if out["amount_cents"] < 0:
            for into in incoming.get(-out["amount_cents"], ()):
                value = score(out, into)
                if value > 0:
                    pairs.append((value, out, into))
    pairs.sort(key=lambda p: -p[0])
    for _, out, into in pairs:
        if out["id"] in used or into["id"] in used:
            continue
        used.update((out["id"], into["id"]))
        is_card = "credit_card" in (accounts[out["account_id"]]["type"], accounts[into["account_id"]]["type"])
        category = settlement_id if is_card and settlement_id else transfer_id
        for tx, peer in ((out, into), (into, out)):
            conn.execute("UPDATE transactions SET transfer_peer_id = ? WHERE id = ?", (peer["id"], tx["id"]))
            if tx["category_source"] not in ("manual", "rule"):
                conn.execute(
                    f"UPDATE transactions SET category_id = ?, category_source = 'transfer', {CLEARED} WHERE id = ?",
                    (category, tx["id"]),
                )
        found += 1

    # Buchung von/an ein eigenes Konto, dessen Gegenseite (noch) nicht importiert ist.
    for tx in candidates:
        if tx["id"] in used or tx["category_source"] in ("manual", "rule", "transfer"):
            continue
        target = own_ibans.get(tx["counterparty_iban"])
        to_own_account = target is not None and target != tx["account_id"]
        card_side = accounts[tx["account_id"]]["type"] == "credit_card" and tx["amount_cents"] > 0 and _has_hint(
            tx, ("ausgleich", "einzahlung", "ueberweisung", "abrechnung"))
        card_debit = accounts[tx["account_id"]]["type"] == "giro" and tx["amount_cents"] < 0 and _has_hint(
            tx, ("kreditkartenabrechnung", "visa abrechnung", "kreditkarten abrechnung"))
        if to_own_account or card_side or card_debit:
            category = settlement_id if (card_side or card_debit) and settlement_id else transfer_id
            conn.execute(
                f"UPDATE transactions SET category_id = ?, category_source = 'transfer', {CLEARED} WHERE id = ?",
                (category, tx["id"]),
            )
            found += 1
    return found


def unlink(conn: sqlite3.Connection, transaction_id: int) -> None:
    """Umsatz und Gegenbuchung trennen. Was sie dann sind, bestimmt `release_orphans`."""
    conn.execute("UPDATE transactions SET transfer_peer_id = NULL WHERE id = ? OR transfer_peer_id = ?", (transaction_id, transaction_id))


def release_orphans(conn: sqlite3.Connection) -> None:
    """Umbuchungen ohne Gegenbuchung neu bewerten, nachdem sich Umsätze oder Konten geändert haben oder gelöscht wurden."""
    orphans = [r["id"] for r in conn.execute(
        "SELECT id FROM transactions WHERE category_source = 'transfer' AND transfer_peer_id IS NULL")]
    conn.executemany("UPDATE transactions SET category_id = NULL, category_source = NULL WHERE id = ?",
                     [(i,) for i in orphans])
    recategorize(conn, orphans)
    link_transfers(conn)
