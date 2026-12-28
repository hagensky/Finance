"""Mitgelieferte Kategorien, auch in schon vorhandenen Datenbanken."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import category_id, make_account

from finanzen import db, seed
from finanzen.services import marks, spending


def names(conn, parent: str | None = None) -> list[str]:
    condition = "p.name = ?" if parent else "c.parent_id IS NULL AND ? IS NULL"
    return [r[0] for r in conn.execute(
        f"SELECT c.name FROM categories c LEFT JOIN categories p ON p.id = c.parent_id WHERE {condition} ORDER BY c.sort_order, c.id", (parent,))]


@pytest.fixture
def old_database(config, monkeypatch):
    """Datenbank der Version 0.6.0, noch ohne „Vermietung“ und „Selbständigkeit“."""
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:8])
        old.setattr(seed, "EXPENSE", [g for g in seed.EXPENSE if g[0] not in ("rental", "business")])
        db.init_db(config.db_path)
        with db.session(config.db_path) as conn:
            seed.seed_categories(conn)
    return config.db_path


def test_new_groups_in_an_existing_database(old_database):
    with db.session(old_database) as conn:
        account = make_account(conn)
        conn.execute("INSERT INTO transactions(account_id, booking_date, amount_cents, category_id, category_source, fingerprint, source, created_at) "
                     "VALUES (?, '2026-12-01', -5000, ?, 'manual', 'a', 'manual', 'x')", (account, category_id(conn, "diy")))
    db.init_db(old_database)
    with db.session(old_database) as conn:
        assert "Sanierung & Reparaturen" in names(conn, "Vermietung") and "Weiterbildung" in names(conn, "Selbständigkeit")
        order = names(conn)
        assert order.index("Finanzen & Steuern") < order.index("Vermietung") < order.index("Selbständigkeit") < order.index("Bargeld")
        assert conn.execute("SELECT category_id FROM transactions").fetchone()[0] == category_id(conn, "diy")
        # Dieselben Kategorien wie bei einer Neueinrichtung
        fresh = {(slug, name) for main, title, children in seed.EXPENSE for slug, name in [(main, title), *children]}
        assert fresh == {tuple(r) for r in conn.execute("SELECT slug, name FROM categories WHERE kind = 'expense'")}
        conn.execute("DELETE FROM categories WHERE slug = 'rental'")
        conn.execute("UPDATE categories SET name = 'Büro' WHERE slug = 'business'")
    db.init_db(old_database)
    with db.session(old_database) as conn:
        seed.seed_categories(conn)
        assert "Vermietung" not in names(conn) and "Selbständigkeit" not in names(conn) and "Büro" in names(conn)


def test_own_category_is_not_doubled(old_database):
    with db.session(old_database) as conn:
        own = conn.execute("INSERT INTO categories(name, kind, sort_order) VALUES ('Vermietung Altbau', 'expense', 999)").lastrowid
        conn.execute("INSERT INTO categories(name, parent_id, kind) VALUES ('Handwerker', ?, 'expense')", (own,))
        conn.execute("INSERT INTO categories(name, kind) VALUES ('SELBSTSTÄNDIGKEIT', 'expense')")
    db.init_db(old_database)
    with db.session(old_database) as conn:
        assert [n for n in names(conn) if "vermiet" in n.lower()] == ["Vermietung Altbau"]
        assert names(conn, "Vermietung Altbau") == ["Handwerker"]
        assert [n for n in names(conn) if "ständig" in n.lower()] == ["SELBSTSTÄNDIGKEIT"]


def test_new_database_has_every_category_once(conn):
    everything = [r[0] for r in conn.execute("SELECT slug FROM categories")]
    assert len(everything) == len(set(everything)) == sum(1 + len(g[2]) for g in seed.INCOME + seed.EXPENSE + seed.TRANSFER)


def test_rental_and_business_are_not_optional(conn):
    facts = spending.Facts(conn, date(2026, 12, 20))
    assert {spending.need_of(facts, category_id(conn, slug)) for slug in ("rental", "rental_repairs", "business", "business_travel")} == {"needed"}


def test_business_expenses_have_their_own_group(conn):
    account = make_account(conn)
    for number, (tax_type, cents) in enumerate((("work", -1000), ("business", -2000), ("business", -500))):
        conn.execute("INSERT INTO transactions(account_id, booking_date, amount_cents, fingerprint, source, created_at) "
                     "VALUES (?, '2026-05-01', ?, ?, 'manual', 'x')", (account, cents, str(number)))
        marks.set_tax(conn, conn.execute("SELECT MAX(id) FROM transactions").fetchone()[0], tax_type, None)
    report = marks.tax_report(conn, 2026, date(2026, 12, 20))
    assert [(g["label"], g["total_cents"]) for g in report["groups"]] == [
        ("Werbungskosten & Arbeitsmittel", -1000), ("Betriebsausgaben (Selbständigkeit)", -2500)]
