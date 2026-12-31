import json
import threading
from datetime import date

import pytest
import samples
from conftest import is_private
from fastapi.testclient import TestClient

from finanzen import __main__ as cli
from finanzen import db
from finanzen.app import create_app
from finanzen.config import Config
from finanzen.services import ingest, ledger
from finanzen.services.schedule import add_months


def upload(client, text, path="commit", **form):
    return client.post(f"/api/imports/{path}", files={"file": ("umsaetze.csv", text.encode(), "text/csv")}, data=form)


def category(client, slug):
    return next(c["id"] for c in client.get("/api/categories").json() if c["slug"] == slug)


# --- Zugriffsschutz -------------------------------------------------------------------------------


def test_everything_needs_login(anonymous):
    for path in ("/api/accounts", "/api/transactions", "/api/dashboard", "/api/transactions/export.csv", "/api/settings",
                 "/api/bank/connections", "/api/backups", "/api/forecast"):
        assert anonymous.get(path).status_code == 401, path
    assert anonymous.get("/api/session").json()["setup_required"]


def test_all_api_routes_are_protected(anonymous):
    public = {"/api/session", "/api/setup", "/api/login", "/api/recover", "/api/setup/restore", "/api/quit",
              "/api/demo"}  # legt nur erfundene Daten an, siehe test_demo.py
    paths = {r.path for r in anonymous.app.routes if getattr(r, "path", "").startswith("/api/")}
    paths |= {r.path for router in anonymous.app.routes for r in getattr(getattr(router, "original_router", None), "routes", [])}
    assert len(paths) > 20
    for path in paths - public:
        url = path.replace("{", "").replace("}", "")
        assert anonymous.get(url).status_code == 401, path


def test_login_logout(client):
    assert client.get("/api/accounts").status_code == 200
    client.post("/api/logout", json={})
    assert client.get("/api/accounts").status_code == 401
    assert client.post("/api/login", json={"password": "falsch"}).status_code == 401
    assert client.post("/api/login", json={"password": "ein-langes-passwort"}).status_code == 200
    assert client.post("/api/setup", json={"password": "noch-ein-passwort"}).status_code == 409


def test_login_is_throttled(client):
    client.post("/api/logout", json={})
    codes = [client.post("/api/login", json={"password": "falsch"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_requests_from_other_sites_are_rejected(client):
    assert client.post("/api/accounts", json={"name": "X"}, headers={"X-Finanzen": ""}).status_code == 403
    assert client.get("/api/session", headers={"Host": "boese-seite.example"}).status_code == 400
    cookie = client.post("/api/login", json={"password": "ein-langes-passwort"}).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_validation_errors_do_not_echo_input(client):
    response = client.post("/api/login", json={"password": {"geheim": "abc123"}})
    assert response.status_code == 422 and "abc123" not in response.text


def test_security_headers(client):
    headers = client.get("/").headers
    assert "script-src 'self'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"


def test_demo_refuses_public_address(tmp_path):
    with pytest.raises(SystemExit):
        create_app(Config(data_dir=tmp_path, demo=True, host="0.0.0.0"))


def test_reports_see_one_state_while_others_save(client, vault, monkeypatch):
    client.post("/api/accounts", json={"name": "Erstes"})
    load = ledger.load_ledgers

    def load_then_save(conn, *args):
        result = load(conn, *args)
        with vault.session() as other:
            other.execute("INSERT INTO accounts(name, type, created_at) VALUES ('Zweites', 'giro', '')")
        return result

    monkeypatch.setattr(ledger, "load_ledgers", load_then_save)
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Erstes"]
    monkeypatch.undo()
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Erstes", "Zweites"]


def test_browser_does_not_offer_translation(client):
    """Es würde den Seiteninhalt an fremde Server schicken."""
    page = client.get("/").text
    assert 'translate="no"' in page and '<meta name="google" content="notranslate" />' in page


def test_database_file_is_private(client, config):
    assert is_private(config.db_path)
    assert is_private(config.data_dir)


# --- Import ---------------------------------------------------------------------------------------


def test_import_dkb_file(client):
    preview = upload(client, samples.DKB_GIRO, "preview").json()
    assert preview["account_id"] is None and [i["state"] for i in preview["items"]] == ["new"] * 3
    result = upload(client, samples.DKB_GIRO).json()
    assert result["new"] == 3
    account = client.get("/api/accounts").json()[0]
    assert (account["name"], account["iban"], account["balance_cents"]) == ("DKB Girokonto", "DE02120300000000202051", 123456)

    again = upload(client, samples.DKB_GIRO, "preview").json()
    assert again["account_id"] == account["id"] and {i["state"] for i in again["items"]} == {"duplicate"}
    assert upload(client, samples.DKB_GIRO).json()["new"] == 0

    imports = client.get("/api/imports").json()
    assert client.delete(f"/api/imports/{imports[-1]['id']}").json()["deleted"] == 3
    assert client.get("/api/transactions").json()["total"] == 0


def test_import_respects_selection(client):
    result = upload(client, samples.DKB_GIRO, skip="[0, 1]").json()
    assert result["new"] == 1


def test_deleted_transaction_does_not_come_back(client):
    upload(client, samples.DKB_GIRO)
    first = client.get("/api/transactions").json()["items"][0]
    client.delete(f"/api/transactions/{first['id']}")
    assert upload(client, samples.DKB_GIRO).json()["new"] == 0


def test_deleted_transaction_does_not_come_back_from_another_source(client):
    upload(client, samples.DKB_GIRO)
    power = next(t for t in client.get("/api/transactions").json()["items"] if t["counterparty"].startswith("Stadtwerke"))
    client.delete(f"/api/transactions/{power['id']}")
    # Derselbe Umsatz im MT940-Auszug: anderer Text, gleiche Gegenseite.
    other = samples.MT940.replace("D45,67", "D84,00")
    items = upload(client, other, "preview", account_id=str(power["account_id"])).json()["items"]
    assert [i["state"] for i in items if i["amount_cents"] == -8400] == ["duplicate"]
    upload(client, other, account_id=str(power["account_id"]))
    assert all(t["amount_cents"] != -8400 for t in client.get("/api/transactions").json()["items"])


def test_edited_manual_transaction_gets_a_new_fingerprint(client):
    account = client.post("/api/accounts", json={"name": "Giro", "opening_date": "2026-01-01"}).json()["id"]
    entry = client.post("/api/transactions", json={"account_id": account, "booking_date": "2026-12-01", "amount_cents": -2340,
                                                   "counterparty": "Bio Laden", "purpose": "Einkauf"}).json()["id"]
    client.patch(f"/api/transactions/{entry}", json={"amount_cents": -9900, "counterparty": "Werkstatt", "booking_date": "2026-11-01"})
    preview = upload(client, samples.OTHER_BANK, "preview", account_id=str(account)).json()
    assert [i["state"] for i in preview["items"]] == ["new", "new"]


def test_new_account_for_a_known_file(client):
    known = upload(client, samples.DKB_GIRO).json()["account_id"]
    assert {i["state"] for i in upload(client, samples.DKB_GIRO, "preview").json()["items"]} == {"duplicate"}
    preview = upload(client, samples.DKB_GIRO, "preview", new_account="true").json()
    assert preview["account_id"] is None and {i["state"] for i in preview["items"]} == {"new"}
    result = upload(client, samples.DKB_GIRO, account_name="Zweitkonto", skip="[0]").json()
    assert result["new"] == 2 and result["account_id"] != known
    # Die nächste Datei gehört weiterhin eindeutig zum ersten Konto.
    assert upload(client, samples.DKB_GIRO, "preview").json()["account_id"] == known


def test_skipped_rows_are_never_stored(client):
    account = upload(client, samples.DKB_GIRO).json()["account_id"]
    for state in ("[0, 1, 2]",):
        result = upload(client, samples.DKB_GIRO, account_id=str(account), skip=state, force_new=state).json()
        assert (result["new"], result["duplicates"]) == (0, 3)


def test_undo_through_the_api_takes_back_balance_and_number(client):
    account = client.post("/api/accounts", json={"name": "Giro", "opening_balance_cents": 5_000, "opening_date": "2026-01-01"}).json()["id"]
    result = upload(client, samples.DKB_GIRO, account_id=str(account)).json()
    assert client.get("/api/accounts").json()[0]["balance_cents"] == 123456
    listed = client.get("/api/imports").json()[0]
    assert listed["has_balance"] and "iban" not in listed
    assert client.delete(f"/api/imports/{result['import_id']}").json() == {"deleted": 3, "restored": 0}
    after = client.get("/api/accounts").json()[0]
    assert (after["balance_cents"], after["iban"]) == (5_000, "")


def test_deleted_balance_does_not_reveal_an_older_one(client):
    account = upload(client, samples.DKB_GIRO).json()["account_id"]
    upload(client, samples.DKB_GIRO.replace("1.234,56", "2.000,00"))
    anchors = client.get(f"/api/accounts/{account}/anchors").json()
    assert [a["amount_cents"] for a in anchors] == [200_000]
    client.delete(f"/api/accounts/{account}/anchors/{anchors[0]['id']}")
    assert client.get(f"/api/accounts/{account}/anchors").json() == []


def test_generic_csv_mapping_is_remembered(client):
    preview = upload(client, samples.OTHER_BANK, "preview").json()
    assert preview["table"]["header"][0] == "Buchungstag" and len(preview["items"]) == 2
    mapping = {**preview["mapping"], "purpose": None, "invert_sign": True}
    upload(client, samples.OTHER_BANK, mapping=json.dumps(mapping), account_name="Zweitbank")
    items = client.get("/api/transactions").json()["items"]
    assert {(i["amount_cents"], i["purpose"]) for i in items} == {(2340, ""), (-1500, "")}
    assert upload(client, samples.OTHER_BANK, "preview").json()["mapping"]["invert_sign"] is True


def test_bad_uploads(client):
    assert upload(client, "").status_code == 422
    assert upload(client, "nur text ohne tabelle").status_code == 422
    assert upload(client, samples.OTHER_BANK, mapping='{"unfug": 1}').status_code == 422
    assert upload(client, samples.DKB_GIRO, account_id="999").status_code == 404
    for mapping in ({"delimiter": ";;", "header_row": 1}, {"delimiter": ";", "header_row": "x"},
                    {"delimiter": ";", "header_row": 99, "booking_date": 0, "amount": 1}):
        assert upload(client, samples.OTHER_BANK, "preview", mapping=json.dumps(mapping)).status_code == 422
    damaged = upload(client, samples.CAMT.replace('<Ntry><Amt Ccy="EUR">30.00</Amt>', "<Ntry>", 1), "preview")
    assert damaged.status_code == 422 and "03.12.2026" in damaged.json()["detail"]


# --- Umsätze --------------------------------------------------------------------------------------


@pytest.fixture
def filled(client):
    upload(client, samples.DKB_GIRO)
    upload(client, samples.DKB_VISA)
    return client


def test_search_and_filter(filled):
    def names(**params):
        return {i["counterparty"] for i in filled.get("/api/transactions", params=params).json()["items"]}

    assert names(q="stadtwerke") == {"Stadtwerke Musterstadt"}
    assert names(q="CAFÉ") == {"Café Morgenrot"}
    assert names(q="45,67") == {"REWE Markt GmbH"}
    assert names(q="100%") == set()
    assert names(kind="income") == {"Muster AG"}
    assert names(**{"from": "2026-12-19"}) == {"Café Morgenrot"}
    assert names(category=str(category(filled, "housing"))) == {"Stadtwerke Musterstadt"}
    assert names(accounts="2") == {"Café Morgenrot", "HOTEL ZURICH"}
    assert filled.get("/api/transactions", params={"accounts": "1; DROP"}).status_code == 422


def test_categorise_and_apply_to_similar(client):
    account = client.post("/api/accounts", json={"name": "Bar", "type": "cash", "opening_balance_cents": 10_000,
                                                 "opening_date": "2026-12-01"}).json()["id"]
    ids = [client.post("/api/transactions", json={"account_id": account, "booking_date": f"2026-12-0{d}", "amount_cents": -500,
                                                  "counterparty": "Hof Birkental"}).json()["id"] for d in (1, 2, 3)]
    assert client.get("/api/accounts").json()[0]["balance_cents"] == 8_500
    target = category(client, "groceries")
    # Die beiden anderen waren noch offen, eine Antwort klärt sie mit.
    assert client.put(f"/api/transactions/{ids[0]}/category", json={"category_id": target}).json() == {
        "ok": True, "same": 0, "payee": 0, "own": 0, "changed": 2}
    assert {i["category_id"] for i in client.get("/api/transactions").json()["items"]} == {target}
    other = category(client, "bakery")
    assert client.put(f"/api/transactions/{ids[0]}/category", json={"category_id": other}).json() == {
        "ok": True, "same": 2, "payee": 2, "own": 0, "changed": 0}
    result = client.put(f"/api/transactions/{ids[0]}/category", json={"category_id": other, "apply_to": "same"}).json()
    assert result["copied"] == 2
    assert {i["category_id"] for i in client.get("/api/transactions").json()["items"]} == {other}
    assert client.post(f"/api/review/undo/{result['undo']}").json() == {"ok": True}
    assert {i["id"]: i["category_id"] for i in client.get("/api/transactions").json()["items"]} == {ids[0]: other, ids[1]: target, ids[2]: target}
    assert client.post(f"/api/review/undo/{result['undo']}").status_code == 409


def test_splits_must_add_up(filled):
    item = next(i for i in filled.get("/api/transactions").json()["items"] if i["counterparty"].startswith("REWE"))
    url = f"/api/transactions/{item['id']}/splits"
    assert filled.put(url, json=[{"category_id": None, "amount_cents": -4000}, {"category_id": None, "amount_cents": -500}]).status_code == 422
    assert filled.put(url, json=[{"category_id": None, "amount_cents": -4000}, {"category_id": None, "amount_cents": -567}]).status_code == 200


def test_bank_amounts_are_not_editable(filled):
    item = filled.get("/api/transactions").json()["items"][0]
    assert filled.patch(f"/api/transactions/{item['id']}", json={"amount_cents": 1}).status_code == 422
    assert filled.patch(f"/api/transactions/{item['id']}", json={"note": "Notiz"}).status_code == 200


def test_export_neutralises_formulas(client):
    account = client.post("/api/accounts", json={"name": "Bar", "type": "cash"}).json()["id"]
    client.post("/api/transactions", json={"account_id": account, "booking_date": "2026-12-01", "amount_cents": -500,
                                           "counterparty": "=HYPERLINK(1)"})
    text = client.get("/api/transactions/export.csv").text
    assert "\"'=HYPERLINK(1)\"" in text and '"-5,00"' in text


# --- Planung und Einstellungen --------------------------------------------------------------------


def test_rules_budgets_contracts(filled):
    rule = {"field": "counterparty", "pattern": "rewe", "category_id": category(filled, "hobby")}
    assert filled.post("/api/rules/preview", json=rule).json()["count"] == 1
    assert filled.post("/api/rules", json=rule).json()["changed"] == 1
    assert filled.post("/api/rules", json={**rule, "match_type": "regex", "pattern": "("}).status_code == 422
    assert filled.put(f"/api/budgets/{category(filled, 'hobby')}", json={"amount_cents": 5000}).status_code == 200
    assert filled.put(f"/api/budgets/{category(filled, 'salary')}", json={"amount_cents": 5000}).status_code == 422
    assert len(filled.get("/api/budgets").json()) == 1
    contract = filled.post("/api/recurring", json={"name": "Miete", "amount_cents": -90000, "anchor_date": "2026-12-01"}).json()["id"]
    assert filled.patch(f"/api/recurring/{contract}", json={"amount_cents": -95000}).status_code == 200
    assert filled.get("/api/recurring").json()[0]["amount_cents"] == -95000
    assert filled.get("/api/forecast", params={"months": 3}).json()["points"]
    assert filled.delete(f"/api/recurring/{contract}").status_code == 200


def test_category_management(filled):
    parent = category(filled, "leisure")
    new = filled.post("/api/categories", json={"name": "Garten", "parent_id": parent}).json()["id"]
    assert filled.post("/api/categories", json={"name": "Tiefer", "parent_id": new}).status_code == 422
    groceries = category(filled, "groceries")
    assert filled.delete(f"/api/categories/{groceries}", params={"move_to": new}).status_code == 200
    assert filled.get("/api/transactions", params={"category": new}).json()["total"] == 1
    assert filled.delete(f"/api/categories/{category(filled, 'transfer')}").status_code == 422


def test_category_cannot_move_into_its_own_child(filled):
    parent = filled.post("/api/categories", json={"name": "Haushalt"}).json()["id"]
    child = filled.post("/api/categories", json={"name": "Garten", "parent_id": parent}).json()["id"]
    item = filled.get("/api/transactions").json()["items"][0]["id"]
    filled.put(f"/api/transactions/{item}/category", json={"category_id": parent})
    refused = filled.delete(f"/api/categories/{parent}", params={"move_to": child})
    assert refused.status_code == 422 and "Unterkategorie" in refused.json()["detail"]
    assert filled.get("/api/transactions", params={"category": parent}).json()["total"] == 1


def test_rule_for_a_transfer_can_be_undone(client):
    accounts = [client.post("/api/accounts", json={"name": n, "opening_date": "2026-01-01"}).json()["id"] for n in ("Giro", "Tagesgeld")]
    ids = [client.post("/api/transactions", json={"account_id": a, "booking_date": "2026-12-01", "amount_cents": c,
                                                  "counterparty": "Alex", "purpose": "Umbuchung"}).json()["id"]
           for a, c in zip(accounts, (-30_000, 30_000), strict=True)]

    def sources():
        items = {t["id"]: t for t in client.get("/api/transactions").json()["items"]}
        return [items[i]["category_source"] for i in ids]

    assert sources() == ["transfer", "transfer"]
    rule = client.post("/api/rules", json={"pattern": "alex", "amount_max": 0, "category_id": category(client, "hobby")}).json()
    assert rule["changed"] == 1 and sources() == ["rule", "transfer"]
    client.delete(f"/api/rules/{rule['id']}")
    assert sources() == ["transfer", "transfer"]


def test_ending_a_contract_through_the_api(client):
    account = client.post("/api/accounts", json={"name": "Giro", "opening_date": "2026-01-01"}).json()["id"]
    today = date.today()
    for back in range(1, 6):  # Die letzte Zahlung liegt höchstens einen Monat zurück, sonst gälte der Vertrag als beendet.
        client.post("/api/transactions", json={"account_id": account, "amount_cents": -1299, "counterparty": "Netflix",
                                               "booking_date": add_months(today, -back).isoformat()})
    client.post("/api/recurring/refresh")
    contract = client.get("/api/recurring").json()[0]

    def set_status(value):
        assert client.patch(f"/api/recurring/{contract['id']}", json={"status": value}).status_code == 200
        client.post("/api/recurring/refresh")
        return client.get("/api/recurring").json()[0]["status"]

    assert [set_status(s) for s in ("active", "ended", "active")] == ["active", "ended", "active"]


def test_budget_averages(client):
    assert client.get("/api/budgets/averages").json() == {"months": 0, "categories": {}}


def test_reports_reject_reversed_range(filled):
    assert filled.get("/api/reports/summary", params={"from": "2026-12-31", "to": "2026-12-01"}).status_code == 422


def test_demo_mode_works_without_login(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, demo=True)), base_url="http://localhost", headers={"X-Finanzen": "1"}) as demo:
        board = demo.get("/api/dashboard").json()
        assert len(board["accounts"]) == 6 and board["gaps"] == []
        assert demo.get("/api/forecast").json()["points"]
        assert not (tmp_path / "finanzen.db").exists()


def test_demo_never_touches_the_data_directory(tmp_path, monkeypatch):
    used = []
    monkeypatch.setattr("sys.argv", ["finanzen", "--demo", "--kein-browser", "--port", "0"])
    monkeypatch.setenv("FINANZEN_DATA_DIR", str(tmp_path / "echt"))

    def run(server, sockets):
        config = server.config.app.state.config
        used.append((config.db_path, config.db_path.exists()))
        sockets[0].close()

    monkeypatch.setattr("finanzen.server.Server.run", run)
    cli.main()
    cli.main()
    assert not (tmp_path / "echt").exists()
    assert [existed for _, existed in used] == [True, True]
    assert used[0][0] != used[1][0] and not used[0][0].parent.exists()  # jeder Start beginnt neu


def test_deleting_one_side_of_a_transfer_releases_the_other(client):
    def account(name, iban):
        return client.post("/api/accounts", json={"name": name, "iban": iban, "opening_date": "2026-01-01"}).json()["id"]

    def book(account_id, cents):
        return client.post("/api/transactions", json={"account_id": account_id, "booking_date": "2026-12-01", "amount_cents": cents,
                                                      "counterparty": "Alex", "purpose": "Umbuchung"}).json()["id"]

    def by_id():
        return {t["id"]: t for t in client.get("/api/transactions").json()["items"]}

    giro, savings = account("Giro", ""), account("Tagesgeld", "")
    out, into = book(giro, -30_000), book(savings, 30_000)
    assert by_id()[out]["transfer_peer_id"] == into and by_id()[out]["category_source"] == "transfer"
    client.delete(f"/api/transactions/{into}")
    assert (by_id()[out]["transfer_peer_id"], by_id()[out]["category_source"]) == (None, None)

    into = book(savings, 30_000)
    assert by_id()[out]["transfer_peer_id"] == into
    client.delete(f"/api/accounts/{savings}")
    assert (by_id()[out]["transfer_peer_id"], by_id()[out]["category_source"]) == (None, None)


def test_upgrade_from_the_first_schema(config, monkeypatch):
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:1])
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        conn.executescript("""
            INSERT INTO bank_connections(id, name, bank_code, url, login_name, last_sync_at, created_at)
                VALUES (1, 'DKB', '12030000', 'https://bank.example', 'x', '2026-12-10T08:00:00+00:00', '');
            INSERT INTO accounts(id, name, type, connection_id, last_sync_at, created_at) VALUES
                (1, 'Giro', 'giro', 1, '2026-12-10T08:00:00+00:00', ''), (2, 'Karte', 'credit_card', 1, '2026-11-20T08:00:00+00:00', '');
            INSERT INTO imports(id, account_id, source, label, created_at) VALUES
                (1, 1, 'csv', 'Umsatz.STA', '2026-12-01T10:00:00+00:00'), (2, 1, 'csv', 'umsatz.csv', '2026-12-02T10:00:00+00:00');
            INSERT INTO transactions(id, account_id, booking_date, amount_cents, counterparty, source, import_id, fingerprint, created_at) VALUES
                (1, 1, '2026-12-01', -100, 'A', 'csv', 1, 'a', '2026-12-01T10:00:01+00:00'),
                (2, 1, '2026-12-01', -200, 'B', 'csv', 2, 'b', '2026-12-02T10:00:01+00:00'),
                (3, 1, '2026-12-01', -300, 'C', 'csv', 2, 'c', '2026-11-30T10:00:00+00:00');
            INSERT INTO balance_anchors(account_id, date, amount_cents, source, created_at) VALUES
                (1, '2026-11-01', 5000, 'manual', '2026-11-01T10:00:00+00:00'), (1, '2026-12-02', 4400, 'csv', '2026-12-02T10:00:02+00:00');
            INSERT INTO deleted_fingerprints(account_id, fingerprint) VALUES (1, 'z');
        """)
    monkeypatch.undo()
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert [r[0] for r in conn.execute("SELECT origin FROM transactions ORDER BY id")] == ["MT940", "", ""]
        assert [tuple(r) for r in conn.execute("SELECT amount_cents, intraday FROM current_anchors ORDER BY date")] == [(5000, 0), (4400, 1)]
        assert ledger.load_ledgers(conn)[1].balance("2026-12-02") == 4400
        assert conn.execute("SELECT complete_until FROM bank_connections").fetchone()[0].startswith("2026-11-20")
        # Ein früher ergänzter eigener Eintrag (älter als der Import) bleibt bei der Rücknahme erhalten.
        undone = ingest.undo_import(conn, 2)
        assert (undone.deleted, undone.restored) == (1, 1)
        assert [tuple(r) for r in conn.execute("SELECT id, source FROM transactions ORDER BY id")] == [(1, "csv"), (3, "manual")]


def test_existing_database_is_upgraded(config, monkeypatch):
    """Fassung 0.1.0 (Migration 2) mit Daten: Kategorien, Regeln und Aufteilungen bleiben, wie sie waren."""
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:2])
        db.init_db(config.db_path)
    raw = db.connect(config.db_path)
    raw.executescript("""
        INSERT INTO accounts(id, name, type, created_at) VALUES (1, 'Giro', 'giro', 'x');
        INSERT INTO categories(id, name, kind) VALUES (1, 'Essen', 'expense'), (2, 'Haushalt', 'expense');
        INSERT INTO rules(id, field, match_type, pattern, category_id, created_at) VALUES (7, 'any', 'contains', 'REWE', 1, 'x');
        INSERT INTO transactions(id, account_id, booking_date, amount_cents, counterparty, category_id, category_source, fingerprint, source, created_at)
            VALUES (1, 1, '2026-12-01', -1000, 'REWE', 1, 'rule', 'a', 'manual', 'x'), (2, 1, '2026-12-02', -500, 'dm', NULL, NULL, 'b', 'manual', 'x');
        INSERT INTO transaction_splits(transaction_id, category_id, amount_cents) VALUES (2, 1, -200), (2, 2, -300);
    """)
    raw.commit()
    raw.close()
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        [rule] = conn.execute("SELECT * FROM rules").fetchall()
        assert (rule["id"], rule["pattern"], rule["category_id"], rule["tag_id"], rule["tax_type"]) == (7, "REWE", 1, None, None)
        assert [tuple(r) for r in conn.execute("SELECT category_id, amount_cents FROM entries ORDER BY amount_cents")] == [
            (1, -1000), (2, -300), (1, -200)]
        assert conn.execute("SELECT split_by_hand FROM transactions WHERE id = 2").fetchone()[0] == 1


def test_simultaneous_writers_wait_for_each_other(vault):
    """Erst lesen, dann schreiben: Speichert dazwischen jemand anderes, darf das nicht mit "database is locked" enden."""
    ready, errors = threading.Barrier(2), []

    def work(number):
        try:
            for _ in range(15):
                with vault.session() as conn:
                    ready.wait(timeout=5)
                    conn.executemany("DELETE FROM tags WHERE id = ?", [])  # öffnet eine Transaktion, ohne zu schreiben
                    count = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
                    conn.execute("INSERT INTO tags(name, name_key, created_at) VALUES (?, ?, '')", (f"{number}-{count}",) * 2)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            ready.abort()

    threads = [threading.Thread(target=work, args=(n,)) for n in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_migrations_are_repeatable(config):
    db.init_db(config.db_path)
    db.init_db(config.db_path)
