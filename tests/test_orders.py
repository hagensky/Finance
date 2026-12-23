"""PayPal- und Amazon-Dateien: einlesen, zuordnen, aufteilen, zurücknehmen."""

import io
import json
import zipfile
from datetime import date

import pytest
import samples
from conftest import category_id, make_account, statement, tx

from finanzen import db
from finanzen.importers import StatementError
from finanzen.importers import orders as files
from finanzen.services import ingest, orders, reports


def parse(text: str, provider: str = "") -> files.OrderFile:
    return files.parse(text, files.guess_mapping(text, provider))


def paypal(*payments: tuple) -> files.OrderFile:
    """(Code, Tag, Euro, Händler)"""
    return files.OrderFile("paypal", [files.RawOrder(code, code, date.fromisoformat(day), round(euros * 100), who)
                                      for code, day, euros, who in payments])


def amazon(*parcels: tuple) -> files.OrderFile:
    """(Bestellung, Lieferung, Tag, {Artikel: Euro})"""
    return files.OrderFile("amazon", [
        files.RawOrder(f"{ref}/{parcel}", ref, date.fromisoformat(day), sum(round(v * 100) for v in items.values()), "Amazon",
                       [files.OrderItem(n, round(v * 100)) for n, v in items.items()])
        for ref, parcel, day, items in parcels])


def bank(conn, account, *transactions):
    return ingest.ingest(conn, account, statement(*transactions), "csv", "t")


def tx_row(conn, amount_cents):
    return conn.execute("SELECT * FROM transactions WHERE amount_cents = ?", (amount_cents,)).fetchone()


def splits(conn, tx_id):
    return {r["category_id"]: r["amount_cents"] for r in conn.execute(
        "SELECT category_id, amount_cents FROM transaction_splits WHERE transaction_id = ?", (tx_id,))}


# --- Dateien ----------------------------------------------------------------------------------------


def test_paypal_file():
    result = parse(samples.PAYPAL)
    assert [(o.merchant, str(o.date), o.amount_cents, [i.name for i in o.items]) for o in result.orders] == [
        ("Spotify AB", "2026-12-01", -1099, ["Premium"]),
        ("Example Software Inc", "2026-12-05", -1876, ["Lizenz"]),  # der Betrag in Euro, nicht in Dollar
        ("Modehaus Beispiel", "2026-12-08", 4990, ["Jacke"])]
    assert (result.unreadable, result.foreign) == (0, 0)


def test_paypal_older_and_english_headers():
    old = ('"Datum","Uhrzeit","Zeitzone","Beschreibung","Währung","Brutto ","Entgelt ","Netto","Transaktionscode","Name",'
           '"Zugehöriger Transaktionscode"\n'
           '"02.12.2026","10:00:00","CET","Allgemeine Zahlung","EUR","-30,00","0,00","-30,00","A","Laden",""\n'
           # Teils aus dem Guthaben bezahlt: Vom Bankkonto gehen nur 20 € ab.
           '"02.12.2026","10:00:00","CET","Bankgutschrift auf PayPal-Konto","EUR","20,00","0,00","20,00","B","","A"\n')
    assert [(o.merchant, o.amount_cents) for o in parse(old).orders] == [("Laden", -2000)]
    english = ('"Date","Time","TimeZone","Name","Type","Status","Currency","Gross","Fee","Net","Transaction ID","Reference Txn ID"\n'
               '"12/12/2026","10:00:00","CET","Shop","Express Checkout Payment","Completed","EUR","-5.00","0","-5.00","A",""\n'
               '"12/12/2026","10:01:00","CET","Shop","Express Checkout Payment","Denied","EUR","-6.00","0","-6.00","B",""\n'
               '"12/12/2026","10:02:00","CET","Shop","Express Checkout Payment","Completed","USD","-6.00","0","-6.00","C",""\n')
    result = parse(english)
    assert [(o.reference, o.amount_cents) for o in result.orders] == [("A", -500)] and result.foreign == 1


def test_amazon_file():
    result = parse(samples.AMAZON)
    assert [(o.order_ref, str(o.date), o.amount_cents, len(o.items)) for o in result.orders] == [
        ("302-1", "2026-12-02", -4299, 2), ("302-1", "2026-12-05", -109900, 1)]
    assert result.foreign == 1
    assert len({o.reference for o in result.orders}) == 2


def test_amazon_archive():
    header, *rows = samples.AMAZON.strip().split("\n")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Retail.OrderHistory.1/Retail.OrderHistory.1.csv", "\ufeff" + "\r\n".join([header, *rows[:2]]) + "\r\n")
        archive.writestr("Retail.OrderHistory.2/Retail.OrderHistory.2.csv", "\ufeff" + "\r\n".join([header, *rows[2:]]) + "\r\n")
        archive.writestr("Lies mich.txt", "Hallo")
        archive.writestr("Anderes.csv", "a;b\n1;2\n")
    assert files.detect(buffer.getvalue()) == "amazon"
    assert parse(files.read_text(buffer.getvalue())) == parse(samples.AMAZON)
    with pytest.raises(StatementError):
        files.read_text(b"PK\x03\x04kaputt")
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("a.csv", "x")
    with pytest.raises(StatementError):
        files.read_text(empty.getvalue())


def test_archive_bomb_is_refused(monkeypatch):
    monkeypatch.setattr(files, "MAX_UNPACKED", 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.csv", "0" * 100_000)
    with pytest.raises(StatementError, match="zu groß"):
        files.read_text(buffer.getvalue())


@pytest.mark.parametrize("text", [samples.DKB_GIRO, samples.DKB_VISA, "", "Datum;Betrag;Name\n01.12.2026;1,00;x\n"])
def test_bank_files_are_not_mistaken(text):
    assert files.detect(text.encode()) == ""


# --- Zuordnen ---------------------------------------------------------------------------------------


def test_merchant_and_category_from_paypal(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-12-03", -10.99, "PayPal Europe S.a.r.l.", "PP.1234.PP"), tx("2026-12-03", -10.99, "Kiosk"))
    before = dict(tx_row(conn, -1099))
    result = orders.store(conn, parse(samples.PAYPAL), "paypal.csv")
    assert (result.new_count, result.linked_count) == (3, 1)
    row = conn.execute("SELECT * FROM transactions WHERE merchant <> ''").fetchone()
    assert (row["merchant"], row["merchant_items"]) == ("Spotify AB", "Premium")
    assert row["category_id"] == category_id(conn, "streaming")
    # Die Angaben der Bank bleiben, sonst käme der Umsatz beim nächsten Import doppelt.
    assert {k: row[k] for k in ("counterparty", "purpose", "fingerprint")} == {k: before[k] for k in ("counterparty", "purpose", "fingerprint")}
    assert bank(conn, account, tx("2026-12-03", -10.99, "PayPal Europe S.a.r.l.", "PP.1234.PP")).new_count == 0
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 2
    summary = reports.summary(conn, date(2026, 12, 1), date(2026, 12, 31))
    assert {p["name"]: p["amount_cents"] for p in summary["top_payees"]} == {"Spotify AB": 1099, "Kiosk": 1099}

    assert orders.store(conn, parse(samples.PAYPAL), "nochmal").import_id is None  # alles bekannt
    orders.undo(conn, result.import_id)
    row = conn.execute("SELECT * FROM transactions WHERE counterparty LIKE 'PayPal%'").fetchone()
    assert (row["merchant"], row["merchant_key"], row["merchant_items"]) == ("", "", "")
    assert row["category_id"] == before["category_id"]


def test_file_first_bank_later(conn):
    account = make_account(conn)
    orders.store(conn, paypal(("A", "2026-12-01", -25, "Buchladen")), "x")
    assert bank(conn, account, tx("2026-12-04", -25, "PayPal")).new_count == 1
    assert tx_row(conn, -2500)["merchant"] == "Buchladen"


def test_ambiguous_payments_are_left_to_the_user(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-12-03", -5, "PayPal", "eins"), tx("2026-12-05", -5, "PayPal", "zwei"))
    result = orders.store(conn, paypal(("A", "2026-12-02", -5, "Alpha"), ("B", "2026-12-03", -5, "Beta")), "x")
    assert result.linked_count == 0
    unclear = orders.unclear(conn)
    assert [(u["merchant"], len(u["candidates"])) for u in unclear] == [("Alpha", 2), ("Beta", 2)]
    first = conn.execute("SELECT id FROM transactions WHERE purpose = 'zwei'").fetchone()[0]
    orders.link(conn, first, unclear[0]["order_ids"])
    # Damit bleibt für die andere Zahlung nur noch ein Umsatz.
    assert orders.unclear(conn) == []
    assert {r["purpose"]: r["merchant"] for r in conn.execute("SELECT * FROM transactions")} == {"eins": "Beta", "zwei": "Alpha"}


def test_merchant_in_purpose_settles_equal_amounts(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-12-03", -5, "PayPal", "Ihr Einkauf bei BETA GMBH"), tx("2026-12-05", -5, "PayPal", "Ihr Einkauf bei Alpha"))
    assert orders.store(conn, paypal(("A", "2026-12-02", -5, "Alpha"), ("B", "2026-12-03", -5, "Beta GmbH")), "x").linked_count == 2
    assert {r["purpose"][-5:]: r["merchant"] for r in conn.execute("SELECT * FROM transactions")} == {"Alpha": "Alpha", " GMBH": "Beta GmbH"}


def test_wrong_date_amount_or_payee_do_not_match(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-11-25", -5, "PayPal"), tx("2026-12-20", -5, "PayPal"), tx("2026-12-03", -5.01, "PayPal"),
         tx("2026-12-03", -5, "Kiosk"), tx("2026-12-03", 5, "PayPal"))
    assert orders.store(conn, paypal(("A", "2026-12-02", -5, "Alpha")), "x").linked_count == 0
    assert orders.unclear(conn) == []


def test_amazon_shipments_and_whole_order(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-12-03", -12, "AMZN Mktp DE"), tx("2026-12-06", -30, "Amazon.de"), tx("2026-12-12", -50, "AMAZON EU"))
    result = orders.store(conn, amazon(
        ("1", "a", "2026-12-02", {"Buch": -12}), ("1", "b", "2026-12-05", {"Lampe": -30}),
        # Zusammen abgebucht, obwohl in zwei Paketen verschickt.
        ("2", "a", "2026-12-08", {"Hose": -20}), ("2", "b", "2026-12-10", {"Hemd": -30})), "x")
    assert result.linked_count == 3
    assert {r["amount_cents"]: r["merchant_items"] for r in conn.execute("SELECT * FROM transactions")} == {
        -1200: "Buch", -3000: "Lampe", -5000: "Hose · Hemd"}
    assert tx_row(conn, -1200)["merchant"] == ""  # Amazon bleibt Amazon


def test_rejecting_the_whole_order_keeps_its_shipments(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-12-03", -50, "AMZN Mktp DE"), tx("2026-12-03", -20, "AMZN Mktp DE"), tx("2026-12-04", -30, "AMZN Mktp DE"))
    orders.store(conn, amazon(("1", "a", "2026-12-02", {"Buch": -20}), ("1", "b", "2026-12-03", {"Lampe": -30})), "x")
    whole = next(u for u in orders.unclear(conn) if u["amount_cents"] == -5000)
    orders.ignore(conn, whole["order_ids"])
    assert orders.unclear(conn) == []
    assert [tx_row(conn, amount)["merchant_items"] for amount in (-5000, -2000, -3000)] == ["", "Buch", "Lampe"]


def test_rejected_payment_is_not_offered_again(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-12-03", -5, "PayPal", "eins"), tx("2026-12-05", -5, "PayPal", "zwei"))
    file = paypal(("A", "2026-12-02", -5, "Alpha"))
    orders.store(conn, file, "x")
    [question] = orders.unclear(conn)
    orders.ignore(conn, question["order_ids"])
    orders.store(conn, file, "x")
    assert orders.unclear(conn) == [] and {r[0] for r in conn.execute("SELECT merchant FROM transactions")} == {""}


def test_reject_after_an_upgrade(config, monkeypatch):
    """Datenbank mit Migration 3, die "Keiner davon" noch nicht je Kombination kannte."""
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:3])
        db.init_db(config.db_path)
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        bank(conn, make_account(conn), tx("2026-12-03", -5, "PayPal", "eins"), tx("2026-12-05", -5, "PayPal", "zwei"))
        orders.store(conn, paypal(("A", "2026-12-02", -5, "Alpha")), "x")
        orders.ignore(conn, orders.unclear(conn)[0]["order_ids"])
        assert orders.unclear(conn) == []


def test_collective_booking_is_split_by_rules(conn):
    account = make_account(conn)
    for pattern, slug in (("buch", "hobby"), ("lampe", "furnishing")):
        conn.execute("INSERT INTO rules(field, match_type, pattern, category_id, created_at) VALUES ('purpose', 'contains', ?, ?, 'x')",
                     (pattern, category_id(conn, slug)))
    bank(conn, account, tx("2026-12-03", -52, "Amazon"))
    result = orders.store(conn, amazon(("1", "a", "2026-12-02", {"Kinderbuch": -12, "Lampe": -30, "Kleinkram": -10})), "x")
    row = tx_row(conn, -5200)
    parts = splits(conn, row["id"])
    assert parts == {category_id(conn, "hobby"): -1200, category_id(conn, "furnishing"): -3000, category_id(conn, "online_shopping"): -1000}
    spent = reports.summary(conn, date(2026, 12, 1), date(2026, 12, 31))["totals"]["expense_cents"]
    assert spent == 5200

    # Geänderte Regeln wirken nach, eine Entscheidung von Hand bleibt.
    from finanzen.services import enrich
    conn.execute("DELETE FROM rules WHERE pattern = 'lampe'")
    enrich.everything(conn)
    assert set(splits(conn, row["id"])) == {category_id(conn, "hobby"), category_id(conn, "online_shopping")}
    conn.execute("UPDATE transactions SET split_by_hand = 1")
    conn.execute("DELETE FROM transaction_splits")
    enrich.everything(conn)
    assert splits(conn, row["id"]) == {}
    conn.execute("UPDATE transactions SET split_by_hand = 0")
    enrich.everything(conn)
    orders.undo(conn, result.import_id)
    assert splits(conn, row["id"]) == {}


def test_manual_category_is_never_changed(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-12-03", -10.99, "PayPal"))
    conn.execute("UPDATE transactions SET category_id = ?, category_source = 'manual'", (category_id(conn, "gifts"),))
    orders.store(conn, parse(samples.PAYPAL), "x")
    assert (tx_row(conn, -1099)["merchant"], tx_row(conn, -1099)["category_id"]) == ("Spotify AB", category_id(conn, "gifts"))


def test_later_file_with_shipping_dates_replaces_open_orders(conn):
    account = make_account(conn)
    whole = files.OrderFile("amazon", [files.RawOrder("1", "1", date(2026, 12, 1), -4200, "Amazon"),
                                       files.RawOrder("2", "2", date(2026, 12, 1), -700, "Amazon")])
    bank(conn, account, tx("2026-12-02", -7, "Amazon"))
    assert orders.store(conn, whole, "x").linked_count == 1
    again = orders.store(conn, amazon(("1", "a", "2026-12-03", {"Buch": -12}), ("1", "b", "2026-12-04", {"Lampe": -30}),
                                      ("2", "a", "2026-12-02", {"Stift": -7})), "y")
    assert again.new_count == 2  # Bestellung 2 ist schon zugeordnet
    assert [r["amount_cents"] for r in conn.execute("SELECT amount_cents FROM orders ORDER BY amount_cents")] == [-3000, -1200, -700]


def test_deleted_bank_import_frees_the_payment(conn):
    account = make_account(conn)
    first = bank(conn, account, tx("2026-12-03", -5, "PayPal"))
    orders.store(conn, paypal(("A", "2026-12-02", -5, "Alpha")), "x")
    ingest.undo_import(conn, first.import_id)
    assert conn.execute("SELECT transaction_id FROM orders").fetchone()[0] is None
    bank(conn, account, tx("2026-12-03", -5, "PayPal"))
    assert tx_row(conn, -500)["merchant"] == "Alpha"


# --- Oberfläche -------------------------------------------------------------------------------------


def upload(client, url, text, **data):
    return client.post(url, files={"file": ("Bestellungen.csv", text.encode(), "text/csv")}, data=data)


def test_orders_through_the_api(client):
    account = client.post("/api/accounts", json={"name": "Giro", "type": "giro"}).json()["id"]
    created = [client.post("/api/transactions", json={"account_id": account, "booking_date": "2026-12-04", "amount_cents": cents,
                                                      "counterparty": "Amazon"}).json()["id"] for cents in (-4299, -109900)]
    assert upload(client, "/api/imports/preview", samples.AMAZON).json() == {"provider": "amazon"}
    assert upload(client, "/api/imports/preview", samples.PAYPAL, as_statement="1").json()["format"] == "CSV"
    preview = upload(client, "/api/orders/preview", samples.AMAZON).json()
    assert (preview["provider_name"], len(preview["orders"]), preview["foreign"]) == ("Amazon", 2, 1)
    assert upload(client, "/api/orders/preview", samples.DKB_GIRO).status_code == 422
    result = upload(client, "/api/orders/commit", samples.AMAZON).json()
    # Bankbuchungen dürfen bis zu zwei Tage vor dem Versand liegen.
    assert (result["new"], result["linked"], result["unclear"]) == (2, 2, 0)
    assert [i["linked_count"] for i in client.get("/api/orders/imports").json()] == [2]
    assert client.get("/api/transactions", params={"q": "notebook"}).json()["total"] == 1

    details = client.get(f"/api/transactions/{created[0]}/orders").json()
    assert [i["name"] for i in details["linked"][0]["items"]] == ["Kinderbuch, Band 1", "Druckerpapier"]
    assert client.put(f"/api/transactions/{created[0]}/orders", json={"order_ids": []}).status_code == 200
    details = client.get(f"/api/transactions/{created[0]}/orders").json()
    assert details["linked"] == [] and [o["amount_cents"] for o in details["others"]] == [-4299]
    client.post("/api/categorize")  # Gelöstes ordnet die Automatik nicht wieder zu
    assert client.get(f"/api/transactions/{created[0]}/orders").json()["linked"] == []
    client.post("/api/orders/link", json={"transaction_id": created[0], "order_ids": [details["others"][0]["id"]]})
    assert client.get(f"/api/transactions/{created[0]}/orders").json()["linked"] != []
    assert client.post("/api/orders/link", json={"transaction_id": created[0], "order_ids": [999]}).status_code == 404

    client.delete(f"/api/orders/imports/{result['import_id']}")
    assert client.get("/api/transactions", params={"q": "notebook"}).json()["total"] == 0


def test_unknown_columns_can_be_mapped(client):
    text = "Wann;Was;Kosten;Nummer\n01.12.2026;Buch;12,00;A1\n"
    preview = upload(client, "/api/orders/preview", text, provider="amazon").json()
    assert not preview["complete"] and preview["table"]["header"] == ["Wann", "Was", "Kosten", "Nummer"]

    mapping = {**preview["mapping"], "columns": {**preview["mapping"]["columns"], "date": 0, "name": 1, "amount": 2, "reference": 3}}
    assert upload(client, "/api/orders/commit", text, mapping=json.dumps(mapping)).json()["new"] == 1
    assert upload(client, "/api/orders/preview", text, provider="amazon").json()["complete"]  # gemerkt
    broken = {**mapping, "columns": {"date": "0; DROP TABLE orders"}}
    assert upload(client, "/api/orders/preview", text, mapping=json.dumps(broken)).status_code == 422
