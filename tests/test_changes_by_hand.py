"""Was Änderungen von Hand an Umsätzen, Konten und Kategorien nach sich ziehen."""

from datetime import date, timedelta

import pytest

from finanzen.services.schedule import add_months

TODAY = date.today()
IBAN, OTHER_IBAN = "DE02120300000000202051", "DE75512108001245126199"


def account(client, name="Giro", type="giro", **extra):
    body = {"name": name, "type": type, "opening_date": "2020-01-01", "opening_balance_cents": 1_000_000, **extra}
    return client.post("/api/accounts", json=body).json()["id"]


def book(client, account_id, cents, day=TODAY, who="", what="", **extra):
    body = {"account_id": account_id, "booking_date": day.isoformat(), "amount_cents": cents, "counterparty": who, "purpose": what, **extra}
    return client.post("/api/transactions", json=body).json()["id"]


def change(client, transaction_id, **values):
    assert client.patch(f"/api/transactions/{transaction_id}", json=values).status_code == 200


def show(client, transaction_id):
    return next(t for t in client.get("/api/transactions", params={"limit": 500}).json()["items"] if t["id"] == transaction_id)


def events(client, name):
    return [e for e in client.get("/api/forecast", params={"months": 1}).json()["events"] if e["name"] == name]


def totals(client):
    year = {"from": f"{TODAY.year}-01-01", "to": f"{TODAY.year}-12-31"}
    return client.get("/api/reports/summary", params=year).json()["totals"]


def category(client, slug):
    return next(c["id"] for c in client.get("/api/categories").json() if c["slug"] == slug)


# --- Verträge und Forecast --------------------------------------------------------------------------


@pytest.fixture
def rent(client):
    """Von Hand geführtes Konto. Die Miete ist als Vertrag erkannt und morgen wieder fällig."""
    giro, due = account(client), TODAY + timedelta(days=1)
    for month in range(8, 0, -1):
        book(client, giro, -900_00, add_months(due, -month), "Hausverwaltung Linde", "Miete")
    assert len(events(client, "Hausverwaltung Linde")) in (1, 2)
    return giro


def next_rent(client):
    return min(e["date"] for e in events(client, "Hausverwaltung Linde"))


def test_payment_entered_by_hand_counts_for_its_contract(client, rent):
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    assert next_rent(client) == tomorrow
    paid = book(client, rent, -900_00, TODAY, "Hausverwaltung Linde", "Miete")
    assert all(e["date"] > tomorrow for e in events(client, "Hausverwaltung Linde"))
    # Ändern, ausschließen und löschen wirken genauso sofort.
    for undo, redo in (({"counterparty": "Bäckerei"}, {"counterparty": "Hausverwaltung Linde"}), ({"excluded": True}, {"excluded": False})):
        change(client, paid, **undo)
        assert next_rent(client) == tomorrow, undo
        change(client, paid, **redo)
        assert all(e["date"] > tomorrow for e in events(client, "Hausverwaltung Linde")), redo
    client.post("/api/transactions/bulk", json={"ids": [paid], "excluded": True})
    assert next_rent(client) == tomorrow
    client.post("/api/transactions/bulk", json={"ids": [paid], "excluded": False})
    client.delete(f"/api/transactions/{paid}")
    assert next_rent(client) == tomorrow


def test_excluded_transactions_do_not_count_in_the_forecast(client):
    planned = book(client, account(client), -50_00, TODAY + timedelta(days=5), "Ausgelegt")
    before = client.get("/api/forecast", params={"months": 1}).json()["end_balance_cents"]
    assert len(events(client, "Ausgelegt")) == 1
    change(client, planned, excluded=True)
    assert events(client, "Ausgelegt") == []
    assert client.get("/api/forecast", params={"months": 1}).json()["end_balance_cents"] == before + 50_00


# --- Umbuchungen ------------------------------------------------------------------------------------


@pytest.fixture
def pair(client):
    """Zwei Seiten einer Umbuchung: (vom Girokonto, aufs Sparkonto)."""
    giro, savings = account(client), account(client, "Sparen", "savings")
    out, into = (book(client, a, cents, who="Alex Beispiel", what="Umbuchung") for a, cents in ((giro, -100_00), (savings, 100_00)))
    assert show(client, out)["transfer_peer_id"] == into and totals(client)["expense_cents"] == 0
    return out, into


@pytest.mark.parametrize("values", [{"amount_cents": -500_00}, {"booking_date": (TODAY - timedelta(days=20)).isoformat()}])
def test_changed_transfer_is_taken_apart(client, pair, values):
    out, into = pair
    change(client, out, **values)
    for side in pair:
        assert (show(client, side)["transfer_peer_id"], show(client, side)["category_id"]) == (None, None)
    # Und passt es wieder, gehört auch wieder zusammen, was zusammengehört.
    change(client, out, amount_cents=-100_00, booking_date=TODAY.isoformat())
    assert show(client, out)["transfer_peer_id"] == into and show(client, into)["transfer_peer_id"] == out
    assert totals(client)["expense_cents"] == 0


def test_amount_no_longer_disappears_from_the_reports(client, pair):
    change(client, pair[0], amount_cents=-500_00)
    assert (totals(client)["expense_cents"], totals(client)["income_cents"]) == (500_00, 100_00)


def test_note_does_not_touch_a_transfer(client, pair):
    change(client, pair[0], note="Urlaubskasse", amount_cents=-100_00, counterparty="Alex Beispiel")
    assert show(client, pair[0])["transfer_peer_id"] == pair[1]


def test_iban_is_unique_when_editing_too(client):
    giro, savings = account(client, iban=IBAN), account(client, "Sparen", "savings")
    assert client.patch(f"/api/accounts/{savings}", json={"iban": "DE02 1203 0000 0000 2020 51"}).status_code == 409
    assert client.patch(f"/api/accounts/{giro}", json={"name": "Alltag", "iban": IBAN}).status_code == 200
    assert client.patch(f"/api/accounts/{savings}", json={"iban": OTHER_IBAN}).status_code == 200


def test_adding_the_iban_reveals_transfers(client, vault):
    giro, savings = account(client, iban=IBAN), account(client, "Sparen", "savings")
    out, into = book(client, giro, -100_00, who="Alex Beispiel"), book(client, savings, 100_00, who="Alex Beispiel")
    with vault.session() as conn:
        conn.execute("UPDATE transactions SET counterparty_iban = ? WHERE id = ?", (OTHER_IBAN, out))
    assert show(client, out)["transfer_peer_id"] is None and totals(client)["expense_cents"] == 100_00
    client.patch(f"/api/accounts/{savings}", json={"iban": OTHER_IBAN})
    assert show(client, out)["transfer_peer_id"] == into and totals(client)["expense_cents"] == 0


# --- Regeln, Kategorien, Filter ---------------------------------------------------------------------


def test_new_payee_follows_the_rules(client):
    pets = client.post("/api/categories", json={"name": "Tiere", "kind": "expense"}).json()["id"]
    client.post("/api/rules", json={"pattern": "Tierheim", "category_id": pets, "tag": "Spende", "tax_type": "donations"})
    gift, by_hand = (book(client, account(client, name), -20_00, who="Irgendwer") for name in ("Giro", "Bar"))
    client.put(f"/api/transactions/{by_hand}/category", json={"category_id": category(client, "groceries")})
    for transaction_id in (gift, by_hand):
        change(client, transaction_id, counterparty="Tierheim Musterstadt")
    found = show(client, gift)
    assert (found["category_id"], found["tags"], found["tax_type"]) == (pets, ["Spende"], "donations")
    assert show(client, by_hand)["category_id"] == category(client, "groceries")  # von Hand gesetzt bleibt
    change(client, gift, counterparty="Irgendwer")
    found = show(client, gift)
    assert (found["category_id"], found["tags"], found["tax_type"]) == (None, [], None)


def test_merging_categories_keeps_the_budget(client):
    hobby, music, sport = (client.post("/api/categories", json={"name": n, "kind": "expense"}).json()["id"] for n in ("Hobby", "Musik", "Verein"))
    client.put(f"/api/budgets/{hobby}", json={"amount_cents": 50_00})
    client.delete(f"/api/categories/{hobby}", params={"move_to": sport})
    assert [(b["category_id"], b["amount_cents"]) for b in client.get("/api/budgets").json()] == [(sport, 50_00)]
    client.put(f"/api/budgets/{music}", json={"amount_cents": 30_00})
    client.delete(f"/api/categories/{music}", params={"move_to": sport})  # das eigene Budget des Ziels gilt weiter
    assert [(b["category_id"], b["amount_cents"]) for b in client.get("/api/budgets").json()] == [(sport, 50_00)]
    earned = client.post("/api/categories", json={"name": "Verkauf", "kind": "income"}).json()["id"]
    client.delete(f"/api/categories/{sport}", params={"move_to": earned})
    assert client.get("/api/budgets").json() == []


def test_filters_find_the_parts_of_a_split(client):
    giro, food = account(client), category(client, "groceries")
    shop, pay = book(client, giro, -30_00, who="Markt"), book(client, giro, 2000_00, who="Muster AG", category_id=category(client, "salary"))
    client.put(f"/api/transactions/{shop}/splits", json=[{"category_id": food, "amount_cents": -24_00}, {"category_id": None, "amount_cents": -6_00}])
    client.put(f"/api/transactions/{pay}/splits", json=[
        {"category_id": category(client, "salary"), "amount_cents": 2100_00}, {"category_id": food, "amount_cents": -100_00}])

    def found(**params):
        return {t["id"] for t in client.get("/api/transactions", params=params).json()["items"]}

    assert found(category="none") == {shop} and client.get("/api/dashboard").json()["uncategorized_count"] == 1
    assert found(kind="expense") == {shop, pay} and found(kind="income") == {pay} and found(kind="transfer") == set()


def test_deleting_an_account_forgets_decisions_about_its_goals(client, vault):
    keep, gone = account(client), account(client, "Sparen", "savings")
    goal = {"name": "Reise", "amount_cents": 900_00, "target_date": add_months(TODAY, 24).isoformat()}
    first, last = (client.post("/api/goals", json=goal | {"account_id": a}).json()["id"] for a in (keep, gone))
    with vault.session() as conn:
        conn.executemany("INSERT INTO plan_decisions(kind, accepted, decided_at) VALUES (?, 0, '2026-01-01')",
                         [(f"date:{first}",), (f"date:{last}",), ("loan",)])
    client.delete(f"/api/accounts/{gone}")
    with vault.session() as conn:
        assert {r[0] for r in conn.execute("SELECT kind FROM plan_decisions")} == {f"date:{first}", "loan"}
