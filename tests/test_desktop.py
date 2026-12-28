"""Start per Doppelklick und Einspielen von Sicherungen in der Oberfläche."""

import json
import logging
import shutil
import socket
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from conftest import HEADERS, PASSWORD, make_account, statement, tx
from fastapi.testclient import TestClient
from test_bank import StubConnector
from test_encryption import assert_unreadable, make_old_backup, names, old  # noqa: F401 – Fixture

from finanzen import desktop
from finanzen.app import create_app
from finanzen.banking.base import FetchedAccount
from finanzen.config import Config
from finanzen.instance import Instance, open_socket
from finanzen.server import IDLE_MINUTES, IdleWatch
from finanzen.services import backup
from finanzen.vault import Vault, VaultError


def ask(url, path="/api/session", post=False):
    request = urllib.request.Request(url + path, headers=HEADERS, method="POST" if post else "GET")
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as response:
        return json.load(response)


@contextmanager
def running(config):
    """Das Programm wie nach einem Doppelklick, mit echtem Webserver."""
    opened, ready = [], threading.Event()

    def browser(url):
        opened.append(url)
        ready.set()

    thread = threading.Thread(target=desktop.run, args=(config, browser))
    thread.start()
    assert ready.wait(20)
    try:
        yield opened[0], thread
    finally:
        if thread.is_alive():
            ask(opened[0], "/api/quit", post=True)
        thread.join(10)
        assert not thread.is_alive()


# --- Starten und beenden --------------------------------------------------------------------------


def test_second_start_opens_the_running_application(tmp_path):
    config = Config(data_dir=tmp_path / "daten", desktop=True)
    with running(config) as (url, thread):
        state = ask(url)
        assert state["desktop"] and state["setup_required"]
        opened = []
        desktop.run(config, opened.append)  # zweiter Doppelklick: kehrt sofort zurück
        assert opened == [url]
        assert ask(url, "/api/quit", post=True) == {"ok": True}
        thread.join(10)
        assert not thread.is_alive()
    assert not (config.data_dir / "laeuft.json").exists()
    with running(config):  # und wieder von vorn
        pass


def test_installer_stops_the_running_application(tmp_path, monkeypatch):
    config = Config(data_dir=tmp_path / "daten", desktop=True)
    monkeypatch.setenv("FINANZEN_DATA_DIR", str(config.data_dir))
    monkeypatch.setattr("sys.argv", ["Finanzen", "--beenden"])

    def stop():
        with pytest.raises(SystemExit) as result:
            desktop.main()
        return result.value.code

    assert stop() == 0 and not config.data_dir.exists()  # noch nie benutzt
    with running(config) as (_, thread):
        assert stop() == 0
        thread.join(1)
        assert not thread.is_alive()
    assert stop() == 0
    busy = Instance(config.data_dir)
    assert busy.acquire() and not Instance(config.data_dir).stop_running(wait=0.3)
    busy.release()


def test_simultaneous_double_clicks_start_only_once(tmp_path):
    config = Config(data_dir=tmp_path / "daten", desktop=True)
    opened, done = [], threading.Semaphore(0)

    def browser(url):
        opened.append(url)
        done.release()

    threads = [threading.Thread(target=desktop.run, args=(config, browser)) for _ in range(3)]
    for thread in threads:
        thread.start()
    assert all(done.acquire(timeout=20) for _ in threads)
    assert len(set(opened)) == 1
    ask(opened[0], "/api/quit", post=True)
    for thread in threads:
        thread.join(10)
    assert not any(t.is_alive() for t in threads)


def test_start_while_the_previous_one_is_still_shutting_down(tmp_path):
    config = Config(data_dir=tmp_path / "daten", desktop=True)
    leaving = Instance(config.data_dir)
    assert leaving.acquire()  # antwortet nicht mehr, hält aber noch die Sperre
    threading.Timer(0.5, leaving.release).start()
    with running(config) as (url, _):
        assert ask(url)["setup_required"]


def test_start_when_the_running_one_hangs(tmp_path):
    hanging = Instance(tmp_path / "daten")
    assert hanging.acquire()
    with pytest.raises(RuntimeError, match="antwortet aber nicht"):
        Instance(tmp_path / "daten").acquire_or_find(wait=0.3)
    hanging.release()


def test_two_data_directories_run_side_by_side(tmp_path):
    first, second = (Config(data_dir=tmp_path / name, desktop=True) for name in ("a", "b"))
    with running(first) as (url_a, _), running(second) as (url_b, _):
        assert url_a != url_b and ask(url_a)["instance"] != ask(url_b)["instance"]


def test_leftovers_of_a_crash_do_not_matter(tmp_path):
    config = Config(data_dir=tmp_path / "daten", desktop=True)
    config.data_dir.mkdir()
    (config.data_dir / "laeuft.lock").touch()
    (config.data_dir / "laeuft.json").write_text('{"port": 1, "id": "alt"}')
    with running(config) as (url, _):
        assert ask(url)["setup_required"]
    (config.data_dir / "laeuft.json").write_text("kaputt")
    assert Instance(config.data_dir).running_url() is None


def test_port_in_use():
    with open_socket("127.0.0.1", 0) as taken:
        port = taken.getsockname()[1]
        with pytest.raises(OSError):
            open_socket("127.0.0.1", port)
        with open_socket("127.0.0.1", port, attempts=5) as other:
            assert isinstance(other, socket.socket) and other.getsockname()[1] != port


def test_quit_exists_only_without_console(client):
    assert client.post("/api/quit", json={}).status_code == 404
    assert client.get("/api/session").json()["desktop"] is False


def test_other_sites_cannot_quit(tmp_path):
    config = Config(data_dir=tmp_path, desktop=True)
    app = create_app(config)
    stopped = []
    app.state.quit = lambda: stopped.append(True)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/quit").status_code == 403 and not stopped
        assert client.post("/api/quit", headers=HEADERS).status_code == 200 and stopped


def test_quits_when_no_page_is_open():
    quit_, busy = threading.Event(), [True]
    watch = IdleWatch(quit_.set, busy=lambda: busy[0], minute=0.002)
    watch.start()
    assert not quit_.wait(0.002 * IDLE_MINUTES * 4)  # ein laufender Bankabruf zählt als Benutzung
    busy[0] = False
    assert quit_.wait(5)

    quit_.clear()
    watch = IdleWatch(quit_.set, busy=lambda: False, minute=0.01)
    watch.start()
    for _ in range(100):
        watch.touch()
        time.sleep(0.005)
    assert not quit_.is_set()
    watch.stop()


def test_open_page_keeps_it_running(tmp_path):
    config = Config(data_dir=tmp_path / "daten", desktop=True)
    app = create_app(config)
    app.state.idle = IdleWatch(lambda: None, busy=lambda: False)
    app.state.idle._silent = 20
    with TestClient(app, base_url="http://localhost", headers=HEADERS) as client:
        client.get("/")
        assert app.state.idle._silent == 20
        client.get("/api/session")
        assert app.state.idle._silent == 0


def test_start_problems_are_shown(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(desktop, "show_error", shown.append)
    monkeypatch.setattr("sys.argv", ["Finanzen", "--kein-browser"])
    (tmp_path / "datei").touch()
    monkeypatch.setenv("FINANZEN_DATA_DIR", str(tmp_path / "datei"))
    with pytest.raises(SystemExit):
        desktop.main()
    assert len(shown) == 1 and "konnte nicht gestartet werden" in shown[0]


def test_address_is_shown_if_the_browser_does_not_open(monkeypatch):
    shown = []
    monkeypatch.setattr(desktop, "show_error", shown.append)
    desktop._open(lambda _: False, "http://localhost:8765")
    desktop._open(lambda _: True, "http://localhost:8765")
    assert len(shown) == 1 and "http://localhost:8765" in shown[0]


def test_works_without_standard_output(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr("sys.argv", ["Finanzen", "--demo"])
    started = threading.Event()

    def browser(url):
        assert ask(url)["demo"]
        started.set()
        ask(url, "/api/quit", post=True)

    monkeypatch.setattr("webbrowser.open", browser)
    desktop.main()
    assert started.is_set()


def test_error_log_holds_places_but_no_texts():
    try:
        try:
            raise KeyError("REWE 45,67")
        except KeyError as exc:
            raise ValueError("Umsatz REWE") from exc
    except ValueError:
        record = logging.LogRecord("uvicorn.error", logging.ERROR, __file__, 1, "Exception REWE", (), sys.exc_info())
    text = desktop._PlacesOnly().format(record)
    assert "ValueError" in text and "KeyError" in text and "test_desktop.py" in text
    assert "REWE" not in text


# --- Sicherung einspielen -------------------------------------------------------------------------


@pytest.fixture
def saved(tmp_path):
    """Sicherung von einem anderen Rechner."""
    vault = Vault(Config(data_dir=tmp_path / "alter-rechner"))
    vault.create("altes-passwort")
    with vault.session() as conn:
        make_account(conn, "Umgezogen")
    vault.confirm_recovery_key()
    return backup.create_backup(vault)


def send(client, path, source=None, **form):
    files = {"file": (source.name, source.read_bytes())} if source else None
    return client.post(path, data=form, files=files)


def test_setup_from_a_backup(anonymous, saved):
    assert send(anonymous, "/api/setup/restore", saved, secret="falsch").status_code == 403
    assert anonymous.get("/api/session").json()["setup_required"]
    assert send(anonymous, "/api/setup/restore", saved, secret="altes-passwort").json() == {"recovery_key": None}
    state = anonymous.get("/api/session").json()
    assert state["authenticated"] and not state["recovery_pending"]
    assert [a["name"] for a in anonymous.get("/api/accounts").json()] == ["Umgezogen"]


def test_strangers_cannot_restore(client, saved):
    client.cookies.clear()
    assert send(client, "/api/setup/restore", saved, secret="altes-passwort").status_code == 409
    # Abgelehnt, bevor der Inhalt gelesen wird: Sonst könnte jeder den Server mit großen Dateien füllen.
    broken = client.post("/api/setup/restore", content=b"kaputt", headers={"Content-Type": "multipart/form-data"})
    assert broken.status_code == 409
    assert send(client, "/api/restore", saved, secret="altes-passwort").status_code == 401


def test_restore_while_running(client, config, vault, saved):
    with vault.session() as conn:
        make_account(conn, "Vorher")
    name = client.post("/api/backups", json={}).json()["name"]
    client.app.state.sync._pins[1] = "geheim"
    assert send(client, "/api/restore", saved, secret="altes-passwort").status_code == 200
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Umgezogen"]
    assert client.app.state.sync.remembered_pin(1) is None
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 401
    # Zurück aus der eigenen Liste, mit dem damaligen Passwort
    assert send(client, "/api/restore", name=name, secret="altes-passwort").status_code == 403
    assert client.get("/api/session").json()["authenticated"]  # weiter angemeldet
    assert send(client, "/api/restore", name=name, secret=PASSWORD).status_code == 200
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Vorher"]
    assert send(client, "/api/restore", name="../finanzen.db", secret=PASSWORD).status_code == 404
    assert send(client, "/api/restore", config.key_path, secret=PASSWORD).status_code == 409
    assert not [f for f in config.data_dir.iterdir() if f.name.startswith(".unvollstaendig")]


@pytest.mark.parametrize("locked", ["finanzen.db", "finanzen.schluessel"])
def test_restore_changes_nothing_while_a_file_is_locked(client, config, vault, saved, monkeypatch, locked):
    """Datenbank und Schlüsseldatei passen nur zusammen. Lässt sich eine nicht austauschen, bleibt es bei beiden."""
    with vault.session() as conn:
        make_account(conn, "Vorher")
    before = config.key_path.read_bytes()
    replace = Path.replace

    def refuse(source, target):
        if locked in (source.name if source.parent == config.data_dir else "", target.name if source.name == "finanzen.schluessel" else ""):
            raise PermissionError("in Benutzung")
        return replace(source, target)

    monkeypatch.setattr("finanzen.services.restore.TRIES", 1)
    monkeypatch.setattr(Path, "replace", refuse)
    response = send(client, "/api/restore", saved, secret="altes-passwort")
    assert response.status_code == 409 and "bleibt alles beim Alten" in response.json()["detail"]
    monkeypatch.setattr(Path, "replace", replace)
    assert config.key_path.read_bytes() == before
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Vorher"]
    assert send(client, "/api/restore", saved, secret="altes-passwort").status_code == 200


def test_failed_setup_from_a_backup_leaves_nothing_behind(anonymous, config, saved, monkeypatch):
    replace, calls = Path.replace, []

    def refuse(source, target):
        if target == config.key_path and len(calls) < 2:
            calls.append(source)
            raise PermissionError("in Benutzung")
        return replace(source, target)

    monkeypatch.setattr("finanzen.services.restore.TRIES", 1)
    monkeypatch.setattr(Path, "replace", refuse)
    assert send(anonymous, "/api/setup/restore", saved, secret="altes-passwort").status_code == 409
    assert anonymous.get("/api/session").json()["setup_required"] and not config.db_path.exists()
    assert send(anonymous, "/api/setup/restore", saved, secret="altes-passwort").status_code == 200


def test_restore_when_the_key_file_is_lost(client, config, vault):
    with vault.session() as conn:
        make_account(conn, "Gerettet")
    name = client.post("/api/backups", json={}).json()["name"]
    config.key_path.unlink()
    state = client.get("/api/session").json()
    assert state["damaged"] and not state["setup_required"] and not state["authenticated"]
    assert state["backups"] == [name]  # zur Auswahl, ohne sie im Datenverzeichnis suchen zu müssen
    assert send(client, "/api/setup/restore", name=name, secret=PASSWORD).status_code == 200
    client.cookies.clear()
    state = client.get("/api/session").json()
    assert not state["damaged"] and state["backups"] == []
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Gerettet"]


def test_restore_when_key_and_database_do_not_match(client, config, vault, saved, tmp_path):
    name = client.post("/api/backups", json={}).json()["name"]
    shutil.copy(tmp_path / "alter-rechner" / "finanzen.schluessel", config.key_path)
    assert not client.get("/api/session").json()["damaged"]
    assert client.post("/api/login", json={"password": "altes-passwort"}).status_code == 409
    assert client.get("/api/session").json()["damaged"]  # das richtige Passwort hat nicht geholfen
    assert send(client, "/api/setup/restore", name=name, secret=PASSWORD).status_code == 200
    assert not client.get("/api/session").json()["damaged"]


def test_restore_an_old_unencrypted_file(anonymous, config, old):  # noqa: F811
    source = shutil.copy(make_old_backup(old, "finanzen-20261205-100000-000000-manuell.db"), config.data_dir.parent / "alt.db")
    for file in config.data_dir.glob("finanzen.*"):
        file.unlink()
    assert send(anonymous, "/api/setup/restore", source, secret=PASSWORD).json()["recovery_key"]
    assert anonymous.get("/api/transactions").json()["total"] == 500
    assert_unreadable(config.data_dir)


def test_no_restore_during_a_bank_sync(client, saved):
    release = threading.Event()

    class Slow(StubConnector):
        def fetch(self, interaction, since):
            release.wait(10)
            return super().fetch(interaction, since)

    with client.app.state.vault.session() as conn:
        conn.execute("INSERT INTO bank_connections(id, name, bank_code, url, login_name, created_at) VALUES (1, 'DKB', '1', 'https://x', 'x', '')")
    account = FetchedAccount(ref="giro", statement=statement(tx("2026-12-01", -5, "A"), account_name="giro"))
    session = client.app.state.sync.start(1, Slow(account), date(2026, 12, 1))
    response = send(client, "/api/restore", saved, secret="altes-passwort")
    assert response.status_code == 409 and "Bankabruf" in response.json()["detail"]
    release.set()
    while not session.finished:
        time.sleep(0.01)
    assert send(client, "/api/restore", saved, secret="altes-passwort").status_code == 200


def test_restore_waits_for_requests_and_holds_new_ones(client, vault, saved):
    """Während andere Seiten laden, darf kein Zugriff auf eine halb ausgetauschte Datenbank treffen."""
    done = threading.Event()

    def browse():
        codes = set()
        while not done.is_set():
            codes.add(client.get("/api/accounts").status_code)
        return codes

    with ThreadPoolExecutor(4) as pool:
        pages = [pool.submit(browse) for _ in range(4)]
        try:
            for _ in range(5):
                assert send(client, "/api/restore", saved, secret="altes-passwort").status_code == 200
        finally:
            done.set()
        assert set.union(*(p.result() for p in pages)) <= {200, 401}
    assert names(vault) == {"Umgezogen"}


def test_nobody_gets_in_while_files_are_exchanged(client, vault, saved, monkeypatch):
    """Zwischen dem Austausch von Datenbank und Schlüsseldatei passt beides nicht zusammen."""
    seen = []

    def visit():
        with vault.session() as conn:
            seen.append([a["name"] for a in conn.execute("SELECT name FROM accounts")])

    visitor = threading.Thread(target=visit)

    def between(_folder):
        visitor.start()
        time.sleep(0.2)
        assert not seen and visitor.is_alive()

    monkeypatch.setattr("finanzen.services.restore.sync_folder", between)
    assert send(client, "/api/restore", saved, secret="altes-passwort").status_code == 200
    visitor.join(5)
    assert seen == [["Umgezogen"]]


def test_old_logins_in_a_backup_are_void(client):
    name = client.post("/api/backups", json={}).json()["name"]
    cookies = dict(client.cookies)
    assert send(client, "/api/restore", name=name, secret=PASSWORD).status_code == 200
    client.cookies.clear()
    client.cookies.update(cookies)
    assert not client.get("/api/session").json()["authenticated"]


def test_replacing_gives_up_while_someone_is_working(vault):
    with vault.session(), pytest.raises(VaultError, match="in Benutzung"), vault._gate.exclusive(timeout=0.05):
        raise AssertionError("darf nicht hineinkommen")
    with vault._gate.exclusive(timeout=0.05):
        pass


def test_demo_refuses_restore(tmp_path, saved):
    with TestClient(create_app(Config(data_dir=tmp_path / "demo", demo=True)), base_url="http://localhost", headers=HEADERS) as demo:
        for path in ("/api/restore", "/api/setup/restore"):
            assert send(demo, path, saved, secret="altes-passwort").status_code == 409
