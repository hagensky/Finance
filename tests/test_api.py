import json

import pytest
import samples
from fastapi.testclient import TestClient

from finanzen import __main__ as cli
from finanzen import db
from finanzen.app import create_app
from finanzen.config import Config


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
    public = {"/api/session", "/api/setup", "/api/login"}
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


def test_database_file_is_private(client, config):
    assert config.db_path.stat().st_mode & 0o077 == 0
    assert config.data_dir.stat().st_mode & 0o077 == 0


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
    assert client.put(f"/api/transactions/{ids[0]}/category", json={"category_id": target}).json()["similar"] == 2
    client.put(f"/api/transactions/{ids[0]}/category", json={"category_id": target, "apply_similar": True})
    assert {i["category_id"] for i in client.get("/api/transactions").json()["items"]} == {target}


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


def test_backup_and_download(filled, config):
    name = filled.post("/api/backups", json={}).json()["name"]
    data = filled.get(f"/api/backups/{name}").content
    assert data.startswith(b"SQLite format 3")
    assert filled.get("/api/backups/..%2Ffinanzen.db").status_code == 404


def test_reports_reject_reversed_range(filled):
    assert filled.get("/api/reports/summary", params={"from": "2026-12-31", "to": "2026-12-01"}).status_code == 422


def test_demo_mode_works_without_login(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, demo=True)), base_url="http://localhost", headers={"X-Finanzen": "1"}) as demo:
        board = demo.get("/api/dashboard").json()
        assert len(board["accounts"]) == 5 and board["gaps"] == []
        assert demo.get("/api/forecast").json()["points"]
        assert not (tmp_path / "finanzen.db").exists()


def test_demo_never_touches_the_data_directory(tmp_path, monkeypatch):
    used = []
    monkeypatch.setattr("sys.argv", ["finanzen", "--demo", "--kein-browser"])
    monkeypatch.setenv("FINANZEN_DATA_DIR", str(tmp_path / "echt"))
    monkeypatch.setattr("uvicorn.run", lambda app, **_: used.append((app.state.config.db_path, app.state.config.db_path.exists())))
    cli.main()
    cli.main()
    assert not (tmp_path / "echt").exists()
    assert [existed for _, existed in used] == [True, True]
    assert used[0][0] != used[1][0] and not used[0][0].parent.exists()  # jeder Start beginnt neu


def test_migrations_are_repeatable(config):
    db.init_db(config.db_path)
    db.init_db(config.db_path)


def test_reset_password_on_the_command_line(client, config, monkeypatch, capsys):
    answers = iter(["neues-passwort-1", "neues-passwort-1", "a-passwort-1", "b-passwort-1"])
    monkeypatch.setattr("getpass.getpass", lambda _: next(answers))
    monkeypatch.setattr("sys.argv", ["finanzen", "passwort"])
    monkeypatch.setenv("FINANZEN_DATA_DIR", str(config.data_dir))
    cli.main()
    assert "Passwort geändert" in capsys.readouterr().out
    assert client.get("/api/accounts").status_code == 401  # bestehende Anmeldung beendet
    assert client.post("/api/login", json={"password": "ein-langes-passwort"}).status_code == 401
    assert client.post("/api/login", json={"password": "neues-passwort-1"}).status_code == 200
    with pytest.raises(SystemExit, match="stimmen nicht überein"):
        cli.main()
