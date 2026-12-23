"""Forecast für das ganze Vermögen, angenommene Wertentwicklung und Einnahmen, die nur einmal im Jahr kommen."""

from datetime import date

import pytest
from conftest import category_id, make_account, statement, tx
from test_planning import monthly

from finanzen import db
from finanzen.services import forecast, ingest, ledger, recurring, reports, seasonal

TODAY = date(2026, 12, 20)
SAVINGS = "DE88120300001000222299"


def outlook(conn, months=12, today=TODAY, **extra):
    recurring.refresh(conn, today)
    return forecast.forecast(conn, months, today=today, **extra)


def by_month(result, key):
    return {m["month"]: m[key] for m in result["months"] if m[key]}


def salary(first, count, extra=None, what="Gehalt"):
    """Gehalt zum 27., in den Monaten aus `extra` steckt in derselben Überweisung mehr."""
    return monthly(first, count, 27, lambda i: 3000 + (extra or {}).get(i, 0), "Muster AG", what)


@pytest.fixture
def giro(conn):
    account = make_account(conn)
    ledger.set_anchor(conn, account, TODAY, 500_000, "manual")
    return account


# --- Weihnachtsgeld und Ähnliches -------------------------------------------------------------------


@pytest.mark.parametrize("separate", [True, False], ids=["eigene Überweisung", "zusammen mit dem Gehalt"])
def test_yearly_bonus_is_part_of_the_forecast(conn, giro, separate):
    if separate:
        payments = [*salary(date(2024, 12, 1), 24), *(tx(f"{y}-11-27", 1500 + y - 2025, "Muster AG", "Sonderzahlung Gehalt") for y in (2025, 2026))]
    else:
        payments = salary(date(2024, 12, 1), 24, {11: 1500, 23: 1501})
    ingest.ingest(conn, giro, statement(*payments), "csv", "t")
    result = outlook(conn)
    # Das laufende Gehalt bleibt unverändert, auch wenn die letzte Zahlung die erhöhte war.
    assert set(by_month(result, "income_cents").values()) == {300_000}
    assert by_month(result, "seasonal_cents") == {"2027-11": 150_000}  # vorsichtig: das schlechtere der beiden Jahre
    [item] = result["seasonal"]
    assert (item["id"], item["date"]) == (None, "2027-11-27")
    before = {p["date"]: p["balance_cents"] for p in result["points"]}
    assert before["2027-11-27"] - before["2027-11-26"] == 450_000


def test_bonus_seen_only_once_is_a_suggestion(conn, giro):
    ingest.ingest(conn, giro, statement(*salary(date(2025, 11, 1), 13, {12: 1500})), "csv", "t")
    assert outlook(conn)["seasonal"] == []
    found = seasonal.suggestions(conn, TODAY)
    [item] = found["items"]
    assert found["automatic"] == []
    assert (item["amount_cents"], item["typical_cents"], item["spent_cents"], item["year_before_cents"]) == (150_000, 300_000, 450_000, None)


def test_bonus_can_be_changed_and_rejected(client):
    with client.app.state.vault.session() as conn:
        account = make_account(conn)
        this_month = date.today().replace(day=1)
        first = date(this_month.year - 2, this_month.month, 1)
        ingest.ingest(conn, account, statement(*salary(first, 24, {4: 1500, 16: 1500})), "csv", "t")
        recurring.refresh(conn)
    [item] = client.get("/api/seasonal").json()["automatic"]
    assert item["amount_cents"] == 150_000 and client.get("/api/seasonal").json()["suggestions"]["items"] == []
    decision = {k: item[k] for k in ("category_id", "month", "based_on")}

    def planned():
        return [s["amount_cents"] for s in client.get("/api/forecast", params={"months": 11}).json()["seasonal"]]

    assert planned() == [150_000]
    assert client.post("/api/seasonal", json={**decision, "amount_cents": 0, "status": "accepted"}).status_code == 422
    client.post("/api/seasonal", json={**decision, "amount_cents": 90_000, "status": "accepted"})
    assert planned() == [90_000] and client.get("/api/seasonal").json()["automatic"] == []
    client.post("/api/seasonal", json={**decision, "amount_cents": 90_000, "status": "rejected"})
    assert planned() == [] and client.get("/api/seasonal").json()["rejected_count"] == 1


def test_a_raise_is_not_a_bonus(conn, giro):
    ingest.ingest(conn, giro, statement(*salary(date(2024, 12, 1), 24, {i: 600 for i in range(9, 24)})), "csv", "t")
    result = outlook(conn)
    found = seasonal.suggestions(conn, TODAY)
    assert (found["items"], found["automatic"], result["seasonal"]) == ([], [], [])
    assert set(by_month(result, "income_cents").values()) == {360_000}


@pytest.mark.parametrize(("today", "expected"), [
    (date(2026, 11, 10), 150_000),  # kommt noch, zusammen mit dem Gehalt
    (date(2026, 11, 28), None),  # ist schon da
])
def test_bonus_in_the_current_month_counts_once(conn, giro, today, expected):
    payments = salary(date(2024, 10, 1), 26, {1: 1500, 13: 1500, 25: 1500})
    ingest.ingest(conn, giro, statement(*(t for t in payments if t.booking_date <= today)), "csv", "t")
    result = outlook(conn, 6, today)
    assert by_month(result, "seasonal_cents").get("2026-11") == expected
    assert by_month(result, "income_cents").get("2026-11") == (300_000 if expected else None)


def test_yearly_tax_refund(conn, giro):
    ingest.ingest(conn, giro, statement(
        *salary(date(2024, 12, 1), 24), *(tx(f"{y}-06-{d}", 600, "Finanzamt Musterstadt", "Erstattung") for y, d in ((2025, 18), (2026, 11)))),
        "csv", "t")
    conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty LIKE 'Finanzamt%'", (category_id(conn, "taxes"),))
    conn.execute("DELETE FROM recurring")
    result = outlook(conn)
    found = by_month(result, "seasonal_cents") or {m["month"]: m["income_cents"] for m in result["months"] if m["income_cents"] > 300_000}
    assert list(found) == ["2027-06"]  # als saisonaler Posten oder als jährlicher Vertrag, aber nicht doppelt
    assert sum(m["net_cents"] for m in result["months"]) == 13 * 300_000 + 60_000


def test_older_seasonal_items_survive_the_update(config, monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(db, "MIGRATIONS", db.MIGRATIONS[:5])
        db.init_db(config.db_path)
        with db.session(config.db_path) as conn:
            conn.execute("INSERT INTO categories(id, name, kind) VALUES (1, 'Geschenke', 'expense')")
            conn.execute("INSERT INTO seasonal_items VALUES (7, 1, 12, -40000, '2025-12', 'accepted', 'x')")
    db.init_db(config.db_path)
    with db.session(config.db_path) as conn:
        assert tuple(conn.execute("SELECT * FROM seasonal_items").fetchone()) == (7, 1, 12, -40000, "2025-12", "accepted", "x")
        conn.execute("INSERT INTO seasonal_items VALUES (8, 1, 11, 150000, '2025-11', 'accepted', 'x')")
        conn.execute("DELETE FROM categories")
        assert conn.execute("SELECT COUNT(*) FROM seasonal_items").fetchone()[0] == 0


# --- Vermögen ---------------------------------------------------------------------------------------


@pytest.fixture
def family(conn):
    """Gehalt 3000, Miete 2400, Kreditrate 300. Gespart werden 200 aufs Tagesgeld und 150 ins Depot: Es bleibt weniger als nichts."""
    giro = make_account(conn, iban="DE02120300000000202051")
    savings = make_account(conn, "Tagesgeld", "savings", iban=SAVINGS, include_in_forecast=0)
    depot = make_account(conn, "Depot", "depot", include_in_forecast=0)
    loan = make_account(conn, "Autokredit", "loan", include_in_forecast=0)
    first = date(2026, 6, 1)
    moved = monthly(first, 7, 2, -200, "Alex", "Sparen Tagesgeld", counterparty_iban=SAVINGS)
    ingest.ingest(conn, giro, statement(
        *monthly(first, 7, 15, 3000, "Muster AG", "Gehalt"), *monthly(first, 7, 1, -2400, "Vermieterin", "Miete"),
        *monthly(first, 7, 10, -300, "Autobank", "Autokredit Lastschrift"), *monthly(first, 7, 6, -150, "Broker", "Sparplan Dauerauftrag"),
        *moved, balance_cents=500_000, balance_date=TODAY), "csv", "t")
    ingest.ingest(conn, savings, statement(*[
        tx(t.booking_date.isoformat(), 200, "Alex", "Sparen Tagesgeld", counterparty_iban="DE02120300000000202051") for t in moved],
        balance_cents=1_000_000, balance_date=TODAY), "csv", "t")
    ledger.set_anchor(conn, depot, TODAY, 2_000_000, "manual")
    ledger.set_anchor(conn, loan, TODAY, -1_000_000, "manual")
    conn.execute("INSERT INTO loans(account_id, rate_millis, payment_cents, payment_day, created_at) VALUES (?, 6000, 30000, 10, 'x')", (loan,))
    for slug, name in (("saving", "Broker"), ("loan", "Autobank"), ("rent", "Vermieterin")):
        conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty = ?", (category_id(conn, slug), name))
    recurring.refresh(conn, TODAY)
    return {"giro": giro, "savings": savings, "depot": depot, "loan": loan}


def test_everyday_money_falls_while_wealth_grows(conn, family):
    everyday = outlook(conn)
    assert everyday["start_balance_cents"] == 500_000 and everyday["depot_cents"] is None
    assert everyday["accounts"] == [family["giro"]]
    for month in everyday["months"][1:]:
        assert (month["surplus_cents"], month["saving_cents"], month["net_cents"]) == (30_000, -35_000, -5_000)

    wealth = outlook(conn, wealth=True)
    assert (wealth["start_balance_cents"], wealth["depot_cents"]) == (2_500_000, 2_000_000)
    # Die Umbuchung aufs Tagesgeld ist unsichtbar, der Sparplan bleibt Vermögen, die Tilgung kommt hinzu.
    january = wealth["months"][1]
    assert (january["surplus_cents"], january["principal_cents"], january["growth_cents"]) == (30_000, 25_000, 0)
    assert january["net_cents"] == 55_000 and january["saving_cents"] == -15_000
    assert wealth["end_balance_cents"] == wealth["start_balance_cents"] + sum(m["net_cents"] for m in wealth["months"])
    assert wealth["end_balance_cents"] > wealth["start_balance_cents"] and everyday["end_balance_cents"] < everyday["start_balance_cents"]


def test_assumed_growth_only_affects_the_depot(conn, family):
    plain = outlook(conn, wealth=True)["end_balance_cents"]
    # 20.000 € über 376 Tage und zwölf Raten von 150 €, die im Schnitt gut ein halbes Jahr liegen
    grown = outlook(conn, wealth=True, scenario=forecast.Scenario(growth_permille=100))
    gain = 2_000_000 * (1.1 ** (376 / 365.25) - 1) + sum(15_000 * (1.1 ** ((376 - 17 - i * 30.44) / 365.25) - 1) for i in range(12))
    assert grown["end_balance_cents"] - plain == pytest.approx(gain, rel=0.01)
    assert sum(m["growth_cents"] for m in grown["months"]) == pytest.approx(grown["end_balance_cents"] - plain, abs=15)
    assert outlook(conn, wealth=True, scenario=forecast.Scenario(growth_permille=-100))["end_balance_cents"] < plain
    everyday = outlook(conn)["end_balance_cents"]
    assert outlook(conn, scenario=forecast.Scenario(growth_permille=100))["end_balance_cents"] == everyday


def test_loan_with_bank_transactions_needs_no_plan(conn, family):
    ingest.ingest(conn, family["loan"], statement(tx("2026-12-10", 300, "Alex", "Rate"), tx("2026-12-10", -50, "Autobank", "Zinsen")), "csv", "t")
    assert all(m["principal_cents"] == 0 for m in outlook(conn, wealth=True)["months"])


def test_loan_payment_marked_as_transfer_still_leaves(conn, family):
    before = outlook(conn, wealth=True)["end_balance_cents"]
    conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty = 'Autobank'", (category_id(conn, "transfer"),))
    assert outlook(conn, wealth=True)["end_balance_cents"] == before


def test_planned_transfer_counts_as_saving(conn, family):
    before = outlook(conn), outlook(conn, wealth=True)
    conn.execute("INSERT INTO recurring(name, account_id, category_id, amount_cents, interval, anchor_date, status, source, created_at) "
                 "VALUES ('Einmal ins Depot', ?, ?, -100000, 'once', '2027-02-10', 'active', 'manual', '')", (family["giro"], category_id(conn, "saving")))
    after = outlook(conn), outlook(conn, wealth=True)
    assert after[0]["end_balance_cents"] == before[0]["end_balance_cents"] - 100_000
    assert after[0]["months"][2]["planned_cents"] == 0 and after[0]["months"][2]["saving_cents"] == -135_000
    assert after[1]["end_balance_cents"] == before[1]["end_balance_cents"]


def test_summary_tells_what_stayed_on_everyday_accounts(conn, family):
    start, end = date(2026, 6, 1), date(2026, 11, 30)
    summary = reports.summary(conn, start, end)
    assert (summary["totals"]["net_cents"], summary["kept_cents"]) == (180_000, -30_000)  # 6 × 350 € gingen aufs Sparen
    assert reports.summary(conn, start, end, [family["giro"]])["kept_cents"] is None
    ingest.insert_transaction(conn, tx("2026-07-02", -400, "DKB AG", "Kreditkartenabrechnung"), family["giro"], "manual",
                              category_id=category_id(conn, "card_settlement"))
    assert reports.summary(conn, start, end)["kept_cents"] is None  # Kartenausgaben unbekannt, also keine Aussage


def test_summary_mentions_income_still_to_come(conn, giro):
    ingest.ingest(conn, giro, statement(*salary(date(2026, 1, 1), 11)), "csv", "t")
    recurring.refresh(conn, TODAY)

    def pending(start, end, today=TODAY, accounts=None):
        return reports.summary(conn, start, end, accounts, today)["pending_income_cents"]

    assert pending(date(2026, 7, 1), TODAY) == 300_000
    assert pending(date(2026, 6, 1), date(2026, 11, 30)) == 0  # der laufende Monat gehört nicht dazu
    assert pending(date(2026, 7, 1), TODAY, accounts=[giro]) == 0


def test_forecast_views_through_the_api(client):
    account = client.post("/api/accounts", json={"name": "Depot", "type": "depot", "include_in_forecast": False,
                                                 "opening_balance_cents": 1_000_000, "opening_date": date.today().isoformat()})
    assert account.status_code == 201
    assert client.get("/api/forecast").json()["points"] == []
    result = client.get("/api/forecast", params={"wealth": True, "growth": 60, "months": 12}).json()
    assert result["depot_cents"] == result["start_balance_cents"] == 1_000_000 < result["end_balance_cents"]
    assert client.get("/api/forecast", params={"growth": 501}).status_code == 422
