"""Schlagwörter, Steuer-Merker und Regeln, die sie vergeben."""

import csv
import io
from datetime import date

import pytest
from conftest import category_id, make_account, statement, tx

from finanzen.services import enrich, ingest, marks, reports


@pytest.fixture
def account(client):
    return client.post("/api/accounts", json={"name": "Giro", "type": "giro"}).json()["id"]


def add(client, account, day="2026-12-01", cents=-1000, who="Baumarkt", **extra) -> int:
    response = client.post("/api/transactions", json={"account_id": account, "booking_date": day, "amount_cents": cents,
                                                      "counterparty": who, **extra})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def items(client, **filters):
    return client.get("/api/transactions", params=filters).json()["items"]


def tags_of(client, tx_id):
    return next(t["tags"] for t in items(client) if t["id"] == tx_id)


def test_several_tags_per_transaction(client, account):
    first = add(client, account, tags=["Urlaub 2026", "Übernachtung"])
    second = add(client, account, cents=-2500, who="Hotel")
    assert client.post("/api/transactions/bulk", json={"ids": [first, second], "add_tags": ["urlaub 2026"]}).status_code == 200
    assert tags_of(client, first) == ["Urlaub 2026", "Übernachtung"]
    assert tags_of(client, second) == ["Urlaub 2026"]  # Groß- und Kleinschreibung legt kein zweites Schlagwort an
    tags = {t["name"]: t for t in client.get("/api/tags").json()}
    assert {n: t["transaction_count"] for n, t in tags.items()} == {"Urlaub 2026": 2, "Übernachtung": 1}

    assert [t["id"] for t in items(client, tag=tags["Übernachtung"]["id"])] == [first]
    report = client.get("/api/reports/tags", params={"from": "2026-01-01", "to": "2026-12-31"}).json()
    assert [(t["name"], t["expense_cents"], t["count"]) for t in report] == [("Urlaub 2026", 3500, 2), ("Übernachtung", 1000, 1)]
    exported = list(csv.DictReader(io.StringIO(client.get("/api/transactions/export.csv").text.lstrip("\ufeff")), delimiter=";"))
    assert "Übernachtung" in exported[0]["Schlagwörter"] and exported[1]["Schlagwörter"] == "Urlaub 2026"

    client.put(f"/api/transactions/{first}/tags", json={"tags": ["Neu"]})
    assert tags_of(client, first) == ["Neu"]
    client.post("/api/transactions/bulk", json={"ids": [first, second], "remove_tags": ["Urlaub 2026", "gibt es nicht"]})
    assert tags_of(client, second) == []
    assert client.patch(f"/api/tags/{tags['Übernachtung']['id']}", json={"name": "NEU"}).status_code == 409
    assert client.patch(f"/api/tags/{tags['Übernachtung']['id']}", json={"name": "Hotel"}).status_code == 200


def test_tag_report_ignores_transfers_and_excluded(client, account):
    kept = add(client, account, tags=["X"])
    excluded = add(client, account, tags=["X"])
    client.post("/api/transactions/bulk", json={"ids": [excluded], "excluded": True})
    client.put(f"/api/transactions/{kept}/splits", json=[{"category_id": None, "amount_cents": -400},
                                                         {"category_id": None, "amount_cents": -600}])
    report = client.get("/api/reports/tags", params={"from": "2026-01-01", "to": "2026-12-31"}).json()
    assert [(t["expense_cents"], t["count"]) for t in report] == [(1000, 1)]


def test_rule_sets_tag_and_tax_but_respects_the_user(client, account):
    first, second = add(client, account, who="Tischlerei Holz"), add(client, account, who="Tischlerei Holz")
    client.put(f"/api/transactions/{second}/tax", json={"tax_type": "craftsmen", "amount_cents": -400})
    rule = {"field": "counterparty", "pattern": "tischlerei", "tag": "Haus", "tax_type": "other"}
    assert client.post("/api/rules/preview", json=rule).json()["count"] == 2
    assert client.get("/api/tags").json() == []  # die Vorschau legt nichts an
    rule_id = client.post("/api/rules", json=rule).json()["id"]
    by_id = {t["id"]: t for t in items(client)}
    assert (by_id[first]["tags"], by_id[first]["tax_type"], by_id[first]["tax_source"]) == (["Haus"], "other", "rule")
    assert (by_id[second]["tax_type"], by_id[second]["tax_amount_cents"]) == ("craftsmen", -400)

    # Von Hand Entferntes bringt die Regel nicht zurück.
    client.put(f"/api/transactions/{first}/tags", json={"tags": []})
    client.put(f"/api/transactions/{first}/tax", json={"tax_type": None})
    client.post("/api/categorize")
    third = add(client, account, who="Tischlerei Holz")
    by_id = {t["id"]: t for t in items(client)}
    assert (by_id[first]["tags"], by_id[first]["tax_type"]) == ([], None)
    assert (by_id[third]["tags"], by_id[third]["tax_type"]) == (["Haus"], "other")

    # Ohne die Regel verschwindet, was nur sie vergeben hat.
    client.put(f"/api/transactions/{third}/tags", json={"tags": ["Haus", "Selbst"]})
    client.delete(f"/api/rules/{rule_id}")
    by_id = {t["id"]: t for t in items(client)}
    assert by_id[third]["tags"] == ["Selbst"] and by_id[third]["tax_type"] is None
    assert by_id[second]["tax_type"] == "craftsmen"


def test_rule_needs_an_effect(client):
    assert client.post("/api/rules", json={"pattern": "x"}).status_code == 422
    assert client.post("/api/rules", json={"pattern": "x", "tag": "  "}).status_code == 422
    assert client.post("/api/rules", json={"pattern": "x", "tax_type": "unbekannt"}).status_code == 422


def test_deleting_tag_or_category_keeps_the_rest_of_a_rule(client, account):
    category = client.post("/api/categories", json={"name": "Werkstatt"}).json()["id"]
    client.post("/api/rules", json={"pattern": "both", "category_id": category, "tag": "Haus"})
    client.post("/api/rules", json={"pattern": "tag", "tag": "Haus"})
    client.delete(f"/api/tags/{client.get('/api/tags').json()[0]['id']}")
    assert [(r["pattern"], r["tag"], r["category_id"]) for r in client.get("/api/rules").json()] == [("both", None, category)]
    client.delete(f"/api/categories/{category}")
    assert client.get("/api/rules").json() == []


def test_rules_reach_imported_and_merged_transactions(conn):
    account = make_account(conn)
    conn.execute("INSERT INTO rules(field, match_type, pattern, tag_id, tax_type, created_at) VALUES "
                 "('purpose', 'contains', 'spende', ?, 'donations', 'jetzt')", (marks.get_tag(conn, "Gutes"),))
    ingest.insert_transaction(conn, tx("2026-12-01", -50, "Verein"), account, "manual")
    ingest.ingest(conn, account, statement(tx("2026-12-02", -50, "Verein e.V.", "Spende Dezember"),
                                           tx("2026-12-05", -20, "Verein e.V.", "Spende")), "csv", "t")
    assert [t["transaction_count"] for t in marks.list_tags(conn)] == [2]
    report = marks.tax_report(conn, None, date(2026, 12, 20))
    assert [(g["type"], g["total_cents"], len(g["items"])) for g in report["groups"]] == [("donations", -7000, 2)]


def test_tax_report_per_year(client, account):
    add(client, account, "2026-01-01", -10000, "Verein", tax_type="donations")
    partly = add(client, account, "2026-12-31", -30000, "=Laden", tax_type="work", note="Notebook")
    add(client, account, "2025-12-31", -5000, "Verein", tax_type="donations")
    add(client, account, "2026-05-05", 2000, "Verein", tax_type="donations")
    client.post("/api/transactions/bulk", json={"ids": [partly], "excluded": True})  # zählt für die Steuer trotzdem
    url = f"/api/transactions/{partly}/tax"
    assert client.put(url, json={"tax_type": "work", "amount_cents": -40000}).status_code == 422
    assert client.put(url, json={"tax_type": "work", "amount_cents": 100}).status_code == 422
    assert client.put(url, json={"tax_type": "work", "amount_cents": -15000}).status_code == 200
    # Die Sammelbearbeitung mit derselben Art lässt den Teilbetrag stehen.
    client.post("/api/transactions/bulk", json={"ids": [partly], "set_tax": True, "tax_type": "work"})

    report = client.get("/api/tax/report").json()
    assert (report["year"], report["years"]) == (2026, [2026, 2025])
    assert [(g["type"], g["total_cents"]) for g in report["groups"]] == [("work", -15000), ("donations", -8000)]
    text = client.get("/api/tax/report.csv", params={"year": 2026}).text
    assert '"-300,00";"-150,00"' in text and "'=Laden" in text and '"Summe"' in text
    assert client.get("/api/tax/report", params={"year": 2024}).json()["groups"] == []
    assert len(items(client, tax="any")) == 4 and len(items(client, tax="work")) == 1

    client.patch(f"/api/transactions/{partly}", json={"amount_cents": -10000})
    assert client.get("/api/tax/report").json()["groups"][0]["total_cents"] == -10000  # Teilbetrag passte nicht mehr


def test_undo_import_keeps_marks_of_the_manual_entry(conn):
    account = make_account(conn)
    own = ingest.insert_transaction(conn, tx("2026-12-01", -50, "Verein"), account, "manual")
    marks.set_tags(conn, own, ["Gutes"])
    marks.set_tax(conn, own, "donations", None)
    result = ingest.ingest(conn, account, statement(tx("2026-12-02", -50, "Verein e.V.")), "csv", "t")
    ingest.undo_import(conn, result.import_id)
    row = conn.execute("SELECT * FROM transactions").fetchone()
    assert (row["source"], row["tax_type"]) == ("manual", "donations")
    assert marks.list_tags(conn)[0]["transaction_count"] == 1


def test_category_rule_keeps_priority(conn):
    """Regeln ohne Kategorie halten die Kategorisierung nicht auf."""
    account = make_account(conn)
    conn.execute("INSERT INTO rules(field, match_type, pattern, tax_type, priority, created_at) VALUES "
                 "('any', 'contains', 'laden', 'other', 1, 'jetzt')")
    conn.execute("INSERT INTO rules(field, match_type, pattern, category_id, priority, created_at) VALUES "
                 "('any', 'contains', 'laden', ?, 5, 'jetzt')", (category_id(conn, "hobby"),))
    ingest.insert_transaction(conn, tx("2026-12-01", -50, "Laden"), account, "manual")
    enrich.everything(conn)
    row = conn.execute("SELECT * FROM transactions").fetchone()
    assert (row["category_id"], row["tax_type"]) == (category_id(conn, "hobby"), "other")
    assert reports.tags(conn, date(2026, 1, 1), date(2026, 12, 31)) == []


def test_filter_for_directly_assigned_only(client, account):
    """„Direkt zugeordnet“ in den Auswertungen führt nur zu Umsätzen ohne Unterkategorie."""
    parent = next(c for c in client.get("/api/categories").json() if c["slug"] == "groceries_group")
    child = next(c for c in client.get("/api/categories").json() if c["parent_id"] == parent["id"])
    add(client, account, who="Oben", category_id=parent["id"])
    add(client, account, who="Unten", category_id=child["id"])
    assert {t["counterparty"] for t in items(client, category=parent["id"])} == {"Oben", "Unten"}
    assert [t["counterparty"] for t in items(client, category=parent["id"], direct=True)] == ["Oben"]
