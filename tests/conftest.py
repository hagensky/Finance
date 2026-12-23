from __future__ import annotations

import os
from datetime import date

import pytest
from fastapi.testclient import TestClient

from finanzen import db, keyfile, seed
from finanzen.app import create_app
from finanzen.config import Config
from finanzen.importers.base import ParsedStatement, RawTransaction

HEADERS = {"X-Finanzen": "1"}
PASSWORD = "ein-langes-passwort"


@pytest.fixture(autouse=True)
def fast_key_derivation(monkeypatch):
    """scrypt absichtlich schwach: Hier geht es um Abläufe, nicht um Rechenzeit."""
    monkeypatch.setitem(keyfile._SCRYPT, "n", 2**10)


@pytest.fixture
def config(tmp_path):
    return Config(data_dir=tmp_path / "daten")


@pytest.fixture
def conn(config):
    db.init_db(config.db_path)
    with db.session(config.db_path) as connection:
        seed.seed_categories(connection)
        yield connection


@pytest.fixture
def anonymous(config):
    with TestClient(create_app(config), base_url="http://localhost", headers=HEADERS) as client:
        yield client


@pytest.fixture
def client(anonymous):
    response = anonymous.post("/api/setup", json={"password": PASSWORD})
    assert response.status_code == 200
    return anonymous


@pytest.fixture
def vault(client):
    """Entsperrte Datenbank hinter `client`."""
    return client.app.state.vault


def is_private(path) -> bool:
    """Nur der Besitzer darf hinein. Unter Windows sorgt dafür der Benutzerordner, einzelne Dateien haben keine solchen Rechte."""
    return os.name == "nt" or path.stat().st_mode & 0o077 == 0


def tx(day: str, euros: float, who: str = "", what: str = "", **extra) -> RawTransaction:
    return RawTransaction(booking_date=date.fromisoformat(day), amount_cents=round(euros * 100), counterparty=who,
                          purpose=what, **extra)


def statement(*transactions: RawTransaction, **extra) -> ParsedStatement:
    return ParsedStatement(format="Test", transactions=list(transactions), **extra)


def make_account(conn, name="Giro", type="giro", iban="", **extra) -> int:
    values = {"name": name, "type": type, "iban": iban, "created_at": db.now_iso(), **extra}
    return conn.execute(
        f"INSERT INTO accounts({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", list(values.values())
    ).lastrowid


def category_id(conn, slug: str) -> int:
    return conn.execute("SELECT id FROM categories WHERE slug = ?", (slug,)).fetchone()["id"]
