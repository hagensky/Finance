"""Sparziele, saisonale Ausgaben, Depotpositionen, Kredite und Jahresvergleich."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from conftest import category_id, make_account, statement, tx
from test_planning import monthly

from finanzen.importers.base import Position
from finanzen.services import (
    amortization,
    forecast,
    goals,
    holdings,
    ingest,
    ledger,
    loans,
    recurring,
    reports,
    seasonal,
)
from finanzen.services.amortization import Changes, Terms

TODAY = date(2026, 12, 20)


def bank(conn, account, *transactions):
    ingest.ingest(conn, account, statement(*transactions), "csv", "t")
    recurring.refresh(conn, TODAY)


def add_goal(conn, account, name, euros, target=None, position=1):
    conn.execute("INSERT INTO goals(name, amount_cents, target_date, account_id, position, created_at) VALUES (?, ?, ?, ?, ?, 'x')",
                 (name, euros * 100, target, account, position))


# --- Sparziele --------------------------------------------------------------------------------------


@pytest.fixture
def savings(conn):
    """5.000 € auf dem Tagesgeldkonto, jeden Monat kommen 300 € dazu."""
    account = make_account(conn, "Tagesgeld", "savings")
    bank(conn, account, *monthly(date(2026, 1, 1), 12, 1, 300, "Alex Beispiel", "Sparen"))
    ledger.set_anchor(conn, account, TODAY, 500000, "manual")
    return account


def test_goals_on_one_account_share_the_money(conn, savings):
    add_goal(conn, savings, "Notgroschen", 4000, position=1)
    add_goal(conn, savings, "Urlaub", 1900, "2027-04-15", position=2)
    add_goal(conn, savings, "Auto", 5000, "2027-08-31", position=3)
    result = goals.overview(conn, TODAY)
    reserve, holiday, car = result["goals"]
    assert (reserve["status"], reserve["saved_cents"], reserve["missing_cents"]) == ("reached", 400000, 0)
    assert (holiday["saved_cents"], holiday["needed_monthly_cents"], holiday["status"], holiday["expected_date"]) == (
        100000, 22500, "on_track", "2027-03-01")
    assert (car["saved_cents"], car["status"], car["needed_monthly_cents"]) == (0, "behind", 62500)
    assert car["expected_date"] == "2028-08-01"  # 5.900 € fehlen insgesamt: 20 Raten zu 300 €
    assert sum(g["saved_cents"] for g in result["goals"]) == 500000
    assert (result["accounts"][0]["monthly_cents"], result["accounts"][0]["free_cents"]) == (30000, 0)


def test_goal_far_away_overdue_and_unreachable(conn, savings):
    add_goal(conn, savings, "Haus", 50000)
    add_goal(conn, savings, "Zu spät", 60000, "2026-12-01", position=2)
    house, late = goals.overview(conn, TODAY)["goals"]
    assert house["status"] == "open" and house["expected_date"].startswith("2039")  # 45.000 € / 300 € = 150 Monate
    assert (late["status"], late["needed_monthly_cents"]) == ("overdue", 6000000)
    empty = make_account(conn, "Leer", "savings")
    ledger.set_anchor(conn, empty, TODAY, 1000, "manual")
    add_goal(conn, empty, "Nie", 100, "2027-12-01")
    goal = goals.overview(conn, TODAY)["goals"][-1]
    assert (goal["status"], goal["expected_date"], goal["saved_cents"]) == ("behind", None, 1000)


def test_goal_on_hand_kept_account_uses_past_growth(conn):
    account = make_account(conn, "Sparbuch", "savings")
    ledger.set_anchor(conn, account, TODAY - timedelta(days=200), 100000, "manual")
    ledger.set_anchor(conn, account, TODAY, 160000, "manual")
    add_goal(conn, account, "Rad", 2000, "2027-06-30")
    result = goals.overview(conn, TODAY)
    assert result["accounts"][0]["monthly_cents"] == 10000
    assert (result["goals"][0]["expected_date"], result["goals"][0]["status"]) == ("2027-04-20", "on_track")


def test_goal_on_overdrawn_account(conn):
    account = make_account(conn)
    ledger.set_anchor(conn, account, TODAY, -50000, "manual")
    add_goal(conn, account, "Puffer", 100)
    result = goals.overview(conn, TODAY)
    assert (result["goals"][0]["saved_cents"], result["accounts"][0]["free_cents"]) == (0, 0)


def test_goals_through_the_api(client):
    account = client.post("/api/accounts", json={"name": "Sparen", "type": "savings", "opening_balance_cents": 50000}).json()["id"]
    card = client.post("/api/accounts", json={"name": "Visa", "type": "credit_card"}).json()["id"]
    goal = {"name": "Rad", "amount_cents": 80000, "target_date": "2099-01-01", "account_id": account}
    ids = [client.post("/api/goals", json={**goal, "name": n}).json()["id"] for n in ("Rad", "Reise")]
    assert client.post("/api/goals", json={**goal, "account_id": card}).status_code == 422
    assert client.post("/api/goals", json={**goal, "amount_cents": 0}).status_code == 422
    assert [g["saved_cents"] for g in client.get("/api/goals").json()["goals"]] == [50000, 0]
    client.post("/api/goals/order", json={"ids": ids[::-1]})
    assert [(g["name"], g["saved_cents"]) for g in client.get("/api/goals").json()["goals"]] == [("Reise", 50000), ("Rad", 0)]
    assert client.put(f"/api/goals/{ids[0]}", json={**goal, "amount_cents": 10000, "target_date": None}).status_code == 200
    assert client.put(f"/api/goals/{ids[0]}", json={**goal, "account_id": card}).status_code == 422
    client.delete(f"/api/goals/{ids[1]}")
    assert [(g["name"], g["status"]) for g in client.get("/api/goals").json()["goals"]] == [("Rad", "reached")]
    client.delete(f"/api/accounts/{account}")
    assert client.get("/api/goals").json() == {"goals": [], "accounts": []}


# --- Saisonale Ausgaben -----------------------------------------------------------------------------


@pytest.fixture
def seasonal_year(conn):
    """Vierzehn Monate mit Einkäufen, Geschenke kosten im Dezember 2025 deutlich mehr."""
    account = make_account(conn)
    groceries = [tx(add_months_day(2025, 11 + i, d), -100, "REWE") for i in range(14) for d in (4, 9, 18) if (i, d) != (13, 18)]
    gifts = [tx(add_months_day(2025, 11 + i, 11), -20, f"Laden {chr(97 + i)}", "Geschenk") for i in range(13)]
    bank(conn, account, *groceries, *gifts, tx("2025-12-15", -400, "Juwelier", "Geschenk"))
    conn.execute("UPDATE transactions SET category_id = ?, category_source = 'manual', recurring_id = NULL WHERE purpose = 'Geschenk'",
                 (category_id(conn, "gifts"),))
    conn.execute("UPDATE transactions SET recurring_id = NULL")
    conn.execute("DELETE FROM recurring")
    ledger.set_anchor(conn, account, TODAY, 1000000, "manual")
    return account


def add_months_day(year, month, day):
    return date(year + (month - 1) // 12, (month - 1) % 12 + 1, day).isoformat()


def decide(conn, item, status="accepted"):
    conn.execute("INSERT INTO seasonal_items(category_id, month, amount_cents, based_on, status, created_at) VALUES (?, ?, ?, ?, ?, 'x')",
                 (item["category_id"], item["month"], item["amount_cents"], item["based_on"], status))


def test_seasonal_suggestion_is_never_applied_unasked(conn, seasonal_year):
    result = seasonal.suggestions(conn, TODAY)
    assert result["ready"]
    [gift] = result["items"]
    assert (gift["name"], gift["month"], gift["based_on"], gift["amount_cents"], gift["typical_cents"]) == (
        "Geschenke", 12, "2025-12", -40000, 2000)
    assert gift["year_before_cents"] is None
    outlook = forecast.forecast(conn, 13, today=TODAY)
    assert outlook["seasonal"] == [] and all(m["seasonal_cents"] == 0 for m in outlook["months"])

    decide(conn, gift, "rejected")
    assert seasonal.suggestions(conn, TODAY)["items"] == []
    conn.execute("UPDATE seasonal_items SET based_on = '2024-12'")  # im Jahr davor abgelehnt, jetzt wieder auffällig
    assert len(seasonal.suggestions(conn, TODAY)["items"]) == 1


def test_accepted_item_appears_in_its_month(conn, seasonal_year):
    before = {m["month"]: m for m in forecast.forecast(conn, 13, today=TODAY)["months"]}
    decide(conn, seasonal.suggestions(conn, TODAY)["items"][0])
    assert seasonal.suggestions(conn, TODAY)["items"] == []
    outlook = forecast.forecast(conn, 13, today=TODAY)
    months = {m["month"]: m for m in outlook["months"]}
    assert months["2027-12"]["seasonal_cents"] == -40000
    assert months["2026-12"]["seasonal_cents"] == -40000  # dieses Jahr noch nicht ausgegeben
    assert {k for k, m in months.items() if m["seasonal_cents"]} == {"2026-12", "2027-12"}
    assert months["2027-12"]["net_cents"] == before["2027-12"]["net_cents"] - 40000
    assert outlook["end_balance_cents"] == pytest.approx(
        forecast.forecast(conn, 13, today=TODAY)["end_balance_cents"])
    # Schon Gekauftes zählt nicht ein zweites Mal.
    account = seasonal_year
    ingest.insert_transaction(conn, tx("2026-12-10", -250, "Juwelier"), account, "manual", category_id=category_id(conn, "gifts"))
    months = {m["month"]: m for m in forecast.forecast(conn, 13, today=TODAY)["months"]}
    assert months["2026-12"]["seasonal_cents"] == -17000  # 250 € + 20 €, davon sind 20 € üblich


def test_seasonal_month_does_not_raise_the_typical_month(conn, seasonal_year):
    january = date(2027, 1, 10)
    account = seasonal_year
    ingest.insert_transaction(conn, tx("2026-12-15", -500, "Juwelier"), account, "manual", category_id=category_id(conn, "gifts"))
    decide(conn, {"category_id": category_id(conn, "gifts"), "month": 12, "amount_cents": -50000, "based_on": "2026-12"})
    items = seasonal.for_accounts(conn, [account], january)
    # Zweiter Ausreißer: Weglassen des höchsten Monats allein genügt dann nicht mehr.
    ingest.insert_transaction(conn, tx("2026-10-15", -600, "Reparatur"), account, "manual", category_id=category_id(conn, "car"))
    without, plain = forecast.baseline(conn, [account], january, items), forecast.baseline(conn, [account], january)
    assert (without["expense_cents"], plain["expense_cents"]) == (-32000, -41500)
    assert without["sigma_cents"] < plain["sigma_cents"]


def test_yearly_contract_covers_the_seasonal_item(conn, seasonal_year):
    gift = category_id(conn, "gifts")
    decide(conn, {"category_id": gift, "month": 6, "amount_cents": -40000, "based_on": "2026-06"})
    contract = conn.execute(
        "INSERT INTO recurring(name, account_id, category_id, amount_cents, interval, anchor_date, status, source, created_at) "
        "VALUES ('Abo', ?, ?, -30000, 'yearly', '2026-06-01', 'active', 'detected', 'y')", (seasonal_year, gift)).lastrowid
    ingest.insert_transaction(conn, tx("2026-06-01", -300, "Abo"), seasonal_year, "manual", category_id=gift)
    conn.execute("UPDATE transactions SET recurring_id = ? WHERE counterparty = 'Abo'", (contract,))

    def planned():
        return [(i["month"], i["amount_cents"]) for i in forecast.forecast(conn, 12, today=TODAY)["seasonal"]]

    assert planned() == [("2027-06", -10000)]  # erst nach der Zustimmung erkannt, steckt also im saisonalen Betrag
    conn.execute("UPDATE recurring SET created_at = 'a'")
    assert planned() == [("2027-06", -40000)]  # war beim Vorschlag schon herausgerechnet und kommt hinzu


def test_seasonal_item_paid_early_does_not_count_again(conn, seasonal_year):
    """Die Versicherung für Januar geht wegen des Feiertags schon an Silvester ab."""
    silvester, insurance = date(2026, 12, 31), category_id(conn, "insurance")
    decide(conn, {"category_id": insurance, "month": 1, "amount_cents": -60000, "based_on": "2026-01"})

    def january(today=silvester):
        return [(i["month"], i["amount_cents"]) for i in forecast.forecast(conn, 1, today=today)["seasonal"]]

    assert january() == [("2027-01", -60000)]
    ingest.insert_transaction(conn, tx("2026-12-30", -50, "Haftpflicht"), seasonal_year, "manual", category_id=insurance)
    assert january() == [("2027-01", -60000)]  # Kleineres gehört zum Dezember
    ingest.insert_transaction(conn, tx("2026-12-31", -590, "Autoversicherung"), seasonal_year, "manual", category_id=insurance)
    assert january() == [("2027-01", -1000)] and january(date(2027, 1, 5)) == [("2027-01", -1000)]


def test_goal_ignores_contracts_without_an_account(conn):
    """Eine Miete ohne eingetragenes Konto geht nicht vom Tagesgeld ab."""
    make_account(conn)
    saving = make_account(conn, "Tagesgeld", "savings", include_in_forecast=0)
    today = date(2026, 12, 23)
    for month in range(6):
        ingest.insert_transaction(conn, tx(add_months_day(2026, 7 + month, 1), 300, "Sparen"), saving, "manual")
    ledger.set_anchor(conn, saving, today, 1000_00, "manual")
    conn.execute("INSERT INTO recurring(name, amount_cents, interval, anchor_date, status, source, created_at) "
                 "VALUES ('Miete', -90000, 'monthly', '2026-12-01', 'active', 'manual', 'x')")
    conn.execute("INSERT INTO goals(name, amount_cents, target_date, account_id, position, created_at) VALUES ('Rad', 160000, '2027-06-01', ?, 1, 'x')", (saving,))
    result = goals.overview(conn, today)
    assert result["accounts"][0]["monthly_cents"] > 0 and result["goals"][0]["status"] == "on_track"


def test_seasonal_item_belongs_to_the_accounts_that_paid(conn, seasonal_year):
    decide(conn, seasonal.suggestions(conn, TODAY)["items"][0])
    other = make_account(conn, "Tagesgeld", "savings")
    ledger.set_anchor(conn, other, TODAY, 1000, "manual")
    assert forecast.forecast(conn, 13, [other], today=TODAY)["seasonal"] == []
    assert forecast.forecast(conn, 13, [seasonal_year], today=TODAY)["seasonal"][0]["amount_cents"] == -40000


def test_outlier_of_one_year_is_not_suggested(conn):
    account = make_account(conn)
    gifts = category_id(conn, "gifts")
    for month in range(24):
        when = add_months_day(2025, 1 + month, 5)
        ingest.insert_transaction(conn, tx(when, -20, "Blumen"), account, "manual", category_id=gifts)
    ingest.insert_transaction(conn, tx("2026-10-20", -500, "Uhr"), account, "manual", category_id=gifts)
    today = date(2026, 12, 23)
    assert seasonal.suggestions(conn, today)["items"] == []  # im Oktober des Vorjahres war nichts
    ingest.insert_transaction(conn, tx("2025-10-21", -450, "Kette"), account, "manual", category_id=gifts)
    [item] = seasonal.suggestions(conn, today)["items"]
    assert (item["based_on"], item["amount_cents"], item["year_before_cents"]) == ("2026-10", -50000, 47000)


def test_no_suggestions_without_a_full_year(conn):
    account = make_account(conn)
    bank(conn, account, tx("2026-03-01", -10, "REWE"), tx("2026-07-01", -900, "Reisebüro"))
    result = seasonal.suggestions(conn, TODAY)
    assert (result["ready"], result["months_available"], result["items"]) == (False, 9, [])
    assert seasonal.suggestions(conn, date(2026, 12, 31))["ready"] is False


def test_seasonal_on_last_day_of_month(conn, seasonal_year):
    decide(conn, seasonal.suggestions(conn, TODAY)["items"][0])
    outlook = forecast.forecast(conn, 12, today=date(2026, 12, 31))
    assert [i["month"] for i in outlook["seasonal"]] == ["2027-12"]


def test_seasonal_through_the_api(client):
    assert client.get("/api/seasonal").json() == {"accepted": [], "automatic": [], "suggestions": {"ready": False, "months_available": 0, "items": []},
                                                  "rejected_count": 0}
    categories = {c["slug"]: c["id"] for c in client.get("/api/categories").json()}
    body = {"category_id": categories["gifts"], "month": 12, "amount_cents": -40000, "based_on": "2025-12", "status": "accepted"}
    assert client.post("/api/seasonal", json=body).status_code == 201
    assert client.post("/api/seasonal", json={**body, "month": 13}).status_code == 422
    [item] = client.get("/api/seasonal").json()["accepted"]
    assert client.patch(f"/api/seasonal/{item['id']}", json={"amount_cents": -100}).status_code == 200
    assert client.get("/api/seasonal").json()["accepted"][0]["amount_cents"] == -100
    # Kategorie zusammenlegen: Der Posten zieht mit um, ein vorhandener am Ziel geht vor.
    own = client.post("/api/categories", json={"name": "Präsente"}).json()["id"]
    client.delete(f"/api/categories/{categories['gifts']}", params={"move_to": own})
    assert client.get("/api/seasonal").json()["accepted"][0]["category_id"] == own
    client.delete(f"/api/seasonal/{item['id']}")
    client.post("/api/seasonal", json={**body, "category_id": own, "status": "rejected"})
    after = client.get("/api/seasonal").json()
    assert (after["accepted"], after["rejected_count"]) == ([], 1)
    client.delete("/api/seasonal")
    assert client.get("/api/seasonal").json()["rejected_count"] == 0


# --- Kredite ----------------------------------------------------------------------------------------


def test_schedule_matches_known_example():
    """100.000 € zu 5 % mit 2 % Anfangstilgung: Rate 583,33 €, erste Zinsen 416,67 €, Tilgung 166,66 €."""
    plan = amortization.schedule(100_000_00, Terms(5000, 583_33, 1), date(2026, 12, 20))
    assert [(r.date.isoformat(), r.interest_cents, r.principal_cents, r.balance_cents) for r in plan.rows[:3]] == [
        ("2027-01-01", 416_67, 166_66, 99_833_34), ("2027-02-01", 415_97, 167_36, 99_665_98), ("2027-03-01", 415_27, 168_06, 99_497_92)]
    assert plan.paid_off and plan.rows[-1].balance_cents == 0
    assert sum(r.principal_cents for r in plan.rows) == 100_000_00
    assert all(r.interest_cents + r.principal_cents == 583_33 for r in plan.rows[:-1])
    # Gegenprobe mit der geschlossenen Formel: Restschuld nach zehn Jahren.
    q = 1 + Decimal(5) / 1200
    exact = Decimal(100_000) * q**120 - Decimal("583.33") * (q**120 - 1) / (q - 1)
    assert abs(plan.rows[119].balance_cents - exact * 100) < 60


def test_interest_free_loan_and_last_payment():
    plan = amortization.schedule(1000_00, Terms(0, 300_00, 31), date(2027, 1, 31))
    assert [(r.date.isoformat(), r.principal_cents, r.balance_cents) for r in plan.rows] == [
        ("2027-02-28", 30000, 70000), ("2027-03-31", 30000, 40000), ("2027-04-30", 30000, 10000), ("2027-05-31", 10000, 0)]


def test_extra_repayment_and_follow_up_rate():
    terms = Terms(3000, 1000_00, 15, date(2028, 12, 31))
    start = date(2026, 12, 20)
    base = amortization.schedule(200_000_00, terms, start)
    extra = amortization.schedule(200_000_00, terms, start, changes=Changes(once_cents=10_000_00, once_date=date(2027, 6, 20)))
    assert [r.extra_cents for r in extra.rows if r.extra_cents] == [10_000_00]
    assert next(r.date for r in extra.rows if r.extra_cents) == date(2027, 7, 15)
    assert extra.interest_cents < base.interest_cents and len(extra.rows) < len(base.rows)
    yearly = amortization.schedule(200_000_00, terms, start, changes=Changes(yearly_cents=5_000_00))
    assert {r.date.month for r in yearly.rows if r.extra_cents} == {12}
    dearer = amortization.schedule(200_000_00, terms, start, changes=Changes(follow_rate_millis=5000))
    assert [r.interest_cents for r in dearer.rows[:24]] == [r.interest_cents for r in base.rows[:24]]
    assert dearer.rows[24].interest_cents > base.rows[24].interest_cents
    stuck = amortization.schedule(200_000_00, terms, start, changes=Changes(follow_rate_millis=9000))
    assert not stuck.paid_off and stuck.stuck_since == date(2029, 1, 15)


def test_debt_falls_with_the_plan(conn):
    account = make_account(conn, "Baukredit", "loan")
    today = date.today()
    ledger.set_anchor(conn, account, today - timedelta(days=65), -100_000_00, "manual")
    conn.execute("INSERT INTO loans(account_id, rate_millis, payment_cents, payment_day, created_at) VALUES (?, 5000, 58333, 1, 'x')", (account,))
    entry = ledger.load_ledgers(conn)[account]
    count = len(entry.repayments)
    assert count in (2, 3) and entry.balance(today - timedelta(days=65)) == -100_000_00
    expected = {2: -99_665_98, 3: -99_497_92}[count]
    assert entry.balance(today) == expected
    result = loans.overview(conn, account, today, Changes())
    assert (result["debt_cents"], result["estimated"]) == (-expected, True)
    points = reports.net_worth(conn, today - timedelta(days=65), today)["points"]
    assert (points[0]["balance_cents"], points[-1]["balance_cents"]) == (-100_000_00, expected)
    # Eine von Hand erfasste Sondertilgung kommt zum Plan hinzu.
    ingest.insert_transaction(conn, tx((today - timedelta(days=64)).isoformat(), 1000, "Sondertilgung"), account, "manual")
    with_extra = ledger.load_ledgers(conn)[account].balance(today)
    assert expected + 1000_00 < with_extra < expected + 1020_00  # dazu etwas weniger Zinsen
    # Sobald die Bank selbst Umsätze liefert, zählen nur noch die.
    ingest.insert_transaction(conn, tx((today - timedelta(days=62)).isoformat(), 100, "Rate"), account, "csv")
    entry = ledger.load_ledgers(conn)[account]
    assert all(day <= (today - timedelta(days=62)).isoformat() for day, _ in entry.repayments)
    assert entry.balance(today) == -100_000_00 + 1000_00 + 100_00 + sum(a for _, a in entry.repayments)


def test_debt_between_two_confirmed_balances(conn):
    """Zwischen zwei bestätigten Ständen sinkt die Schuld mit jeder Rate und springt nicht erst am Ende."""
    account = make_account(conn, "Baukredit", "loan")
    ledger.set_anchor(conn, account, "2026-01-15", -10_000_00, "manual")
    ledger.set_anchor(conn, account, "2026-05-01", -9_000_01, "manual")
    conn.execute("INSERT INTO loans(account_id, rate_millis, payment_cents, payment_day, created_at) VALUES (?, 0, 1, 1, 'x')", (account,))
    entry = ledger.load_ledgers(conn)[account]
    assert [entry.balance(d) for d in ("2026-01-15", "2026-02-01", "2026-04-30", "2026-05-01")] == [
        -10_000_00, -9_750_01, -9_250_03, -9_000_01]


def test_new_terms_keep_todays_debt(client):
    account = client.post("/api/accounts", json={
        "name": "Kredit", "type": "loan", "opening_balance_cents": -10000000,
        "opening_date": (date.today() - timedelta(days=300)).isoformat()}).json()["id"]
    url = f"/api/accounts/{account}/loan"
    terms = {"rate_millis": 3450, "payment_cents": 100000, "payment_day": 1}
    client.put(url, json=terms)
    assert client.get(url).json()["debt_cents"] == 10000000  # im Formular so bestätigt
    client.put(url, json={**terms, "rate_millis": 9000})
    assert client.get(url).json()["debt_cents"] == 10000000
    client.delete(url)
    assert client.get(url).json()["debt_cents"] == 10000000


def test_loan_through_the_api(client):
    account = client.post("/api/accounts", json={"name": "Kredit", "type": "loan"}).json()["id"]
    url = f"/api/accounts/{account}/loan"
    assert client.get(url).json()["terms"] is None
    terms = {"rate_millis": 5000, "payment_cents": 58333, "payment_day": 1, "fixed_until": "2099-12-31", "debt_cents": 10000000}
    assert client.put(url, json={**terms, "payment_cents": 41667}).status_code == 422  # reicht nur für die Zinsen
    assert client.get(url).json()["debt_cents"] == 0  # nichts davon gespeichert
    assert client.put(url, json=terms).status_code == 200
    result = client.get(url).json()
    assert (result["debt_cents"], result["plan"]["rows"][0]["interest_cents"], result["scenario"]) == (10000000, 41667, None)
    changed = client.get(url, params={"once": 1000000, "yearly": 100000}).json()
    assert changed["scenario"]["interest_cents"] < changed["plan"]["interest_cents"]
    giro = client.post("/api/accounts", json={"name": "Giro"}).json()["id"]
    assert client.get(f"/api/accounts/{giro}/loan").status_code == 422
    client.delete(url)
    assert client.get(url).json()["terms"] is None


# --- Depot ------------------------------------------------------------------------------------------


def position(name, isin, quantity, price, cost=None):
    q, p = Decimal(quantity), Decimal(price)
    return Position(name, isin, q, p, holdings.value_cents(q, p), cost)


def test_positions_and_history(conn):
    depot = make_account(conn, "Depot", "depot")
    world = position("Welt-ETF", "IE00TEST0001", "10.5", "100.01", 90000)
    total = holdings.store(conn, depot, date(2026, 10, 1), [world, position("Gold", "", "1", "50")])
    assert total == 105011 + 5000  # 1.050,105 € werden zu 1.050,11 €
    holdings.store(conn, depot, date(2026, 11, 1), [position("Welt-ETF (umbenannt)", "IE00TEST0001", "12", "101")])
    result = holdings.overview(conn, depot, TODAY)
    assert [(p["name"], p["quantity"], p["value_cents"]) for p in result["positions"]] == [("Welt-ETF (umbenannt)", "12", 121200)]
    assert result["dates"] == ["2026-10-01", "2026-11-01"]
    assert {h["name"]: h["values"] for h in result["history"]} == {"Welt-ETF (umbenannt)": [105011, 121200], "Gold": [5000, 0]}
    # Später nachgetragener älterer Bestand ändert am aktuellen nichts.
    holdings.store(conn, depot, date(2026, 9, 1), [position("Silber", "", "2", "10")])
    assert [p["isin"] for p in holdings.overview(conn, depot, TODAY)["positions"]] == ["IE00TEST0001"]
    # Alles verkauft
    assert holdings.store(conn, depot, date(2026, 12, 1), []) == 0
    result = holdings.overview(conn, depot, TODAY)
    assert (result["date"], result["positions"]) == ("2026-12-01", [])


def test_same_security_twice_and_kept_cost(conn):
    depot = make_account(conn, "Depot", "depot")
    holdings.store(conn, depot, date(2026, 10, 1), [position("A", "X1", "1", "10", 900), position("A", "X1", "2", "10", 1800)])
    [p] = holdings.overview(conn, depot, TODAY)["positions"]
    assert (p["quantity"], p["value_cents"], p["cost_cents"]) == ("3", 3000, 2700)
    holdings.store(conn, depot, date(2026, 10, 2), [position("A", "X1", "3", "11")], keep_cost=True)
    assert holdings.overview(conn, depot, TODAY)["positions"][0]["cost_cents"] == 2700
    holdings.store(conn, depot, date(2026, 10, 3), [position("A", "X1", "4", "11")], keep_cost=True)
    assert holdings.overview(conn, depot, TODAY)["positions"][0]["cost_cents"] is None


def test_depot_through_the_api(client):
    depot = client.post("/api/accounts", json={"name": "Depot", "type": "depot"}).json()["id"]
    url = f"/api/accounts/{depot}/holdings"
    day = date.today().isoformat()
    body = {"date": day, "positions": [{"name": "ETF", "isin": "ie00test0001", "quantity": "1.33333333", "price": "99.99"},
                                       {"name": "Aktie", "quantity": "3", "price": "0.005"}]}
    assert client.put(url, json=body).json()["sum_cents"] == 13332 + 2
    result = client.get(url).json()
    assert result["sum_cents"] == result["balance_cents"] == next(
        a for a in client.get("/api/accounts").json() if a["id"] == depot)["balance_cents"]
    assert client.put(url, json={**body, "positions": [{"name": "X", "quantity": "0", "price": "1"}]}).status_code == 422
    assert client.put(url, json={**body, "date": "2099-01-01"}).status_code == 422
    # Der Kontostand dieses Tages ist die Summe der Positionen und nicht getrennt änderbar.
    assert client.put(f"/api/accounts/{depot}/balance", json={"date": day, "amount_cents": 5}).status_code == 409
    anchor = client.get(f"/api/accounts/{depot}/anchors").json()[0]
    client.delete(f"/api/accounts/{depot}/anchors/{anchor['id']}")
    assert client.get(url).json()["positions"] == []


# --- Jahresvergleich --------------------------------------------------------------------------------


def test_running_year_is_compared_with_the_same_period(conn):
    account = make_account(conn)
    bank(conn, account, tx("2025-01-01", -1, "REWE"), tx("2025-12-20", -10, "REWE"), tx("2025-12-21", -999, "REWE"),
         tx("2026-12-20", -30, "REWE"), tx("2026-12-01", -500, "IKEA"), tx("2026-06-01", 2000, "Muster AG", "Gehalt"))
    result = reports.year_comparison(conn, 2026, None, TODAY)
    assert (result["to"], result["previous_to"], result["partial"], result["years"]) == ("2026-12-20", "2025-12-20", True, [2026, 2025])
    assert (result["totals"]["expense_cents"], result["previous_totals"]["expense_cents"]) == (53000, 1100)
    assert [(c["kind"], c["difference_cents"]) for c in result["changes"]] == [("income", 200000), ("expense", 50000), ("expense", 1900)]
    assert len(result["months"]) == len(result["previous_months"]) == 12 and result["previous_since"] is None
    food = next(g for g in result["expense"] if g["name"].startswith("Lebensmittel"))
    assert (food["current_cents"], food["previous_cents"]) == (3000, 1100)
    full = reports.year_comparison(conn, 2025, None, TODAY)
    assert (full["from"], full["to"], full["partial"], full["previous_since"]) == ("2025-01-01", "2025-12-31", False, "2025-01-01")


def test_comparison_warns_about_the_chosen_account(conn):
    """Die Kreditkarte gibt es erst seit Oktober 2025, auch wenn das Girokonto viel weiter zurückreicht."""
    giro, card = make_account(conn), make_account(conn, "Visa", "credit_card")
    ingest.insert_transaction(conn, tx("2023-01-02", -10, "REWE"), giro, "manual")
    ingest.insert_transaction(conn, tx("2025-10-05", -10, "REWE"), card, "manual")
    assert reports.year_comparison(conn, 2026, None, TODAY)["previous_since"] is None
    assert reports.year_comparison(conn, 2026, [giro], TODAY)["previous_since"] is None
    chosen = reports.year_comparison(conn, 2026, [card], TODAY)
    assert chosen["previous_since"] == "2025-10-05" and chosen["years"] == [2026, 2025, 2024, 2023]


def test_comparison_keeps_direct_and_child_amounts(conn):
    account = make_account(conn)
    parent = conn.execute("SELECT parent_id FROM categories WHERE slug = 'groceries'").fetchone()[0]
    for day, category in (("2026-03-01", parent), ("2025-03-01", category_id(conn, "groceries"))):
        ingest.insert_transaction(conn, tx(day, -10, "X"), account, "manual", category_id=category)
    [group] = reports.year_comparison(conn, 2026, None, TODAY)["expense"]
    assert sorted((c["name"], c["current_cents"], c["previous_cents"]) for c in group["children"]) == [
        ("Direkt zugeordnet", 1000, 0), ("Supermarkt", 0, 1000)]


def test_leap_year_february(conn):
    result = reports.year_comparison(conn, 2024, None, date(2024, 2, 29))
    assert (result["to"], result["previous_to"]) == ("2024-02-29", "2023-02-28")
    assert reports.year_comparison(conn, 2025, None, date(2025, 2, 28))["previous_to"] == "2024-02-29"
