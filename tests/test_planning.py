from datetime import date, timedelta

import pytest
from conftest import category_id, make_account, statement, tx

from finanzen.services import forecast, ingest, ledger, recurring, reports
from finanzen.services.schedule import add_months, occurrences

TODAY = date(2026, 12, 20)


def monthly(first: date, count: int, day: int, euros, who: str, what: str = "", **extra):
    return [tx(add_months(first, i, day).isoformat(), euros(i) if callable(euros) else euros, who, what, **extra)
            for i in range(count)]


def test_occurrences_keep_the_31st():
    days = list(occurrences(date(2026, 1, 31), "monthly", date(2026, 2, 1), date(2026, 4, 30)))
    assert days == [date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30)]
    assert list(occurrences(date(2026, 3, 15), "quarterly", date(2025, 11, 1), date(2026, 6, 30))) == [
        date(2025, 12, 15), date(2026, 3, 15), date(2026, 6, 15)]
    assert list(occurrences(date(2026, 1, 1), "weekly", date(2026, 1, 9), date(2026, 1, 22))) == [date(2026, 1, 15), date(2026, 1, 22)]


def contracts(conn):
    recurring.refresh(conn, TODAY)
    return {c["name"]: c for c in recurring.list_contracts(conn, TODAY)}


def test_detects_contract_with_price_change(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(*monthly(
        date(2026, 1, 15), 12, 15, lambda i: -12.99 if i < 9 else -14.99, "Netflix", creditor_id="NL1", mandate_ref="1")), "csv", "t")
    netflix = contracts(conn)["Netflix"]
    assert (netflix["interval"], netflix["amount_cents"], netflix["next_date"]) == ("monthly", -1499, "2027-01-15")
    assert netflix["price_change"] == {"date": "2026-10-15", "from_cents": -1299, "to_cents": -1499}


def test_bonus_does_not_distort_salary(conn):
    account = make_account(conn)
    salary = monthly(date(2026, 1, 27), 11, 27, 3000, "Muster AG", "Gehalt")
    ingest.ingest(conn, account, statement(*salary, tx("2026-11-27", 1500, "Muster AG", "Sonderzahlung Gehalt")), "csv", "t")
    contract = contracts(conn)["Muster AG"]
    assert (contract["amount_cents"], contract["variable_amount"], contract["next_date"]) == (300000, 0, "2026-12-27")


def test_groceries_are_not_a_contract(conn):
    account = make_account(conn)
    amounts = [31.2, 54.9, 22.4, 80.1, 45.5, 61.7, 38.3, 71.0]
    ingest.ingest(conn, account, statement(*[
        tx(f"2026-{10 + i // 4}-{1 + (i % 4) * 7:02d}", -a, "REWE") for i, a in enumerate(amounts)]), "csv", "t")
    assert contracts(conn) == {}


def test_two_contracts_with_same_company_are_separated(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(
        *monthly(date(2026, 1, 3), 12, 3, -20, "Versicherung AG", "Lastschrift Hausrat"),
        *monthly(date(2026, 1, 3), 12, 3, -75, "Versicherung AG", "Lastschrift BU")), "csv", "t")
    recurring.refresh(conn, TODAY)
    assert sorted(c["amount_cents"] for c in recurring.list_contracts(conn, TODAY)) == [-7500, -2000]


def test_ended_and_ignored_contracts(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(*monthly(date(2026, 1, 5), 10, 5, -30, "FitWerk", creditor_id="A", mandate_ref="1")), "csv", "t")
    recurring.refresh(conn, date(2026, 10, 10))
    conn.execute("UPDATE recurring SET status = 'active'")
    assert contracts(conn)["FitWerk"]["status"] == "ended"
    conn.execute("UPDATE recurring SET status = 'ignored'")
    assert contracts(conn)["FitWerk"]["status"] == "ignored"
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE recurring_id IS NOT NULL").fetchone()[0] == 0


@pytest.fixture
def household(conn):
    """Gehalt 3000, Miete 1000, variabel 600 je Monat. Kontostand heute 5000."""
    account = make_account(conn, iban="DE02120300000000202051")
    first = date(2026, 5, 1)
    ingest.ingest(conn, account, statement(
        *monthly(first, 7, 27, 3000, "Muster AG", "Gehalt"),
        *monthly(first, 8, 1, -1000, "Vermieterin", "Miete"),
        *[tx(add_months(first, i, 10 + k * 7).isoformat(), -a, "REWE") for i in range(7)
          for k, a in enumerate((150 + i * 9, 250 - i * 4, 200 - i * 5))],
        balance_cents=500_000, balance_date=TODAY), "csv", "t")
    recurring.refresh(conn, TODAY)
    return account


def test_forecast_combines_fixed_and_variable(conn, household):
    result = forecast.forecast(conn, 3, today=TODAY)
    assert result["start_balance_cents"] == 500_000
    assert result["baseline"]["expense_cents"] == -60_000
    december, january, february, march = result["months"]
    assert december["partial"] and december["income_cents"] == 300_000 and december["fixed_cents"] == 0
    for month in (january, february, march):
        assert (month["income_cents"], month["fixed_cents"]) == (300_000, -100_000)
        assert month["variable_cents"] == pytest.approx(-60_000, abs=2)
        assert month["net_cents"] == pytest.approx(140_000, abs=2)
    assert result["end_balance_cents"] == pytest.approx(500_000 + 300_000 - 60_000 * 11 / 31 + 3 * 140_000, abs=5)
    assert result["points"][-1]["date"] == "2027-03-31"


def test_forecast_scenario_and_planned_item(conn, household):
    plain = forecast.forecast(conn, 3, today=TODAY)["end_balance_cents"]
    conn.execute("INSERT INTO recurring(name, account_id, amount_cents, interval, anchor_date, status, source, created_at) "
                 "VALUES ('Urlaub', ?, -90000, 'once', '2027-02-10', 'active', 'manual', '')", (household,))
    planned = forecast.forecast(conn, 3, today=TODAY)
    assert planned["end_balance_cents"] == plain - 90_000
    assert planned["months"][2]["planned_cents"] == -90_000
    cheaper = forecast.forecast(conn, 3, today=TODAY, scenario=forecast.Scenario(variable_percent=-50))
    assert cheaper["end_balance_cents"] - planned["end_balance_cents"] == pytest.approx(30_000 * (3 + 11 / 31), abs=5)


def test_forecast_ignores_transfers_inside_selection(conn, household):
    savings = make_account(conn, "Tagesgeld", "savings", iban="DE88120300001000222299")
    ledger.set_anchor(conn, savings, TODAY, 0, "manual")
    pairs = monthly(date(2026, 5, 2), 8, 2, -200, "Alex", "Sparen", counterparty_iban="DE88120300001000222299")
    ingest.ingest(conn, household, statement(*pairs), "csv", "t")
    ingest.ingest(conn, savings, statement(*[
        tx(t.booking_date.isoformat(), 200, "Alex", "Sparen", counterparty_iban="DE02120300000000202051") for t in pairs]), "csv", "t")
    recurring.refresh(conn, TODAY)
    both = forecast.forecast(conn, 1, [household, savings], today=TODAY)
    only_giro = forecast.forecast(conn, 1, [household], today=TODAY)
    assert both["months"][1]["saving_cents"] == 0
    assert only_giro["months"][1]["saving_cents"] == -20_000


def test_forecast_without_accounts(conn):
    assert forecast.forecast(conn, 6, today=TODAY)["points"] == []


def test_overdue_payment_is_expected_tomorrow(conn, household):
    # Miete zum 1. ist am 3. noch nicht gebucht.
    result = forecast.forecast(conn, 1, today=date(2027, 1, 3))
    rent = [e["date"] for e in result["events"] if e["name"] == "Vermieterin"]
    assert rent == ["2027-01-04", "2027-02-01"]


def test_summary_ignores_transfers_and_nets_refunds(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(
        tx("2026-12-01", 3000, "Muster AG", "Gehalt"), tx("2026-12-02", -120, "Zalando"), tx("2026-12-05", 40, "Zalando", "Retoure"),
        tx("2026-12-06", -500, "Broker", "Sparplan"), tx("2026-12-07", -10, "Unbekannt")), "csv", "t")
    result = reports.summary(conn, date(2026, 12, 1), date(2026, 12, 31))
    assert result["totals"] == {"income_cents": 300_000, "expense_cents": 9_000, "net_cents": 291_000, "savings_rate": 0.97}
    assert {c["name"]: c["amount_cents"] for c in result["expense_categories"]} == {"Einkaufen": 8_000, "Ohne Kategorie": 1_000}
    assert result["uncategorized_count"] == 1


def test_splits_count_in_their_own_categories(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(tx("2026-12-02", -100, "REWE")), "csv", "t")
    tx_id = conn.execute("SELECT id FROM transactions").fetchone()[0]
    conn.executemany("INSERT INTO transaction_splits(transaction_id, category_id, amount_cents) VALUES (?, ?, ?)",
                     [(tx_id, category_id(conn, "groceries"), -7000), (tx_id, category_id(conn, "gifts"), -3000)])
    result = reports.summary(conn, date(2026, 12, 1), date(2026, 12, 31))
    assert {c["name"]: c["amount_cents"] for c in result["expense_categories"]} == {
        "Lebensmittel & Drogerie": 7_000, "Familie & Bildung": 3_000}


@pytest.mark.parametrize(("start", "end", "expected"), [
    ("2026-12-01", "2026-12-31", ("2026-11-01", "2026-11-30")),
    ("2026-07-01", "2026-12-20", ("2026-01-01", "2026-06-20")),
    ("2026-01-01", "2026-12-31", ("2025-01-01", "2025-12-31")),
    ("2026-12-11", "2026-12-20", ("2026-12-01", "2026-12-10")),
])
def test_previous_period(start, end, expected):
    result = reports.previous_period(date.fromisoformat(start), date.fromisoformat(end))
    assert tuple(d.isoformat() for d in result) == expected


def test_internal_transfer_appears_only_once(conn):
    giro, savings = make_account(conn, "Giro"), make_account(conn, "Tagesgeld", type="savings")
    for account, euros in ((giro, -300), (savings, 300)):
        ingest.ingest(conn, account, statement(*monthly(date(2026, 6, 15), 7, 15, euros, "Kim Muster", "Sparen")), "csv", "t")
    recurring.refresh(conn, TODAY)
    found = recurring.list_contracts(conn, TODAY)
    assert sorted((c["amount_cents"], c["mirror"]) for c in found) == [(-30000, False), (30000, True)]
    assert next(c["counter_account_name"] for c in found if not c["mirror"]) == "Tagesgeld"


def test_matrix_shows_income_subcategories_directly(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(tx("2026-11-27", 3000, "Muster AG", "Gehalt November")), "csv", "t")
    matrix = reports.matrix(conn, date(2026, 11, 1), TODAY)
    assert [(g["name"], g["values"]) for g in matrix["income"]] == [("Gehalt", [300000, 0])]


# --- Verträge: Zuordnung und Lebenslauf -----------------------------------------------------------


def by_amount(conn, today=TODAY):
    recurring.refresh(conn, today)
    return {c["amount_cents"]: c for c in recurring.list_contracts(conn, today)}


def test_contract_ended_by_hand_stays_ended_until_the_next_payment(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(*monthly(date(2026, 1, 15), 12, 15, -12.99, "Netflix")), "csv", "t")
    recurring.refresh(conn, TODAY)
    conn.execute("UPDATE recurring SET status = 'active'")
    before = forecast.forecast(conn, 3, today=TODAY)
    conn.execute("UPDATE recurring SET status = 'ended', ended_on = '2026-12-20'")
    assert contracts(conn)["Netflix"]["status"] == "ended"
    after = forecast.forecast(conn, 3, today=TODAY)
    # Die alten Zahlungen tauchen auch nicht als variable Ausgabe wieder auf.
    assert after["events"] == [] and after["baseline"]["expense_cents"] == 0
    assert after["end_balance_cents"] - before["end_balance_cents"] == 3 * 1299

    ingest.ingest(conn, account, statement(tx("2027-01-15", -12.99, "Netflix")), "csv", "t")
    recurring.refresh(conn, date(2027, 1, 16))
    row = conn.execute("SELECT status, ended_on FROM recurring").fetchone()
    assert tuple(row) == ("active", None)


def test_contracts_keep_their_identity_when_another_one_starts(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(
        *monthly(date(2026, 1, 3), 12, 3, -20, "Versicherung AG", "Lastschrift Hausrat"),
        *monthly(date(2026, 1, 3), 12, 3, -75, "Versicherung AG", "Lastschrift BU")), "csv", "t")
    recurring.refresh(conn, TODAY)
    conn.execute("UPDATE recurring SET status = 'ignored' WHERE amount_cents = -2000")
    conn.execute("UPDATE recurring SET status = 'active', name = 'Berufsunfähigkeit' WHERE amount_cents = -7500")
    ids = {c["amount_cents"]: c["id"] for c in recurring.list_contracts(conn, TODAY)}
    ingest.ingest(conn, account, statement(*monthly(date(2026, 6, 3), 7, 3, -8, "Versicherung AG", "Lastschrift Handy")), "csv", "t")
    for _ in range(2):  # auch ein zweiter Durchlauf ändert nichts mehr
        now = by_amount(conn)
        assert {a: (c["id"], c["status"]) for a, c in now.items() if a in ids} == {
            -2000: (ids[-2000], "ignored"), -7500: (ids[-7500], "active")}
        assert now[-7500]["name"] == "Berufsunfähigkeit" and now[-7500]["payment_count"] == 12
        assert now[-800]["status"] == "suggested"


@pytest.mark.parametrize(("days", "expected"), [
    # Zum Monatsletzten, an Wochenenden am nächsten Werktag
    (("2026-02-02", "2026-03-02", "2026-03-31", "2026-04-30", "2026-06-01", "2026-06-30"),
     ["2026-07-31", "2026-08-31", "2026-09-30", "2026-10-31"]),
    # Zum 28., der Ende Februar und im März auf ein Wochenende fällt
    (("2026-01-28", "2026-03-02", "2026-03-30", "2026-04-28", "2026-05-28", "2026-06-29"),
     ["2026-07-28", "2026-08-28", "2026-09-28", "2026-10-28"]),
    # Zum 1., an Wochenenden am letzten Werktag davor
    (("2026-01-30", "2026-02-27", "2026-04-01", "2026-05-01", "2026-05-29", "2026-07-01"),
     ["2026-08-01", "2026-09-01", "2026-10-01"]),
])
def test_payments_around_the_end_of_the_month(conn, days, expected):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(*[tx(d, -50, "Sparplan Bank", "Lastschrift") for d in days]), "csv", "t")
    today = date(2026, 7, 5)
    recurring.refresh(conn, today)
    contract = recurring.list_contracts(conn, today)[0]
    assert contract["next_date"] == expected[0]
    assert [d.isoformat() for d in recurring.upcoming(contract, today, date(2026, 10, 31))] == expected


def add_manual(conn, name, cents, anchor, **extra):
    values = {"name": name, "amount_cents": cents, "interval": "monthly", "anchor_date": anchor, "status": "active",
              "source": "manual", "created_at": "", "amount_locked": 1, **extra}
    return conn.execute(f"INSERT INTO recurring({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                        list(values.values())).lastrowid


@pytest.mark.parametrize("name", ["Miete", "Wohnung Musterstraße"])  # über den Namen bzw. nur über Betrag und Termin
def test_manual_contract_without_match_text_is_not_counted_twice(conn, household, name):
    contract = add_manual(conn, name, -100_000, "2026-12-01")
    for _ in range(2):
        recurring.refresh(conn, TODAY)
        result = forecast.forecast(conn, 3, today=TODAY)
        assert [m["fixed_cents"] for m in result["months"][1:]] == [-100_000] * 3
        assert result["baseline"]["expense_cents"] == -60_000
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE recurring_id = ?", (contract,)).fetchone()[0] == 8


def test_manual_contract_leaves_confirmed_ones_alone(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(*monthly(date(2026, 1, 1), 12, 1, -20, "Verein A", "Spende")), "csv", "t")
    recurring.refresh(conn, TODAY)
    conn.execute("UPDATE recurring SET status = 'active'")
    add_manual(conn, "Spende Verein B", -2_000, "2027-01-01")
    recurring.refresh(conn, TODAY)
    assert sorted((c["name"], c["status"], c["payment_count"]) for c in recurring.list_contracts(conn, TODAY)) == [
        ("Spende Verein B", "active", 0), ("Verein A", "active", 12)]
    # Der Erkennungstext sagt dagegen ausdrücklich, welche Umsätze gemeint sind.
    conn.execute("UPDATE recurring SET match_text = 'verein a' WHERE source = 'manual'")
    recurring.refresh(conn, TODAY)
    assert sorted((c["name"], c["status"], c["payment_count"]) for c in recurring.list_contracts(conn, TODAY)) == [
        ("Spende Verein B", "active", 12), ("Verein A", "ended", 0)]


def test_clearing_the_match_text_releases_transactions(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(tx("2026-12-01", -50, "Laden"), tx("2026-12-05", -60, "Laden")), "csv", "t")
    contract = add_manual(conn, "Unterricht", -20_000, "2026-12-01", match_text="laden")
    recurring.refresh(conn, TODAY)
    linked = "SELECT COUNT(*) FROM transactions WHERE recurring_id IS NOT NULL"
    assert conn.execute(linked).fetchone()[0] == 2
    conn.execute("UPDATE recurring SET match_text = '' WHERE id = ?", (contract,))
    recurring.refresh(conn, TODAY)
    assert conn.execute(linked).fetchone()[0] == 0
    assert conn.execute("SELECT last_seen FROM recurring").fetchone()[0] is None


def test_manual_contract_ends_with_its_end_date(conn):
    add_manual(conn, "Kurs", -5_000, "2026-01-10", end_date="2026-12-10")
    add_manual(conn, "Leasing", -9_000, "2026-01-10", end_date="2027-12-10")
    assert {c["name"]: c["status"] for c in recurring.list_contracts(conn, TODAY)} == {"Kurs": "ended", "Leasing": "active"}


# --- Durchschnitt für Budgets ---------------------------------------------------------------------


@pytest.mark.parametrize(("first", "months", "average"), [
    (date(2026, 8, 1), 3, 10_000), (date(2026, 11, 1), 1, 10_000), (date(2026, 10, 1), 2, 10_000)])
def test_average_uses_only_months_with_data(conn, first, months, average):
    account = make_account(conn)
    count = 12 - first.month
    ingest.ingest(conn, account, statement(*monthly(first, count, 1, -100, "REWE")), "csv", "t")
    group = category_id(conn, "groceries_group")
    conn.execute("INSERT INTO budgets(category_id, amount_cents) VALUES (?, 50000)", (group,))
    result = reports.category_averages(conn, TODAY)
    assert (result["months"], result["categories"][group]) == (months, average)
    assert reports.budget_status(conn, TODAY)[0]["average_cents"] == average


def test_average_ignores_a_partial_first_month(conn):
    account = make_account(conn)
    ingest.ingest(conn, account, statement(tx("2026-10-28", -5, "REWE"), tx("2026-11-10", -100, "REWE")), "csv", "t")
    group = category_id(conn, "groceries_group")
    assert reports.category_averages(conn, TODAY) == {"months": 1, "categories": {category_id(conn, "groceries"): 10_000, group: 10_000}}
    assert reports.category_averages(conn, date(2026, 10, 30)) == {"months": 0, "categories": {}}


def test_hints_about_contracts_can_be_hidden(client, vault):
    """Ausgeblendet bleibt nur, was zu sehen war. Die nächste Preisänderung oder Frist erscheint wieder."""
    today = date.today()

    def day(months: int) -> str:
        return add_months(today.replace(day=1), months, 1).isoformat()

    with vault.session() as conn:
        account = make_account(conn)
        payments = [tx(day(-i), -12.99 if i else -14.99, "Netflix", creditor_id="NL1", mandate_ref="1") for i in range(10)]
        ingest.ingest(conn, account, statement(*payments), "csv", "t")
        recurring.refresh(conn)

    def hints() -> tuple[list, list]:
        board = client.get("/api/dashboard").json()
        return [(p["date"], p["to_cents"]) for p in board["price_changes"]], [c["cancel_by"] for c in board["cancel_reminders"]]

    contract = client.get("/api/recurring").json()[0]["id"]
    seen = f"/api/recurring/{contract}/seen"
    soon, later = ((today + timedelta(days=d)).isoformat() for d in (10, 20))
    client.patch(f"/api/recurring/{contract}", json={"cancel_by": soon})
    assert hints() == ([(day(0), -1499)], [soon])

    assert client.post(seen, json={"hint": "price_change", "date": day(0)}).status_code == 200
    assert hints() == ([], [soon])
    assert client.post(seen, json={"hint": "cancel_by", "date": soon}).status_code == 200
    client.post("/api/recurring/refresh")
    assert hints() == ([], [])
    assert client.get("/api/recurring").json()[0]["price_change"]["to_cents"] == -1499  # beim Vertrag steht es weiter

    client.patch(f"/api/recurring/{contract}", json={"cancel_by": later})
    client.post(seen, json={"hint": "price_change", "date": day(-1)})  # nur eine ältere Änderung gesehen
    assert hints() == ([(day(0), -1499)], [later])
    assert client.post("/api/recurring/999/seen", json={"hint": "cancel_by", "date": soon}).status_code == 404
    assert client.post(seen, json={"hint": "name", "date": soon}).status_code == 422


# --- Vor dem Termin gebucht -------------------------------------------------------------------------

SILVESTER = date(2026, 12, 31)  # Am 1. Januar ist Feiertag, viele Banken und Anbieter buchen schon vorher.


def still_due(conn, today=SILVESTER, days=14) -> list[tuple[str, int]]:
    recurring.refresh(conn, today)
    return sorted((c["name"], c["amount_cents"]) for c in recurring.list_contracts(conn, today)
                  if c["status"] in ("active", "suggested") and recurring.upcoming(c, today, today + timedelta(days=days)))


def book(conn, account, *transactions):
    return ingest.ingest(conn, account, statement(*transactions), "csv", "t")


@pytest.mark.parametrize("new_price", [-75, -82, -98])
def test_paid_before_a_holiday_is_no_longer_due(conn, new_price):
    """Auch dann, wenn einer von zwei Verträgen beim selben Anbieter zum Jahreswechsel teurer wird."""
    account = make_account(conn)
    book(conn, account, *monthly(date(2026, 1, 1), 12, 1, -20, "Versicherung AG", "Lastschrift Hausrat"),
         *monthly(date(2026, 1, 1), 12, 1, -75, "Versicherung AG", "Lastschrift BU"))
    assert still_due(conn) == [("Versicherung AG", -7500), ("Versicherung AG", -2000)]
    conn.execute("UPDATE recurring SET status = 'active'")
    book(conn, account, tx("2026-12-31", -20, "Versicherung AG", "Lastschrift Hausrat"))
    assert still_due(conn) == [("Versicherung AG", -7500)]  # nur einer ist bezahlt
    book(conn, account, tx("2026-12-31", new_price, "Versicherung AG", "Lastschrift BU"))
    assert still_due(conn) == []
    found = recurring.list_contracts(conn, SILVESTER)
    assert sorted((c["amount_cents"], c["status"]) for c in found) == [(new_price * 100, "active"), (-2000, "active")]
    assert not [e for e in forecast.forecast(conn, 1, today=SILVESTER)["events"] if e["date"] < "2027-01-25"]


def test_contract_stays_the_same_after_a_price_change(conn):
    """Auch wenn der neue Preis oft genug vorkommt, um für sich als Vertrag zu gelten."""
    account = make_account(conn)
    book(conn, account, *monthly(date(2026, 1, 1), 18, 1, -20, "Versicherung AG", "Lastschrift Hausrat"),
         *monthly(date(2026, 1, 1), 18, 1, lambda i: -75 if i < 12 else -98, "Versicherung AG", "Lastschrift BU"))
    today = date(2027, 6, 5)
    recurring.refresh(conn, today)
    found = {c["amount_cents"]: c for c in recurring.list_contracts(conn, today)}
    assert {k: (c["payment_count"], c["next_date"]) for k, c in found.items()} == {-9800: (18, "2027-07-01"), -2000: (18, "2027-07-01")}
    assert found[-9800]["price_change"] == {"date": "2027-01-01", "from_cents": -7500, "to_cents": -9800}


def test_purchase_does_not_replace_the_payment_due(conn):
    """Bei einem Händler mit vielen Einkäufen sagt eine Zahlung in ähnlicher Höhe nichts über das Abo."""
    account = make_account(conn)
    book(conn, account, *monthly(date(2026, 1, 2), 12, 2, -8.99, "Kaufhaus", "Abo"),
         *[tx(add_months(date(2026, 1, 17), i, 17).isoformat(), -30 - 17 * i, "Kaufhaus", "Bestellung") for i in range(12)],
         tx("2026-12-31", -11.5, "Kaufhaus", "Bestellung"))
    assert still_due(conn) == [("Kaufhaus", -899)]


def planned_payment(conn, name="Badsanierung", cents=-450000, day="2027-01-04", created="2026-12-20", **extra):
    values = {"name": name, "amount_cents": cents, "interval": "once", "anchor_date": day, "status": "active", "source": "manual",
              "created_at": f"{created}T10:00:00", **extra}
    return conn.execute(f"INSERT INTO recurring({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", [*values.values()]).lastrowid


@pytest.mark.parametrize(("payment", "due"), [
    (("2026-12-30", -4500, "Fliesen Beispiel GmbH"), False),                        # auf den Cent gleich, sonst nichts an diesen Empfänger
    (("2026-12-30", -4387.5, "Fliesen Beispiel GmbH", "Rechnung Badsanierung"), False),
    (("2026-12-30", -4387.5, "Fliesen Beispiel GmbH", "Rechnung"), True),           # weder Betrag noch Name stimmen
    (("2026-12-30", 4500, "Fliesen Beispiel GmbH", "Badsanierung"), True),          # Geldeingang
    (("2026-12-19", -4500, "Fliesen Beispiel GmbH", "Badsanierung"), True),         # vor dem Einplanen, also etwas anderes
    (("2026-12-22", -4500, "Fliesen Beispiel GmbH", "Badsanierung"), True),         # zu weit vom Termin
])
def test_planned_payment_disappears_once_it_is_booked(conn, payment, due):
    account = make_account(conn)
    plan = planned_payment(conn)
    book(conn, account, tx(*payment))
    assert still_due(conn) == ([("Badsanierung", -450000)] if due else [])
    outlook = forecast.forecast(conn, 1, today=SILVESTER)
    assert [e["name"] for e in outlook["events"]] == (["Badsanierung"] if due else [])
    assert outlook["paid"] == ([] if due else [{"id": plan, "name": "Badsanierung", "date": payment[0]}])


def test_one_payment_settles_only_one_plan(conn):
    account = make_account(conn)
    planned_payment(conn, "Anzahlung Reise", -50000, "2027-01-02")
    planned_payment(conn, "Restzahlung Reise", -50000, "2027-01-08")
    book(conn, account, tx("2026-12-31", -500, "Reisebüro Beispiel", "Reise"))
    assert still_due(conn) == [("Restzahlung Reise", -50000)]


def test_own_contract_recognises_a_higher_price(conn):
    account = make_account(conn)
    book(conn, account, *monthly(date(2026, 1, 1), 12, 1, -820, "Hausverwaltung Beispiel", "Miete Whg 3"))
    add_manual(conn, "Miete", -82000, "2026-01-01")
    assert still_due(conn) == [("Miete", -82000)]
    book(conn, account, tx("2026-12-31", -890, "Hausverwaltung Beispiel", "Miete Whg 3"))
    assert still_due(conn) == []
    [rent] = [c for c in recurring.list_contracts(conn, SILVESTER) if c["status"] != "ended"]
    assert (rent["name"], rent["payment_count"], rent["price_change"]["to_cents"]) == ("Miete", 13, -89000)


@pytest.mark.parametrize(("payment", "due"), [
    (("2026-12-31", -61.2, "Stadtwerke Beispiel", "Lastschrift Abschlag"), False),
    (("2026-12-31", -61.3, "Stadtwerke Beispiel", "Lastschrift Abschlag"), True),   # fremder Name, anderer Betrag
    (("2026-12-31", -61.2, "Drogerie", "Kartenzahlung"), True),                     # nichts spricht für einen Vertrag
])
def test_first_payment_of_an_own_contract_under_another_name(conn, payment, due):
    account = make_account(conn)
    add_manual(conn, "Strom", -6120, "2027-01-01")
    book(conn, account, tx(*payment))
    # Der Termin liegt nach heute, der Vertrag beginnt also gerade erst.
    assert still_due(conn) == ([("Strom", -6120)] if due else [])


def test_bonus_before_payday_does_not_replace_the_salary(conn):
    account = make_account(conn)
    book(conn, account, *monthly(date(2026, 1, 1), 12, 1, 3000, "Muster AG", "Gehalt"))
    add_manual(conn, "Gehalt", 300000, "2026-01-01")
    assert still_due(conn) == [("Gehalt", 300000)]
    book(conn, account, tx("2026-12-23", 3900, "Muster AG", "Sonderzahlung"))
    assert still_due(conn) == [("Gehalt", 300000)]
