from datetime import date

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
