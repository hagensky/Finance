"""Checkliste „Erste Schritte“: Was erkannt wird, was der Benutzer abhakt und wer sie überhaupt sieht."""

from __future__ import annotations

from conftest import make_account, statement, tx

from finanzen import db, demo
from finanzen.services import first_steps, ingest, ledger


def done(conn) -> set[str]:
    return {s["id"] for s in first_steps.state(conn) if s["done"]}


def test_a_new_household_starts_with_nothing_done(conn):
    assert first_steps.is_visible(conn) and done(conn) == set()
    assert [s["id"] for s in first_steps.state(conn) if s["optional"]] == ["plan", "bank"]


def test_steps_are_recognised(conn):
    giro = make_account(conn)
    ledger.set_anchor(conn, giro, "2026-10-31", 100_00, "manual")
    assert done(conn) == {"account"}
    ingest.insert_transaction(conn, tx("2026-11-02", -5, "Kiosk"), giro, "manual")
    assert done(conn) == {"account"}  # von Hand erfasst ist nicht importiert
    ingest.ingest(conn, giro, statement(tx("2026-11-03", -10, "Beispiel")), "csv", "t")
    assert done(conn) == {"account", "transactions"}  # der Anfangsbestand allein bestätigt nichts
    ledger.set_anchor(conn, giro, "2026-11-04", 85_00, "manual")
    assert done(conn) == {"account", "transactions", "balance"}

    card = make_account(conn, "Karte", "credit_card")
    ingest.ingest(conn, card, statement(tx("2026-11-05", -20, "Beispiel")), "csv", "t")
    assert "balance" not in done(conn)  # jedes Konto mit importierten Umsätzen zählt
    conn.execute("UPDATE accounts SET archived = 1 WHERE id = ?", (card,))
    assert "balance" in done(conn)
    # Spätere Umsätze machen einen geprüften Stand nicht wieder ungeprüft.
    ingest.ingest(conn, giro, statement(tx("2026-12-03", -10, "Beispiel")), "csv", "t")
    assert "balance" in done(conn)


def test_contracts_budget_goal_and_bank(conn):
    contract = """INSERT INTO recurring(name, amount_cents, interval, anchor_date, status, source, created_at)
                  VALUES ('x', -100, 'monthly', '2026-11-01', ?, 'detected', '')"""
    conn.execute(contract, ("active",))
    assert done(conn) == {"contracts"}
    conn.execute(contract, ("suggested",))
    assert done(conn) == set()
    savings = make_account(conn, "Tagesgeld", "savings")
    conn.execute("INSERT INTO goals(name, amount_cents, account_id, position, created_at) VALUES ('Fahrrad', 50000, ?, 1, '')", (savings,))
    conn.execute("INSERT INTO bank_connections(name, bank_code, url, login_name, created_at) VALUES ('Bank', '1', 'x', 'x', '')")
    assert done(conn) == {"account", "plan"}  # eingetragen ist noch nicht verbunden
    conn.execute("UPDATE bank_connections SET last_sync_at = '2026-12-01T10:00:00+00:00'")
    assert done(conn) == {"account", "plan", "bank"}


def test_marked_by_hand_and_hidden(client):
    def steps() -> dict:
        return {s["id"]: (s["done"], s["detected"]) for s in client.get("/api/dashboard").json()["first_steps"]}

    assert client.put("/api/first-steps/recovery", json={"done": True}).status_code == 200
    client.put("/api/first-steps/backup", json={"done": True})
    assert steps()["recovery"] == steps()["backup"] == (True, False)
    client.put("/api/first-steps/recovery", json={"done": False})
    assert steps()["recovery"] == (False, False) and steps()["backup"] == (True, False)
    assert client.put("/api/first-steps/unbekannt", json={"done": True}).status_code == 422

    client.put("/api/settings", json={"first_steps_visible": False})
    assert client.get("/api/dashboard").json()["first_steps"] is None and client.get("/api/settings").json()["first_steps_visible"] is False
    client.put("/api/settings", json={"first_steps_visible": True})
    assert steps()["backup"] == (True, False)


def test_only_new_users_see_it_unasked(config, monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:8])  # Fassung 0.6.0
        db.init_db(config.db_path)
        with db.session(config.db_path) as conn:
            make_account(conn)
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        assert not first_steps.is_visible(conn)


def test_not_in_the_demo(conn):
    demo.load(conn)
    assert not first_steps.is_visible(conn)
