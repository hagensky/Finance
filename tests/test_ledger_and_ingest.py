from datetime import date

from conftest import category_id, make_account, statement, tx

from finanzen.services import ingest, ledger
from finanzen.services.categorize import match_keywords, recategorize


def test_balance_forwards_and_backwards_from_anchor(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(
        tx("2026-11-10", -10, "A"), tx("2026-12-01", 100, "B"), tx("2026-12-05", -30, "C"),
        balance_cents=50_000, balance_date=date(2026, 12, 1)), "csv", "t")
    book = ledger.load_ledgers(conn)[account]
    assert book.balance("2026-12-01") == 50_000
    assert book.balance("2026-12-05") == 47_000
    assert book.balance("2026-11-30") == 40_000
    assert book.balance("2026-11-01") == 41_000


def test_manual_transaction_on_anchor_day_counts_if_entered_later(conn):
    account = make_account(conn, type="cash")
    ledger.set_anchor(conn, account, "2026-12-01", 5_000, "manual")
    ingest.insert_transaction(conn, tx("2026-12-01", -10, "Kiosk"), account, "manual")
    book = ledger.load_ledgers(conn)[account]
    assert book.balance("2026-12-01") == 4_000
    assert book.balance("2026-12-31") == 4_000


def test_gap_between_two_reported_balances(conn):
    account = make_account(conn)
    ledger.set_anchor(conn, account, "2026-11-01", 10_000, "csv")
    ledger.set_anchor(conn, account, "2026-12-01", 7_000, "csv")
    ingest.ingest(conn, account, statement(tx("2026-11-15", -20, "A")), "csv", "t")
    assert ledger.load_ledgers(conn)[account].gaps() == [
        {"from": "2026-11-01", "to": "2026-12-01", "difference_cents": -1_000}]
    ingest.ingest(conn, account, statement(tx("2026-11-20", -10, "B")), "csv", "t")
    assert ledger.load_ledgers(conn)[account].gaps() == []


def test_reimport_adds_nothing_but_keeps_real_twins(conn):
    account = make_account(conn)
    coffee = [tx("2026-12-01", -2.5, "Bäcker"), tx("2026-12-01", -2.5, "Bäcker")]
    assert ingest.ingest(conn, account, statement(*coffee), "csv", "t").new_count == 2
    again = ingest.ingest(conn, account, statement(*coffee, tx("2026-12-01", -2.5, "Bäcker")), "csv", "t")
    assert (again.new_count, again.duplicate_count) == (1, 2)


def test_same_transaction_from_csv_and_bank_is_recognised(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(tx("2026-12-01", -45.67, "REWE Markt GmbH", "VISA Debitkartenumsatz")), "csv", "t")
    result = ingest.ingest(conn, account, statement(
        tx("2026-12-02", -45.67, "REWE Markt", "Kartenzahlung", counterparty_iban="DE96120300009005290904"),
        tx("2026-12-02", -45.67, "Ganz Anderer Laden", "Rechnung")), "fints", "t")
    assert (result.new_count, result.duplicate_count) == (1, 1)
    row = conn.execute("SELECT * FROM transactions WHERE counterparty = 'REWE Markt GmbH'").fetchone()
    assert row["counterparty_iban"] == "DE96120300009005290904"


def test_manual_entry_is_completed_by_bank_transaction(conn):
    account = make_account(conn)
    hobby = category_id(conn, "hobby")
    entry = ingest.insert_transaction(conn, tx("2026-12-01", -20, "Modellbau"), account, "manual", category_id=hobby)
    result = ingest.ingest(conn, account, statement(tx("2026-12-03", -20, "MB Handels GmbH", "RE 1")), "fints", "t")
    assert (result.new_count, result.merged_count) == (0, 1)
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (entry,)).fetchone()
    assert (row["counterparty"], row["category_id"], row["source"], row["note"]) == ("MB Handels GmbH", hobby, "fints", "Modellbau")
    # Ein zweiter Abruf darf ihn nicht erneut anlegen.
    assert ingest.ingest(conn, account, statement(tx("2026-12-03", -20, "MB Handels GmbH", "RE 1")), "fints", "t").new_count == 0


def test_transfer_between_own_accounts(conn):
    giro = make_account(conn, "Giro", iban="DE02120300000000202051")
    savings = make_account(conn, "Tagesgeld", "savings", iban="DE88120300001000222299")
    ingest.ingest(conn, giro, statement(
        tx("2026-12-01", -300, "Alex", "Sparen", counterparty_iban="DE88120300001000222299"),
        tx("2026-12-01", -300, "Reisebüro", "Anzahlung")), "csv", "t")
    ingest.ingest(conn, savings, statement(tx("2026-12-02", 300, "Alex", "Sparen")), "csv", "t")
    pairs = conn.execute("SELECT counterparty, category_source FROM transactions WHERE transfer_peer_id IS NOT NULL").fetchall()
    assert [tuple(p) for p in pairs] == [("Alex", "transfer"), ("Alex", "transfer")]


def test_equal_amounts_alone_are_no_transfer(conn):
    giro, other = make_account(conn, "A"), make_account(conn, "B")
    ingest.ingest(conn, giro, statement(tx("2026-12-01", -50, "Laden")), "csv", "t")
    ingest.ingest(conn, other, statement(tx("2026-12-01", 50, "Oma")), "csv", "t")
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE transfer_peer_id IS NOT NULL").fetchone()[0] == 0


def test_credit_card_settlement_is_not_an_expense(conn):
    giro, card = make_account(conn, "Giro"), make_account(conn, "Visa", "credit_card")
    ingest.ingest(conn, card, statement(tx("2026-12-02", 210.5, "Ausgleich Kreditkarte")), "csv", "t")
    ingest.ingest(conn, giro, statement(tx("2026-12-02", -210.5, "DKB AG", "Kreditkartenabrechnung 11/2026")), "csv", "t")
    names = {r[0] for r in conn.execute("SELECT c.slug FROM transactions t JOIN categories c ON c.id = t.category_id")}
    assert names == {"card_settlement"}


def test_undo_import_releases_the_other_side_of_a_transfer(conn):
    giro = make_account(conn, "Giro", iban="DE02120300000000202051")
    savings = make_account(conn, "Tagesgeld", "savings")
    ingest.ingest(conn, giro, statement(tx("2026-12-01", -300, "Alex", "Umbuchung")), "csv", "t")
    second = ingest.ingest(conn, savings, statement(
        tx("2026-12-01", 300, "Alex", "Umbuchung", counterparty_iban="DE02120300000000202051")), "csv", "t")
    assert ingest.undo_import(conn, second.import_id) == 1
    left = conn.execute("SELECT transfer_peer_id, category_source FROM transactions").fetchone()
    assert left["transfer_peer_id"] is None and left["category_source"] != "transfer"


def test_keywords():
    assert match_keywords("REWE Markt GmbH", "", -100) == "groceries"
    assert match_keywords("Normalerweise GmbH", "", -100) is None  # nicht "norma"
    assert match_keywords("Telekom Deutschland", "Gehalt 12/2026", 100) == "salary"
    assert match_keywords("Hausverwaltung Meier", "Miete Dezember", -100) == "rent"
    assert match_keywords("Finanzamt", "Einkommensteuer", -100) == "taxes"
    assert match_keywords("Finanzamt", "Erstattung", 100) == "tax_refund"


def test_rules_beat_learned_beat_keywords_and_manual_stays(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(
        tx("2026-12-01", -10, "REWE"), tx("2026-12-02", -11, "REWE"), tx("2026-12-03", -99, "REWE")), "csv", "t")
    hobby, travel = category_id(conn, "hobby"), category_id(conn, "travel")

    def categories():
        return [r[0] for r in conn.execute("SELECT category_id FROM transactions ORDER BY booking_date")]

    assert categories() == [category_id(conn, "groceries")] * 3
    conn.execute("UPDATE transactions SET category_id = ?, category_source = 'manual' WHERE amount_cents = -1000", (hobby,))
    recategorize(conn)
    assert categories() == [hobby] * 3
    conn.execute("INSERT INTO rules(field, match_type, pattern, amount_max, category_id, created_at) "
                 "VALUES ('counterparty', 'contains', 'rewe', -1050, ?, '')", (travel,))
    recategorize(conn)
    assert categories() == [hobby, travel, travel]
