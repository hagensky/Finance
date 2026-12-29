import json
import socket
import sqlite3
import ssl
import threading
import time
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import fake_bank
import pytest
from conftest import make_account, statement, tx
from fints.models import SEPAAccount

from finanzen.banking.base import BankError, ConnectionSettings, FetchedAccount, FetchResult
from finanzen.banking.fints_connector import FinTSConnector
from finanzen.banking.sync import store_result
from finanzen.importers.mt535 import parse_positions
from finanzen.services import holdings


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


@pytest.mark.parametrize("with_tan", [False, True])
def test_depot_positions(conn, with_tan):
    server = fake_bank.FakeBank(depot=fake_bank.DEPOT_STATEMENT, depot_tan=with_tan)
    try:
        connector, pilot = FinTSConnector(settings(server)), Autopilot()
        result = connector.fetch(pilot, date(2026, 12, 1))
    finally:
        server.close()
    assert (("app", "Bitte bestätige die Depotabfrage.", True) in pilot.log) == with_tan
    depot = result.accounts[-1]
    assert (depot.error, depot.statement.account_type, depot.statement.balance_cents) == (None, "depot", 1609267)
    etf, bond = depot.statement.positions
    assert (etf.name, etf.isin, etf.quantity, etf.value_cents, etf.cost_cents) == (
        "BEISPIEL ETF ÜBERSEE", "XF0000000001", Decimal("135.25"), 1326667, 1109997)
    assert (bond.name, bond.quantity, bond.price, bond.value_cents, bond.cost_cents) == (
        "MUSTER ANLEIHE 26/36", 1, 2826, 282600, None)
    assert connector.diagnostics["accounts"][-1]["positions"] == {"count": 2, "isin": 2, "cost": 1}

    connection = conn.execute("INSERT INTO bank_connections(name, bank_code, url, login_name, created_at) VALUES ('DKB', '', '', '', '')").lastrowid
    account = next(a["account_id"] for a in store_result(conn, connection, result) if a["name"] == "DKB Broker")
    shown = holdings.overview(conn, account, date.today())
    assert shown["sum_cents"] == shown["balance_cents"] == 1609267
    assert [p["name"] for p in shown["positions"]] == ["BEISPIEL ETF ÜBERSEE", "MUSTER ANLEIHE 26/36"]


def test_depot_statement_in_parts():
    """Die Bank darf die Aufstellung überall trennen, auch mitten in einer Zeile."""
    text = fake_bank.DEPOT_STATEMENT.replace("\n", "\r\n")
    whole = parse_positions([text])
    assert [p.value_cents for p in whole] == [1326667, 282600]
    for cut in range(1, len(text)):
        assert parse_positions([text[:cut], text[cut:]]) == whole, cut
    lines = text.splitlines()
    # Vollständige Zeilen, nur der Umbruch zwischen beiden Teilen fehlt.
    border = lines.index(":16S:FIN") + 1
    assert parse_positions(["\r\n".join(lines[:border]), "\r\n".join(lines[border:])]) == whole
    with pytest.raises(ValueError, match="unvollständig"):
        parse_positions([text[:text.index(":16S:FIN")], text[text.index(":16R:FIN"):]])


@pytest.mark.parametrize("answer", ["0020", ":16R:GENL\n:16S:GENL\n-\n"])
def test_unreadable_depot_is_an_error_and_not_zero(answer):
    server = fake_bank.FakeBank(depot=answer)
    try:
        depot = FinTSConnector(settings(server)).fetch(Autopilot(), date(2026, 12, 1)).accounts[-1]
    finally:
        server.close()
    assert "Abruf nicht möglich" in depot.error and depot.statement.balance_cents is None


def test_empty_depot():
    server = fake_bank.FakeBank(depot="3010")
    try:
        depot = FinTSConnector(settings(server)).fetch(Autopilot(), date(2026, 12, 1)).accounts[-1]
    finally:
        server.close()
    assert (depot.error, depot.statement.positions, depot.statement.balance_cents) == (None, [], 0)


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


@pytest.mark.parametrize("known", [False, True])  # erster Abruf und spätere gehen verschieden vor
@pytest.mark.parametrize("code, reason, text", [
    ("9078", "FinTS-Produkt ist nicht registriert.", "Die Bank kennt deine Registrierungsnummer noch nicht."),
    ("9999", "Wartungsarbeiten.", "Die Bank hat den Abruf nicht ausgeführt.")])
def test_reason_of_the_bank_wins_over_the_errors_that_follow(bank, known, code, reason, text):
    state = FinTSConnector(settings(bank)).fetch(Autopilot(), date(2026, 12, 1)).client_state if known else None
    bank.refusal = f"9800::Dialog abgebrochen.+{code}::Dialog abgebrochen \x13 {reason}+3079::Bitte wenden Sie sich an den Hersteller."
    connector = FinTSConnector(settings(bank, client_state=state, tan_mechanism="940" if known else None))
    with pytest.raises(BankError) as failure:
        connector.fetch(Autopilot(), date(2026, 12, 1))
    message = str(failure.value)
    assert message.startswith(text) and message.endswith(f"Meldung der Bank: Dialog abgebrochen – {reason} ({code}).")
    assert "Serveradresse" not in message and not failure.value.forget_pin
    assert connector.diagnostics["connection"]["http_status"] == 400


def _failed_connection(url):
    """Meldung und Bericht eines Abrufs, der schon an der Verbindung scheitert."""
    connector = FinTSConnector(ConnectionSettings("12030000", url, "beispielnutzer", "geheim-pin", product_id="TESTPRODUKT"))
    with pytest.raises(BankError) as failure:
        connector.fetch(Autopilot(), date(2026, 12, 1))
    assert not failure.value.forget_pin
    assert not any(secret in json.dumps(connector.diagnostics) for secret in ("beispielnutzer", "geheim-pin", "TESTPRODUKT"))
    return str(failure.value), connector.diagnostics["connection"]


@pytest.fixture
def no_proxy(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


def _raise(error):
    def fail(*_args, **_kwargs):
        raise error
    return fail


def test_unreachable_bank_names_the_reason(no_proxy, monkeypatch):
    message, report = _failed_connection("http://127.0.0.1:9/fints")
    assert "nicht erreichbar" in message and "nimmt gerade keine Verbindung an" in message
    assert (report["problem"], report["server"], report["errors"][-1]) == ("refused", "127.0.0.1", "ConnectionRefusedError")
    monkeypatch.setattr("socket.getaddrinfo", _raise(socket.gaierror(11001, "getaddrinfo failed")))
    message, report = _failed_connection("https://bank.invalid/fints")
    assert "bank.invalid wurde nicht gefunden" in message
    assert (report["problem"], report["error_number"]) == ("name", 11001)


@pytest.mark.parametrize("error, problem", [
    (PermissionError(13, "WinError 10013"), "blocked"), (TimeoutError("timed out"), "timeout"), (ConnectionResetError(10054, "reset"), "aborted"),
    (ssl.SSLEOFError(8, "EOF"), "tls"), (OSError(10051, "unreachable"), "other")])
def test_connection_problems_are_told_apart(no_proxy, monkeypatch, error, problem):
    monkeypatch.setattr("urllib3.util.connection.create_connection", _raise(error))
    message, report = _failed_connection("https://bank.invalid/fints")
    assert message.startswith("Der Bankserver ist nicht erreichbar. ")
    assert report["problem"] == problem


def test_broken_proxy_is_named(no_proxy, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    message, report = _failed_connection("https://bank.invalid/fints")
    assert report["problem"] == "proxy" and "Proxyserver" in message


@contextmanager
def _server(status=200, location=None, certificate=None):
    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "Testserver", ""

        def do_POST(self):
            requests.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.end_headers()

        def log_message(self, *_args):
            pass

    requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.handle_error = lambda *_: None  # Der Blick auf das Zertifikat endet ohne Anfrage.
    if certificate:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield f"{'https' if certificate else 'http'}://127.0.0.1:{server.server_port}/fints", requests
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("status, text", [(503, "Störung (Fehler 503)"), (403, "lehnt die Anfrage aber ab (Fehler 403)")])
def test_bank_answers_with_an_error(status, text):
    with _server(status) as (url, _):
        message, report = _failed_connection(url)
    assert text in message and "nicht erreichbar" not in message
    assert (report["problem"], report["http_status"]) == ("http", status) and report["answered_by"] == "Testserver"


def test_moved_bank_server_is_not_followed():
    with _server() as (elsewhere, requests), _server(302, f"{elsewhere}/neu?sitzung=1") as (url, _):
        message, report = _failed_connection(url)
        assert not requests
    assert f"andere Adresse ({report['redirect_to']})" in message and "sitzung" not in message
    assert report["redirect_to"].endswith("/fints/neu")


def test_unknown_certificate_is_refused_and_its_issuer_named():
    with _server(certificate=Path(__file__).with_name("unbekannter_aussteller.pem")) as (url, requests):
        message, report = _failed_connection(url)
    assert not requests  # nichts übertragen
    assert "Stelle („Erfundener Virenschutz“)" in message and "Virenschutz verschlüsselte Verbindungen" in message
    assert (report["problem"], report["issuer"]) == ("certificate", "Erfundener Virenschutz")


def _wait(client, session_id, statuses):
    for _ in range(200):
        state = client.get(f"/api/bank/sync/{session_id}").json()
        if state["status"] in statuses:
            return state
        time.sleep(0.05)
    raise AssertionError(state)


def _connect(client, bank):
    client.put("/api/settings", json={"fints_product_id": "TESTPRODUKT"})
    connection = client.post("/api/bank/connections", json={"name": "DKB", "login_name": fake_bank.LOGIN}).json()["id"]
    with client.app.state.vault.session() as conn:  # Die API erlaubt nur https-Adressen.
        conn.execute("UPDATE bank_connections SET url = ?", (bank.url,))
    return connection


def test_sync_through_the_api(client, bank):
    connection = _connect(client, bank)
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
    connection = _connect(client, bank)
    bank.approve_after = 1
    started = client.post(f"/api/bank/connections/{connection}/sync", json={"pin": fake_bank.PIN, "remember_pin": True}).json()
    _wait(client, started["id"], ("done",))
    # Die Datei selbst ist verschlüsselt und immer unauffällig, deshalb auch den entschlüsselten Inhalt durchsuchen.
    with client.app.state.vault.session() as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        values = [v for t in tables for row in conn.execute(f'SELECT * FROM "{t}"') for v in row if isinstance(v, (str, bytes))]
    content = b"\n".join(v.encode() if isinstance(v, str) else v for v in values)
    assert fake_bank.LOGIN.encode() in content and fake_bank.PIN.encode() not in content
    for file in config.data_dir.rglob("*"):
        if file.is_file():
            assert fake_bank.PIN.encode() not in file.read_bytes(), file


def test_cancel_sync(client, bank):
    connection = _connect(client, bank)
    bank.approve_after = 10_000
    started = client.post(f"/api/bank/connections/{connection}/sync", json={"pin": fake_bank.PIN}).json()
    _wait(client, started["id"], ("app",))
    assert client.post(f"/api/bank/connections/{connection}/sync", json={"pin": "x"}).status_code == 422
    client.post(f"/api/bank/sync/{started['id']}/cancel", json={})
    assert _wait(client, started["id"], ("cancelled", "done", "error"))["status"] == "cancelled"


# --- Ablauf und Zuordnung ohne Bankserver ---------------------------------------------------------


class StubConnector:
    """Liefert vorbereitete Konten, ohne eine Verbindung aufzubauen."""

    def __init__(self, *accounts):
        self.diagnostics = {}
        self.result = FetchResult(accounts=list(accounts))

    def fetch(self, interaction, since):
        return self.result


def fetched(ref, *transactions, error=None, unsupported=False, **extra):
    return FetchedAccount(ref=ref, statement=statement(*transactions, account_name=ref, **extra), error=error, unsupported=unsupported)


@pytest.fixture
def manager(client):
    with client.app.state.vault.session() as conn:
        conn.execute("INSERT INTO bank_connections(id, name, bank_code, url, login_name, created_at) "
                     "VALUES (1, 'DKB', '12030000', 'https://bank.example', 'x', '')")
    return client.app.state.sync


def run(manager, connector, since):
    session = manager.start(1, connector, since)
    for _ in range(200):
        if session.finished:
            return session.snapshot()
        time.sleep(0.02)
    raise AssertionError("Abruf hängt")


def default_since(client):
    return date.fromisoformat(client.get("/api/bank/connections").json()["connections"][0]["default_since"])


def test_failed_account_is_fetched_again_from_where_it_stopped(client, manager):
    first = date.today() - timedelta(days=90)
    assert default_since(client) == first
    run(manager, StubConnector(fetched("giro"), fetched("tagesgeld")), first)
    with client.app.state.vault.session() as conn:
        conn.execute("UPDATE bank_connections SET complete_until = ?", ((date.today() - timedelta(days=40)).isoformat(),))
    expected = date.today() - timedelta(days=50)

    assert run(manager, StubConnector(fetched("giro"), fetched("tagesgeld", error="Störung")), expected)["status"] == "done"
    assert default_since(client) == expected
    # Ein von Hand später gewählter Beginn lässt eine Lücke, die der nächste Abruf noch schließen muss.
    run(manager, StubConnector(fetched("giro"), fetched("tagesgeld")), date.today() - timedelta(days=5))
    assert default_since(client) == expected
    # Konten, die es über FinTS nie gibt, halten den Stand nicht auf.
    run(manager, StubConnector(fetched("giro"), fetched("tagesgeld"), fetched("karte", error="Nicht über FinTS", unsupported=True)), expected)
    assert default_since(client) == date.today() - timedelta(days=10)


def test_sync_ends_even_if_the_outcome_cannot_be_saved(client, manager, monkeypatch):
    def locked(*_):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("finanzen.banking.sync._store_outcome", locked)
    connector = StubConnector(fetched("giro", tx("2026-12-01", -5, "A")))
    assert run(manager, connector, date(2026, 12, 1))["status"] == "done"
    monkeypatch.undo()
    assert run(manager, connector, date(2026, 12, 1))["status"] == "done"


def test_card_with_another_number_is_a_different_card(conn):
    conn.execute("INSERT INTO bank_connections(id, name, bank_code, url, login_name, created_at) VALUES (1, 'DKB', '1', '', '', '')")
    old = make_account(conn, "Alte Karte", "credit_card", institution="DKB", card_last4="1111")

    def store(number):
        card = fetched(f"karte-{number}", tx("2026-12-01", -5, "A"), account_type="credit_card", institution="DKB", card_last4=number)
        return store_result(conn, 1, FetchResult(accounts=[card]))[0]

    other = store("2222")
    assert other["created"] and other["account_id"] != old
    # Ohne bekannte Nummer auf einer Seite bleibt die Zuordnung über Bank und Art.
    unknown = make_account(conn, "Karte aus CSV", "credit_card", institution="DKB")
    third = store("3333")
    assert (third["account_id"], third["created"]) == (unknown, False)
    assert conn.execute("SELECT card_last4 FROM accounts WHERE id = ?", (unknown,)).fetchone()[0] == "3333"
