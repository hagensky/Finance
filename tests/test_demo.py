"""Demo aus der Oberfläche: getrennt von den echten Daten, mit Beispieldateien für jeden Import."""

import gc
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import HEADERS
from fastapi.testclient import TestClient

from finanzen.app import create_app
from finanzen.config import Config
from finanzen.demo import load
from finanzen.services import savings
from finanzen.services.schedule import add_months


@pytest.fixture
def temp(tmp_path, monkeypatch):
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(folder))
    return folder


@pytest.fixture
def demo(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path / "demo", demo=True)), base_url="http://localhost", headers=HEADERS) as client:
        yield client


def upload(client, url, name, data, **form):
    return client.post(url, files={"file": (name, data, "text/csv")}, data=form)


def sample(demo, name):
    response = demo.get(f"/api/demo/files/{name}")
    assert response.status_code == 200
    return response.content


def test_demo_opens_before_setup(anonymous, config, temp):
    session = anonymous.get("/api/session").json()
    assert session["demo_offered"] and session["setup_required"] and not session["embedded"]
    assert anonymous.post("/api/demo", json={}).status_code == 200
    inside = anonymous.get("/demo/api/session").json()
    assert inside["demo"] and inside["embedded"] and inside["authenticated"] and not inside["demo_offered"]
    assert len(anonymous.get("/demo/api/accounts").json()) == 6
    assert "Finanzen" in anonymous.get("/demo/").text and anonymous.get("/demo/js/app.js").status_code == 200
    # Draußen hat sich nichts geändert.
    assert anonymous.get("/api/accounts").status_code == 401
    assert anonymous.get("/api/session").json()["setup_required"]
    assert not config.db_path.exists()


def test_demo_and_real_data_stay_apart(client, config, temp):
    client.post("/api/accounts", json={"name": "Echtes Konto", "opening_date": "2026-01-01"})
    client.post("/api/demo", json={})
    assert "Echtes Konto" not in client.get("/demo/api/accounts").text
    assert client.post("/demo/api/accounts", json={"name": "Nur in der Demo", "opening_date": "2026-01-01"}).status_code == 201
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Echtes Konto"]
    assert str(temp) in client.get("/demo/api/settings").json()["data_dir"]
    client.post("/demo/api/backups")
    assert client.get("/api/backups").json() == [] and not list(config.data_dir.glob("**/demo*"))


def test_reopening_keeps_changes_and_starting_over_drops_them(client, temp):
    def names():
        return [a["name"] for a in client.get("/demo/api/accounts").json()]

    client.post("/api/demo", json={})
    client.post("/demo/api/accounts", json={"name": "Neu", "opening_date": "2026-01-01"})
    client.post("/api/demo", json={})
    assert "Neu" in names() and len(list(temp.iterdir())) == 1
    client.post("/api/demo", json={"fresh": True})
    assert "Neu" not in names() and len(list(temp.iterdir())) == 1


def test_demo_folder_disappears_with_the_program(config, temp):
    app = create_app(config)
    app.state.demo.open()
    assert len(list(temp.iterdir())) == 1
    del app
    gc.collect()
    assert not list(temp.iterdir())


def test_demo_is_as_protected_as_the_application(client, temp):
    client.post("/api/demo", json={})
    without_header = {"X-Finanzen": ""}
    assert client.post("/api/demo", json={"fresh": True}, headers=without_header).status_code == 403
    assert client.post("/demo/api/accounts", json={"name": "Fremd"}, headers=without_header).status_code == 403
    assert client.get("/demo/api/accounts", headers={"Host": "evil.example"}).status_code == 400
    page, data = client.get("/demo/"), client.get("/demo/api/accounts")
    assert "script-src 'self'" in page.headers["content-security-policy"] and data.headers["cache-control"] == "no-store"
    client.post("/api/logout")
    assert client.get("/api/accounts").status_code == 401 and client.get("/demo/api/accounts").status_code == 200


def test_closed_demo_leads_back(client):
    assert client.get("/demo/api/session").status_code == 410
    response = client.get("/demo/", follow_redirects=False)
    assert response.status_code == 307 and response.headers["location"] == "/"


@pytest.mark.parametrize("extra", [{"host": "0.0.0.0"}, {"allowed_hosts": ("finanzen.example.org",)}, {"https": True}, {"behind_proxy": True}])
def test_no_demo_on_a_server(tmp_path, extra):
    with TestClient(create_app(Config(data_dir=tmp_path, **extra)), base_url="http://localhost", headers=HEADERS) as server:
        assert not server.get("/api/session").json()["demo_offered"]
        assert server.post("/api/demo", json={}).status_code == 404 and server.get("/demo/").status_code == 404


def test_sample_files_only_in_the_demo(client):
    assert client.get("/api/demo/files").json() == []
    assert client.get("/api/demo/files/DKB-Umsatzliste.csv").status_code == 404


def test_dkb_sample_fits_the_demo_account(demo):
    giro = next(a for a in demo.get("/api/accounts").json() if a["name"] == "DKB Girokonto")
    before = giro["balance_cents"]
    data = sample(demo, "DKB-Umsatzliste.csv")
    preview = upload(demo, "/api/imports/preview", "DKB-Umsatzliste.csv", data).json()
    states = [i["state"] for i in preview["items"]]
    assert preview["account_id"] == giro["id"] and preview["pending_skipped"] == 1
    assert states.count("new") == 5 and states.count("duplicate") == len(states) - 5 > 5
    upload(demo, "/api/imports/commit", "DKB-Umsatzliste.csv", data)
    board = demo.get("/api/dashboard").json()
    assert board["gaps"] == []
    assert next(a for a in demo.get("/api/accounts").json() if a["id"] == giro["id"])["balance_cents"] == before - 50_57
    # Noch einmal geholt passt die Datei zum neuen Stand.
    again = upload(demo, "/api/imports/preview", "DKB-Umsatzliste.csv", sample(demo, "DKB-Umsatzliste.csv")).json()
    assert {i["state"] for i in again["items"]} == {"duplicate"} and again["balance_cents"] == before - 50_57


def test_other_bank_sample_becomes_a_new_account(demo):
    data = sample(demo, "Musterbank-Umsatzliste.csv")
    preview = upload(demo, "/api/imports/preview", "Musterbank-Umsatzliste.csv", data).json()
    assert preview["account_id"] is None and {i["state"] for i in preview["items"]} == {"new"} and len(preview["items"]) >= 15
    assert upload(demo, "/api/imports/commit", "Musterbank-Umsatzliste.csv", data, account_name="Musterbank").status_code == 200
    assert "Musterbank" in [a["name"] for a in demo.get("/api/accounts").json()]


@pytest.mark.parametrize(("name", "provider"), [("PayPal-Bericht.csv", "paypal"), ("Amazon-Bestellungen.csv", "amazon")])
def test_order_samples_explain_the_latest_payment(demo, name, provider):
    data = sample(demo, name)
    assert upload(demo, "/api/imports/preview", name, data).json()["provider"] == provider
    orders = upload(demo, "/api/orders/preview", name, data, provider=provider).json()["orders"]
    assert [o["known"] for o in orders].count(False) == 1 and len(orders) == 4
    result = upload(demo, "/api/orders/commit", name, data, provider=provider).json()
    assert (result["new"], result["linked"]) == (1, 1)
    assert all(o["known"] for o in upload(demo, "/api/orders/preview", name, sample(demo, name), provider=provider).json()["orders"])


def test_savings_page_has_something_to_show(demo):
    page = demo.get("/api/savings").json()
    assert len(page["levers"]) == 3 and page["goal"] and page["balance"]["months"] == 12 and len(page["quarters"]["periods"]) == 4
    assert [(p["name"], p.get("result_count", 0)) for p in page["plans"]["items"]] == [("Café Morgenrot", 3), ("FitWerk Studio", 0)]
    assert page["needs"]["optional"]["amount_cents"] > 0


@pytest.mark.parametrize("month", range(24))
def test_new_habit_shows_in_every_month(conn, month):
    today = add_months(date(2026, 12, 1), month) + timedelta(days=month * 7 % 28)
    load(conn, today)
    page = savings.overview(conn, today)
    [habit] = [f for f in page["levers"] if f["kind"] == "new"]
    assert (habit["name"], habit["since"]) == ("Blitz Lieferdienst", add_months(today.replace(day=1), -7).isoformat())
    assert {"similar", "compare"} <= {f["kind"] for f in page["levers"] + page["findings"]}
    [cafe] = [p for p in page["plans"]["items"] if p["name"] == "Café Morgenrot"]
    assert cafe["result_count"] == 3 and cafe["total_saved_cents"] > 0


def test_every_listed_sample_exists(demo):
    files = demo.get("/api/demo/files").json()
    assert len(files) == 4 and all(sample(demo, f["name"]) for f in files)
    assert demo.get("/api/demo/files/" + Path(__file__).name).status_code == 404
