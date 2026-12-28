"""Kategorien anlegen und löschen, auch selbsttätig: Fehlt für mehrere ähnliche Umsätze eine gebräuchliche Kategorie, entsteht sie.

Vorher wird geprüft, ob eine vorhandene gemeint ist. Was der Benutzer ablehnt, umbenennt oder löscht, kommt nicht wieder.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from sqlcipher3 import dbapi2 as sqlite3

from ..db import get_setting, rows
from ..textnorm import normalize
from ..usual import SYNONYMS, USUAL, Usual, name_words, own_match, same
from . import review
from .categorize import CLEARED, Decision, match_keywords, recategorize, save
from .learning import payee_of

ENOUGH = 3  # so viele ähnliche Umsätze braucht eine neue Kategorie
ASK_FIRST = "new_categories_ask_first"


class Duplicate(ValueError):
    """Diese Kategorie gibt es schon."""


# --- Gleiche und ähnliche Namen ---------------------------------------------------------------------


def like(conn: sqlite3.Connection, name: str, kind: str = "expense") -> dict | None:
    """Vorhandene Kategorie, die mit diesem Namen gemeint sein dürfte: „Fortbildung“ → „Weiterbildung & Bücher“."""
    present = _all(conn, kind)
    wanted = name_words(name)
    if not wanted:
        return None
    by_slug = {c["slug"]: c for c in present if c["slug"]}
    found = next((c for c in present if same(c["name"], name)), None)
    if found is None and kind == "expense":
        found = next((by_slug[slug] for slug, words in SYNONYMS.items() if slug in by_slug and any(w in words for w in wanted)), None)
        found = found or next((by_slug[e.slug] for e in USUAL if e.slug in by_slug and e.pattern.search(normalize(name))), None)
        found = found or by_slug.get(match_keywords(name, "", -1))
    if found is None:
        found = next((c for c in present if set(wanted) <= set(name_words(c["name"]))), None)
    return {**{k: found[k] for k in ("id", "name", "parent_name")}, "same": same(found["name"], name)} if found else None


def _all(conn: sqlite3.Connection, kind: str) -> list[dict]:
    return rows(conn.execute("SELECT c.*, p.name AS parent_name FROM categories c LEFT JOIN categories p ON p.id = c.parent_id "
                             "WHERE c.kind = ? ORDER BY c.sort_order, c.id", (kind,)))


# --- Anlegen und löschen ----------------------------------------------------------------------------


def create(conn: sqlite3.Connection, name: str, parent_id: int | None, kind: str, slug: str | None = None) -> int:
    order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM categories WHERE id = ? OR parent_id = ? OR (? IS NULL AND kind = ?)",
        (parent_id, parent_id, parent_id, kind)).fetchone()[0]
    return conn.execute("INSERT INTO categories(slug, name, parent_id, kind, sort_order) VALUES (?, ?, ?, ?, ?)",
                        (slug, name, parent_id, kind, order)).lastrowid


def reject(conn: sqlite3.Connection, name: str, slug: str | None = None) -> None:
    """Diese Kategorie nicht mehr von selbst anlegen oder vorschlagen."""
    slugs = [e.slug for e in USUAL if same(e.name, name)]
    conn.executemany("INSERT OR IGNORE INTO category_rejections(key) VALUES (?)", [(k,) for k in {normalize(name), slug or "", *slugs} - {""}])


def remove(conn: sqlite3.Connection, category_id: int, unwanted: bool = True) -> None:
    """Kategorie löschen. Ihre Umsätze sind danach ohne Kategorie. `unwanted`: Sie soll auch nicht wiederkommen."""
    if unwanted:
        for category in conn.execute("SELECT slug, name FROM categories WHERE id = ? OR parent_id = ?", (category_id, category_id)).fetchall():
            reject(conn, category["name"], category["slug"])
    conn.execute(f"UPDATE transactions SET category_source = NULL, {CLEARED} WHERE category_id = ? OR category_id IN "
                 "(SELECT id FROM categories WHERE parent_id = ?)", (category_id, category_id))
    conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))


def create_for(conn: sqlite3.Connection, transaction_ids: list[int], name: str, parent_id: int | None, mode: str) -> tuple[int, int]:
    """Frage mit einer neuen Kategorie beantworten. Liefert (Kategorie, Zahl der dadurch geklärten weiteren Umsätze)."""
    parent = conn.execute("SELECT kind FROM categories WHERE id = ?", (parent_id,)).fetchone()
    incoming = conn.execute("SELECT amount_cents > 0 FROM transactions WHERE id = ?", (transaction_ids[0],)).fetchone()[0]
    kind = parent["kind"] if parent else "income" if incoming else "expense"
    if existing := next((c for c in _all(conn, kind) if same(c["name"], name)), None):
        raise Duplicate(f"Es gibt schon die Kategorie „{existing['name']}“.")
    taken = {r[0] for r in conn.execute("SELECT slug FROM categories WHERE slug IS NOT NULL")}
    slug = next((e.slug for e in USUAL if same(e.name, name) and e.slug not in taken), None) if kind == "expense" else None
    category_id = create(conn, name.strip(), parent_id, kind, slug)
    return category_id, review.answer(conn, transaction_ids, category_id, mode, created=category_id)


# --- Von selbst anlegen -----------------------------------------------------------------------------


def _missing(conn: sqlite3.Connection) -> list[tuple[Usual, int]]:
    """Gebräuchliche Kategorien, die es noch nicht gibt und die nicht abgelehnt sind, mit ihrer Hauptkategorie."""
    present = _all(conn, "expense")
    mains = {c["slug"]: c["id"] for c in present if c["slug"] and c["parent_id"] is None}
    slugs = {c["slug"] for c in present}
    rejected = {r[0] for r in conn.execute("SELECT key FROM category_rejections")}
    return [(entry, mains[entry.parent]) for entry in USUAL
            if entry.parent in mains and entry.slug not in slugs and entry.slug not in rejected
            and not any(same(entry.name, key) for key in rejected) and not own_match(entry, present)]


def create_obvious(conn: sqlite3.Connection) -> list[int]:
    """Gebräuchliche Unterkategorien anlegen, für die es mehrere eindeutige Umsätze ohne passende Kategorie gibt."""
    if get_setting(conn, ASK_FIRST) == "1":
        return []
    missing = _missing(conn)
    if not missing:
        return []
    loose = [dict(r) for r in conn.execute(
        """SELECT * FROM transactions t WHERE amount_cents < 0 AND excluded = 0 AND transfer_peer_id IS NULL
              AND (category_id IS NULL OR category_id = (SELECT id FROM categories WHERE slug = 'other_expense'))
              AND COALESCE(category_source, '') NOT IN ('manual', 'rule', 'transfer')
              AND NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id) ORDER BY id""")]
    texts = [(tx, payee_of(tx), normalize(payee_of(tx).name), normalize(tx["purpose"])) for tx in loose]
    created = []
    for entry, parent_id in missing:
        pattern = entry.pattern
        hits = []
        for tx, payee, name, purpose in texts:
            if (found := pattern.search(name)) or payee.key and (found := pattern.search(purpose)) and all(
                    pattern.search(p) for _, other, _, p in texts if other.key == payee.key):
                hits.append((tx, found[0]))
        if len(hits) < ENOUGH:
            continue
        ids = [tx["id"] for tx, _ in hits]
        category_id = create(conn, entry.name, parent_id, "expense", entry.slug)
        before = review.states(conn, ids)
        for tx, word in hits:
            save(conn, tx["id"], Decision(category_id, "keyword", f"Bekanntes Stichwort „{word}“", "keyword"))
        after = review.states(conn, ids)
        review.log(conn, "category", category_id, {"transactions": [[i, before[i], after[i]] for i in ids]})
        texts = [t for t in texts if t[0]["id"] not in after]
        created.append(category_id)
    return created


def notices(conn: sqlite3.Connection) -> list[dict]:
    """Von selbst angelegte Kategorien, die der Benutzer noch nicht bestätigt hat."""
    result = []
    for row in conn.execute("SELECT l.id, l.changes, c.id AS category_id, c.name, p.name AS parent_name FROM assignment_log l "
                            "JOIN categories c ON c.id = l.category_id LEFT JOIN categories p ON p.id = c.parent_id "
                            "WHERE l.kind = 'category' AND l.seen = 0 ORDER BY l.id"):
        present = [dict(tx) for t in json.loads(row["changes"])["transactions"]
                   for tx in conn.execute("SELECT * FROM transactions WHERE id = ? AND category_id = ?", (t[0], row["category_id"]))]
        names = dict.fromkeys(payee_of(tx).name for tx in present)
        result.append({**{k: row[k] for k in ("id", "category_id", "name", "parent_name")}, "count": len(present), "payees": list(names)[:3]})
    return result


def undo_created(conn: sqlite3.Connection, log_id: int) -> bool:
    """Selbst angelegte Kategorie wieder entfernen und die frühere Zuordnung zurückholen."""
    row = conn.execute("SELECT * FROM assignment_log WHERE id = ? AND kind = 'category'", (log_id,)).fetchone()
    if row is None:
        return False
    review.restore(conn, json.loads(row["changes"])["transactions"])
    _withdraw(conn, row["category_id"], unwanted=True)
    return True


def undo_answer(conn: sqlite3.Connection) -> bool:
    """Letzte Antwort zurücknehmen, samt der Kategorie, die eigens dafür entstanden ist."""
    changes = review.undo_answer(conn)
    if changes and changes["created"]:
        _withdraw(conn, changes["created"], unwanted=False)
    return changes is not None


def _withdraw(conn: sqlite3.Connection, category_id: int, unwanted: bool) -> None:
    """Kategorie entfernen. Was seit dem Anlegen dort gelandet ist, wird neu bestimmt."""
    others = [r[0] for r in conn.execute("SELECT id FROM transactions WHERE category_id = ?", (category_id,))]
    remove(conn, category_id, unwanted)
    recategorize(conn, others)


# --- Vorschlag für eine Frage -----------------------------------------------------------------------


def proposer(conn: sqlite3.Connection) -> Callable[[list[dict]], dict]:
    """Schlägt zu einer Gruppe von Umsätzen Name und Hauptkategorie vor, falls keine vorhandene passt.

    `usual` heißt: eine gebräuchliche Kategorie, die offenbar fehlt.
    """
    missing = _missing(conn)
    mains = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories WHERE slug IS NOT NULL AND parent_id IS NULL")}

    def propose(group: list[dict]) -> dict:
        name = payee_of(group[0]).name
        if group[0]["amount_cents"] > 0:
            return {"name": name[:60], "parent_id": mains.get("income"), "usual": False}
        text = normalize(" ".join([name, *(t["purpose"] for t in group)]))
        for entry, parent_id in missing:
            if entry.pattern.search(text):
                return {"name": entry.name, "parent_id": parent_id, "usual": True}
        return {"name": name[:60], "parent_id": mains.get("other_expense"), "usual": False}

    return propose
