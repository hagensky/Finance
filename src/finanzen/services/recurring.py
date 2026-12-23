"""Wiederkehrende Zahlungen (Verträge, Gehalt, Daueraufträge) aus den Umsätzen erkennen."""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median

from ..db import now_iso, rows
from ..textnorm import normalize
from .schedule import APPROX_DAYS, PER_MONTH, add_months, occurrences

# Intervall → (Solltage, Toleranz in Tagen, Mindestzahl an Buchungen)
_PATTERNS = {
    "weekly": (7, 1, 6),
    "biweekly": (14, 2, 5),
    "monthly": (30.44, 5, 3),
    "bimonthly": (60.9, 8, 3),
    "quarterly": (91.3, 12, 3),
    "halfyearly": (182.6, 18, 2),
    "yearly": (365.25, 25, 2),
}
_CONTRACT_WORDS = ("dauerauftrag", "lastschrift", "gehalt", "lohn", "bezuege", "rente", "miete", "kindergeld")


def detect_interval(days: list[date]) -> str | None:
    """Intervall, wenn mindestens 75 % der Abstände passen."""
    gaps = [(b - a).days for a, b in zip(days, days[1:], strict=False) if (b - a).days > 2]
    if not gaps:
        return None
    middle = median(gaps)
    for name, (target, tolerance, minimum) in _PATTERNS.items():
        if len(days) < minimum or abs(middle - target) > tolerance:
            continue
        fitting = sum(abs(g - target) <= tolerance for g in gaps)
        if fitting / len(gaps) >= 0.75:
            return name
    return None


def _spread(amounts: list[int]) -> float:
    """Typische Abweichung vom Median, relativ (0 = immer gleich)."""
    middle = median(amounts)
    if not middle:
        return 1.0
    return median(abs(a - middle) for a in amounts) / abs(middle)


def _is_fixed(amounts: list[int]) -> bool:
    """Fester Betrag, auch wenn er sich zwischendurch einmal geändert hat (Preiserhöhung)."""
    recent = amounts[-7:]
    if _spread(recent) <= 0.02:
        return True
    unchanged = sum(abs(a - b) <= abs(a) * 0.01 for a, b in zip(recent, recent[1:], strict=False))
    return unchanged / (len(recent) - 1) >= 0.6


def _split_by_amount(group: list[sqlite3.Row]) -> list[list[sqlite3.Row]]:
    """Mehrere Verträge beim selben Anbieter trennen, wenn sich die Beträge klar in Stufen aufteilen."""
    ordered = sorted(group, key=lambda t: abs(t["amount_cents"]))
    clusters = [[ordered[0]]]
    for tx in ordered[1:]:
        previous = abs(clusters[-1][-1]["amount_cents"])
        if abs(tx["amount_cents"]) - previous > max(200, previous * 0.18):
            clusters.append([])
        clusters[-1].append(tx)
    return [sorted(c, key=lambda t: t["booking_date"]) for c in clusters]


def _main_amount_per_day(payments: list) -> list[tuple[str, int]]:
    """Je Tag nur die größte Zahlung: Sonderzahlungen neben dem Gehalt sollen den Betrag nicht verfälschen."""
    result: dict[str, int] = {}
    for payment in payments:
        day, amount = payment["booking_date"], payment["amount_cents"]
        if day not in result or abs(amount) > abs(result[day]):
            result[day] = amount
    return sorted(result.items())


def _analyse(group: list[sqlite3.Row], from_split: bool = False) -> dict | None:
    days = sorted({date.fromisoformat(t["booking_date"]) for t in group})
    interval = detect_interval(days)
    if interval is None or len(group) > len(days) * 1.3:
        return None
    amounts = [amount for _, amount in _main_amount_per_day(group)]
    spread = _spread(amounts)
    contract = any(t["creditor_id"] for t in group) or any(
        word in normalize(f"{t['booking_type']} {t['purpose']}") for t in group[-3:] for word in _CONTRACT_WORDS
    )
    # Ohne Vertragsmerkmale (z. B. Einkäufe) nur bei praktisch gleichem Betrag und genügend Buchungen,
    # sonst würden zufällig ähnliche Käufe als Vertrag gelten.
    if not contract and (spread > 0.02 or len(days) < (4 if from_split else 3)):
        return None
    if spread > 0.35:
        return None
    if interval in ("weekly", "biweekly") and spread > 0.05:
        return None
    fixed = _is_fixed(amounts)
    recent = amounts[-1] if fixed else round(median(amounts[-6:]))
    last = days[-1]
    if interval in ("weekly", "biweekly"):
        anchor = last
    else:
        # Üblicher Buchungstag statt des letzten, der wegen Wochenenden wandern kann.
        usual = round(median(d.day for d in days[-6:])) if interval == "monthly" else last.day
        anchor = min(
            (add_months(last, shift, usual) for shift in (-1, 0, 1)), key=lambda d: abs((d - last).days)
        )
    return {"interval": interval, "amount_cents": recent, "variable_amount": int(not fixed),
            "anchor_date": anchor.isoformat(), "last_seen": last.isoformat()}


def _group_key(tx: sqlite3.Row) -> str | None:
    direction = "in" if tx["amount_cents"] > 0 else "out"
    if tx["creditor_id"] and tx["mandate_ref"]:
        identity = f"{tx['creditor_id']}/{tx['mandate_ref']}"
    elif tx["counterparty_iban"]:
        identity = tx["counterparty_iban"]
    elif tx["counterparty_key"]:
        identity = tx["counterparty_key"]
    else:
        return None
    return f"{tx['account_id']}|{direction}|{identity}"


def refresh(conn: sqlite3.Connection, today: date | None = None) -> dict:
    """Verträge neu erkennen und Umsätze zuordnen. Vom Benutzer bestätigte Angaben bleiben erhalten."""
    today = today or date.today()
    conn.execute(
        "UPDATE transactions SET recurring_id = NULL WHERE recurring_id IN (SELECT id FROM recurring WHERE source = 'detected')"
    )
    _link_manual(conn)

    since = (today - timedelta(days=3 * 366)).isoformat()
    groups: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for tx in conn.execute(
        """SELECT t.*, p.account_id AS peer_account_id FROM transactions t
             LEFT JOIN transactions p ON p.id = t.transfer_peer_id
            WHERE t.booking_date >= ? AND t.excluded = 0 AND t.recurring_id IS NULL
              AND t.amount_cents <> 0 AND COALESCE(t.category_id, 0) NOT IN
                  (SELECT id FROM categories WHERE slug = 'card_settlement')
            ORDER BY t.booking_date, t.id""",
        (since,),
    ):
        key = _group_key(tx)
        if key:
            groups[key].append(tx)

    existing = {r["key"]: r for r in conn.execute("SELECT * FROM recurring WHERE key IS NOT NULL")}
    found: set[str] = set()
    created = 0
    for key, group in groups.items():
        for number, candidate in enumerate(_contracts_in(group)):
            members, info = candidate
            full_key = key if number == 0 else f"{key}#{number}"
            found.add(full_key)
            created += _store(conn, full_key, members, info, existing.get(full_key), today)

    # Nicht mehr erkannte Vorschläge verschwinden; bestätigte Verträge bleiben stehen.
    for key, row in existing.items():
        if key not in found and row["status"] == "suggested":
            conn.execute("DELETE FROM recurring WHERE id = ?", (row["id"],))
    return {"created": created, "total": len(found)}


def _contracts_in(group: list[sqlite3.Row]) -> list[tuple[list[sqlite3.Row], dict]]:
    info = _analyse(group)
    if info:
        return [(group, info)]
    result = []
    clusters = _split_by_amount(group)
    if len(clusters) > 1:
        for cluster in clusters:
            info = _analyse(cluster, from_split=True)
            if info:
                result.append((cluster, info))
    return result


def _is_over(last_seen: str, interval: str, today: date) -> bool:
    overdue_after = APPROX_DAYS[interval] * 1.35 + 7
    return (today - date.fromisoformat(last_seen)).days > overdue_after


def _store(conn: sqlite3.Connection, key: str, members: list[sqlite3.Row], info: dict,
           current: sqlite3.Row | None, today: date) -> int:
    latest = members[-1]
    over = _is_over(info["last_seen"], info["interval"], today)
    categories = Counter(t["category_id"] for t in members if t["category_id"])
    category_id = categories.most_common(1)[0][0] if categories else None
    peers = Counter(t["peer_account_id"] for t in members if t["peer_account_id"])
    counter_account = peers.most_common(1)[0][0] if peers else None
    created = 0
    if current is None:
        if over:
            return 0  # Längst Beendetes nicht mehr vorschlagen.
        recurring_id = conn.execute(
            """INSERT INTO recurring(key, name, account_id, counter_account_id, category_id, amount_cents,
                   variable_amount, interval, anchor_date, last_seen, status, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'suggested', 'detected', ?)""",
            (key, latest["counterparty"] or latest["purpose"][:60] or "Unbenannt", latest["account_id"],
             counter_account, category_id, info["amount_cents"], info["variable_amount"], info["interval"],
             info["anchor_date"], info["last_seen"], now_iso()),
        ).lastrowid
        created = 1
    else:
        recurring_id = current["id"]
        status = current["status"]
        if status in ("active", "suggested") and over:
            status = "ended"
        elif status == "ended" and not over:
            status = "active"
        conn.execute(
            """UPDATE recurring SET counter_account_id = ?,
                      interval = CASE WHEN amount_locked = 1 THEN interval ELSE ? END, anchor_date = ?, last_seen = ?,
                      variable_amount = ?, status = ?,
                      category_id = CASE WHEN amount_locked = 1 THEN category_id ELSE COALESCE(?, category_id) END,
                      amount_cents = CASE WHEN amount_locked = 1 THEN amount_cents ELSE ? END
                WHERE id = ?""",
            (counter_account, info["interval"], info["anchor_date"], info["last_seen"], info["variable_amount"],
             status, category_id, info["amount_cents"], recurring_id),
        )
        if current["status"] == "ignored":
            return 0  # Umsätze ignorierter Vorschläge zählen als normale, variable Ausgaben.
    conn.executemany(
        "UPDATE transactions SET recurring_id = ? WHERE id = ?", [(recurring_id, t["id"]) for t in members]
    )
    return created


def _link_manual(conn: sqlite3.Connection) -> None:
    """Umsätze zu selbst angelegten Verträgen über den Erkennungstext finden."""
    manual = conn.execute(
        "SELECT * FROM recurring WHERE source = 'manual' AND match_text <> '' AND status <> 'ignored'"
    ).fetchall()
    for contract in manual:
        needle = normalize(contract["match_text"])
        if not needle:
            continue
        conn.execute("UPDATE transactions SET recurring_id = NULL WHERE recurring_id = ?", (contract["id"],))
        query = "SELECT id, booking_date, counterparty, purpose FROM transactions WHERE recurring_id IS NULL AND "
        query += "amount_cents > 0" if contract["amount_cents"] > 0 else "amount_cents < 0"
        parameters: tuple = ()
        if contract["account_id"]:
            query += " AND account_id = ?"
            parameters = (contract["account_id"],)
        hits = [
            t for t in conn.execute(query, parameters).fetchall()
            if needle in normalize(f"{t['counterparty']} {t['purpose']}")
        ]
        conn.executemany(
            "UPDATE transactions SET recurring_id = ? WHERE id = ?", [(contract["id"], t["id"]) for t in hits]
        )
        last = max((t["booking_date"] for t in hits), default=None)
        conn.execute("UPDATE recurring SET last_seen = ? WHERE id = ?", (last, contract["id"]))


def upcoming(contract: dict | sqlite3.Row, today: date, end: date) -> list[date]:
    """Noch ausstehende Termine. Überfällige (z. B. wegen Wochenende) rutschen auf morgen."""
    interval = contract["interval"]
    anchor = date.fromisoformat(contract["anchor_date"])
    if contract["end_date"]:
        end = min(end, date.fromisoformat(contract["end_date"]))
    tomorrow = today + timedelta(days=1)
    if interval == "once":
        return [d for d in [anchor] if today < d <= end and not contract["last_seen"]]
    grace = min(10, round(APPROX_DAYS[interval] / 3))
    start = today - timedelta(days=grace) if contract["last_seen"] else tomorrow
    earliest = date.min
    if contract["last_seen"]:
        earliest = date.fromisoformat(contract["last_seen"]) + timedelta(days=round(APPROX_DAYS[interval] / 2))
    if contract["source"] == "manual":
        earliest = max(earliest, anchor)
    return [max(d, tomorrow) for d in occurrences(anchor, interval, start, end) if d >= earliest]


def list_contracts(conn: sqlite3.Connection, today: date | None = None) -> list[dict]:
    today = today or date.today()
    contracts = rows(conn.execute(
        """SELECT r.*, a.name AS account_name, ca.name AS counter_account_name, c.name AS category_name,
                  c.kind AS category_kind
             FROM recurring r
             LEFT JOIN accounts a ON a.id = r.account_id
             LEFT JOIN accounts ca ON ca.id = r.counter_account_id
             LEFT JOIN categories c ON c.id = r.category_id
            ORDER BY r.status = 'ended', r.status = 'ignored', ABS(r.amount_cents) DESC"""
    ))
    history: dict[int, list[dict]] = defaultdict(list)
    for tx in conn.execute(
        "SELECT recurring_id, booking_date, amount_cents FROM transactions WHERE recurring_id IS NOT NULL "
        "ORDER BY booking_date"
    ):
        history[tx["recurring_id"]].append(dict(tx))
    paying = {(c["account_id"], c["counter_account_id"]) for c in contracts if c["amount_cents"] < 0}
    for contract in contracts:
        payments = history.get(contract["id"], [])
        contract["payment_count"] = len(payments)
        # Umbuchungen zwischen eigenen Konten gibt es zweimal. Die empfangende Seite blendet die Oberfläche aus.
        contract["mirror"] = (contract["amount_cents"] > 0 and contract["counter_account_id"] is not None
                              and (contract["counter_account_id"], contract["account_id"]) in paying)
        if contract["interval"] == "once":
            contract["monthly_cents"] = 0
        else:
            contract["monthly_cents"] = round(contract["amount_cents"] * PER_MONTH[contract["interval"]])
        running = contract["status"] in ("active", "suggested")
        following = upcoming(contract, today, today + timedelta(days=400)) if running else []
        contract["next_date"] = following[0].isoformat() if following else None
        contract["price_change"] = None if contract["variable_amount"] else _price_change(payments)
    return contracts


def _price_change(payments: list[dict]) -> dict | None:
    """Letzte Preisänderung bei Verträgen mit festem Betrag."""
    amounts = _main_amount_per_day(payments)
    for (_, before), (day, after) in zip(reversed(amounts[:-1]), reversed(amounts[1:]), strict=False):
        if before != after:
            return {"date": day, "from_cents": before, "to_cents": after}
    return None
