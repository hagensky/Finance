"""Verschlüsselung: ohne Schlüssel kein Zugriff, Umwandlung älterer Datenbanken, Wiederherstellung."""

import hashlib
import json
import shutil
import sqlite3 as plain_sqlite
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import samples
from conftest import HEADERS, PASSWORD, is_private, make_account
from fastapi.testclient import TestClient
from sqlcipher3 import dbapi2 as sqlite3

from finanzen import __main__ as cli
from finanzen import db, keyfile, seed
from finanzen.app import create_app
from finanzen.config import Config
from finanzen.keyfile import KeyFile, WrongSecret
from finanzen.services import backup
from finanzen.services.restore import restore
from finanzen.vault import Locked, Vault, VaultError

SECRET_TEXTS = (b"REWE", b"Stadtwerke", b"SQLite format 3", b"CREATE TABLE", b"counterparty")


def upload(client):
    response = client.post("/api/imports/commit", files={"file": ("umsaetze.csv", samples.DKB_GIRO.encode(), "text/csv")})
    assert response.status_code == 200, response.text


def start(config):
    """Wie ein Neustart: neue Anwendung, gleiche Daten."""
    return TestClient(create_app(config), base_url="http://localhost", headers=HEADERS)


def files(folder):
    return [f for f in folder.rglob("*") if f.is_file()]


def assert_unreadable(folder, *extra):
    assert files(folder)
    for file in files(folder):
        content = file.read_bytes()
        for text in (*SECRET_TEXTS, *extra):
            assert text not in content, (file.name, text)


def names(vault):
    with vault.session() as conn:
        return {r[0] for r in conn.execute("SELECT name FROM accounts")}


def restore_into(config, source, secret):
    """Wie auf der Kommandozeile: eigener Zugang zu den Daten, ohne laufende Anwendung."""
    vault = Vault(config)
    result = restore(vault, source, secret)
    return SimpleNamespace(vault=vault, recovery_key=result.recovery_key, previous=result.previous)


def content(conn):
    tables = sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
    return {t: sorted(map(repr, (tuple(r) for r in conn.execute(f'SELECT * FROM "{t}"')))) for t in tables}


# --- Ohne Schlüssel kein Zugriff ------------------------------------------------------------------


def test_nothing_on_disk_is_readable(client, config, vault):
    upload(client)
    name = client.post("/api/backups", json={}).json()["name"]
    with vault.session() as conn:  # offene Verbindung, damit auch die WAL-Datei dabei ist
        conn.execute("UPDATE transactions SET note = 'REWE Notiz'")
        conn.commit()
        assert config.db_path.with_name("finanzen.db-wal").stat().st_size > 0
        assert_unreadable(config.data_dir, PASSWORD.encode(), vault.key.encode(), bytes.fromhex(vault.key))
        assert conn.execute("SELECT COUNT(*) FROM transactions WHERE counterparty LIKE 'REWE%'").fetchone()[0] == 1
    assert {f.name for f in files(config.data_dir)} >= {"finanzen.db", "finanzen.schluessel", name}


def test_database_and_backups_need_the_key(client, config, vault, tmp_path):
    upload(client)
    downloaded = client.get(f"/api/backups/{client.post('/api/backups', json={}).json()['name']}").content
    (tmp_path / "geladen.sicherung").write_bytes(downloaded)
    with zipfile.ZipFile(tmp_path / "geladen.sicherung") as archive:
        assert sorted(archive.namelist()) == ["LIESMICH.txt", "finanzen.db", "finanzen.schluessel"]
        archive.extractall(tmp_path / "ausgepackt")
    for path in (config.db_path, tmp_path / "ausgepackt" / "finanzen.db"):
        for key in (None, "00" * 32):
            with pytest.raises(sqlite3.DatabaseError, match="not a database"):
                db.connect(path, key)
        with pytest.raises(plain_sqlite.DatabaseError):
            plain_sqlite.connect(path).execute("SELECT * FROM sqlite_master").fetchall()
        with db.session(path, vault.key) as conn:
            assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 3
    assert client.get("/api/backups/..%2Ffinanzen.db").status_code == 404
    assert client.get("/api/backups/finanzen.schluessel").status_code == 404


def test_files_are_private(client, config, vault):
    client.post("/api/backups", json={})
    assert all(is_private(f) for f in files(config.data_dir))
    restore_into(config, backup.create_backup(vault), PASSWORD)
    assert all(is_private(f) for f in files(config.data_dir))


def test_locked_after_restart(client, config):
    upload(client)
    cookies = dict(client.cookies)
    with start(config) as again:
        again.cookies.update(cookies)
        assert again.get("/api/accounts").status_code == 401
        state = again.get("/api/session").json()
        assert not state["authenticated"] and not state["setup_required"] and not state["encrypts_on_login"]
        with pytest.raises(Locked):
            again.app.state.vault.key  # noqa: B018
        assert again.post("/api/setup", json={"password": "ein-anderes-passwort"}).status_code == 409
        assert again.post("/api/login", json={"password": "falsch-falsch"}).status_code == 401
        assert again.post("/api/login", json={"password": PASSWORD}).json() == {"recovery_key": None}
        assert again.get("/api/transactions").json()["total"] == 3


def test_setup_never_replaces_an_encrypted_database(config, vault):
    add_account(vault, "Bleibt")
    with pytest.raises(VaultError, match="bereits ein Passwort"):
        Vault(config).create("ein-anderes-passwort")
    assert names(vault) == {"Bleibt"}


def test_key_derivation_with_real_cost(monkeypatch):
    monkeypatch.setitem(keyfile._SCRYPT, "n", 2**17)
    file, key, recovery = KeyFile.create("Pässwort mit Ümlaut")
    assert file.slots["password"]["n"] == 2**17
    assert file.unwrap("password", "Pa\u0308sswort mit U\u0308mlaut") == key  # zerlegte Umlaute, etwa von macOS
    assert file.unwrap("recovery", recovery) == key
    with pytest.raises(WrongSecret):
        file.unwrap("password", recovery)


@pytest.mark.parametrize("damage", ["", "{}", "[]", '{"version": 1, "id": "x", "password": {}, "recovery": {}}', None])
def test_damaged_or_missing_key_file(client, config, damage):
    if damage is None:
        config.key_path.unlink()
    else:
        config.key_path.write_text(damage)
    assert client.get("/api/accounts").status_code == 401
    assert client.get("/api/session").json()["setup_required"] is False
    response = client.post("/api/login", json={"password": PASSWORD})
    assert response.status_code == 409 and "Schlüsseldatei" in response.json()["detail"]


def test_key_file_of_another_database(client, config, tmp_path):
    Vault(Config(data_dir=tmp_path / "andere")).create(PASSWORD)
    shutil.copy(tmp_path / "andere" / "finanzen.schluessel", config.key_path)
    assert client.get("/api/accounts").status_code == 401
    response = client.post("/api/login", json={"password": PASSWORD})
    assert response.status_code == 409 and "passen nicht zusammen" in response.json()["detail"]


def test_database_of_a_newer_version(client, config, vault):
    with vault.session() as conn:
        conn.execute("PRAGMA user_version = 99")
    with start(config) as again:
        response = again.post("/api/login", json={"password": PASSWORD})
        assert response.status_code == 409 and "neueren Programmversion" in response.json()["detail"]


# --- Passwort und Wiederherstellungsschlüssel -----------------------------------------------------


def test_change_password(client, config):
    assert client.post("/api/password", json={"current": "falsch", "new": "neues-passwort"}).status_code == 403
    assert client.post("/api/password", json={"current": PASSWORD, "new": "kurz"}).status_code == 422
    assert client.post("/api/password", json={"current": PASSWORD, "new": "neues-passwort"}).status_code == 200
    assert client.get("/api/accounts").status_code == 200
    with start(config) as again:
        assert again.post("/api/login", json={"password": PASSWORD}).status_code == 401
        assert again.post("/api/login", json={"password": "neues-passwort"}).status_code == 200


def test_forgotten_password(anonymous, config):
    recovery = anonymous.post("/api/setup", json={"password": PASSWORD}).json()["recovery_key"]
    assert len(recovery) == 39 and recovery.count("-") == 7
    old_session = dict(anonymous.cookies)
    with start(config) as again:
        wrong = "-".join(["AAAA"] * 8)
        assert again.post("/api/recover", json={"recovery_key": wrong, "password": "neues-passwort"}).status_code == 401
        assert again.post("/api/recover", json={"recovery_key": recovery, "password": "kurz"}).status_code == 422
        typed = recovery.lower().replace("-", " ").replace("o", "0").replace("i", "1")
        assert again.post("/api/recover", json={"recovery_key": typed, "password": "neues-passwort"}).status_code == 200
        assert again.get("/api/accounts").status_code == 200
        again.cookies.clear()
        again.cookies.update(old_session)
        assert again.get("/api/accounts").status_code == 401  # frühere Anmeldungen sind beendet
        assert again.post("/api/login", json={"password": PASSWORD}).status_code == 401
        assert again.post("/api/login", json={"password": "neues-passwort"}).status_code == 200


def test_recovery_key_is_throttled(client):
    codes = [client.post("/api/recover", json={"recovery_key": "x", "password": "neues-passwort"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_recovery_key_has_to_be_confirmed(anonymous):
    first = anonymous.post("/api/setup", json={"password": PASSWORD}).json()["recovery_key"]
    assert anonymous.get("/api/session").json()["recovery_pending"]
    assert anonymous.post("/api/recovery-key", json={"password": "falsch"}).status_code == 403
    second = anonymous.post("/api/recovery-key", json={"password": PASSWORD}).json()["recovery_key"]
    assert first != second and anonymous.get("/api/session").json()["recovery_pending"]
    anonymous.post("/api/recovery-key/confirm", json={})
    assert not anonymous.get("/api/session").json()["recovery_pending"]
    assert anonymous.post("/api/recover", json={"recovery_key": first, "password": "neues-passwort"}).status_code == 401
    assert anonymous.post("/api/recover", json={"recovery_key": second, "password": "neues-passwort"}).status_code == 200


# --- Datenbanken aus Versionen ohne Verschlüsselung -----------------------------------------------


def old_hash(password):
    digest = hashlib.scrypt(password.encode(), salt=b"0123456789abcdef", n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)
    return f"scrypt${b'0123456789abcdef'.hex()}${digest.hex()}"


def make_old_backup(config, name):
    config.backup_dir.mkdir(exist_ok=True)
    source, target = plain_sqlite.connect(config.db_path), plain_sqlite.connect(config.backup_dir / name)
    source.backup(target)
    target.close()
    source.close()
    return config.backup_dir / name


@pytest.fixture
def old(config):
    """Datenverzeichnis, wie es die Version ohne Verschlüsselung hinterlässt."""
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        seed.seed_categories(conn)
        db.set_setting(conn, "password_hash", old_hash(PASSWORD))
        account = make_account(conn, "REWE-Konto Bäcker")
        conn.executemany("INSERT INTO transactions(account_id, booking_date, amount_cents, counterparty, source, fingerprint, created_at) "
                         "VALUES (?, '2026-12-01', ?, ?, 'csv', ?, '')", [(account, -i, f"REWE {i}", str(i)) for i in range(500)])
    make_old_backup(config, "finanzen-20261201-100000-000000-vor-import.db")
    (config.backup_dir / "finanzen-20261202-100000-000000-vor-import.db.unvollstaendig").write_bytes(b"SQLite format 3\0 REWE")
    return config


def test_old_database_is_encrypted_on_first_login(old):
    with db.session(old.db_path) as conn:
        before = content(conn)
    with start(old) as client:
        state = client.get("/api/session").json()
        assert state["encrypts_on_login"] and not state["setup_required"] and not state["authenticated"]
        original = old.db_path.read_bytes()
        assert client.post("/api/setup", json={"password": "feindliche-uebernahme"}).status_code == 409
        assert client.post("/api/recover", json={"recovery_key": "x", "password": "neues-passwort"}).status_code == 409
        assert client.post("/api/login", json={"password": "falsch-falsch"}).status_code == 401
        assert old.db_path.read_bytes() == original and not old.key_path.exists()

        recovery = client.post("/api/login", json={"password": PASSWORD}).json()["recovery_key"]
        assert recovery and client.get("/api/session").json()["recovery_pending"]
        assert client.get("/api/transactions").json()["total"] == 500
        vault = client.app.state.vault
        with vault.session() as conn:
            after = content(conn)
            assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert [s for s in before.pop("settings") if "password_hash" not in s] == after.pop("settings")
        after.pop("login_sessions"), before.pop("login_sessions")
        assert before == after
        assert client.post("/api/login", json={"password": PASSWORD}).json() == {"recovery_key": None}
        assert [b["encrypted"] for b in client.get("/api/backups").json()] == [True]
    assert_unreadable(old.data_dir)
    assert {f.name for f in files(old.data_dir)} == {"finanzen.db", "finanzen.schluessel",
                                                     "finanzen-20261201-100000-000000-vor-import.sicherung"}
    assert all(is_private(f) for f in files(old.data_dir))


def test_unused_old_database_starts_with_setup(config):
    db.init_db(config.db_path)
    with start(config) as client:
        assert client.get("/api/session").json()["setup_required"]
        assert client.post("/api/login", json={"password": PASSWORD}).status_code == 409
        assert client.post("/api/setup", json={"password": PASSWORD}).json()["recovery_key"]
        assert client.get("/api/categories").json()
    assert not db.is_plain(config.db_path)


def test_old_schema_is_upgraded_while_encrypting(config, monkeypatch):
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:1])
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        db.set_setting(conn, "password_hash", old_hash(PASSWORD))
        make_account(conn, "Alt")
    monkeypatch.undo()
    monkeypatch.setitem(keyfile._SCRYPT, "n", 2**10)
    vault = Vault(config)
    assert vault.unlock(PASSWORD)
    with vault.session() as conn:
        assert conn.execute("SELECT name, (SELECT COUNT(*) FROM current_anchors) FROM accounts").fetchone()[0] == "Alt"


@pytest.mark.parametrize("step", ["encrypt_copy", "is_intact", "_same_rows", "save"])
def test_failed_encryption_keeps_the_original(old, monkeypatch, step):
    if step == "encrypt_copy":
        def fail(*_):
            raise sqlite3.OperationalError("database or disk is full")
        monkeypatch.setattr(db, step, fail)
    elif step == "save":
        def fail(*_):
            raise OSError("No space left on device")
        monkeypatch.setattr(KeyFile, step, fail)
    else:
        monkeypatch.setattr(db, step, lambda *_: False)
    with start(old) as client:
        response = client.post("/api/login", json={"password": PASSWORD})
        assert response.status_code == 409 and "unverändert" in response.json()["detail"]
        assert db.is_plain(old.db_path) and not old.key_path.exists() and not old.db_path.with_name("finanzen.db.neu").exists()
        monkeypatch.undo()
        monkeypatch.setitem(keyfile._SCRYPT, "n", 2**10)
        assert client.post("/api/login", json={"password": PASSWORD}).json()["recovery_key"]
        assert client.get("/api/transactions").json()["total"] == 500


def test_interrupted_between_key_file_and_database(old, monkeypatch):
    """Stromausfall, nachdem die Schlüsseldatei steht, aber vor dem Austausch der Datenbank."""
    real = KeyFile.save

    def save_and_die(self, path):
        real(self, path)
        raise KeyboardInterrupt

    monkeypatch.setattr(KeyFile, "save", save_and_die)
    with pytest.raises(KeyboardInterrupt):
        Vault(old).unlock(PASSWORD)
    monkeypatch.setattr(KeyFile, "save", real)
    assert old.key_path.exists() and db.is_plain(old.db_path)
    vault = Vault(old)
    assert vault.unlock(PASSWORD) and names(vault) == {"REWE-Konto Bäcker"}
    assert_unreadable(old.data_dir)


def test_old_database_in_use_is_left_alone(old, monkeypatch):
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda path, **options: real(path, **{**options, "timeout": 0.1}))
    other = db.connect(old.db_path)
    other.execute("SELECT * FROM accounts").fetchall()
    try:
        with pytest.raises(VaultError, match="zweites Mal"):
            Vault(old).unlock(PASSWORD)
    finally:
        other.close()
    assert db.is_plain(old.db_path) and not old.key_path.exists()
    assert Vault(old).unlock(PASSWORD)


def test_other_tabs_do_not_disturb_the_encryption(old):
    with start(old) as client:
        done = threading.Event()

        def ask():
            count = 0
            while not done.is_set():
                assert client.get("/api/session").status_code == 200
                count += 1
            return count

        with ThreadPoolExecutor(3) as pool:
            tabs = [pool.submit(ask) for _ in range(3)]
            response = start(old).post("/api/login", json={"password": "falsch-falsch"})
            assert response.status_code == 401
            response = client.post("/api/login", json={"password": PASSWORD})
            done.set()
            assert response.json()["recovery_key"] and all(t.result() for t in tabs)
        with client.app.state.vault.session() as conn:
            assert db.is_intact(conn) and conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 500
    assert_unreadable(old.data_dir)


def test_comparison_notices_differences(old, tmp_path):
    db.encrypt_copy(old.db_path, tmp_path / "kopie.db", "ab" * 32)
    conn = db.open_file(old.db_path)
    conn.execute("ATTACH DATABASE ? AS kopie KEY ?", (str(tmp_path / "kopie.db"), f"x'{'ab' * 32}'"))
    assert db._same_rows(conn, "transactions", "*")
    conn.execute("UPDATE kopie.transactions SET amount_cents = 1 WHERE id = 5")
    assert not db._same_rows(conn, "transactions", "*")
    conn.rollback()
    conn.execute("DELETE FROM kopie.transactions WHERE id = 5")
    assert not db._same_rows(conn, "transactions", "*")
    conn.close()


def test_simultaneous_logins_encrypt_only_once(old):
    vault, barrier = Vault(old), threading.Barrier(4)

    def login(_):
        barrier.wait()
        return vault.unlock(PASSWORD)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(login, range(4)))
    assert sum(r is not None for r in results) == 1
    assert names(vault) == {"REWE-Konto Bäcker"}


def test_unreadable_old_backup_is_reported_not_hidden(old):
    broken = old.backup_dir / "finanzen-20261130-100000-000000-vor-import.db"
    broken.write_bytes(b"SQLite format 3\0" + b"kaputt" * 500)
    with start(old) as client:
        assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
        listed = {b["name"]: b["encrypted"] for b in client.get("/api/backups").json()}
    assert listed == {"finanzen-20261201-100000-000000-vor-import.sicherung": True, broken.name: False}


# --- Sicherungen und Wiederherstellung ------------------------------------------------------------


def test_failed_backup_leaves_nothing_behind(client, config, vault, monkeypatch):
    good = client.post("/api/backups", json={}).json()["name"]

    def full(*_, **__):
        raise OSError("No space left on device")

    monkeypatch.setattr(zipfile.ZipFile, "write", full)
    with pytest.raises(OSError, match="No space"):
        backup.create_backup(vault)
    assert [f.name for f in config.backup_dir.iterdir()] == [good]


def test_only_the_latest_backups_are_kept(vault, monkeypatch):
    monkeypatch.setattr(backup, "KEEP", 3)
    created = [backup.create_backup(vault).name for _ in range(5)]
    assert sorted(f.name for f in vault.backup_dir.iterdir()) == created[-3:]


def add_account(vault, name):
    with vault.session() as conn:
        make_account(conn, name)


def test_restore(client, config, vault, tmp_path):
    add_account(vault, "Vorher")
    saved = shutil.copy(backup.create_backup(vault), tmp_path / "sicherung")
    add_account(vault, "Nachher")
    vault.set_password(PASSWORD, "neues-passwort")

    with pytest.raises(WrongSecret):
        restore_into(config, tmp_path / "sicherung", "neues-passwort")  # es gilt das damalige Passwort
    assert names(vault) == {"Vorher", "Nachher"}

    result = restore_into(config, saved, PASSWORD)
    assert result.recovery_key is None and names(result.vault) == {"Vorher"}
    # Die laufende Anwendung arbeitet mit demselben Datenschlüssel weiter, neu anmelden mit dem alten Passwort.
    assert names(vault) == {"Vorher"}
    assert client.post("/api/login", json={"password": "neues-passwort"}).status_code == 401
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
    # Zurück zum Stand vor der Wiederherstellung
    assert names(restore_into(config, result.previous, "neues-passwort").vault) == {"Vorher", "Nachher"}
    assert not [f for f in config.data_dir.iterdir() if f.name.startswith(".unvollstaendig")]


def test_restore_on_another_computer(vault, tmp_path):
    add_account(vault, "Umzug")
    recovery = vault.replace_recovery_key(PASSWORD)
    saved = backup.create_backup(vault)
    result = restore_into(Config(data_dir=tmp_path / "neu"), saved, recovery)
    assert names(result.vault) == {"Umzug"} and result.previous is None


def test_restore_replaces_a_foreign_database_under_a_running_app(client, config, tmp_path):
    other = Vault(Config(data_dir=tmp_path / "andere"))
    other.create("anderes-passwort")
    add_account(other, "Fremd")
    restore_into(config, backup.create_backup(other), "anderes-passwort")
    assert client.get("/api/accounts").status_code == 401  # der gemerkte Schlüssel passt nicht mehr
    assert client.post("/api/login", json={"password": "anderes-passwort"}).status_code == 200
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Fremd"]


def test_restore_old_unencrypted_backup(old):
    saved = shutil.copy(old.backup_dir / "finanzen-20261201-100000-000000-vor-import.db", old.data_dir.parent / "alt.db")
    result = restore_into(old, saved, PASSWORD)
    assert result.recovery_key and names(result.vault) == {"REWE-Konto Bäcker"}
    assert result.previous.suffix == ".sicherung"
    assert_unreadable(old.data_dir)  # auch der vorige, noch unverschlüsselte Stand
    assert names(restore_into(old, result.previous, result.recovery_key).vault) == {"REWE-Konto Bäcker"}


def test_restore_after_losing_the_key_file(client, config, vault):
    add_account(vault, "Gerettet")
    saved = backup.create_backup(vault)
    config.key_path.unlink()
    assert names(restore_into(config, saved, PASSWORD).vault) == {"Gerettet"}


def test_previous_state_includes_changes_after_a_crash(client, config, vault, tmp_path):
    """Nach einem Absturz stehen die letzten Änderungen nur in der WAL-Datei."""
    saved = backup.create_backup(vault)
    conn = db.connect(config.db_path, vault.key)
    make_account(conn, "Nur in der WAL")
    conn.commit()
    crashed = Config(data_dir=tmp_path / "absturz")
    shutil.copytree(config.data_dir, crashed.data_dir)
    conn.close()
    assert crashed.db_path.with_name("finanzen.db-wal").stat().st_size > 0
    result = restore_into(crashed, saved, PASSWORD)
    assert names(result.vault) == set()
    assert names(restore_into(crashed, result.previous, PASSWORD).vault) == {"Nur in der WAL"}


def test_restore_rejects_unusable_files(client, config, vault, tmp_path):
    add_account(vault, "Bleibt")
    good = backup.create_backup(vault).read_bytes()
    (tmp_path / "text").write_text("keine Sicherung")
    (tmp_path / "halb").write_bytes(good[: len(good) // 2])
    middle = len(good) // 2
    (tmp_path / "kaputt").write_bytes(good[:middle] + bytes(b ^ 0xFF for b in good[middle:middle + 100]) + good[middle + 100:])
    with zipfile.ZipFile(tmp_path / "zip", "w") as archive:
        archive.writestr("../finanzen.db", "x")
    before = {f: f.read_bytes() for f in (config.db_path, config.key_path)}
    for name in ("text", "halb", "kaputt", "zip"):
        with pytest.raises(VaultError):
            restore_into(config, tmp_path / name, PASSWORD)
    assert before == {f: f.read_bytes() for f in before} and names(vault) == {"Bleibt"}


def test_restore_checks_the_backup_first(client, config, vault, monkeypatch):
    add_account(vault, "Bleibt")
    saved = backup.create_backup(vault)
    monkeypatch.setattr(db, "is_intact", lambda *_: False)
    with pytest.raises(VaultError, match="beschädigt"):
        restore_into(config, saved, PASSWORD)
    assert names(vault) == {"Bleibt"} and backup.list_backups(config.backup_dir, "finanzen") == [saved]


# --- Kommandozeile --------------------------------------------------------------------------------


@pytest.fixture
def command(config, monkeypatch, capsys):
    monkeypatch.setenv("FINANZEN_DATA_DIR", str(config.data_dir))

    def run(*args, answers=(), choice=""):
        remaining = iter(answers)
        monkeypatch.setattr("getpass.getpass", lambda _: next(remaining))
        monkeypatch.setattr("builtins.input", lambda _: choice)
        monkeypatch.setattr("sys.argv", ["finanzen", *map(str, args)])
        cli.main()
        assert next(remaining, None) is None
        return capsys.readouterr().out

    return run


def recovery_key_in(output):
    return next(line.strip() for line in output.splitlines() if line.count("-") == 7)


def test_command_line_before_the_first_start(command, config):
    """Reihenfolge auf dem Server: erst das Passwort, dann starten."""
    with pytest.raises(SystemExit, match="noch keine Datenbank"):
        command("sicherung")
    output = command("passwort", answers=[PASSWORD, PASSWORD])
    with start(config) as client:
        assert not client.get("/api/session").json()["setup_required"]
        assert client.post("/api/login", json={"password": PASSWORD}).status_code == 200
        assert not client.get("/api/session").json()["recovery_pending"]
    Vault(config).unlock_with_any(recovery_key_in(output))


def test_command_line_password(command, client):
    assert "Passwort geändert" in command("passwort", answers=[PASSWORD, "neues-passwort-1", "neues-passwort-1"])
    assert client.get("/api/accounts").status_code == 401  # bestehende Anmeldung beendet
    assert client.post("/api/login", json={"password": PASSWORD}).status_code == 401
    assert client.post("/api/login", json={"password": "neues-passwort-1"}).status_code == 200
    recovery = client.post("/api/recovery-key", json={"password": "neues-passwort-1"}).json()["recovery_key"]
    command("passwort", answers=[recovery, "neues-passwort-2", "neues-passwort-2"])
    assert client.post("/api/login", json={"password": "neues-passwort-2"}).status_code == 200
    with pytest.raises(SystemExit, match="falsch"):
        command("passwort", answers=["neues-passwort-1"])
    with pytest.raises(SystemExit, match="falsch"):
        command("passwort", answers=[""])
    with pytest.raises(SystemExit, match="stimmen nicht überein"):
        command("passwort", answers=["neues-passwort-2", "a-passwort-1", "b-passwort-1"])
    with pytest.raises(SystemExit, match="mindestens 10"):
        command("passwort", answers=["neues-passwort-2", "kurz", "kurz"])


def test_command_line_forgotten_password_of_an_old_database(command, old):
    output = command("passwort", answers=["neues-passwort-1", "neues-passwort-1"])
    vault = Vault(old)
    vault.unlock("neues-passwort-1")
    assert names(vault) == {"REWE-Konto Bäcker"} and recovery_key_in(output)
    assert_unreadable(old.data_dir)


def test_command_line_backup_and_restore(command, client, config, vault):
    assert ".sicherung" in command("sicherung", answers=[PASSWORD])
    add_account(vault, "Später")
    assert "Wiederhergestellt" in command("wiederherstellen", answers=[PASSWORD], choice="1")
    assert names(vault) == set()
    with pytest.raises(SystemExit, match="Abgebrochen"):
        command("wiederherstellen", choice="99")
    with pytest.raises(SystemExit, match="gibt es nicht"):
        command("wiederherstellen", config.data_dir / "fehlt")
    with pytest.raises(SystemExit, match="keine Sicherung dieser"):
        command("wiederherstellen", config.key_path, answers=[PASSWORD])


def test_key_file_holds_no_secrets(vault, config):
    data = json.loads(config.key_path.read_text())
    assert set(data) == {"version", "id", "password", "recovery"}
    assert all(set(data[slot]) == {"n", "r", "p", "salt", "box"} for slot in ("password", "recovery"))
    assert data["password"]["salt"] != data["recovery"]["salt"]
