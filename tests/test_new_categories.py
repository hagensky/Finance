"""Fehlende gebräuchliche Kategorien: selbst anlegen, vorschlagen, zurücknehmen, nie doppelt."""

from __future__ import annotations

import pytest
from conftest import category_id, make_account, statement, tx

from finanzen import db
from finanzen.services import categories, enrich, ingest, review
from finanzen.services.categorize import match_keywords
from finanzen.usual import USUAL, same


def book(conn, account: int, *transactions) -> list[int]:
    return ingest.ingest(conn, account, statement(*transactions), "csv", "t").new_ids


def flowers(count: int, month: int = 10, who: str = "Blumen Reuter") -> list:
    return [tx(f"2026-{month:02}-{day:02}", -10 - day, who) for day in range(1, count + 1)]


def placed(conn, tx_id: int) -> tuple:
    return tuple(conn.execute("SELECT c.name, t.category_source, t.review FROM transactions t LEFT JOIN categories c ON c.id = t.category_id "
                              "WHERE t.id = ?", (tx_id,)).fetchone())


def named(conn, name: str) -> list[dict]:
    return db.rows(conn.execute("SELECT c.*, p.name AS parent FROM categories c LEFT JOIN categories p ON p.id = c.parent_id WHERE c.name = ?", (name,)))


def test_created_only_with_enough_clear_transactions(conn):
    account = make_account(conn)
    first = book(conn, account, *flowers(2))
    assert named(conn, "Blumen") == [] and placed(conn, first[0]) == (None, None, 1)
    more = book(conn, account, *flowers(1, 11, "Florist am Ring"))
    [flower] = named(conn, "Blumen")
    assert (flower["parent"], flower["kind"]) == ("Einkaufen", "expense")
    assert {placed(conn, i) for i in first + more} == {("Blumen", "keyword", 0)}
    [notice] = categories.notices(conn)
    assert (notice["name"], notice["parent_name"], notice["count"]) == ("Blumen", "Einkaufen", 3)
    assert set(notice["payees"]) == {"Blumen Reuter", "Florist am Ring"}
    [later] = book(conn, account, *flowers(1, 12, "Blumenhaus Nord"))
    assert placed(conn, later) == ("Blumen", "keyword", 0) and len(categories.notices(conn)) == 1


def test_undo_brings_back_the_old_assignment_for_good(conn):
    account = make_account(conn)
    ids = book(conn, account, *flowers(4))
    [later] = book(conn, account, *flowers(1, 11))
    by_hand = book(conn, account, tx("2026-11-20", -5, "Kiosk"))
    review.assign(conn, by_hand, named(conn, "Blumen")[0]["id"])
    assert categories.undo_created(conn, categories.notices(conn)[0]["id"])
    assert named(conn, "Blumen") == [] and categories.notices(conn) == []
    assert {placed(conn, i) for i in [*ids, later, *by_hand]} == {(None, None, 1)}
    book(conn, account, *flowers(4, 12))
    enrich.everything(conn)
    assert named(conn, "Blumen") == []
    assert not categories.undo_created(conn, 1)
    assert not any(q["new_category"]["usual"] for q in review.questions(conn, propose=categories.proposer(conn))["questions"])


def test_choices_of_the_user_do_not_move(conn):
    account = make_account(conn)
    first = book(conn, account, *flowers(2))
    review.assign(conn, first, category_id(conn, "gifts"), learn=False)
    conn.execute("INSERT INTO rules(field, match_type, pattern, category_id, created_at) VALUES ('any', 'contains', 'florist', ?, '')",
                 (category_id(conn, "diy"),))
    [ruled] = book(conn, account, *flowers(1, 11, "Florist am Ring"))
    book(conn, account, *flowers(2, 12))
    assert named(conn, "Blumen") == []  # Es zählen nur Umsätze, die noch nirgends hingehören.
    book(conn, account, *flowers(3, 9))
    assert len(named(conn, "Blumen")) == 1
    assert {placed(conn, i)[:2] for i in first} == {("Geschenke", "manual")} and placed(conn, ruled)[1] == "rule"


def test_word_in_the_purpose_must_hold_for_the_whole_payee(conn):
    account = make_account(conn)
    book(conn, account, *(tx(f"2026-10-0{d}", -30, "Erika Beispiel", "Nachhilfe Mathe") for d in (1, 2, 3)), tx("2026-10-04", -30, "Erika Beispiel", "Auslage"))
    assert named(conn, "Nachhilfe") == []
    question = review.questions(conn, propose=categories.proposer(conn))["questions"][0]
    assert question["new_category"] == {"name": "Nachhilfe", "parent_id": category_id(conn, "family"), "usual": True}
    book(conn, account, *(tx(f"2026-11-0{d}", -30, "Lena Muster", "Nachhilfe Mathe") for d in (1, 2, 3)))
    assert len(named(conn, "Nachhilfe")) == 1


def test_own_category_is_used_instead(conn):
    account = make_account(conn)
    own = categories.create(conn, "Blumen & Pflanzen", category_id(conn, "housing"), "expense")
    ids = book(conn, account, *flowers(4))
    assert named(conn, "Blumen") == [] and categories.notices(conn) == []
    assert {r[0] for r in conn.execute("SELECT category_id FROM transactions")} == {own} and placed(conn, ids[0])[2] == 0


@pytest.mark.parametrize("change", ["delete", "rename"])
def test_deleted_or_renamed_does_not_return(client, vault, change):
    account = client.post("/api/accounts", json={"name": "Bar", "type": "cash", "opening_date": "2026-01-01"}).json()["id"]

    def buy(month: int) -> None:
        for day in (1, 2, 3):
            client.post("/api/transactions", json={"account_id": account, "booking_date": f"2026-{month}-0{day}", "amount_cents": -900, "counterparty": "Lotto Annahme"})

    def lotto() -> list[dict]:
        return [c for c in client.get("/api/categories").json() if c["name"] == "Lotto"]

    buy(10)
    [category] = lotto()
    [notice] = client.get("/api/dashboard").json()["new_categories"]
    assert notice["category_id"] == category["id"] and client.get("/api/review").json()["created"] == [notice]
    client.post(f"/api/review/created/{notice['id']}/seen")
    assert client.get("/api/dashboard").json()["new_categories"] == []
    if change == "delete":
        client.delete(f"/api/categories/{category['id']}")
    else:
        client.patch(f"/api/categories/{category['id']}", json={"name": "Glücksspiel"})
    buy(11)
    client.post("/api/categorize")
    assert lotto() == []


def test_missing_main_category_creates_nothing(conn):
    categories.remove(conn, category_id(conn, "shopping"))
    book(conn, make_account(conn), *flowers(4))
    assert named(conn, "Blumen") == []


def test_ask_first_and_answer_with_a_new_category(client):
    assert client.get("/api/settings").json()["new_categories_ask_first"] is False
    client.put("/api/settings", json={"new_categories_ask_first": True})
    assert client.get("/api/settings").json()["new_categories_ask_first"] is True
    account = client.post("/api/accounts", json={"name": "Bar", "type": "cash", "opening_date": "2026-01-01"}).json()["id"]
    for day in (1, 2, 3):
        client.post("/api/transactions", json={"account_id": account, "booking_date": f"2026-11-0{day}", "amount_cents": -900, "counterparty": "Blumen Reuter"})
    assert client.get("/api/dashboard").json()["new_categories"] == []
    [question] = client.get("/api/review").json()["questions"]
    assert question["new_category"]["name"] == "Blumen" and question["new_category"]["usual"]
    body = {"ids": question["ids"], "name": " Blumen ", "parent_id": question["new_category"]["parent_id"]}
    children = [c["id"] for c in client.get("/api/categories").json() if c["parent_id"]]
    assert client.post("/api/review/new-category", json={**body, "parent_id": children[0]}).status_code == 422
    assert client.post("/api/review/new-category", json={**body, "name": "  "}).status_code == 422
    doubled = client.post("/api/review/new-category", json={**body, "name": "Geschenk"})
    assert doubled.status_code == 409 and "„Geschenke“" in doubled.json()["detail"]
    created = client.post("/api/review/new-category", json=body)
    assert created.status_code == 201 and created.json()["also_cleared"] == 0
    entry = next(c for c in client.get("/api/categories").json() if c["id"] == created.json()["id"])
    assert (entry["name"], entry["parent_name"], entry["slug"], entry["transaction_count"]) == ("Blumen", "Einkaufen", "usual_flowers", 3)
    client.post("/api/review/undo")
    assert "Blumen" not in [c["name"] for c in client.get("/api/categories").json()]
    [again] = client.get("/api/review").json()["questions"]
    assert again == question  # Zurückgenommen ist nicht abgelehnt.
    client.post("/api/review/reject-category", json={"name": "Blumen"})
    assert client.get("/api/review").json()["questions"][0]["new_category"]["usual"] is False


@pytest.mark.parametrize(("name", "expected"), [
    ("Fortbildung", "Weiterbildung & Bücher"), ("supermärkte", "Supermarkt"), ("Restaurant", "Restaurants & Cafés"), ("Urlaub", "Reisen & Urlaub"),
    ("Friseur", "Friseur & Körperpflege"), ("Geschenk", "Geschenke"), ("Tierarzt", "Haustiere"), ("Handy", "Internet, Telefon & Mobilfunk"),
    ("Modelleisenbahn", None), ("Imkerei", None),
])
def test_existing_category_is_recognised(conn, name, expected):
    found = categories.like(conn, name)
    assert (found and found["name"]) == expected


def test_catalogue_fits_the_standard_categories(conn):
    mains = {r[0] for r in conn.execute("SELECT slug FROM categories WHERE parent_id IS NULL AND kind = 'expense'")}
    present = [r[0] for r in conn.execute("SELECT name FROM categories")]
    names = [entry.name for entry in USUAL]
    assert len({e.slug for e in USUAL}) == len(USUAL) and {e.parent for e in USUAL} <= mains
    for number, name in enumerate(names):
        assert not any(same(name, other) for other in present + names[:number]), name
        assert "vermiet" not in name.lower() and "ständig" not in name.lower()
    # Was die Standardkategorien schon abdecken, gehört nicht in die Liste. Nur die Kfz-Steuer ist genauer.
    assert {word for e in USUAL for word in e.words if match_keywords(word, "", -1)} == {"kfz steuer", "kraftfahrzeugsteuer"}
