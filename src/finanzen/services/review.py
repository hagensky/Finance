"""Rückfragen zur Kategorie: bündeln, beantworten, zurücknehmen. Dazu, was die Anwendung gelernt hat."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Callable

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso
from ..textnorm import counterparty_key, full_key
from .categorize import Categorizer, recategorize, reconsider
from .learning import Payee, payee_of, signature

# Wie eine Antwort weiterwirkt: "learn" fließt in die Erfahrung ein, ohne etwas festzulegen.
ALWAYS, ONCE, ASK, LEARN = "always", "once", "ask", "learn"
_KEPT_ANSWERS = 30
_STATE = ("category_id", "category_source", "category_reason", "review", "auto_signal", "auto_category_id", "confirmed_at", "learn")
_ANSWERS = "kind = 'answer' AND json_extract(changes, '$.copied') IS NULL"  # ohne das, was in der Liste der Umsätze übernommen wurde
_OPEN = """SELECT t.*, a.name AS account_name FROM transactions t JOIN accounts a ON a.id = t.account_id
            WHERE t.review <> 0 AND t.excluded = 0
              AND NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id)
            ORDER BY t.booking_date DESC, t.id DESC"""


# --- Von Hand zuordnen ------------------------------------------------------------------------------


def assign(conn: sqlite3.Connection, ids: list[int], category_id: int | None, learn: bool = True) -> None:
    """Kategorie von Hand setzen. Verlässt ein Umsatz die Umbuchungen, wird auch die Gegenbuchung gelöst."""
    row = conn.execute("SELECT kind FROM categories WHERE id = ?", (category_id,)).fetchone()
    chosen = ",".join("?" * len(ids))
    if not row or row["kind"] != "transfer":
        peers = [r[0] for r in conn.execute(
            f"SELECT transfer_peer_id FROM transactions WHERE id IN ({chosen}) AND transfer_peer_id IS NOT NULL", ids)]
        conn.execute(f"UPDATE transactions SET transfer_peer_id = NULL WHERE id IN ({chosen})", ids)
        for peer in peers:
            conn.execute(
                "UPDATE transactions SET transfer_peer_id = NULL, "
                "category_id = CASE WHEN category_source = 'transfer' THEN NULL ELSE category_id END, "
                "category_source = CASE WHEN category_source = 'transfer' THEN NULL ELSE category_source END WHERE id = ?",
                (peer,))
        recategorize(conn, peers)
    conn.execute(f"DELETE FROM transaction_splits WHERE transaction_id IN ({chosen})", ids)
    # Was die Anwendung zuvor entschieden hatte (auto_*), bleibt stehen: Daran misst sie, wie oft sie daneben lag.
    conn.execute(
        f"UPDATE transactions SET category_id = ?, category_source = ?, category_reason = '', review = 0, split_by_hand = 0, "
        f"confirmed_at = ?, learn = ? WHERE id IN ({chosen})",
        (category_id, "manual" if category_id is not None else None, now_iso() if category_id is not None else None, learn, *ids))
    if category_id is not None and learn:
        _drop_contradicted(conn, ids, category_id)


def _drop_contradicted(conn: sqlite3.Connection, ids: list[int], category_id: int) -> None:
    """„Immer so“ gilt nicht mehr, sobald der Benutzer bei demselben Empfänger etwas anderes wählt."""
    choices = {(r["payee_key"], r["incoming"]) for r in conn.execute(
        "SELECT payee_key, incoming FROM payee_choices WHERE mode = 'always' AND category_id <> ?", (category_id,))}
    if choices:
        for tx in conn.execute(f"SELECT * FROM transactions WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall():
            key = (payee_of(dict(tx)).key, int(tx["amount_cents"] > 0))
            if key in choices:
                conn.execute("DELETE FROM payee_choices WHERE payee_key = ? AND incoming = ?", key)


def similar(conn: sqlite3.Connection, tx_id: int) -> tuple[list[int], list[int]]:
    """Weitere Umsätze, für die eine neue Zuordnung ebenfalls gelten könnte. Der Benutzer entscheidet, ob sie es soll.

    Zuerst die desselben Empfängers mit demselben Zweck und die seiner Filialen, dann die übrigen desselben Empfängers.
    Auch von Hand oder durch eine Regel Zugeordnetes gehört dazu. Aufgeteiltes nicht, erkannte Umbuchungen nur, wenn sie welche bleiben.
    """
    tx = dict(conn.execute("SELECT t.*, c.kind AS category_kind FROM transactions t LEFT JOIN categories c ON c.id = t.category_id "
                           "WHERE t.id = ?", (tx_id,)).fetchone())
    payee = payee_of(tx)
    if not payee.key or tx["category_id"] is None:
        return [], []
    first, purpose = payee.key.split()[0], signature(tx, payee)
    categorizer = Categorizer(conn)
    same, others = [], []
    for row in conn.execute(
        """SELECT * FROM transactions t WHERE (amount_cents > 0) = ? AND id <> ? AND COALESCE(category_id, 0) <> ?
              AND (? = 'transfer' OR transfer_peer_id IS NULL AND COALESCE(category_source, '') <> 'transfer')
              AND NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id)""",
            (tx["amount_cents"] > 0, tx_id, tx["category_id"], tx["category_kind"])):
        other = payee_of(dict(row))
        if other.key == payee.key:
            if signature(dict(row), other) == purpose and (purpose or not payee.vague):
                same.append(row["id"])
            elif not payee.vague:
                others.append(row["id"])
        elif other.key.split()[:1] == [first] and row["category_source"] not in ("manual", "rule", "transfer"):
            decision = categorizer.by_experience(dict(row))
            if decision.signal == "branch" and decision.category_id == tx["category_id"]:
                same.append(row["id"])
    return same, others


def copy_to(conn: sqlite3.Connection, tx_id: int, ids: list[int]) -> int:
    """Zuordnung eines Umsatzes auf ausdrücklichen Wunsch für weitere übernehmen. Liefert die Nummer für `undo_answer`."""
    category_id = conn.execute("SELECT category_id FROM transactions WHERE id = ?", (tx_id,)).fetchone()[0]
    return _answer(conn, ids, category_id, None, None)[1]


# --- Fragen -----------------------------------------------------------------------------------------


def _groups(conn: sqlite3.Connection, ask: set[tuple[str, bool]]) -> list[list[dict]]:
    """Offene Umsätze, gebündelt nur bei demselben Empfänger und demselben Zweck: Auf eine Frage muss eine Kategorie passen.

    Ist der Empfänger unbekannt oder will der Benutzer jedes Mal gefragt werden, steht jeder Umsatz für sich.
    """
    groups: dict[tuple, list[dict]] = defaultdict(list)
    effect: Counter[tuple] = Counter()  # Summe je Empfänger
    for row in conn.execute(_OPEN):
        tx = dict(row)
        payee, incoming = payee_of(tx), tx["amount_cents"] > 0
        purpose = signature(tx, payee)
        if not payee.key or (payee.key, incoming) in ask or payee.vague and not purpose:
            purpose = f"#{tx['id']}"
        whose = (tx["review"], incoming, payee.key, purpose if payee.vague else "")
        groups[whose, purpose].append(tx)
        effect[whose] += abs(tx["amount_cents"])
    # Neue Umsätze zuerst, darin die mit der größten Wirkung. Fragen zum selben Empfänger folgen aufeinander.
    order = {key: (key[0][0], -effect[key[0]], key[0], -sum(abs(t["amount_cents"]) for t in group), -group[0]["id"])
             for key, group in groups.items()}
    return [groups[key] for key in sorted(groups, key=order.get)]


def _asked_each_time(conn: sqlite3.Connection) -> set[tuple[str, bool]]:
    return {(r["payee_key"], bool(r["incoming"])) for r in conn.execute("SELECT * FROM payee_choices WHERE mode = 'ask'")}


def open_count(conn: sqlite3.Connection) -> dict:
    """Offene Fragen zu neuen Umsätzen."""
    groups = [g for g in _groups(conn, _asked_each_time(conn)) if g[0]["review"] == 1]
    return {"questions": len(groups), "transactions": sum(len(g) for g in groups)}


def questions(conn: sqlite3.Connection, limit: int = 100, propose: Callable[[list[dict]], dict] | None = None) -> dict:
    """Offene Fragen. `propose` schlägt eine neue Kategorie vor, falls keine passt."""
    ask = _asked_each_time(conn)
    groups = _groups(conn, ask)
    names = {r["id"]: dict(r) for r in conn.execute(
        "SELECT c.id, c.name, p.name AS parent_name FROM categories c LEFT JOIN categories p ON p.id = c.parent_id")}
    categorizer = Categorizer(conn)
    waiting = Counter((payee_of(t).key, t["amount_cents"] > 0) for g in groups for t in g)
    items = []
    for group in groups[:limit]:
        newest = group[0]
        payee, incoming, older = payee_of(newest), newest["amount_cents"] > 0, newest["review"] == 2
        purpose, varied, each_time = signature(newest, payee), categorizer.memory.varied(newest), (payee.key, incoming) in ask
        offers = {h.category_id: h.reason for h in categorizer.suggestions(newest)}
        if older and newest["category_id"]:
            offers = {newest["category_id"]: "Bisherige Zuordnung", **{c: r for c, r in offers.items() if c != newest["category_id"]}}
        items.append({
            "ids": [t["id"] for t in group], "name": payee.name, "incoming": incoming, "older": older,
            "total_cents": sum(t["amount_cents"] for t in group), "first_date": group[-1]["booking_date"], "last_date": newest["booking_date"],
            "transactions": [{k: t[k] for k in ("id", "booking_date", "amount_cents", "counterparty", "purpose", "merchant_items", "account_name")} for t in group],
            "modes": _modes(payee, purpose, varied, each_time), "by_purpose": bool(purpose), "varied": varied, "each_time": each_time,
            "others": 0 if payee.vague else waiting[payee.key, incoming] - len(group),
            "suggestions": [{**names[c], "reason": r} for c, r in list(offers.items())[:3]],
            "new_category": propose(group) if propose else None,
        })
    return {
        "questions": items,
        "new_count": sum(g[0]["review"] == 1 for g in groups),
        "older_count": sum(g[0]["review"] == 2 for g in groups),
        "statistics": statistics(conn),
        "undo": conn.execute(f"SELECT EXISTS (SELECT 1 FROM assignment_log WHERE {_ANSWERS})").fetchone()[0] == 1,
    }


def _modes(payee: Payee, purpose: str, varied: bool, each_time: bool) -> list[str]:
    """Wie die Antwort weiterwirken kann, das Naheliegende zuerst."""
    if payee.vague or not payee.key:
        return [LEARN, ONCE] if purpose else [ONCE]
    modes = [LEARN, ALWAYS, ONCE, ASK] if purpose or varied or each_time else [ALWAYS, ONCE, ASK]
    return sorted(modes, key=lambda m: m != ASK) if each_time else modes


def statistics(conn: sqlite3.Connection) -> dict:
    """Wie oft der Benutzer eine Entscheidung geändert hat, die ohne Rückfrage fiel."""
    row = conn.execute("""SELECT COUNT(*) AS assigned, COALESCE(SUM(category_id <> auto_category_id), 0) AS changed
                            FROM transactions WHERE auto_category_id IS NOT NULL AND category_id IS NOT NULL""").fetchone()
    return dict(row)


# --- Antworten --------------------------------------------------------------------------------------


def states(conn: sqlite3.Connection, ids: list[int]) -> dict[int, list]:
    return {r["id"]: [r[c] for c in _STATE] for i in ids
            for r in conn.execute(f"SELECT id, {', '.join(_STATE)} FROM transactions WHERE id = ?", (i,))}


def answer(conn: sqlite3.Connection, ids: list[int], category_id: int, mode: str, created: int | None = None) -> int:
    """Frage beantworten. Liefert, wie viele weitere Umsätze sich dadurch geklärt haben.

    `created`: eigens dafür angelegte Kategorie, die beim Zurücknehmen wieder verschwindet.
    """
    return _answer(conn, ids, category_id, mode, created)[0]


def _answer(conn: sqlite3.Connection, ids: list[int], category_id: int, mode: str | None, created: int | None) -> tuple[int, int]:
    """Zuordnen und den Stand davor festhalten. Ohne `mode` bleibt, was zum Empfänger festgelegt ist, solange es nicht widerspricht."""
    affected = list({*ids, *(r[0] for r in conn.execute("SELECT id FROM transactions WHERE review <> 0"))})
    before = states(conn, affected)
    payees = {(p.key, int(tx["amount_cents"] > 0)): p.name for i in ids
              for tx in conn.execute("SELECT * FROM transactions WHERE id = ?", (i,)) if (p := payee_of(dict(tx))).key and not p.vague}
    choices = [dict(r) for key in payees for r in conn.execute("SELECT * FROM payee_choices WHERE payee_key = ? AND incoming = ?", key)]
    assign(conn, ids, category_id, learn=mode != ONCE)
    if mode not in (ONCE, None):
        for (key, incoming), name in payees.items():
            set_choice(conn, key, incoming, name, mode, category_id)
    cleared = reconsider(conn)
    after = states(conn, affected)
    log_id = log(conn, "answer", None, {
        "transactions": [[i, before[i], after[i]] for i in affected if before[i] != after[i]],
        "payees": [[*key] for key in payees], "choices": choices, "created": created,
        **({"copied": True} if mode is None else {})})
    conn.execute("DELETE FROM assignment_log WHERE kind = 'answer' AND id NOT IN "
                 "(SELECT id FROM assignment_log WHERE kind = 'answer' ORDER BY id DESC LIMIT ?)", (_KEPT_ANSWERS,))
    return len([i for i in cleared if i not in ids]), log_id


def log(conn: sqlite3.Connection, kind: str, category_id: int | None, changes: dict) -> int:
    return conn.execute("INSERT INTO assignment_log(kind, category_id, changes, created_at) VALUES (?, ?, ?, ?)",
                        (kind, category_id, json.dumps(changes), now_iso())).lastrowid


def restore(conn: sqlite3.Connection, transactions: list) -> int:
    """Frühere Zuordnung zurückholen, außer der Umsatz wurde seitdem noch einmal geändert."""
    count = 0
    present = {r[0] for r in conn.execute("SELECT id FROM categories")}
    current = states(conn, [t[0] for t in transactions])
    for tx_id, before, after in transactions:
        if current.get(tx_id) == after:
            values = dict(zip(_STATE, before, strict=True))
            if values["category_id"] is not None and values["category_id"] not in present:
                values |= {"category_id": None, "category_source": None, "category_reason": ""}
            if values["auto_category_id"] not in present:
                values["auto_category_id"] = None
            conn.execute(f"UPDATE transactions SET {', '.join(f'{c} = :{c}' for c in _STATE)} WHERE id = :id", {**values, "id": tx_id})
            count += 1
    return count


def undo_answer(conn: sqlite3.Connection, copy_id: int | None = None) -> dict | None:
    """Die letzte Antwort zurücknehmen und liefern, was sie geändert hatte. Mehrmals aufgerufen auch die davor.

    Mit `copy_id` stattdessen das, was `copy_to` übernommen hat.
    """
    row = conn.execute(f"SELECT * FROM assignment_log WHERE {_ANSWERS} ORDER BY id DESC LIMIT 1" if copy_id is None else
                       "SELECT * FROM assignment_log WHERE id = :id AND json_extract(changes, '$.copied')", {"id": copy_id}).fetchone()
    if row is None:
        return None
    changes = json.loads(row["changes"])
    restore(conn, changes["transactions"])
    payees = {(key, incoming) for key, incoming in changes["payees"]}
    if changes.get("short_keys"):  # Antwort aus einer früheren Version
        payees = {(r["payee_key"], r["incoming"]) for r in conn.execute("SELECT payee_key, incoming FROM payee_choices")
                  if (counterparty_key(r["payee_key"]), r["incoming"]) in payees}
        changes["choices"] = [{**c, "payee_key": full_key(c["name"]) or c["payee_key"]} for c in changes["choices"]]
    conn.executemany("DELETE FROM payee_choices WHERE payee_key = ? AND incoming = ?", payees)
    for choice in changes["choices"]:
        conn.execute("INSERT OR IGNORE INTO payee_choices(payee_key, incoming, name, mode, category_id, created_at) "
                     "SELECT :payee_key, :incoming, :name, :mode, :category_id, :created_at "
                     "WHERE :category_id IS NULL OR EXISTS (SELECT 1 FROM categories WHERE id = :category_id)", choice)
    conn.execute("DELETE FROM assignment_log WHERE id = ?", (row["id"],))
    return changes


def show_older(conn: sqlite3.Connection, active: bool) -> int:
    """Ältere automatische Zuordnungen freiwillig durchgehen: nur die, bei denen die Anwendung heute zweifelt oder anders entschiede.

    Liefert die Zahl solcher Umsätze.
    """
    conn.execute("UPDATE transactions SET review = 0 WHERE review = 2")
    if not active:
        return 0
    categorizer = Categorizer(conn)
    doubtful = []
    for row in conn.execute(
        """SELECT * FROM transactions t WHERE review = 0 AND excluded = 0 AND transfer_peer_id IS NULL
              AND COALESCE(category_source, '') NOT IN ('manual', 'rule', 'transfer')
              AND NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id)"""):
        decision = categorizer.by_experience(dict(row))
        if not decision.sure or decision.category_id != row["category_id"]:
            doubtful.append((row["id"],))
    conn.executemany("UPDATE transactions SET review = 2 WHERE id = ?", doubtful)
    return len(doubtful)


# --- Gelerntes --------------------------------------------------------------------------------------


def _taught(conn: sqlite3.Connection) -> dict[tuple[str, int], list[dict]]:
    result: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for row in conn.execute("SELECT * FROM transactions WHERE category_source = 'manual' AND category_id IS NOT NULL AND learn = 1 "
                            "ORDER BY COALESCE(confirmed_at, booking_date), id"):
        payee = payee_of(dict(row))
        if payee.key:
            result[payee.key, int(row["amount_cents"] > 0)].append({"id": row["id"], "name": payee.name, "category_id": row["category_id"]})
    return result


def learned(conn: sqlite3.Connection) -> list[dict]:
    """Je Empfänger, was die Anwendung aus den Zuordnungen des Benutzers weiß."""
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}
    choices = {(r["payee_key"], r["incoming"]): dict(r) for r in conn.execute("SELECT * FROM payee_choices")}
    taught = _taught(conn)
    result = []
    for key in {*taught, *choices}:
        votes, choice = taught.get(key, []), choices.get(key)
        counted = Counter(v["category_id"] for v in votes)
        ranked = [c for c, _ in counted.most_common()]
        if choice and choice["category_id"]:
            ranked = [choice["category_id"], *(c for c in ranked if c != choice["category_id"])]
        result.append({"payee_key": key[0], "incoming": bool(key[1]), "name": votes[-1]["name"] if votes else choice["name"],
                       "count": len(votes), "categories": [{"id": c, "name": names[c], "count": counted[c]} for c in ranked],
                       "mode": choice["mode"] if choice else LEARN})
    return sorted(result, key=lambda e: (e["name"].casefold(), e["incoming"]))


def set_choice(conn: sqlite3.Connection, payee_key: str, incoming: int, name: str, mode: str, category_id: int | None) -> None:
    """Vorgehen bei einem Empfänger festlegen: immer dieselbe Kategorie, jedes Mal fragen oder ("learn") nach Erfahrung."""
    conn.execute("DELETE FROM payee_choices WHERE payee_key = ? AND incoming = ?", (payee_key, int(incoming)))
    if mode in (ALWAYS, ASK):
        conn.execute("INSERT INTO payee_choices(payee_key, incoming, name, mode, category_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (payee_key, int(incoming), name, mode, category_id if mode == ALWAYS else None, now_iso()))


def forget(conn: sqlite3.Connection, payee_key: str, incoming: bool) -> None:
    """Aus den bisherigen Zuordnungen bei diesem Empfänger nichts mehr ableiten. Die Zuordnungen selbst bleiben."""
    conn.executemany("UPDATE transactions SET learn = 0 WHERE id = ?", [(v["id"],) for v in _taught(conn).get((payee_key, int(incoming)), [])])
    conn.execute("DELETE FROM payee_choices WHERE payee_key = ? AND incoming = ?", (payee_key, int(incoming)))
