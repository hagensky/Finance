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


def base(first=date(2024, 12, 1), months=24, price=lambda i: 1):
    """Regelmäßige Ausgaben, die nicht auffallen, aber den Zeitraum füllen."""
    return [t for i in range(4) for t in monthly(first, months, 3 + 7 * i, lambda m, i=i: -(40 + (m * 7 + i * 11) % 9) * price(m), "Supermarkt Muster")]


def orders(first, months, per_month, who="Lieferdienst"):
    return [t for n in range(per_month) for t in monthly(first, months, 2 + 5 * n, lambda m, n=n: -(20 + (m * 3 + n * 5) % 7), who, f"Bestellung {n}")]


def shopping(year_first, per_month, euros, who="Schuhladen"):
    return [t for n in range(per_month) for t in monthly(year_first, 12, 5 + 6 * n, lambda m, n=n: -(euros + (m * 5 + n * 3) % 7), who, f"Kauf {n}")]


def found(conn, kind=None):
    result = savings.overview(conn, TODAY)
    return [f for f in result["levers"] + result["findings"] if kind in (None, f["kind"])]


def plan(conn, limit=None, **target):
    target = dict.fromkeys(("recurring_id", "category_id", "payee_key")) | target
    name, before = savings.cost_of(conn, target, TODAY)
    return conn.execute(
        "INSERT INTO savings_plans(recurring_id, category_id, payee_key, name, limit_cents, before_cents, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, '2026-12-20')", (*target.values(), name, limit, before)).lastrowid


def contract(conn, name):
    return next(c for c in recurring.list_contracts(conn, TODAY) if c["name"].startswith(name))


# --- Was auffällt -----------------------------------------------------------------------------------


def test_new_payee_becomes_a_limit(conn, giro):
    book(conn, giro, *base(), *orders(date(2026, 5, 1), 7, 5), Lieferdienst="restaurants")
    result = savings.overview(conn, TODAY)
    [item] = result["levers"]
    assert (item["kind"], item["name"], item["since"], item["count"], item["times"]) == ("new", "Lieferdienst", "2026-05-01", 35, 2)
    # Aufs Jahr zählt, was es seit Mai kostet, nicht der Schnitt über ein Jahr, in dem es ihn meist noch nicht gab.
    spent = -sum(t.amount_cents for t in orders(date(2026, 5, 1), 7, 5))
    assert item["yearly_cents"] == round(spent * 12 / 7) and item["limit_cents"] % 500 == 0
    assert 2 * item["average_cents"] <= item["limit_cents"] < 2 * item["average_cents"] + 500
    assert item["effect_cents"] == item["yearly_cents"] // 12 - item["limit_cents"]
    plan(conn, item["limit_cents"], payee_key=item["payee_key"])
    result = savings.overview(conn, TODAY)
    assert result["levers"] == [] and result["plans"]["items"][0]["effect_cents"] == item["yearly_cents"] - 12 * item["limit_cents"]


def test_dearer_purchases_lead_halfway_back(conn, giro):
    book(conn, giro, *base(price=lambda i: 1.5 if i >= 12 else 1), Supermarkt="groceries")
    result = savings.overview(conn, TODAY)
    [item] = result["levers"]
    assert (item["kind"], item["cause"], item["since"]) == ("category", "price", "2025-12-01")
    assert item["before"]["count"] == item["now"]["count"] == 48
    assert item["limit_cents"] == round((item["before"]["month_cents"] + item["now"]["month_cents"]) / 2, -3)
    [row] = [r for r in result["balance"]["rows"] if r["kind"] == "category"]
    assert (row["name"], row["reason"]["kind"], row["reason"]["since"], row["reason"]["against"]) == ("Supermarkt", "price", "2025-12-01", False)
    assert row["cents"] == item["before"]["month_cents"] - item["now"]["month_cents"]


def test_calmer_months_show_what_is_enough(conn, giro):
    book(conn, giro, *base(), *[t for n in range(2) for t in monthly(date(2024, 12, 1), 24, 8 + 12 * n, lambda m: -(60 if m % 2 else 25), f"Boutique {'AB'[n]}")],
         Boutique="clothing")
    [item] = found(conn, "calm")
    assert (item["calm_cents"], item["limit_cents"], item["effect_cents"]) == (50_00, 50_00, 35_00)
    # Bei Nötigem macht die Anwendung diesen Vorschlag nicht.
    conn.execute("UPDATE categories SET need = 'needed' WHERE slug = 'clothing'")
    assert found(conn, "calm") == []


def test_new_contract_can_be_cancelled(conn, giro):
    book(conn, giro, *base(), *monthly(date(2026, 3, 1), 10, 4, -29.90, "Studio Muster"), *monthly(date(2026, 3, 1), 10, 9, -35, "Kita Muster"),
         Studio="sports", Kita="childcare")
    [item] = found(conn)
    assert (item["kind"], item["name"], item["since"], item["effect_cents"]) == ("contract", "Studio Muster", "2026-03-04", 29_90)
    plan(conn, recurring_id=item["contracts"][0]["id"])
    assert found(conn) == []


def test_one_large_purchase_is_not_a_habit(conn, giro):
    book(conn, giro, *base(), tx("2026-05-10", -1200, "Möbelhaus"), Möbelhaus="furnishing")
    result = savings.overview(conn, TODAY)
    assert result["levers"] == []
    # Im Vergleich steht er trotzdem, als das, was er ist.
    [row] = [r for r in result["balance"]["rows"] if r["kind"] == "category"]
    assert (row["cents"], row["reason"]) == (-100_00, {"type": "single", "payee": "Möbelhaus", "cents": 1200_00, "date": "2026-05-10"})


def test_recently_added_account_does_not_look_like_a_rise(conn, giro):
    book(conn, giro, *base())
    card = make_account(conn, "Kreditkarte", "credit_card")
    book(conn, card, *shopping(date(2026, 6, 1), 2, 40)[:14], Schuhladen="clothing")
    result = savings.overview(conn, TODAY)
    assert result["levers"] == [] and result["balance"]["left_out"] == ["Kreditkarte"]
    assert [r["kind"] for r in result["balance"]["rows"]] == ["rest"]


def test_goal_is_reached_earlier(conn, giro):
    target = make_account(conn, "Tagesgeld", "savings")
    pay = monthly(date(2026, 1, 1), 12, 2, -100, "Alex Beispiel", "Sparen")
    book(conn, giro, *base(), *orders(date(2026, 5, 1), 7, 5), *pay, Lieferdienst="restaurants")
    ingest.ingest(conn, target, statement(*[tx(t.booking_date.isoformat(), 100, "Alex Beispiel", "Sparen") for t in pay]), "csv", "t")
    transfer = category_id(conn, "transfer")
    conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty = 'Alex Beispiel'", (transfer,))
    conn.execute("INSERT INTO goals(name, amount_cents, account_id, position, created_at) VALUES ('Fahrrad', 320000, ?, 1, '')", (target,))
    recurring.refresh(conn, TODAY)
    result = savings.overview(conn, TODAY)
    [item] = result["levers"]
    # Es fehlen 2.000 Euro bei 100 Euro im Monat.
    assert (result["goal"], item["earlier_months"]) == ("Fahrrad", 20 - -(-2000_00 // (100_00 + item["effect_cents"])))


# --- Vorher und jetzt -------------------------------------------------------------------------------


def test_balance_adds_up(conn, giro):
    book(conn, giro, *base(price=lambda i: 1.5 if i >= 12 else 1), *orders(date(2026, 5, 1), 7, 5),
         *monthly(date(2024, 12, 1), 24, 27, lambda i: 2500 if i < 14 else 2600, "Arbeit Muster", "Gehalt"),
         *monthly(date(2024, 12, 1), 24, 4, lambda i: -78 if i < 11 else -84, "Stromwerk Muster", "Abschlag"),
         *monthly(date(2026, 3, 1), 9, 5, -29.90, "Studio Muster"), *monthly(date(2024, 12, 1), 10, 6, -20, "Zeitung Muster"),
         tx("2026-08-08", -1500, "Reisebüro Muster"), tx("2026-06-06", -90, "Supermarkt Muster"), tx("2026-06-09", 90, "Supermarkt Muster"),
         Lieferdienst="restaurants", Supermarkt="groceries", Reisebüro="travel", Arbeit="salary", Studio="sports", Stromwerk="energy")
    recurring.refresh(conn, date(2025, 9, 10))
    recurring.refresh(conn, TODAY)
    result = savings.overview(conn, TODAY)["balance"]
    per_month = [round(conn.execute("SELECT SUM(amount_cents) FROM transactions WHERE booking_date >= ? AND booking_date < ?", span).fetchone()[0] / 12)
                 for span in (("2024-12-01", "2025-12-01"), ("2025-12-01", "2026-12-01"))]
    assert (result["months"], result["from"]) == (12, "2025-12-01")
    assert abs(result["before_cents"] - per_month[0]) <= 1 and abs(result["now_cents"] - per_month[1]) <= 1
    assert result["now_cents"] - result["before_cents"] == sum(r["cents"] for r in result["rows"])
    rows = {r.get("name", r["kind"]): r for r in result["rows"]}
    assert list(rows) == ["income", "Reisen & Urlaub", "Supermarkt", "Restaurants & Cafés", "contracts", "rest"]
    [pay] = rows["income"]["reason"]["items"]
    assert (pay["name"], pay["how"], pay["since"]) == ("Gehalt", "up", "2026-02-27")
    contracts = {p["name"]: (p["how"], p["since"]) for p in rows["contracts"]["parts"]}
    assert contracts == {"Studio Muster": ("new", "2026-03-05"), "Stromwerk Muster": ("up", "2025-11-04"), "Zeitung Muster": ("ended", "2025-09-06")}
    assert (rows["Restaurants & Cafés"]["reason"]["payee"], rows["Restaurants & Cafés"]["reason"]["up"]) == ("Lieferdienst", True)
    assert rows["rest"]["cents"] == 0


def test_detail_explains_a_category(conn, giro):
    book(conn, giro, *base(), *orders(date(2026, 5, 1), 7, 5), *[t for n in range(2) for t in monthly(date(2024, 12, 1), 24, 3 + 9 * n, -20, "Café Muster", f"{n}")],
         Lieferdienst="restaurants", Café="restaurants")
    detail = savings.overview(conn, TODAY)["details"][str(category_id(conn, "restaurants"))]
    assert (len(detail["values"]), detail["months"][detail["start"]], detail["before_months"], detail["now_months"]) == (24, "2026-05", 12, 7)
    assert (detail["before_cents"], detail["band"]) == (40_00, [40_00, 40_00])
    assert [(p["name"], p["before_count"], p["now_count"]) for p in detail["payees"]] == [("Lieferdienst", 0, 35), ("Café Muster", 24, 14)]
    assert detail["now_cents"] == sum(p["now_cents"] for p in detail["payees"])


def test_quarters_compare_the_same_season(conn, giro):
    trips = [tx(f"{year}-08-0{day}", -400, f"Reisebüro {['Nord', 'Süd', 'West', 'Ost'][2 * (year % 2) + day - 1]}") for year in (2025, 2026) for day in (1, 2)]
    book(conn, giro, *base(), *orders(date(2026, 5, 1), 7, 5), *trips, *monthly(date(2026, 3, 1), 9, 5, -30, "Studio Muster"),
         Lieferdienst="restaurants", Reisebüro="travel", Studio="sports")
    result = savings.overview(conn, TODAY)["quarters"]
    assert result["periods"] == [["2025-12", "2026-02"], ["2026-03", "2026-05"], ["2026-06", "2026-08"], ["2026-09", "2026-11"]]
    rows = {r["name"]: r for r in result["rows"]}
    assert rows["Reisen & Urlaub"]["values"] == [0, 0, 0, 0] and rows["Verträge"]["values"] == [0, 30_00, 30_00, 30_00]
    assert rows["Restaurants & Cafés"]["values"][0] == 0 < rows["Restaurants & Cafés"]["values"][1] < rows["Restaurants & Cafés"]["values"][2]
    assert rows["Restaurants & Cafés"]["trend"]["payee"] == "Lieferdienst"


def test_shorter_history_is_compared_with_the_months_before(conn, giro):
    book(conn, giro, *base(date(2026, 4, 1), 8))
    result = savings.overview(conn, TODAY)
    # Für einen Vergleich reicht es, für die Aussage, dass sich etwas dauerhaft geändert hat, noch nicht.
    assert (result["months"], result["balance"]["months"], result["from"], result["to"]) == (8, 4, "2026-04-01", "2026-11-30")
    assert (result["trend_months"], result["quarters"], result["levers"]) == (9, None, [])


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
    coffee = [t for n in range(3) for t in monthly(date(2024, 12, 1), 24, 6 + 8 * n, lambda m, n=n: -(9 + (m + n) % 4), "Café Muster", f"{n}")]
    book(conn, giro, *base(), *coffee, Café="restaurants")
    [item] = found(conn, "payee")
    cents = -sum(t.amount_cents for t in coffee if t.booking_date >= date(2025, 12, 1))
    assert (item["count"], item["yearly_cents"], item["average_cents"]) == (36, cents, round(cents / 36))


def test_payments_of_an_ended_contract_are_not_a_habit(conn, giro):
    book(conn, giro, *base(), *monthly(date(2025, 12, 1), 9, 2, -29.90, "Studio Muster"), Studio="sports")
    recurring.refresh(conn, date(2026, 8, 10))
    recurring.refresh(conn, TODAY)
    assert contract(conn, "Studio")["status"] == "ended"
    assert found(conn) == []


def test_refunds_belong_to_their_purchase(conn, giro):
    # Voriges Jahr gekauft und zurückgegeben, dieses Jahr ein einziger Kauf: keine Gewohnheit.
    book(conn, giro, *base(), tx("2025-05-05", -1000, "Möbelhaus"), tx("2025-05-20", 1000, "Möbelhaus"),
         tx("2026-05-05", -1000, "Möbelhaus"), Möbelhaus="furnishing")
    assert found(conn, "category") == []
    # Umgekehrt verdeckt eine Erstattung für einen Kauf aus dem Vorjahr nicht, dass es mehr geworden ist.
    book(conn, giro, *shopping(date(2024, 12, 1), 1, 30), *shopping(date(2025, 12, 1), 3, 40),
         tx("2025-11-28", -600, "Schuhladen"), tx("2025-12-10", 600, "Schuhladen Rückgabe"), Schuhladen="clothing")
    [item] = found(conn, "category")
    before, now = (-round(sum(t.amount_cents for t in part) / 12) for part in (shopping(date(2024, 12, 1), 1, 30), shopping(date(2025, 12, 1), 3, 40)))
    assert (item["name"], item["before"]["month_cents"], item["now"]["month_cents"], item["now"]["count"]) == ("Kleidung & Schuhe", before, now, 36)


def test_young_account_is_projected_from_its_own_months(conn, giro):
    book(conn, giro, *base())
    card = make_account(conn, "Kreditkarte", "credit_card")
    coffee = [t for n in range(6) for t in monthly(date(2026, 9, 1), 3, 3 + 4 * n, lambda m, n=n: -(13 + (m + n) % 3), "Café Muster", f"{n}")]
    book(conn, card, *coffee, Café="restaurants")
    [cafe] = found(conn, "payee")
    assert (cafe["yearly_cents"], cafe["from"]) == (-4 * sum(t.amount_cents for t in coffee), "2026-09-01")
    result = savings.overview(conn, TODAY)
    assert (result["months"], result["balance"]["left_out"]) == (12, ["Kreditkarte"])
    assert savings.cost_of(conn, {"recurring_id": None, "category_id": category_id(conn, "restaurants"), "payee_key": None}, TODAY)[1] == cafe["yearly_cents"]


def test_replaced_card_does_not_count_twice(conn, giro):
    old, new = (make_account(conn, name, "credit_card") for name in ("Alte Karte", "Neue Karte"))
    coffee = [t for n in range(3) for t in monthly(date(2025, 12, 1), 12, 6 + 8 * n, lambda m, n=n: -(9 + (m + n) % 4), "Café Muster", f"{n}")]
    book(conn, giro, *base())
    for account, late in ((old, False), (new, True)):
        book(conn, account, *[t for t in coffee if (t.booking_date >= date(2026, 6, 1)) is late], Café="restaurants")
    [cafe] = found(conn, "payee")
    assert (cafe["count"], cafe["yearly_cents"]) == (36, -sum(t.amount_cents for t in coffee))


def test_older_account_does_not_stretch_the_comparison(conn, giro):
    first = date(2025, 10, 1)
    book(conn, giro, *base(first, 14), *shopping(first, 1, 20)[:7], *[t for t in shopping(date(2026, 5, 1), 4, 20) if t.booking_date < date(2026, 12, 1)],
         Schuhladen="clothing")
    [item] = found(conn, "category")
    book(conn, make_account(conn, "Tagesgeld", "savings"), tx("2023-01-10", 50, "Zinsen Muster"))
    result = savings.overview(conn, TODAY)
    assert (item["since"], result["balance"]["months"]) == ("2026-05-01", 7) and found(conn, "category") == [item]
    # Ebenso, wenn von einem anderen Konto mit wenigen Ausgaben mehr Umsätze da sind.
    book(conn, make_account(conn, "Zweitkonto"), *monthly(date(2024, 12, 1), 24, 9, lambda m: -(20 + m % 7), "Drogerie Muster"), Drogerie="drugstore")
    assert found(conn, "category") == [item]


def test_branches_of_a_payee_belong_together(client, vault):
    with vault.session() as conn:
        today = date.today()
        first = date(today.year - 2, today.month, 1)
        bakery = [t for n, branch in enumerate(("0412", "0815", "0007"))
                  for t in monthly(first, 24, 6 + 8 * n, lambda m, n=n: -(9 + (m + n) % 4), f"Bäckerei Muster {branch}")]
        ingest.ingest(conn, make_account(conn), statement(*base(first), *bakery), "csv", "t")
    page = client.get("/api/savings").json()
    [shop] = [f for f in page["findings"] if f["kind"] == "payee"]
    shown = client.get("/api/transactions", params={"payee": shop["payee_key"], "from": shop["from"], "to": page["to"]}).json()
    assert (shop["count"], shown["total"]) == (36, 36) and "bank_key" not in shop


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


def test_choice_for_a_main_category_covers_everything_below(client, vault):
    with vault.session() as conn:
        ids = {slug: category_id(conn, slug) for slug in ("leisure", "restaurants", "streaming", "travel")}
        conn.execute("UPDATE categories SET need = 'optional' WHERE slug = 'travel'")
    # „Reisen“ steht mangels Ausgaben nicht im Dialog, gehört aber dazu. Einzeln Gewähltes geht vor.
    body = {"groups": {ids["leisure"]: "needed"}, "needs": {ids["streaming"]: "open"}}
    assert client.put("/api/savings/needs", json=body).status_code == 200
    with vault.session() as conn:
        needs = {slug: conn.execute("SELECT need FROM categories WHERE id = ?", (i,)).fetchone()[0] for slug, i in ids.items()}
    assert needs == {"leisure": "needed", "restaurants": "needed", "streaming": "open", "travel": "needed"}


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
    assert [(p["done"], p["ended"], p["saved_cents"]) for p in plans["items"]] == [(True, True, 300_00), (True, False, 120_00)]
    assert (plans["open_count"], plans["yearly_cents"]) == (0, 0)


def test_the_others_of_a_group_stay_when_one_is_planned(conn, giro):
    book(conn, giro, *base(),
         *monthly(date(2024, 12, 1), 24, 15, lambda i: -12.99 if i < 14 else -14.99, "Filmdienst"),
         *monthly(date(2024, 12, 1), 24, 20, -10.99, "Musikdienst"), *monthly(date(2024, 12, 1), 24, 21, -7.99, "Zeitung Muster"),
         Filmdienst="streaming", Musikdienst="streaming", Zeitung="streaming")
    plan(conn, recurring_id=contract(conn, "Musikdienst")["id"])
    [item] = found(conn)
    assert (item["kind"], [c["name"] for c in item["contracts"]]) == ("similar", ["Filmdienst", "Zeitung Muster"])
    plan(conn, recurring_id=contract(conn, "Zeitung")["id"])
    [item] = found(conn)
    assert (item["kind"], item["name"]) == ("price", "Filmdienst")


def test_contract_that_runs_out_is_already_in_the_forecast(conn, giro):
    book(conn, giro, *base(), *monthly(date(2024, 12, 1), 25, 2, -25, "Studio Muster"), Studio="sports")
    studio = contract(conn, "Studio")["id"]
    plan(conn, recurring_id=studio)
    assert savings.overview(conn, TODAY)["plans"]["yearly_cents"] == 300_00
    conn.execute("UPDATE recurring SET end_date = '2027-01-31' WHERE id = ?", (studio,))
    plans = savings.overview(conn, TODAY)["plans"]
    [item] = plans["items"]
    assert (item["done"], item["ended"], item["end_date"], item["saved_cents"]) == (True, False, "2027-01-31", 300_00)
    assert (plans["yearly_cents"], plans["open_count"]) == (0, 0)


def test_what_is_already_saved_no_longer_counts(conn, giro):
    def coffee(first, months, euros):
        return [t for n in range(3) for t in monthly(first, months, 6 + 8 * n, lambda m, n=n: -(euros + (m + n) % 3), "Café Muster", f"{n}")]

    book(conn, giro, *base(), *coffee(date(2025, 6, 1), 12, 26), *coffee(date(2026, 6, 1), 6, 7),
         *monthly(date(2024, 12, 1), 25, 8, lambda i: -40 if i < 21 else -35, "Netz Muster", "Internet"), Café="restaurants", Netz="internet")
    for column, value, limit, before in (("payee_key", "cafe muster", 25_00, 972_00), ("recurring_id", contract(conn, "Netz")["id"], 30_00, 480_00)):
        conn.execute(f"INSERT INTO savings_plans({column}, name, limit_cents, before_cents, created_at) VALUES (?, 'x', ?, ?, '2026-05-31T10:00:00')",
                     (value, limit, before))
    plans = savings.overview(conn, TODAY)["plans"]
    cafe, net = plans["items"]
    assert (cafe["since_months"], cafe["done"], cafe["effect_cents"], cafe["current_cents"]) == (6, True, 0, 288_00)
    assert (net["done"], net["effect_cents"], net["saved_cents"]) == (False, 60_00, 60_00)
    assert (plans["yearly_cents"], plans["open_count"]) == (60_00, 1)


def test_deleted_contract_is_not_reported_as_done(client, vault):
    with vault.session() as conn:
        first = date(date.today().year - 1, date.today().month, 1)
        ingest.ingest(conn, make_account(conn), statement(*base(first, 12), *monthly(first, 13, 1, -25, "Studio Muster")), "csv", "t")
        recurring.refresh(conn)
        studio = next(c["id"] for c in recurring.list_contracts(conn) if c["name"] == "Studio Muster")
    assert client.post("/api/savings/plans", json={"recurring_id": studio}).status_code == 201
    assert client.delete(f"/api/recurring/{studio}").status_code == 200
    plans = client.get("/api/savings").json()["plans"]
    [item] = plans["items"]
    assert (item["missing"], item["done"], item["ended"]) == (True, False, False)
    assert (plans["yearly_cents"], plans["open_count"]) == (0, 0)


def test_plan_moves_to_the_contract_that_takes_over(conn, giro):
    book(conn, giro, *base(), *monthly(date(2024, 12, 1), 25, 2, -25, "Studio Muster"), Studio="sports")
    detected = contract(conn, "Studio")["id"]
    conn.execute("UPDATE recurring SET status = 'active' WHERE id = ?", (detected,))
    plan(conn, recurring_id=detected)
    own = conn.execute(
        "INSERT INTO recurring(name, amount_cents, amount_locked, interval, anchor_date, match_text, status, source, created_at) "
        "VALUES ('Fitness', -2500, 1, 'monthly', '2026-12-02', 'Studio Muster', 'active', 'manual', '2026-12-20')").lastrowid
    recurring.refresh(conn, TODAY)
    [item] = savings.overview(conn, TODAY)["plans"]["items"]
    assert (item["recurring_id"], item["name"], item["done"], item["effect_cents"]) == (own, "Fitness", False, 300_00)


def test_plan_survives_merging_categories(client, vault):
    with vault.session() as conn:
        first = date(date.today().year - 1, date.today().month, 1)
        ingest.ingest(conn, make_account(conn), statement(*base(first, 12), *shopping(first, 2, 30, "Gasthaus Muster"), *shopping(first, 2, 10, "Kino Muster")), "csv", "t")
        old, new = category_id(conn, "restaurants"), category_id(conn, "culture")
        for who, target in (("Gasthaus", old), ("Kino", new)):
            conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty LIKE ?", (target, f"{who}%"))
    assert client.post("/api/savings/plans", json={"category_id": old, "limit_cents": 25_00}).status_code == 201
    [before] = client.get("/api/savings").json()["plans"]["items"]
    assert client.delete(f"/api/categories/{old}", params={"move_to": new}).status_code == 200
    [after] = client.get("/api/savings").json()["plans"]["items"]
    assert after["category_id"] == new and after["limit_cents"] > before["limit_cents"]
    assert abs(after["effect_cents"] - before["effect_cents"]) <= 12  # Der Höchstbetrag im Monat ist auf Cent gerundet.


def test_payments_explained_by_a_file_still_belong_to_the_payee(conn, giro):
    book(conn, giro, *base(), *[t for n in range(3) for t in monthly(date(2024, 12, 1), 25, 3 + 5 * n, lambda m, n=n: -(9 + (m + n) % 4), "PayPal Europe", f"{n}")])
    [paypal] = found(conn, "payee")
    plan(conn, 5_00, payee_key=paypal["payee_key"])
    [before] = savings.overview(conn, TODAY)["plans"]["items"]
    conn.execute("UPDATE transactions SET merchant = 'Lieferdienst', merchant_key = 'lieferdienst' WHERE counterparty = 'PayPal Europe'")
    plans = savings.overview(conn, TODAY)["plans"]
    assert plans["items"] == [before] and before["month_cents"] > 0
    assert found(conn, "payee") == []  # Der Lieferdienst ist damit schon vorgemerkt.
    # Ohne Vorgemerktes steht dort der Händler, nicht mehr PayPal.
    conn.execute("DELETE FROM savings_plans")
    assert [f["name"] for f in found(conn, "payee")] == ["Lieferdienst"]
    # Wird beides vorgemerkt, zählt es nur einmal. Gibt es zu einem Eintrag keine Umsätze mehr, ist er überholt.
    plan(conn, 5_00, payee_key="lieferdienst")
    plan(conn, 5_00, payee_key=paypal["payee_key"])
    plans = savings.overview(conn, TODAY)["plans"]
    assert ([p["part_of"] for p in plans["items"]], plans["yearly_cents"]) == (["Lieferdienst", None], before["effect_cents"])
    conn.execute("UPDATE transactions SET merchant = '', merchant_key = ''")
    first, second = savings.overview(conn, TODAY)["plans"]["items"]
    assert (first["missing"], first["done"], second["missing"]) == (True, False, False)


def test_savings_over_http(client, vault):
    with vault.session() as conn:
        account = make_account(conn)
        today = date.today()
        first = date(today.year - 2, today.month, 1)
        coffee = [t for n in range(3) for t in monthly(first, 24, 6 + 8 * n, lambda m, n=n: -(9 + (m + n) % 4), "Café Muster", f"{n}")]
        ingest.ingest(conn, account, statement(*base(first), *coffee), "csv", "t")
        restaurants = category_id(conn, "restaurants")
        conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty = 'Café Muster'", (restaurants,))
    page = client.get("/api/savings").json()
    [cafe] = page["levers"]
    assert client.post("/api/savings/hide", json={"key": cafe["key"]}).status_code == 200
    page = client.get("/api/savings").json()
    assert (page["levers"], page["findings"], page["hidden_count"]) == ([], [], 1)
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
