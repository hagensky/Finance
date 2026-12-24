"""Sparpotenzial: was auffällt, was ausgeblendet bleibt und was Vorgemerktes bringt."""

from datetime import date

import pytest
from conftest import category_id, make_account, statement, tx
from test_planning import monthly

from finanzen.services import ingest, recurring, savings

TODAY = date(2026, 12, 20)


@pytest.fixture
def giro(conn):
    return make_account(conn)


def book(conn, account, *payments, **categories):
    """Umsätze buchen. `categories`: Empfängeranfang (ohne Leerzeichen) → Kennung der Kategorie."""
    ingest.ingest(conn, account, statement(*payments), "csv", "t")
    for who, slug in categories.items():
        conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty LIKE ?", (category_id(conn, slug), f"{who}%"))
    recurring.refresh(conn, TODAY)


def base(first=date(2024, 12, 1), months=24):
    """Regelmäßige Ausgaben, die nicht auffallen, aber den Zeitraum füllen."""
    return [t for i in range(4) for t in monthly(first, months, 3 + 7 * i, lambda m, i=i: -(40 + (m * 7 + i * 11) % 9), "Supermarkt Muster")]


def shopping(year_first, per_month, euros, who="Schuhladen"):
    return [t for n in range(per_month) for t in monthly(year_first, 12, 5 + 6 * n, lambda m, n=n: -(euros + (m * 5 + n * 3) % 7), who, f"Kauf {n}")]


def found(conn, kind=None):
    result = savings.overview(conn, TODAY)
    return [f for f in result["findings"] + result["frequent"] if kind in (None, f["kind"])]


def plan(conn, limit=None, **target):
    target = dict.fromkeys(("recurring_id", "category_id", "payee_key")) | target
    name, before = savings.cost_of(conn, target, TODAY)
    return conn.execute(
        "INSERT INTO savings_plans(recurring_id, category_id, payee_key, name, limit_cents, before_cents, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, '2026-12-20')", (*target.values(), name, limit, before)).lastrowid


def contract(conn, name):
    return next(c for c in recurring.list_contracts(conn, TODAY) if c["name"].startswith(name))


# --- Was auffällt -----------------------------------------------------------------------------------


def test_category_that_costs_more_than_the_year_before(conn, giro):
    book(conn, giro, *base(), *shopping(date(2024, 12, 1), 1, 30), *shopping(date(2025, 12, 1), 2, 40), Schuhladen="clothing")
    [item] = found(conn, "category")
    before = -sum(t.amount_cents for t in shopping(date(2024, 12, 1), 1, 30))
    now = -sum(t.amount_cents for t in shopping(date(2025, 12, 1), 2, 40))
    assert (item["name"], item["yearly_cents"], item["extra_cents"]) == ("Kleidung & Schuhe", now, now - before)
    assert (item["count"], item["payee_count"], item["payee"]) == (24, 24, "Schuhladen")


def test_one_large_purchase_is_not_a_habit(conn, giro):
    book(conn, giro, *base(), tx("2026-05-10", -1200, "Möbelhaus"), Möbelhaus="furnishing")
    assert found(conn, "category") == []


def test_recently_added_account_does_not_look_like_a_rise(conn, giro):
    book(conn, giro, *base())
    card = make_account(conn, "Kreditkarte", "credit_card")
    book(conn, card, *shopping(date(2026, 6, 1), 2, 40)[:14], Schuhladen="clothing")
    assert found(conn, "category") == []


def test_shorter_history_is_compared_with_the_months_before(conn, giro):
    first = date(2026, 4, 1)
    rise = [t for t in shopping(first, 2, 20) if t.booking_date < date(2026, 12, 1) and (t.booking_date.month > 7 or t.booking_date.day < 6)]
    book(conn, giro, *base(first, 8), *rise, Schuhladen="clothing")
    result = savings.overview(conn, TODAY)
    assert (result["months"], result["compared_months"], result["from"], result["to"]) == (8, 4, "2026-04-01", "2026-11-30")
    [item] = [f for f in result["findings"] if f["kind"] == "category"]
    recent, before = (-sum(t.amount_cents for t in rise if (t.booking_date.month > 7) is late) for late in (True, False))
    assert item["extra_cents"] == (recent - before) * 3
    assert item["yearly_cents"] == round((recent + before) * 12 / 8)


def test_too_little_history(conn, giro):
    assert savings.overview(conn, TODAY)["ready"] is False
    book(conn, giro, *base(date(2026, 7, 1), 5))
    result = savings.overview(conn, TODAY)
    assert (result["ready"], result["months_available"]) == (False, 5)


def test_price_increase_and_unchanged_contracts(conn, giro):
    book(conn, giro, *base(),
         *monthly(date(2024, 12, 1), 25, 4, lambda i: -78 if i < 12 else -84, "Stromwerk Muster", "Abschlag"),
         *monthly(date(2024, 12, 1), 25, 8, -39.95, "Netz Muster", "Internet"),
         *monthly(date(2024, 12, 1), 25, 1, lambda i: -900 if i < 20 else -950, "Vermieterin Muster", "Miete"),
         *monthly(date(2024, 12, 1), 25, 12, -45, "Leben Muster", "Beitrag"),
         Stromwerk="energy", Netz="internet", Vermieterin="rent", Leben="insurance_life")
    items = {f["name"]: f for f in found(conn) if f["kind"] in ("price", "compare")}
    # Bei Miete und Lebensversicherung wäre ein Hinweis fehl am Platz.
    assert set(items) == {"Stromwerk Muster", "Netz Muster"}
    power, net = items["Stromwerk Muster"], items["Netz Muster"]
    assert (power["kind"], power["yearly_cents"], power["price_change"]["extra_cents"]) == ("price", 1008_00, 72_00)
    assert (net["kind"], net["yearly_cents"], net["since"], net["since_exact"]) == ("compare", 479_40, "2024-12-08", False)


def test_similar_subscriptions_are_one_hint(conn, giro):
    book(conn, giro, *base(),
         *monthly(date(2024, 12, 1), 24, 15, lambda i: -12.99 if i < 14 else -14.99, "Filmdienst"),
         *monthly(date(2024, 12, 1), 24, 20, -10.99, "Musikdienst"), Filmdienst="streaming", Musikdienst="streaming")
    [item] = found(conn)
    assert (item["kind"], item["yearly_cents"]) == ("similar", 311_76)
    films, music = item["contracts"]
    # Ein schon gekündigtes Abo ist kein zweites mehr.
    conn.execute("UPDATE recurring SET end_date = '2027-01-31' WHERE id = ?", (music["id"],))
    assert [f["kind"] for f in found(conn)] == ["price"]
    conn.execute("UPDATE recurring SET end_date = NULL")
    assert (films["price_change"]["extra_cents"], music["price_change"]) == (24_00, None)
    # „Passt so“ gilt für diese Abos. Kommt eines dazu, erscheint der Hinweis wieder, fällt eines weg, nicht.
    assert savings.hide(conn, item["key"], TODAY) and found(conn) == []
    book(conn, giro, *monthly(date(2026, 6, 1), 6, 9, -7.99, "Sportdienst"), Sportdienst="streaming")
    assert [f["kind"] for f in found(conn)] == ["similar"]


def test_frequent_small_payments(conn, giro):
    coffee = [t for n in range(3) for t in monthly(date(2025, 12, 1), 12, 6 + 8 * n, lambda m, n=n: -(9 + (m + n) % 4), "Café Muster", f"{n}")]
    book(conn, giro, *base(), *coffee, Café="restaurants")
    [item] = found(conn, "payee")
    cents = -sum(t.amount_cents for t in coffee)
    assert (item["count"], item["yearly_cents"], item["average_cents"]) == (36, cents, round(cents / 36))


# --- Ausblenden -------------------------------------------------------------------------------------


def test_hidden_until_it_costs_clearly_more(conn, giro):
    book(conn, giro, *base(), *shopping(date(2024, 12, 1), 1, 30), *shopping(date(2025, 12, 1), 2, 40), Schuhladen="clothing")
    [item] = found(conn, "category")
    assert savings.hide(conn, item["key"], TODAY)
    assert found(conn, "category") == [] and savings.overview(conn, TODAY)["hidden_count"] == 1
    book(conn, giro, tx("2026-11-20", -60, "Schuhladen"), Schuhladen="clothing")
    assert found(conn, "category") == []
    book(conn, giro, tx("2026-11-21", -80, "Schuhladen"), tx("2026-11-22", -95, "Schuhladen"), Schuhladen="clothing")
    assert len(found(conn, "category")) == 1
    assert not savings.hide(conn, "category:999", TODAY)


# --- Nötig oder verzichtbar -------------------------------------------------------------------------


def test_needed_or_optional(conn, giro):
    book(conn, giro, *base(), *shopping(date(2025, 12, 1), 1, 30), tx("2026-03-03", -500, "Unbekannt Muster"),
         tx("2026-03-04", -100, "Kita Muster"), tx("2026-03-05", -60, "Blumen Muster"),
         Schuhladen="clothing", Supermarkt="groceries", Kita="childcare", Blumen="gifts")
    result = savings.overview(conn, TODAY)
    needs = result["needs"]
    assert sum(needs[n]["amount_cents"] for n in ("needed", "optional", "open")) == result["expense_cents"]
    assert [i["name"] for i in needs["needed"]["items"]] == ["Supermarkt", "Kita, Schule & Betreuung"]
    assert [i["name"] for i in needs["optional"]["items"]] == ["Kleidung & Schuhe", "Geschenke"]
    assert needs["open"]["items"] == [{"name": "Ohne Kategorie", "amount_cents": 500_00}]
    # Eigene Festlegung geht vor, Unterkategorien folgen der Hauptkategorie.
    conn.execute("UPDATE categories SET need = 'needed' WHERE slug = 'shopping'")
    assert [i["name"] for i in savings.overview(conn, TODAY)["needs"]["optional"]["items"]] == ["Geschenke"]
    conn.execute("UPDATE categories SET need = 'optional' WHERE slug = 'clothing'")
    assert [i["name"] for i in savings.overview(conn, TODAY)["needs"]["optional"]["items"]] == ["Kleidung & Schuhe", "Geschenke"]


# --- Vorgemerkt -------------------------------------------------------------------------------------


def test_planned_changes_and_their_effect(conn, giro):
    coffee = [t for n in range(3) for t in monthly(date(2025, 12, 1), 13, 6 + 5 * n, lambda m, n=n: -(9 + (m + n) % 4), "Café Muster", f"{n}")]
    book(conn, giro, *base(), *coffee, *monthly(date(2025, 12, 1), 12, 28, lambda m: -(60 + m % 5), "Gasthaus Muster", "Essen"),
         *monthly(date(2024, 12, 1), 25, 2, -25, "Studio Muster"),
         Café="restaurants", Gasthaus="restaurants", Studio="sports")
    [cafe] = found(conn, "payee")
    plan(conn, recurring_id=contract(conn, "Studio")["id"])
    plan(conn, 10_00, payee_key=cafe["payee_key"])
    plans = savings.overview(conn, TODAY)["plans"]
    assert found(conn, "payee") == []
    assert [p["effect_cents"] for p in plans["items"]] == [300_00, cafe["yearly_cents"] - 120_00]
    assert (plans["yearly_cents"], plans["open_count"]) == (300_00 + cafe["yearly_cents"] - 120_00, 2)
    assert plans["items"][1]["month_cents"] == -sum(t.amount_cents for t in coffee if t.booking_date.month == 12 and t.booking_date.year == 2026)
    # Die ganze Kategorie schließt das Café ein, beides zusammen zählt nicht doppelt.
    plan(conn, 50_00, category_id=category_id(conn, "restaurants"))
    plans = savings.overview(conn, TODAY)["plans"]
    restaurants = plans["items"][2]
    assert plans["items"][1]["part_of"] == "Restaurants & Cafés"
    assert plans["yearly_cents"] == 300_00 + max(restaurants["effect_cents"], cafe["yearly_cents"] - 120_00)


def test_plan_is_done_when_the_contract_ends_or_gets_cheaper(conn, giro):
    payments = [*monthly(date(2024, 12, 1), 20, 2, -25, "Studio Muster"),
                *monthly(date(2024, 12, 1), 25, 8, lambda i: -40 if i < 21 else -30, "Netz Muster", "Internet")]
    book(conn, giro, *base(), *[t for t in payments if t.booking_date < date(2026, 7, 20)], Studio="sports", Netz="internet")
    recurring.refresh(conn, date(2026, 7, 20))
    book(conn, giro, *[t for t in payments if t.booking_date > date(2026, 7, 20)], Netz="internet")
    studio, net = contract(conn, "Studio"), contract(conn, "Netz")
    with pytest.raises(savings.SavingsError, match="läuft nicht mehr"):
        plan(conn, recurring_id=studio["id"])
    for row, limit, before in ((studio, None, 300_00), (net, 32_00, 480_00)):
        conn.execute("INSERT INTO savings_plans(recurring_id, name, limit_cents, before_cents, created_at) VALUES (?, 'x', ?, ?, '2026-01-01')",
                     (row["id"], limit, before))
    plans = savings.overview(conn, TODAY)["plans"]
    assert [(p["done"], p["ended"]) for p in plans["items"]] == [(True, True), (True, False)]
    assert (plans["open_count"], plans["yearly_cents"]) == (0, 0)


def test_savings_over_http(client, vault):
    with vault.session() as conn:
        account = make_account(conn)
        today = date.today()
        first = date(today.year - 2, today.month, 1)
        coffee = [t for n in range(3) for t in monthly(first, 24, 6 + 8 * n, lambda m, n=n: -(9 + (m + n) % 4), "Café Muster", f"{n}")]
        ingest.ingest(conn, account, statement(*base(first), *coffee), "csv", "t")
        restaurants = category_id(conn, "restaurants")
    page = client.get("/api/savings").json()
    [cafe] = page["frequent"]
    assert client.post("/api/savings/hide", json={"key": cafe["key"]}).status_code == 200
    page = client.get("/api/savings").json()
    assert (page["frequent"], page["hidden_count"]) == ([], 1)
    client.post("/api/savings/show", json={"key": cafe["key"]})
    assert client.post("/api/savings/hide", json={"key": "payee:gibt es nicht"}).status_code == 404

    def create(**body):
        return client.post("/api/savings/plans", json=body)

    assert create(payee_key=cafe["payee_key"]).status_code == 422
    assert create(payee_key=cafe["payee_key"], category_id=restaurants, limit_cents=1).status_code == 422
    assert "nicht weniger" in create(payee_key=cafe["payee_key"], limit_cents=500_00).json()["detail"]
    created = create(payee_key=cafe["payee_key"], limit_cents=10_00)
    assert created.status_code == 201
    url = f"/api/savings/plans/{created.json()['id']}"
    assert client.patch(url, json={"limit_cents": None}).status_code == 422
    assert client.patch(url, json={"limit_cents": 0}).status_code == 200
    [saved] = client.get("/api/savings").json()["plans"]["items"]
    assert saved["effect_cents"] == saved["before_cents"] == cafe["yearly_cents"]
    assert client.delete(url).status_code == 200
    assert client.put("/api/savings/needs", json={"needs": {restaurants: "needed"}}).status_code == 200
    assert client.put("/api/savings/needs", json={"needs": {restaurants: "egal"}}).status_code == 422
    assert [i["name"] for i in client.get("/api/savings").json()["needs"]["needed"]["items"]] == ["Restaurants & Cafés"]
