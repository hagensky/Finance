"""„Mein Plan“: Bestandsaufnahme, Vorschläge und die Rechnung über zehn Jahre."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from conftest import category_id, make_account, statement, tx

from finanzen import demo
from finanzen.services import amortization, goals, ingest, ledger, loans, plan, projection, recurring
from finanzen.services.amortization import Changes, Terms
from finanzen.services.projection import Goal, Loan, Rules, Start
from finanzen.services.schedule import add_months, month_start

TODAY = date(2026, 12, 20)
CAR = Loan(7, "Autokredit", 11_928_09, Terms(3990, 289_00, 10))


# --- Rechnung ohne Datenbank ------------------------------------------------------------------------


def start(**values):
    return Start(**{"today": TODAY, "free_cents": 452_00, "deposit_cents": 150_00, "cash_cents": 3_400_00, "reserve_cents": 10_000_00,
                    "reserve_target_cents": 10_000_00, "depot_cents": 16_000_00, "loans": (CAR,),
                    "goals": (Goal(3, "Auto", 15_000_00, 0, date(2029, 2, 1)), Goal(2, "Urlaub", 3_600_00, 2_840_00, date(2027, 6, 1)))} | values)


def test_nothing_gets_lost():
    """Vermögen am Ende = Anfang + Übriges + Tilgung − Käufe. Ohne Wertzuwachs muss das auf den Cent stimmen."""
    begin = start()
    for rules in (Rules(), Rules(loans_first=True), Rules(loans_first=True, more_cents=162_00, rest_to_depot=True, spare_cents=500_00)):
        result = projection.run(begin, rules, 120)
        full = [amortization.payment_dates(a, b, 10) for a, b in zip(result.days, result.days[1:], strict=False)]
        shares = [((b - a).days, b.day) for a, b in zip(result.days, result.days[1:], strict=False)]
        flows = sum((begin.free_cents + rules.more_cents) * days // of for days, of in shares) + sum(len(p) for p in full) * CAR.terms.payment_cents
        bought = sum(g.amount_cents for g in begin.goals if g.id in result.reached)
        assert len(result.reached) == 2 and result.paid_off
        assert result.wealth[-1] == result.wealth[0] + flows - result.interest_cents - bought
        assert result.days[1] == date(2026, 12, 31) and len(result.days) == 122 and result.days[-1] == date(2036, 12, 31)


def test_without_extra_payments_the_loan_runs_as_on_its_own_page():
    page = amortization.schedule(CAR.debt_cents, CAR.terms, TODAY)
    for result in (projection.run(start(), Rules(), 120), projection.drift(start(), 0, 0, {}, 120)):
        assert (result.interest_cents, result.paid_off) == (page.interest_cents, page.rows[-1].date)


def test_loan_before_goals_saves_interest():
    usual, first = projection.run(start(), Rules(), 120), projection.run(start(), Rules(loans_first=True), 120)
    assert first.paid_off < usual.paid_off and first.interest_cents < usual.interest_cents
    # Der Urlaub in weniger als zwölf Monaten geht trotzdem vor.
    assert first.reached[2] == usual.reached[2] <= date(2027, 6, 30)
    assert first.at_due[3] < 15_000_00
    # Mit Zinsbindung wird nicht vorzeitig getilgt.
    fixed = start(loans=(Loan(7, "Haus", 11_928_09, Terms(3990, 289_00, 10, date(2032, 1, 1))),))
    assert projection.run(fixed, Rules(loans_first=True), 120).interest_cents == usual.interest_cents


def test_only_expensive_loans_go_before_goals():
    free = Loan(8, "Nullprozentkauf", 5_000_00, Terms(0, 100_00, 10))
    begin = start(loans=(CAR, free), goals=(Goal(3, "Auto", 15_000_00, 0, date(2029, 2, 1)),))
    used = projection.run(begin, Rules(loans_first=True), 120).used
    assert not any(("loan", 8) in month for month in used) and any(("loan", 7) in month for month in used)


def test_order_of_what_is_left():
    begin = start(cash_cents=-600_00, reserve_cents=9_500_00, free_cents=1_000_00, deposit_cents=0)
    used = projection.run(begin, Rules(loans_first=True), 24).used
    first = [target for month in used for target in month]
    assert list(dict.fromkeys(first)) == [("cash", None), ("reserve", None), ("goal", 2), ("loan", 7), ("goal", 3), ("rest", None)]


def test_growth_and_empty_account():
    begin = Start(TODAY, 0, depot_cents=10_000_00)
    assert projection.run(begin, Rules(growth_permille=30), 12).wealth[-1] == pytest.approx(10_300_00, rel=0.002)
    short = projection.run(Start(TODAY, -100_00, deposit_cents=50_00, cash_cents=250_00), Rules(), 12)
    # Ins Minus geht das Konto, eingezahlt wird dann nichts mehr.
    assert short.empty_on == date(2027, 3, 31) and short.depot_cents == 0
    # So weiter wie bisher fließt die Sparrate weiter, bis das Konto leer ist.
    assert projection.drift(Start(TODAY, 100_00, cash_cents=500_00), 0, 300_00, {}, 12).empty_on == date(2027, 3, 31)


def test_how_long_money_lasts():
    assert projection.lasts(10_000_00, 2_000_00, 1_000_00, 0) == 12
    assert projection.lasts(-5_000_00, 8_000_00, 1_000_00, 0) == 3
    assert projection.lasts(0, 100_000_00, 100_00, 30) is None and projection.lasts(0, 0, 0, 0) is None


def test_open_loans_shorten_how_long_money_lasts():
    def owing(debt, rate=1_000_00, millis=0):
        return (Loan(7, "Haus", debt, Terms(millis, rate)),)

    # Drei Monate lang 1.000 Euro Rate zusätzlich, danach reichen die übrigen 6.000 Euro noch sechs Monate.
    assert projection.lasts(12_000_00, 0, 1_000_00, 0, owing(3_000_00)) == 9
    # Von der Rente bleiben 200 Euro übrig, die Rate kostet 1.000.
    assert projection.lasts(0, 1_000_00, -200_00, 0, owing(6_000_00)) == 1
    assert projection.lasts(0, 4_800_00, -200_00, 0, owing(6_000_00)) is None
    # Deckt die Rate nicht einmal die Zinsen, hört das Zahlen nie auf.
    assert projection.lasts(12_000_00, 0, 0, 0, owing(500_000_00, 100_00, 4_000)) == 120
    result = projection.run(start(loans=(Loan(7, "Haus", 190_000_00, Terms(3990, 1_000_00, 10, date(2060, 1, 1))),)), Rules(), 24)
    [left] = result.loans
    assert 180_000_00 < left.debt_cents < 181_000_00 and projection.run(start(), Rules(loans_first=True), 60).loans == ()


def test_smaller_goal_frees_what_is_saved():
    changed = projection.with_amount(start(), 2, 2_000_00)
    assert changed.cash_cents == start().cash_cents + 840_00
    assert projection.run(changed, Rules(), 1).wealth[0] == projection.run(start(), Rules(), 1).wealth[0]


# --- Haushalt ---------------------------------------------------------------------------------------


@pytest.fixture
def home(conn):
    """2.500 Euro Gehalt, Miete, Lebensmittel, Restaurants, Weihnachtsgeld, Kredit, Dauerauftrag aufs Tagesgeld."""
    giro, savings = make_account(conn), make_account(conn, "Tagesgeld", "savings", include_in_forecast=0)
    loan = make_account(conn, "Autokredit", "loan")
    ledger.set_anchor(conn, loan, TODAY, -5_000_00, "manual")
    conn.execute("INSERT INTO loans(account_id, rate_millis, payment_cents, payment_day, created_at) VALUES (?, 4000, 20000, 5, '')", (loan,))
    items, saved = [], []
    for i in range(14):
        month = add_months(date(2025, 11, 1), i)
        day = month.replace
        items += [tx(day(day=1).isoformat(), -800, "Vermieter Muster", "Miete"), tx(day(day=5).isoformat(), -200, "Musterbank", "Kreditrate"),
                  tx(day(day=3).isoformat(), -300, "Alex Beispiel", "Sparen")]
        saved.append(tx(day(day=3).isoformat(), 300, "Alex Beispiel", "Sparen"))
        if i < 13:
            items += [tx(day(day=27).isoformat(), 2500 + (1500 if month.month == 11 else 0), "Arbeit Muster", "Gehalt")]
            items += [tx(day(day=4 + 7 * n).isoformat(), -100 - i % 2, "Supermarkt Muster") for n in range(3)]
            items += [tx(day(day=6 + 5 * n).isoformat(), -(70 if i % 2 else 40), "Gasthaus Muster") for n in range(4)]
    ingest.ingest(conn, giro, statement(*items, balance_cents=4_000_00, balance_date=TODAY), "csv", "t")
    ingest.ingest(conn, savings, statement(*saved, balance_cents=8_000_00, balance_date=TODAY), "csv", "t")
    for who, slug in (("Vermieter", "rent"), ("Musterbank", "loan"), ("Arbeit", "salary"), ("Supermarkt", "groceries"), ("Gasthaus", "restaurants"),
                      ("Alex", "transfer")):
        conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty LIKE ?", (category_id(conn, slug), f"{who}%"))
    recurring.refresh(conn, TODAY)
    conn.executemany("INSERT INTO goals(name, amount_cents, target_date, account_id, position, created_at) VALUES (?, ?, ?, ?, ?, '')", [
        ("Notgroschen", 5_000_00, None, savings, 1), ("Neues Auto", 12_000_00, "2028-06-01", savings, 2)])
    return {"giro": giro, "savings": savings, "loan": loan} | {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM goals")}


def answer(conn, home, **values):
    plan.save_answers(conn, TODAY, **{"income_safe": True, "dependants": False, "reserve_goal_id": home["Notgroschen"], "reserve_cents": 5_000_00,
                                      "account_id": None, "first_goal_id": None} | values)


def accept(conn, *kinds):
    for kind in kinds:
        plan.decide(conn, kind, True, 160_00 if kind == "pot" else None)


def check(result, name):
    return next(c for c in result["checks"] if c["id"] == name)


def step(result, kind):
    return next((s for s in result["open"] + result["decided"] if s["kind"] == kind), None)


def test_typical_month(conn, home):
    result = plan.overview(conn, TODAY)
    month = result["month"]
    assert (month["contracts_cents"], month["rates_cents"], month["regular_cents"], month["special_cents"]) == (800_00, 200_00, 2_500_00, 125_00)
    # Lebensmittel dreimal 100 oder 101 Euro, Restaurants viermal 70 oder 40 Euro
    assert (month["everyday_cents"], month["wishes_cents"]) == (301_50, 220_00)
    assert month["free_cents"] == 2_625_00 - 800_00 - 200_00 - 301_50 - 220_00
    assert result["wealth_cents"] == 4_000_00 + 8_000_00 - 5_000_00 and result["debt_cents"] == 5_000_00
    # Ohne Antworten gibt es die Bestandsaufnahme, aber noch keinen Vorschlag.
    assert result["answers"] is None and "open" not in result and check(result, "reserve")["level"] == "open"
    checks = {c["id"]: c["level"] for c in result["checks"]}
    assert checks == {"reserve": "open", "fixed": "good", "month": "good", "debts": "watch", "goals": "bad"}
    assert sum(line["cents"] for line in check(result, "fixed")["lines"]) == check(result, "fixed")["fixed_cents"] == 1_000_00
    assert sum(line["cents"] for line in check(result, "month")["lines"]) == check(result, "month")["left_cents"]
    assert sum(line["cents"] for line in check(result, "reserve")["lines"]) == check(result, "reserve")["needed_cents"] == 1_301_50


def test_as_before_matches_the_other_pages(conn, home):
    answer(conn, home)
    result = plan.overview(conn, TODAY)
    page = loans.overview(conn, home["loan"], TODAY, Changes())["plan"]
    assert (result["drift"]["paid_off"], result["drift"]["interest_cents"]) == (page["paid_off_on"], page["interest_cents"])
    expected = {g["id"]: g["expected_date"] for g in goals.overview(conn, TODAY)["goals"]}
    assert result["drift"]["goals"][home["Neues Auto"]] == expected[home["Neues Auto"]] is not None
    assert result["drift"]["wealth"][0] == result["plan"]["wealth"][0] == result["wealth_cents"]
    assert result["days"][0] == TODAY.isoformat() and len(result["days"]) == len(result["drift"]["wealth"]) == len(result["plan"]["wealth"])


def test_steps_and_decisions(conn, home):
    answer(conn, home)
    result = plan.overview(conn, TODAY)
    assert [s["kind"] for s in result["open"]] == ["loan", "pot", "spare"] and result["more"] >= 1
    loan, pot, spare = result["open"]
    assert loan["saved_cents"] == result["drift"]["interest_cents"] - result["plan"]["interest_cents"] > 0
    assert (pot["average_cents"], pot["calm_cents"], pot["suggested_cents"], pot["effect_cents"]) == (220_00, 160_00, 160_00, 60_00)
    # Auf dem Girokonto liegen 4.000 Euro, dazu 3.000 Euro für das Auto auf dem Tagesgeld. Ein Monat kostet 1.521,50 Euro.
    assert spare["amount_cents"] == 2_400_00 and spare["targets"][0]["target"] == "loan"
    # Abgelehnt: Es zählt nicht mehr mit, bleibt aber sichtbar und lässt sich zurücknehmen.
    plan.decide(conn, "loan", False, None)
    after = plan.overview(conn, TODAY)
    assert step(after, "loan")["state"] == "declined" and after["plan"]["interest_cents"] == after["drift"]["interest_cents"]
    # Eigener Betrag für den Topf
    plan.decide(conn, "pot", True, 180_00)
    after = plan.overview(conn, TODAY)
    assert (step(after, "pot")["state"], step(after, "pot")["effect_cents"], after["plan"]["future_cents"]) == (
        "accepted", 40_00, result["month"]["free_cents"] + 40_00)
    conn.execute("DELETE FROM plan_decisions")
    assert plan.overview(conn, TODAY)["plan"] == result["plan"]


def test_payday_amounts_come_from_regular_income(conn, home):
    answer(conn, home)
    for kind in ("loan", "pot", "spare"):
        plan.decide(conn, kind, kind == "loan", None)
    payday = step(plan.overview(conn, TODAY), "payday")
    # Übrig sind 978,50 Euro ohne Weihnachtsgeld. Der Dauerauftrag darf es nicht voraussetzen.
    assert payday["amounts"][0]["target"] == "loan" and payday["amounts"][0]["standing_cents"] == 975_00
    assert (payday["day"], payday["current_cents"], payday["status"]) == ("2026-12-28", 300_00, "less")
    assert [s["cents"] for s in payday["special"]] == [1_500_00]


def test_payday_does_not_repeat_one_off_money(conn, home):
    """Am letzten Tag eines Monats beginnt die Rechnung mit einem vollen Monat, und in dem steckt auch das übrige Geld vom Konto."""
    answer(conn, home)
    accept(conn, "loan", "pot", "spare")
    ledger.set_anchor(conn, home["giro"], TODAY, 9_000_00, "manual")
    for day in (date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1)):
        result = plan.overview(conn, day)
        # Das Übrige bezahlt den Kredit auf einmal. Regelmäßig bleibt, was der Monat hergibt, dazu Topf und frei gewordene Rate.
        regular = result["month"]["regular_cents"] - result["month"]["expense_cents"] + step(result, "pot")["effect_cents"] + 200_00
        assert step(result, "spare")["amount_cents"] >= 7_000_00
        assert step(result, "payday")["amounts"][0]["standing_cents"] == regular // 5_00 * 5_00
    # Das einmalige Geld bekommt trotzdem seine Aufgabe.
    spare = step(plan.overview(conn, date(2026, 12, 31)), "spare")
    assert sum(t["cents"] for t in spare["targets"]) == spare["amount_cents"]


@pytest.mark.parametrize("change", ["type = 'other'", "archived = 1", "type = 'depot'"])
def test_goals_may_be_saved_for_on_any_account(conn, home, change):
    answer(conn, home)
    accept(conn, "loan", "pot", "spare")
    usual = plan._Plan(conn, TODAY).start
    conn.execute(f"UPDATE accounts SET {change} WHERE id = ?", (home["savings"],))
    result, start = plan.overview(conn, TODAY), plan._Plan(conn, TODAY).start
    # Auf dem Tagesgeld liegt genau das Geld für die Ziele. Auf dem Girokonto fehlt davon nichts.
    assert start.cash_cents == usual.cash_cents == 4_000_00 and (start.other_cents, start.depot_cents) == (0, 0)
    assert result["plan"]["wealth"][0] == result["wealth_cents"] == 7_000_00
    assert step(result, "payday")["amounts"][0]["target"] != "cash"


def test_plan_says_whether_it_is_carried_out(conn, home):
    answer(conn, home)
    conn.execute("UPDATE goals SET target_date = '2028-02-01' WHERE name = 'Neues Auto'")
    assert check(plan.overview(conn, TODAY), "goals")["level"] == "bad"
    # Alles Übrige geht nach den Entscheidungen aufs Auto, damit reicht es. Weg geht das Geld aber noch nicht.
    for kind in ("loan", "pot", "spare"):
        plan.decide(conn, kind, kind == "pot", 100_00 if kind == "pot" else None)
    plan.decide(conn, "payday", True, None)
    result = plan.overview(conn, TODAY)
    goal = check(result, "goals")
    assert (goal["level"], goal["planned"]["running"], step(result, "payday")["status"]) == ("watch", False, "less")
    assert goal["planned"]["goals"][0]["reached"] <= "2028-02-29"
    # Mit dem passenden Dauerauftrag läuft es. Geht das Geld als Tilgung weg, ist es nicht dort, wo es hin soll.
    wanted = step(result, "payday")["wanted_cents"]
    contract = conn.execute("SELECT recurring_id FROM transactions WHERE counterparty LIKE 'Alex%' AND amount_cents < 0").fetchone()[0]
    conn.execute("UPDATE recurring SET amount_cents = ? WHERE id = ?", (-wanted, contract))
    result = plan.overview(conn, TODAY)
    assert (check(result, "goals")["level"], step(result, "payday")["status"]) == ("good", "running")
    conn.execute("UPDATE recurring SET amount_cents = ? WHERE id = ?", (-wanted * 2, contract))
    assert step(plan.overview(conn, TODAY), "payday")["status"] == "more"


def test_unused_money_is_asked_about_again(conn, home):
    answer(conn, home)
    plan.decide(conn, "spare", True, None)
    assert step(plan.overview(conn, TODAY), "spare")["state"] == "accepted"
    conn.execute("UPDATE plan_decisions SET decided_at = '2026-08-01T10:00:00+00:00'")
    assert step(plan.overview(conn, TODAY), "spare")["state"] == "open"


def test_reserve_follows_the_answers(conn, home):
    answer(conn, home)
    assert check(plan.overview(conn, TODAY), "reserve")["level"] == "good" and step(plan.overview(conn, TODAY), "reserve") is None
    answer(conn, home, income_safe=False, dependants=True)
    result = plan.overview(conn, TODAY)
    assert check(result, "reserve")["level"] == "tight" and result["open"][0]["kind"] == "reserve"
    assert result["open"][0]["advised_cents"] == 6 * 1_301_50
    assert conn.execute("SELECT name FROM goals ORDER BY position").fetchone()[0] == "Notgroschen"
    # Ohne passendes Sparziel entsteht eines, und zwar an oberster Stelle.
    answer(conn, home, reserve_goal_id=None, reserve_cents=4_000_00, account_id=home["savings"])
    assert [g["amount_cents"] for g in goals.overview(conn, TODAY)["goals"]] == [4_000_00, 5_000_00, 12_000_00]


def test_unreachable_date_is_named(conn, home):
    answer(conn, home)
    conn.execute("UPDATE goals SET target_date = '2027-03-01' WHERE name = 'Neues Auto'")
    for kind in ("loan", "pot", "spare", "payday"):
        plan.decide(conn, kind, False, None)
    [late] = plan.overview(conn, TODAY)["open"]
    assert late["kind"] == f"date:{home['Neues Auto']}" and late["expected"] > "2027-03-31" and 0 < late["at_due_cents"] < 12_000_00
    smaller = plan.preview(conn, TODAY, home["Neues Auto"], 5_000_00)["expected"]
    assert smaller < late["expected"]


def test_pot_and_week(conn, home):
    answer(conn, home)
    assert plan.week(conn, TODAY) == {"active": False, "set_up": True, "review_due": False}
    plan.decide(conn, "pot", True, 310_00)
    conn.execute("UPDATE plan_decisions SET decided_at = '2026-09-10T10:00:00+00:00'")
    ingest.ingest(conn, home["giro"], statement(tx("2026-12-03", -60, "Gasthaus Muster"), tx("2026-12-16", -50, "Gasthaus Muster")), "csv", "t")
    conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty LIKE 'Gasthaus%'", (category_id(conn, "restaurants"),))
    week = plan.week(conn, date(2026, 12, 17))
    # Vor dieser Woche (ab Montag, 14.12.) sind 60 von 310 Euro ausgegeben. Bis Monatsende sind es 18 Tage, sieben davon in dieser Woche.
    assert (week["week_from"], week["week_to"], week["spent_cents"], week["week_spent_cents"]) == ("2026-12-14", "2026-12-20", 110_00, 50_00)
    assert week["week_cents"] == 250_00 * 7 // 18
    assert (week["kept_count"], week["month_count"]) == (2, 2)
    # Aus einem Sparziel bezahlt: zählt weder im Topf noch im typischen Monat.
    before = plan.overview(conn, TODAY)["month"]["wishes_cents"]
    conn.execute("INSERT INTO pot_exclusions SELECT id FROM transactions WHERE booking_date = '2026-11-06' AND counterparty LIKE 'Gasthaus%'")
    assert plan.overview(conn, TODAY)["month"]["wishes_cents"] < before


def test_loan_rate_counts_once(conn, home):
    # Mit Versicherung wird etwas mehr abgebucht, als bei den Konditionen steht.
    conn.execute("UPDATE loans SET payment_cents = 19000")
    month = plan.overview(conn, TODAY)["month"]
    assert (month["contracts_cents"], month["rates_cents"]) == (800_00, 190_00)
    # Ohne Konditionen bleibt die Rate ein Vertrag, und die Seite sagt, was fehlt.
    conn.execute("DELETE FROM loans")
    result = plan.overview(conn, TODAY)
    assert (result["month"]["contracts_cents"], result["month"]["rates_cents"]) == (1_000_00, 0)
    assert check(result, "debts")["level"] == "open" and check(result, "debts")["unknown"][0]["cents"] == 5_000_00


def test_one_off_amounts_do_not_repeat(conn, home):
    before = plan.overview(conn, TODAY)["month"]
    ingest.ingest(conn, home["giro"], statement(
        tx("2026-08-11", -15_000, "Autohaus Muster"), tx("2026-05-04", 20_000, "Alex Beispiel", "Erbe"), tx("2026-07-20", -900, "Werkstatt Muster")), "csv", "t")
    after = plan.overview(conn, TODAY)
    # Die Werkstatt zählt, so etwas kommt immer wieder vor.
    assert after["month"] == before | {"everyday_cents": before["everyday_cents"] + 75_00, "expense_cents": before["expense_cents"] + 75_00,
                                       "free_cents": before["free_cents"] - 75_00}
    assert sorted((o["name"], o["cents"], o["month"]) for o in check(after, "month")["once"]) == [
        ("Alex Beispiel", 20_000_00, "2026-05"), ("Autohaus Muster", -15_000_00, "2026-08")]
    # Kommt so etwas jedes Jahr, gehört es dazu.
    ingest.ingest(conn, home["giro"], statement(tx("2025-12-11", -12_000, "Autohaus Muster")), "csv", "t")
    assert len(check(plan.overview(conn, TODAY), "month")["once"]) == 1


def test_when_money_is_missing_every_month(conn, home):
    answer(conn, home, income_safe=False)
    ledger.set_anchor(conn, home["giro"], TODAY, 500_00, "manual")
    conn.execute("UPDATE recurring SET amount_cents = 130000 WHERE amount_cents > 200000")
    result = plan.overview(conn, TODAY)
    # Es fehlen 96,50 Euro. Ein kleinerer Topf gleicht das aus, alles andere braucht Geld, das nicht da ist.
    assert result["month"]["free_cents"] == -96_50 and check(result, "month")["level"] == "bad"
    [pot] = result["open"]
    assert (pot["kind"], pot["suggested_cents"], pot["effect_cents"]) == ("pot", 120_00, 100_00)
    # Das Konto reicht für das neue Auto nicht, auch wenn der Dauerauftrag bisher lief.
    assert result["drift"]["goals"][home["Neues Auto"]] is None
    plan.decide(conn, "pot", True, 120_00)
    assert "reserve" in [s["kind"] for s in plan.overview(conn, TODAY)["open"]]
    conn.execute("DELETE FROM plan_decisions")
    conn.execute("UPDATE recurring SET amount_cents = 110000 WHERE amount_cents = 130000")
    result = plan.overview(conn, TODAY)
    assert [s["kind"] for s in result["open"]] == ["balance", "pot"] and result["more"] == 0
    assert (result["open"][0]["missing_cents"], result["open"][0]["after_cents"]) == (296_50, 236_50)


def test_rate_without_a_loan_is_pointed_out(conn, home):
    conn.execute("DELETE FROM accounts WHERE id = ?", (home["loan"],))
    debts = check(plan.overview(conn, TODAY), "debts")
    assert debts["level"] == "open" and [(u["name"], u["cents"]) for u in debts["unlinked"]] == [("Musterbank", 200_00)]


def test_retirement(conn, home):
    answer(conn, home)
    assert plan.overview(conn, TODAY)["retirement"] is None
    conn.execute("UPDATE plan SET stop_year = 2040, pension_cents = 100000")
    result = plan.overview(conn, TODAY)["retirement"]
    assert result["plan"]["wealth_cents"] > result["drift"]["wealth_cents"]
    assert result["drift"]["monthly_cents"] == 800_00 + 301_50 + 220_00 - 1_000_00 and result["drift"]["debt_cents"] == 0


def test_retirement_with_a_running_loan(conn, home):
    answer(conn, home)
    ledger.set_anchor(conn, home["giro"], TODAY, 60_000_00, "manual")
    conn.execute("UPDATE plan SET stop_year = 2028, pension_cents = 0")
    without = plan.overview(conn, TODAY)["retirement"]["drift"]
    ledger.set_anchor(conn, home["loan"], TODAY, -190_000_00, "manual")
    conn.execute("UPDATE loans SET payment_cents = 100000, rate_millis = 3990, fixed_until = '2035-01-01'")
    conn.execute("UPDATE recurring SET amount_cents = -100000 WHERE amount_cents = -20000")
    owing = plan.overview(conn, TODAY)["retirement"]["drift"]
    # Dieselben Ausgaben, dazu 1.000 Euro Rate. Ohne sie sähe es aus, als reichte das Geld fast doppelt so lange.
    assert owing["monthly_cents"] == without["monthly_cents"] and 170_000_00 < owing["debt_cents"] < 190_000_00
    assert 0 < owing["years"] < without["years"]


def test_loan_decision_without_an_end_in_sight(conn, home):
    answer(conn, home)
    ledger.set_anchor(conn, home["loan"], TODAY, -290_000_00, "manual")
    conn.execute("UPDATE loans SET payment_cents = 100000, rate_millis = 3990")
    plan.decide(conn, "loan", True, None)
    result = plan.overview(conn, TODAY)
    assert step(result, "loan")["loans"] and step(result, "loan")["after"] is None  # die Seite darf nicht „bezahlt“ sagen
    conn.execute("UPDATE loans SET rate_millis = 500")
    result = plan.overview(conn, TODAY)
    assert "loans" not in step(result, "loan") and result["loans"] == ["Autokredit"] and check(result, "debts")["level"] == "good"


def test_decisions_about_deleted_goals_are_ignored(conn, home):
    """Frühere Fassungen haben sie beim Löschen eines Kontos übrig gelassen."""
    answer(conn, home)
    conn.execute("INSERT INTO plan_decisions(kind, accepted, decided_at) VALUES ('date:999', 0, '2026-12-01')")
    assert all(s["kind"] != "date:999" for s in plan.overview(conn, TODAY)["decided"])
    plan.forget_deleted_goals(conn)
    assert conn.execute("SELECT COUNT(*) FROM plan_decisions").fetchone()[0] == 0


def test_quarterly_look_back(conn, home):
    answer(conn, home)
    assert plan.overview(conn, TODAY)["review"] is None
    ledger.set_anchor(conn, home["loan"], date(2026, 9, 1), -5_600_00, "manual")
    conn.execute("UPDATE plan SET checked_at = '2026-09-20'")
    review = plan.overview(conn, TODAY)["review"]
    assert (review["since"], review["debt_before_cents"], review["debt_cents"]) == ("2026-09-20", 5_450_00, 5_000_00)
    assert plan.week(conn, TODAY)["review_due"] is True


# --- Schnittstelle ----------------------------------------------------------------------------------


def test_plan_over_http(client, vault):
    assert client.get("/api/plan").json()["ready"] is False
    assert client.put("/api/plan/decisions/loan", json={"accepted": True}).status_code == 409
    with vault.session() as conn:
        today = date.today()
        first = add_months(month_start(today), -12)
        days = [add_months(first, i) for i in range(12)]
        ingest.ingest(conn, make_account(conn), statement(
            *[tx(d.isoformat(), 2000, "Arbeit Muster", "Gehalt") for d in days], *[tx(d.replace(day=9).isoformat(), -900, "Vermieter Muster") for d in days],
            *[tx(d.replace(day=n).isoformat(), -n * 3, "Gasthaus Muster") for d in days for n in (11, 15, 22)]), "csv", "t")
        conn.execute("UPDATE transactions SET category_id = ? WHERE counterparty LIKE 'Gasthaus%'", (category_id(conn, "restaurants"),))
        savings, card = make_account(conn, "Tagesgeld", "savings"), make_account(conn, "Karte", "credit_card")
        some = conn.execute("SELECT MAX(id) FROM transactions").fetchone()[0]
    answers = {"income_safe": True, "dependants": False, "reserve_cents": 3_000_00}
    assert client.put("/api/plan", json=answers).status_code == 422
    assert client.put("/api/plan", json=answers | {"account_id": card}).status_code == 422
    assert client.put("/api/plan", json=answers | {"account_id": savings}).status_code == 200
    page = client.get("/api/plan").json()
    assert page["ready"] and page["answers"]["income_safe"] == 1 and page["goals"][0]["name"] == "Notgroschen"
    assert client.put("/api/plan/decisions/pot", json={"accepted": True}).status_code == 422
    assert client.put("/api/plan/decisions/quatsch", json={"accepted": True}).status_code == 422
    assert client.put("/api/plan/decisions/pot", json={"accepted": True, "amount_cents": 100_00}).status_code == 200
    assert client.get("/api/plan/week").json()["limit_cents"] == 100_00
    assert client.put(f"/api/plan/pot/{some}").status_code == 200 and client.delete(f"/api/plan/pot/{some}").status_code == 200
    assert client.put("/api/plan/assumptions", json={"growth_permille": 200, "rest_to_depot": True}).status_code == 422
    assert client.put("/api/plan/assumptions", json={"growth_permille": 50, "rest_to_depot": False, "stop_year": today.year}).status_code == 422
    assert client.put("/api/plan/assumptions", json={"growth_permille": 50, "rest_to_depot": False}).status_code == 200
    assert client.get("/api/plan").json()["assumptions"]["growth_permille"] == 50
    assert client.post("/api/plan/checked").status_code == 200
    # Wird das Sparziel gelöscht, fragt die Seite wieder nach der Rücklage.
    assert client.delete(f"/api/goals/{page['goals'][0]['id']}").status_code == 200
    page = client.get("/api/plan").json()
    assert page["answers"]["reserve_goal_id"] is None and next(c for c in page["checks"] if c["id"] == "reserve")["level"] == "open"
    assert client.delete("/api/plan/decisions/pot").status_code == 200 and client.get("/api/plan/week").json()["active"] is False


@pytest.mark.parametrize("month", range(0, 24, 3))
def test_demo_shows_a_full_plan(conn, month):
    today = add_months(date(2026, 12, 1), month) + timedelta(days=month * 7 % 28)
    demo.load(conn, today)
    result = plan.overview(conn, today)
    assert [s["kind"] for s in result["decided"]] == ["pot"] and result["open"][0]["kind"] == "loan"
    assert result["plan"]["wealth"][-1] > result["drift"]["wealth"][-1] and result["plan"]["paid_off"] < result["drift"]["paid_off"]
    assert result["review"] and result["pot"]["month_count"] >= 2 and result["pot"]["purchases"]
