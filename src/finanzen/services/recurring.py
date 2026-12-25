"""Wiederkehrende Zahlungen (Verträge, Gehalt, Daueraufträge) aus den Umsätzen erkennen."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

from sqlcipher3 import dbapi2 as sqlite3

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
    if fixed and len(amounts) > 2 and amounts[-1] > amounts[-2] * 1.1 > 0:
        # Einmal deutlich mehr Geld ist eher eine Sonderzahlung. Eine Gehaltserhöhung bestätigt erst die nächste Zahlung.
        recent = amounts[-2]
    last = days[-1]
    if interval in ("weekly", "biweekly"):
        anchor = last
    else:
        # Üblicher Buchungstag statt des letzten, der wegen Wochenenden wandern kann.
        usual = _usual_day(days[-6:]) if interval == "monthly" else last.day
        anchor = min(
            (add_months(last, shift, usual) for shift in (-1, 0, 1)), key=lambda d: abs((d - last).days)
        )
        if anchor.day != usual:
            # Aus dem 31. würde in einem kurzen Monat dauerhaft der 30. Der Monat davor ist lang genug.
            anchor = add_months(anchor, -1, usual)
    return {"interval": interval, "amount_cents": recent, "variable_amount": int(not fixed),
            "anchor_date": anchor.isoformat(), "last_seen": last.isoformat()}


def _usual_day(days: list[date]) -> int:
    """Üblicher Tag im Monat (31 = Monatsletzter).

    Zahlungen zum Monatsende rutschen an Wochenenden in den nächsten Monat. Der 31. und der 1. liegen dann
    einen Tag auseinander, nicht dreißig. Gesucht ist deshalb der Tag, von dem alle am wenigsten abweichen.
    """
    if not (any(d.day <= 5 for d in days) and any(d.day >= 25 for d in days)):
        return round(median(d.day for d in days))

    def deviation(usual: int) -> int:
        shifts = [min(((d - add_months(d, month, usual)).days for month in (-1, 0, 1)), key=abs) for d in days]
        # Verschoben wird immer in dieselbe Richtung, also nie mal nach vorn und mal nach hinten.
        mixed = min(sum(s > 0 for s in shifts), sum(s < 0 for s in shifts))
        return sum(map(abs, shifts)) + 2 * mixed

    return min(range(1, 32), key=deviation)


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
    return f"{tx['account_id']}|{direction}|{identity.replace('#', '')}"  # „#“ trennt die laufende Nummer ab


@dataclass
class _Candidate:
    """Aus den Umsätzen erkannter Vertrag, noch ohne Bezug zu einem gespeicherten."""

    key: str  # Konto, Richtung und Gegenseite; mehrere Verträge beim selben Anbieter teilen sich den Schlüssel
    members: list[sqlite3.Row]
    info: dict


def refresh(conn: sqlite3.Connection, today: date | None = None) -> dict:
    """Verträge neu erkennen und Umsätze zuordnen. Vom Benutzer bestätigte Angaben bleiben erhalten."""
    today = today or date.today()
    previous = {r["id"]: r["recurring_id"] for r in conn.execute(
        "SELECT id, recurring_id FROM transactions WHERE recurring_id IS NOT NULL")}
    conn.execute("UPDATE transactions SET recurring_id = NULL WHERE recurring_id IS NOT NULL")
    conn.execute("UPDATE recurring SET last_seen = NULL WHERE source = 'manual'")
    existing = {r["id"]: r for r in conn.execute("SELECT * FROM recurring WHERE source = 'detected'")}
    confirmed = {i for i, row in existing.items() if row["status"] == "active"}
    open_manual = _link_manual(conn, {tx_id for tx_id, i in previous.items() if i in confirmed})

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
    candidates = [_Candidate(key, members, info) for key, group in groups.items() for members, info in _contracts_in(group)]

    known = _match_known(candidates, list(existing.values()), previous)
    keys = {r["key"] for r in existing.values()}
    found: set[int] = set()
    created = 0
    for index, candidate in enumerate(candidates):
        current = existing.get(known.get(index))
        if current is None or current["status"] != "active":
            manual = next((m for m in open_manual if _is_same_contract(m, candidate)), None)
            if manual:
                open_manual.remove(manual)
                _assign(conn, manual["id"], candidate.members)
                continue
        key = current["key"] if current else None
        if key is None or key.split("#")[0] != candidate.key:
            key = _free_key(candidate.key, keys)
            keys.add(key)
        recurring_id, is_new = _store(conn, key, candidate, current, today)
        found.add(recurring_id)
        created += is_new

    # Kommt nach dem Beenden doch wieder eine Zahlung, läuft auch ein selbst angelegter Vertrag weiter.
    conn.execute("UPDATE recurring SET status = 'active', ended_on = NULL "
                 "WHERE source = 'manual' AND status = 'ended' AND last_seen > ended_on")
    # Nicht mehr erkannte Vorschläge verschwinden; bestätigte Verträge bleiben stehen, außer ein selbst
    # angelegter hat ihre Umsätze übernommen. Sonst zählten im Forecast beide.
    taken_over = {previous.get(r["id"]): r["recurring_id"] for r in conn.execute(
        "SELECT id, recurring_id FROM transactions WHERE recurring_id IN (SELECT id FROM recurring WHERE source = 'manual') "
        "ORDER BY booking_date, id")}
    for recurring_id, row in existing.items():
        if recurring_id in found:
            continue
        if row["status"] in ("suggested", "active") and recurring_id in taken_over:
            # Was dazu vorgemerkt war, gilt für den neuen Vertrag weiter, außer für ihn ist selbst etwas vorgemerkt.
            conn.execute("UPDATE OR IGNORE savings_plans SET recurring_id = ? WHERE recurring_id = ?", (taken_over[recurring_id], recurring_id))
            conn.execute("DELETE FROM savings_plans WHERE recurring_id = ?", (recurring_id,))
        if row["status"] == "suggested":
            conn.execute("DELETE FROM recurring WHERE id = ?", (recurring_id,))
        elif row["status"] == "active" and recurring_id in taken_over:
            conn.execute("UPDATE recurring SET status = 'ended' WHERE id = ?", (recurring_id,))
    return {"created": created, "total": len(found)}


def _match_known(candidates: list[_Candidate], existing: list[sqlite3.Row], previous: dict[int, int]) -> dict[int, int]:
    """Erkannte Verträge den gespeicherten zuordnen: Position des Kandidaten → ID.

    Entscheidend sind die gemeinsamen Umsätze, dann der Betrag. Die Reihenfolge zählt nicht, denn sie ändert
    sich, sobald beim selben Anbieter ein Vertrag dazukommt.
    """
    by_key: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in existing:
        by_key[row["key"].split("#")[0]].append(row)
    by_id = {row["id"]: row for row in existing}
    pairs = []
    for index, candidate in enumerate(candidates):
        shared = Counter(previous[t["id"]] for t in candidate.members if previous.get(t["id"]) in by_id)
        for recurring_id in {row["id"] for row in by_key[candidate.key]} | set(shared):
            before, now = abs(by_id[recurring_id]["amount_cents"]), abs(candidate.info["amount_cents"])
            difference = abs(before - now) / max(before, now, 1)
            # Ohne gemeinsame Umsätze (etwa bei ausgeblendeten Vorschlägen) muss der Betrag ungefähr passen.
            if shared[recurring_id] or difference <= 0.35:
                pairs.append((-shared[recurring_id], difference, index, recurring_id))
    result: dict[int, int] = {}
    for _, _, index, recurring_id in sorted(pairs):
        if index not in result and recurring_id not in result.values():
            result[index] = recurring_id
    return result


def _free_key(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    number = 1
    while f"{base}#{number}" in taken:
        number += 1
    return f"{base}#{number}"


def _is_same_contract(manual: sqlite3.Row, candidate: _Candidate) -> bool:
    """Beschreibt ein selbst angelegter Vertrag diese Zahlungen? Turnus, Betrag, Konto und Termin müssen passen."""
    info = candidate.info
    if manual["interval"] != info["interval"] or not _similar_amount(manual["amount_cents"], info["amount_cents"]):
        return False
    if manual["account_id"] not in (None, candidate.members[-1]["account_id"]):
        return False
    tolerance = timedelta(days=_PATTERNS[info["interval"]][1])
    day = date.fromisoformat(info["anchor_date"])
    anchor = date.fromisoformat(manual["anchor_date"])
    return any(True for _ in occurrences(anchor, manual["interval"], day - tolerance, day + tolerance))


def _similar_amount(a: int, b: int) -> bool:
    return (a > 0) == (b > 0) and abs(a - b) <= abs(a) * 0.05


def _assign(conn: sqlite3.Connection, recurring_id: int, members: list[sqlite3.Row]) -> None:
    conn.executemany("UPDATE transactions SET recurring_id = ? WHERE id = ?", [(recurring_id, t["id"]) for t in members])
    conn.execute("UPDATE recurring SET last_seen = ? WHERE id = ?",
                 (max(t["booking_date"] for t in members), recurring_id))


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


def _status(current: sqlite3.Row, last_seen: str, over: bool) -> tuple[str, str | None]:
    """(Status, von Hand beendet am) nach neuen Umsätzen."""
    status, ended_on = current["status"], current["ended_on"]
    if status == "ended" and ended_on and last_seen <= ended_on:
        return status, ended_on  # Von Hand beendet, seither kam keine Zahlung mehr.
    if status == "ended" and not over:
        return "active", None
    if status in ("active", "suggested") and over:
        return "ended", None
    return status, ended_on


def _store(conn: sqlite3.Connection, key: str, candidate: _Candidate, current: sqlite3.Row | None,
           today: date) -> tuple[int | None, int]:
    """Vertrag anlegen oder aktualisieren. Liefert (ID, 1 falls neu)."""
    members, info = candidate.members, candidate.info
    latest = members[-1]
    over = _is_over(info["last_seen"], info["interval"], today)
    categories = Counter(t["category_id"] for t in members if t["category_id"])
    category_id = categories.most_common(1)[0][0] if categories else None
    peers = Counter(t["peer_account_id"] for t in members if t["peer_account_id"])
    counter_account = peers.most_common(1)[0][0] if peers else None
    if current is None:
        if over:
            return None, 0  # Längst Beendetes nicht mehr vorschlagen.
        recurring_id = conn.execute(
            """INSERT INTO recurring(key, name, account_id, counter_account_id, category_id, amount_cents,
                   variable_amount, interval, anchor_date, status, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'suggested', 'detected', ?)""",
            (key, latest["counterparty"] or latest["purpose"][:60] or "Unbenannt", latest["account_id"],
             counter_account, category_id, info["amount_cents"], info["variable_amount"], info["interval"],
             info["anchor_date"], now_iso()),
        ).lastrowid
    else:
        recurring_id = current["id"]
        status, ended_on = _status(current, info["last_seen"], over)
        conn.execute(
            """UPDATE recurring SET key = ?, counter_account_id = ?,
                      interval = CASE WHEN amount_locked = 1 THEN interval ELSE ? END, anchor_date = ?, last_seen = ?,
                      variable_amount = ?, status = ?, ended_on = ?,
                      category_id = CASE WHEN amount_locked = 1 THEN category_id ELSE COALESCE(?, category_id) END,
                      amount_cents = CASE WHEN amount_locked = 1 THEN amount_cents ELSE ? END
                WHERE id = ?""",
            (key, counter_account, info["interval"], info["anchor_date"], info["last_seen"], info["variable_amount"],
             status, ended_on, category_id, info["amount_cents"], recurring_id),
        )
        if current["status"] == "ignored":
            return recurring_id, 0  # Umsätze ignorierter Vorschläge zählen als normale, variable Ausgaben.
    _assign(conn, recurring_id, members)
    return recurring_id, int(current is None)


def _link_manual(conn: sqlite3.Connection, confirmed: set[int]) -> list[sqlite3.Row]:
    """Umsätze zu selbst angelegten Verträgen finden: über den Erkennungstext, sonst über Name und Betrag.

    `confirmed`: Umsätze bestätigter Verträge. Name und Betrag allein genügen nicht, um sie dort wegzunehmen.
    Liefert die Verträge ohne Erkennungstext, zu denen es so noch keine Umsätze gibt.
    """
    unmatched = []
    for contract in conn.execute(
        "SELECT * FROM recurring WHERE source = 'manual' AND status <> 'ignored' ORDER BY id"
    ).fetchall():
        needle = normalize(contract["match_text"])
        if not needle and contract["interval"] == "once":
            continue
        words = [w for w in normalize(contract["name"]).split() if len(w) >= 4]
        query = "SELECT id, booking_date, amount_cents, counterparty, purpose FROM transactions WHERE recurring_id IS NULL AND "
        query += "amount_cents > 0" if contract["amount_cents"] > 0 else "amount_cents < 0"
        parameters: tuple = ()
        if contract["account_id"]:
            query += " AND account_id = ?"
            parameters = (contract["account_id"],)

        def belongs(tx: sqlite3.Row, contract=contract, needle=needle, words=words) -> bool:
            text = normalize(f"{tx['counterparty']} {tx['purpose']}")
            if needle:
                return needle in text
            return tx["id"] not in confirmed and _similar_amount(contract["amount_cents"], tx["amount_cents"]) and any(w in text for w in words)

        hits = [t for t in conn.execute(query, parameters).fetchall() if belongs(t)]
        if hits:
            _assign(conn, contract["id"], hits)
        elif not needle:
            unmatched.append(contract)
    return unmatched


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
        if contract["end_date"] and contract["end_date"] < today.isoformat() and contract["status"] in ("active", "suggested"):
            contract["status"] = "ended"
        payments = history.get(contract["id"], [])
        contract["payment_count"] = len(payments)
        contract["first_date"] = payments[0]["booking_date"] if payments else None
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
