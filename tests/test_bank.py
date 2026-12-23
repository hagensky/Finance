import json
import time
from datetime import date

import fake_bank
import pytest
from fints.models import SEPAAccount

from finanzen import db
from finanzen.banking.base import BankError, ConnectionSettings
from finanzen.banking.fints_connector import FinTSConnector


class Autopilot:
    """Beantwortet Rückfragen sofort."""

    def __init__(self, choice=None):
        self.choice, self.log = choice, []

    def progress(self, message):
        self.log.append(message)

    def choose(self, title, options):
        self.log.append([o.label for o in options])
        return self.choice or options[0].id

    def enter_tan(self, challenge):
        raise AssertionError("keine TAN erwartet")

    def await_app_approval(self, challenge, is_approved, first_wait, next_wait, automatic):
        self.log.append(("app", challenge.text, automatic))
        while not is_approved():
            pass


@pytest.fixture
def bank():
    server = fake_bank.FakeBank()
    yield server
    server.close()


def settings(bank, **extra):
    return ConnectionSettings(**{"bank_code": "12030000", "url": bank.url, "login_name": fake_bank.LOGIN,
                                 "pin": fake_bank.PIN, "product_id": "TESTPRODUKT", **extra})


def test_full_fetch_with_app_approval(bank):
    pilot = Autopilot()
    connector = FinTSConnector(settings(bank))
    result = connector.fetch(pilot, date(2026, 12, 1))
    assert ("app", "Bitte bestätige die Anmeldung in der DKB-App.", True) in pilot.log
    giro, card, savings = result.accounts

    assert (giro.statement.account_type, giro.statement.iban) == ("giro", fake_bank.IBAN)
    assert [(t.counterparty, t.amount_cents) for t in giro.statement.transactions] == [
        ("REWE Markt GmbH", -4567), ("Muster AG", 250000)]
    assert (giro.statement.balance_cents, giro.statement.balance_date) == (123456, date(2026, 12, 20))

    assert (card.statement.account_type, card.statement.card_last4) == ("credit_card", "4711")
    assert card.statement.transactions[0].counterparty == "Café Morgenrot"
    assert card.statement.balance_cents == -1240
    assert savings.statement.account_type == "savings"
    assert result.tan_mechanism == "940"


def test_second_fetch_reuses_saved_state(bank):
    first = FinTSConnector(settings(bank)).fetch(Autopilot(), date(2026, 12, 1))
    bank.requests.clear()
    bank.polls = 0
    again = FinTSConnector(settings(bank, client_state=first.client_state, tan_mechanism="940")).fetch(
        Autopilot(), date(2026, 12, 1))
    assert len(again.accounts[0].statement.transactions) == 2
    assert not any(b"HKSYN" in r for r in bank.requests)


def test_user_chooses_between_methods():
    bank = fake_bank.FakeBank(methods=("913", "940"))
    try:
        pilot = Autopilot(choice="940")
        assert FinTSConnector(settings(bank)).fetch(pilot, date(2026, 12, 1)).tan_mechanism == "940"
        assert ["DKB-App", "chipTAN QR"] in pilot.log
    finally:
        bank.close()


def test_wrong_pin_stops_after_one_attempt(bank):
    with pytest.raises(BankError) as error:
        FinTSConnector(settings(bank, pin="falsch")).fetch(Autopilot(), date(2026, 12, 1))
    assert error.value.forget_pin
    assert "9931" in str(error.value)
    assert len(bank.requests) == 1


def test_diagnostics_contain_no_personal_data(bank):
    connector = FinTSConnector(settings(bank))
    connector.fetch(Autopilot(), date(2026, 12, 1))
    report = json.dumps(connector.diagnostics, ensure_ascii=False)
    assert "DKB-App" in report and "HIKAZS" not in report
    for secret in (fake_bank.PIN, fake_bank.LOGIN, fake_bank.IBAN, fake_bank.CARD, "4711", "202051", "REWE", "Muster",
                   "Beispiel", "2500", "1234,56"):
        assert secret not in report, secret


def test_client_refuses_to_pay(bank):
    client = FinTSConnector(settings(bank))._create_client()
    account = SEPAAccount(fake_bank.IBAN, "BYLADEM1001", "202051", "", "12030000")
    with pytest.raises(PermissionError):
        client.simple_sepa_transfer(account, "DE88120300001000222299", "BYLADEM1001", "X", 1, "Y", "Z")
    assert not any(b"HKCCS" in r for r in bank.requests)


def test_requires_https_and_product_id():
    with pytest.raises(BankError, match="https"):
        FinTSConnector(ConnectionSettings("12030000", "http://bank.example/fints", "a", "b", product_id="x"))
    with pytest.raises(BankError, match="Produkt-ID"):
        FinTSConnector(ConnectionSettings("12030000", "https://bank.example/fints", "a", "b"))


def test_unreachable_bank():
    with pytest.raises(BankError, match="nicht erreichbar"):
        FinTSConnector(ConnectionSettings("12030000", "http://127.0.0.1:9/fints", "a", "b", product_id="x")).fetch(
            Autopilot(), date(2026, 12, 1))


def _wait(client, session_id, statuses):
    for _ in range(200):
        state = client.get(f"/api/bank/sync/{session_id}").json()
        if state["status"] in statuses:
            return state
        time.sleep(0.05)
    raise AssertionError(state)


def _connect(client, config, bank):
    client.put("/api/settings", json={"fints_product_id": "TESTPRODUKT"})
    connection = client.post("/api/bank/connections", json={"name": "DKB", "login_name": fake_bank.LOGIN}).json()["id"]
    with db.session(config.db_path) as conn:  # Die API erlaubt nur https-Adressen.
        conn.execute("UPDATE bank_connections SET url = ?", (bank.url,))
    return connection


def test_sync_through_the_api(client, config, bank):
    connection = _connect(client, config, bank)
    client.post("/api/accounts", json={"name": "Mein Giro", "iban": fake_bank.IBAN, "opening_date": "2026-01-01"})
    started = client.post(f"/api/bank/connections/{connection}/sync",
                          json={"pin": fake_bank.PIN, "remember_pin": True, "since": "2026-12-01"})
    assert started.status_code == 200, started.text
    waiting = _wait(client, started.json()["id"], ("app",))
    assert "DKB-App" in waiting["message"]
    client.post(f"/api/bank/sync/{waiting['id']}/answer", json={"value": "ok"})
    done = _wait(client, waiting["id"], ("done", "error"))
    assert done["status"] == "done", done
    names = {a["name"]: a for a in done["accounts"]}
    assert names["Mein Giro"]["new_count"] == 2 and not names["Mein Giro"]["created"]
    assert names["DKB Visa Kreditkarte"]["created"]

    listing = client.get("/api/bank/connections").json()["connections"][0]
    assert listing["last_status"] == "done" and listing["pin_remembered"] and "client_state" not in listing
    report = client.get(f"/api/bank/connections/{connection}/diagnostics").text
    assert fake_bank.IBAN not in report

    # Zweiter Abruf ohne erneute PIN-Eingabe bringt nichts doppelt.
    bank.polls = 5
    again = client.post(f"/api/bank/connections/{connection}/sync", json={"since": "2026-12-01"}).json()
    assert _wait(client, again["id"], ("done", "error"))["message"].startswith("Alles aktuell")


def test_pin_is_never_written_to_disk(client, config, bank):
    connection = _connect(client, config, bank)
    bank.approve_after = 1
    started = client.post(f"/api/bank/connections/{connection}/sync", json={"pin": fake_bank.PIN, "remember_pin": True}).json()
    _wait(client, started["id"], ("done",))
    for file in config.data_dir.rglob("*"):
        if file.is_file():
            assert fake_bank.PIN.encode() not in file.read_bytes(), file


def test_cancel_sync(client, config, bank):
    connection = _connect(client, config, bank)
    bank.approve_after = 10_000
    started = client.post(f"/api/bank/connections/{connection}/sync", json={"pin": fake_bank.PIN}).json()
    _wait(client, started["id"], ("app",))
    assert client.post(f"/api/bank/connections/{connection}/sync", json={"pin": "x"}).status_code == 422
    client.post(f"/api/bank/sync/{started['id']}/cancel", json={})
    assert _wait(client, started["id"], ("cancelled", "done", "error"))["status"] == "cancelled"

