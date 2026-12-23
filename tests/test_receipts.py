"""Belege an Umsätzen: annehmen, ansehen, filtern, sichern, löschen."""

from pathlib import Path

import pytest
from conftest import PASSWORD, statement, tx

from finanzen.services import backup, ingest, receipts

PDF = b"%PDF-1.4\n%geheime Rechnung\n%%EOF"
PNG = b"\x89PNG\r\n\x1a\n" + b"Bild" * 10
JPEG = b"\xff\xd8\xff\xe0" + b"Foto" * 10
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 "


@pytest.fixture
def bought(client) -> int:
    account = client.post("/api/accounts", json={"name": "Giro"}).json()["id"]
    return client.post("/api/transactions", json={"account_id": account, "booking_date": "2026-12-01", "amount_cents": -4999,
                                                  "counterparty": "Elektromarkt", "tax_type": "work"}).json()["id"]


def attach(client, transaction_id: int, name: str, content: bytes):
    return client.post(f"/api/transactions/{transaction_id}/receipts", params={"name": name}, content=content)


def names(client, transaction_id: int) -> list[str]:
    return [r["name"] for r in client.get(f"/api/transactions/{transaction_id}/receipts").json()]


def test_attach_show_and_delete(client, bought):
    first = attach(client, bought, "Rechnung Köln.pdf", PDF)
    assert first.status_code == 201
    attach(client, bought, "foto", JPEG)
    assert attach(client, bought, "nochmal.pdf", PDF).json() == first.json()  # dieselbe Datei nur einmal
    [item] = client.get("/api/transactions").json()["items"]
    assert [(r["name"], r["media_type"], r["size"]) for r in item["receipts"]] == [
        ("Rechnung Köln.pdf", "application/pdf", len(PDF)), ("foto.jpg", "image/jpeg", len(JPEG))]
    assert "content" not in item["receipts"][0]

    url = f"/api/receipts/{first.json()['id']}"
    shown = client.get(url)
    assert (shown.content, shown.headers["content-type"]) == (PDF, "application/pdf")
    assert shown.headers["content-disposition"] == "inline; filename*=UTF-8''Rechnung%20K%C3%B6ln.pdf"
    assert client.delete(url).status_code == 200
    assert client.get(url).status_code == 404
    assert names(client, bought) == ["foto.jpg"]


def test_receipts_cannot_run_code(client, bought):
    """Der Inhalt entscheidet, nicht der Name. Was der Browser ausführen könnte, wird nicht angenommen."""
    page = b"<!doctype html><script>alert(1)</script>"
    for name, content in [("seite.html", page), ("rechnung.pdf", page), ("bild.svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
                          ("foto.heic", b"\x00\x00\x00\x18ftypheic"), ("leer.pdf", b"")]:
        assert attach(client, bought, name, content).status_code == 422, name
    assert names(client, bought) == []
    # Ein Bild mit angehängtem HTML und irreführendem Namen bleibt für den Browser ein Bild.
    shown = client.get(f"/api/receipts/{attach(client, bought, 'seite.html', PNG + page).json()['id']}")
    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["x-content-type-options"] == "nosniff"
    assert "script-src" not in shown.headers["content-security-policy"] and "default-src 'none'" in shown.headers["content-security-policy"]
    assert shown.headers["cache-control"] == "no-store"
    assert names(client, bought) == ["seite.html.png"]


@pytest.mark.parametrize(("given", "expected"), [
    ("../../etc/passwd", "passwd.webp"), ("C:\\Users\\ich\\Bon.WEBP", "Bon.webp"), ("Bon\u202egpj.exe", "Bongpj.exe.webp"),
    ('a"b\r\nX: y.webp', "a_bX_ y.webp"), ("", "Beleg.webp"), ("x" * 500, "x" * 115 + ".webp")])
def test_names_are_harmless(client, bought, given, expected):
    attach(client, bought, given, WEBP)
    assert names(client, bought) == [expected]


def test_limits(client, bought, monkeypatch):
    monkeypatch.setattr(receipts, "MAX_BYTES", 1000)
    assert attach(client, bought, "groß.pdf", PDF + b"x" * 1000).status_code == 413
    monkeypatch.setattr(receipts, "MAX_PER_TRANSACTION", 2)
    results = [attach(client, bought, f"{i}.pdf", PDF + bytes([i])).status_code for i in range(3)]
    assert results == [201, 201, 422]
    assert attach(client, 999, "a.pdf", PDF).status_code == 404


def test_only_after_login_and_from_the_own_page(client, bought):
    url = f"/api/receipts/{attach(client, bought, 'a.pdf', PDF).json()['id']}"
    upload = f"/api/transactions/{bought}/receipts"
    assert client.post(upload, content=PDF, headers={"X-Finanzen": ""}).status_code == 403
    assert client.delete(url, headers={"X-Finanzen": ""}).status_code == 403
    client.cookies.clear()
    assert client.get(url).status_code == 401
    assert client.post(upload, content=PNG).status_code == 401


def test_filter_and_exports(client, bought):
    account = client.get("/api/accounts").json()[0]["id"]
    client.post("/api/transactions", json={"account_id": account, "booking_date": "2026-12-02", "amount_cents": -500, "counterparty": "Kiosk"})
    attach(client, bought, "=Rechnung.pdf", PDF)

    def found(**filters):
        return [t["counterparty"] for t in client.get("/api/transactions", params=filters).json()["items"]]

    assert (found(receipt="yes"), found(receipt="no"), len(found())) == (["Elektromarkt"], ["Kiosk"], 2)
    assert "\"'=Rechnung.pdf\"" in client.get("/api/transactions/export.csv").text
    [group] = client.get("/api/tax/report", params={"year": 2026}).json()["groups"]
    assert [r["name"] for r in group["items"][0]["receipts"]] == ["=Rechnung.pdf"]
    assert "\"'=Rechnung.pdf\"" in client.get("/api/tax/report.csv", params={"year": 2026}).text
    assert client.get("/api/accounts").json()[0]["receipt_count"] == 1


def test_backup_contains_receipts_and_nothing_is_readable(client, bought, config):
    """Fertig-Kriterium: in Sicherungen enthalten, aber nirgends lesbar auf der Festplatte."""
    receipt = attach(client, bought, "Rechnung.pdf", PDF).json()["id"]
    name = client.post("/api/backups").json()["name"]
    for path in Path(config.data_dir).rglob("*"):
        assert path.is_dir() or b"geheime Rechnung" not in path.read_bytes(), path.name
    client.delete(f"/api/receipts/{receipt}")
    assert client.post("/api/restore", data={"name": name, "secret": PASSWORD}).status_code == 200
    assert client.get(f"/api/receipts/{receipt}").content == PDF


def test_large_backups_make_room_but_the_latest_stay(vault, monkeypatch):
    monkeypatch.setattr(backup, "MAX_TOTAL_BYTES", 1)
    for number in range(7):
        backup.create_backup(vault, str(number))
    kept = backup.list_backups(vault.backup_dir, vault.path.stem)
    assert [p.stem[-1] for p in kept] == ["6", "5", "4", "3", "2"]


def test_locked_old_backup_does_not_stop_the_new_one(vault, monkeypatch):
    """Unter Windows lässt sich eine Sicherung nicht löschen, solange sie jemand herunterlädt. Import und Abruf gehen trotzdem weiter."""
    monkeypatch.setattr(backup, "MAX_TOTAL_BYTES", 1)
    for number in range(5):
        backup.create_backup(vault, str(number))
    remove = Path.unlink

    def unlink(path, *args, **kwargs):
        if path.stem.endswith("-0"):
            raise PermissionError(32, "in Benutzung")
        remove(path, *args, **kwargs)

    with monkeypatch.context() as locked:
        locked.setattr(Path, "unlink", unlink)
        assert backup.create_backup(vault, "5").exists()
        assert len(backup.list_backups(vault.backup_dir, vault.path.stem)) == 6
    backup.create_backup(vault, "6")  # beim nächsten Mal
    assert [p.stem[-1] for p in backup.list_backups(vault.backup_dir, vault.path.stem)] == ["6", "5", "4", "3", "2"]


def test_undo_warns_only_about_receipts_that_disappear(client, bought):
    """Der Import ergänzt den von Hand erfassten Umsatz und bringt einen neuen mit. Nur dessen Beleg verschwindet mit ihm."""
    attach(client, bought, "Rechnung.pdf", PDF)
    account = client.get("/api/accounts").json()[0]["id"]
    with client.app.state.vault.session() as conn:
        ingest.ingest(conn, account, statement(tx("2026-12-01", -49.99, "Elektromarkt", "Kartenzahlung"), tx("2026-12-02", -5, "Kiosk")), "csv", "t")
    [item] = client.get("/api/imports").json()
    assert (item["current_count"], item["receipt_count"]) == (2, 0)
    kiosk = next(t["id"] for t in client.get("/api/transactions").json()["items"] if t["counterparty"] == "Kiosk")
    attach(client, kiosk, "Bon.png", PNG)
    [item] = client.get("/api/imports").json()
    assert item["receipt_count"] == 1
    assert client.delete(f"/api/imports/{item['id']}").json() == {"deleted": 1, "restored": 1}
    assert names(client, bought) == ["Rechnung.pdf"] and client.get("/api/transactions", params={"receipt": "yes"}).json()["total"] == 1


def test_receipt_follows_its_transaction(conn):
    """Die Bankbuchung übernimmt den von Hand erfassten Umsatz samt Beleg, auch nach der Rücknahme bleibt er."""
    account = conn.execute("INSERT INTO accounts(name, type, created_at) VALUES ('Giro', 'giro', 'x')").lastrowid
    entry = ingest.insert_transaction(conn, tx("2026-12-01", -20, "Baumarkt"), account, "manual")
    receipts.store(conn, entry, "Bon.png", PNG)
    ingest.ingest(conn, account, statement(tx("2026-12-01", -20, "Baumarkt", "Kartenzahlung")), "csv", "t")
    [row] = conn.execute("SELECT id, source FROM transactions").fetchall()
    assert row["source"] == "csv" and len(receipts.by_transaction(conn, [row["id"]])[row["id"]]) == 1
    ingest.undo_import(conn, 1)
    [row] = conn.execute("SELECT id, source FROM transactions").fetchall()
    assert row["source"] == "manual" and len(receipts.by_transaction(conn, [row["id"]])[row["id"]]) == 1
    conn.execute("DELETE FROM transactions")
    assert conn.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 0
