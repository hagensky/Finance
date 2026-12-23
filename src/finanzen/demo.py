"""Erfundene Beispieldaten und eine simulierte Bank zum gefahrlosen Ausprobieren und Entwickeln."""

from __future__ import annotations

import random
import time
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from . import db
from .banking.base import Challenge, FetchedAccount, FetchResult, Interaction
from .importers.base import ParsedStatement, RawTransaction
from .services import ingest, ledger, recurring
from .services.schedule import add_months, month_end, month_start

GIRO_IBAN = "DE02120300000000202051"  # Beispiel-IBAN aus der Bundesbank-Dokumentation
SAVINGS_IBAN = "DE88120300001000222299"
MONTHS = 18


def _due(month: date, day: int) -> date:
    """Buchungstag, der wie bei echten Banken nicht aufs Wochenende fällt."""
    result = month.replace(day=min(day, month_end(month).day))
    while result.weekday() >= 5:
        result += timedelta(days=1)
    return result


def _giro(today: date, rng: random.Random) -> list[RawTransaction]:
    result: list[RawTransaction] = []

    def add(day: date, euros: float, who: str, what: str, kind: str = "Ausgang", **extra) -> None:
        if day <= today:
            result.append(RawTransaction(booking_date=day, value_date=day, amount_cents=round(euros * 100),
                                         counterparty=who, purpose=what, booking_type=kind, **extra))

    first = add_months(month_start(today), -MONTHS)
    for index in range(MONTHS + 1):
        month = add_months(first, index)
        label = f"{month:%m/%Y}"
        salary = 3120.40 if index < 9 else 3245.80
        add(_due(month, 27), salary, "Nordlicht Software GmbH", f"Gehalt {label}", "Eingang",
            counterparty_iban="DE75512108001245126199")
        if month.month == 11:
            add(_due(month, 27), 1480.00, "Nordlicht Software GmbH", "Jahressonderzahlung Gehalt", "Eingang",
                counterparty_iban="DE75512108001245126199")
        add(_due(month, 1), -985.00, "Hausverwaltung Lindenhof", f"Miete Wohnung 12 {label}", "Dauerauftrag",
            counterparty_iban="DE21500500009876543210")
        add(_due(month, 5), -78.00 if index < 11 else -84.00, "Stadtwerke Musterstadt", "Abschlag Strom",
            creditor_id="DE11ZZZ00000000001", mandate_ref="SW-1001")
        add(_due(month, 12), -39.95, "Glasfaser Nordwest GmbH", "Internet und Telefon",
            creditor_id="DE11ZZZ00000000002", mandate_ref="GF-77")
        add(_due(month, 15), -12.99 if index < 13 else -14.99, "Netflix International", "Abo Netflix",
            creditor_id="NL11ZZZ000000003", mandate_ref="NF-1")
        add(_due(month, 3), -24.90, "FitWerk Studio", "Fitness Mitgliedsbeitrag",
            creditor_id="DE11ZZZ00000000004", mandate_ref="FW-9")
        add(_due(month, 2), -63.00, "Verkehrsbetriebe Musterstadt", "Deutschlandticket Abo",
            creditor_id="DE11ZZZ00000000005", mandate_ref="VB-3")
        add(_due(month, 28), -300.00, "Alex Beispiel", "Sparen Tagesgeld", "Dauerauftrag", counterparty_iban=SAVINGS_IBAN)
        add(_due(month, 6), -150.00, "Beispiel Broker", "ETF-Sparplan Welt", "Dauerauftrag",
            counterparty_iban="DE12100110012345678901")
        if month.month in (2, 5, 8, 11):
            add(_due(month, 15), -55.08, "Rundfunk ARD, ZDF, DRadio", "Rundfunkbeitrag",
                creditor_id="DE11ZZZ00000000006", mandate_ref="RF-5")
        if month.month == 1:
            add(_due(month, 4), -412.60, "Muster Versicherung AG", "Kfz-Versicherung Jahresbeitrag",
                creditor_id="DE11ZZZ00000000007", mandate_ref="KFZ-1")
        if month.month == 6:
            add(_due(month, 18), 612.35, "Finanzamt Musterstadt", "Einkommensteuer Erstattung", "Eingang")

        for day in range(1, month_end(month).day + 1):
            when = month.replace(day=day)
            if when.weekday() == 5 or (when.weekday() == 2 and rng.random() < 0.55):
                shop = rng.choice(["REWE Markt GmbH", "EDEKA Neumann", "ALDI SE", "Lidl", "REWE Markt GmbH"])
                add(when, -rng.uniform(18, 92), shop, f"Kartenzahlung Filiale {rng.randint(100, 999)}", "Kartenzahlung")
            if rng.random() < 0.07:
                add(when, -rng.uniform(6, 34), "dm-drogerie markt", "Kartenzahlung", "Kartenzahlung")
            if rng.random() < 0.055:
                add(when, -rng.uniform(42, 78), "ARAL Station", "Kartenzahlung Tanken", "Kartenzahlung")
            if rng.random() < 0.05:
                add(when, -rng.uniform(3, 16), "Bäckerei Sonnenkorn", "Kartenzahlung", "Kartenzahlung")
            if rng.random() < 0.02:
                add(when, -rng.uniform(12, 60), rng.choice(["Hof Birkental", "Kiosk am Markt", "Blumen Reuter"]),
                    "Kartenzahlung", "Kartenzahlung")
        if rng.random() < 0.6:
            add(month.replace(day=rng.randint(5, 25)), -50.0, "Sparkasse Geldautomat", "Bargeldauszahlung", "Bargeldauszahlung")
    return result


def _card(today: date, rng: random.Random) -> tuple[list[RawTransaction], list[RawTransaction]]:
    """Kartenumsätze und die dazugehörigen Abbuchungen vom Girokonto."""
    purchases: list[RawTransaction] = []
    settlements: list[RawTransaction] = []
    shops = [("Trattoria Bella Vista", 24, 78, 0.10), ("Café Morgenrot", 5, 19, 0.12), ("AMZN Mktp DE", 9, 85, 0.09),
             ("Zalando", 29, 140, 0.03), ("DB Vertrieb GmbH", 19, 110, 0.04), ("Cinemaxx", 12, 34, 0.03),
             ("Media Markt", 25, 260, 0.012), ("Apotheke am Dom", 6, 38, 0.03)]
    first = add_months(month_start(today), -MONTHS)
    for index in range(MONTHS + 1):
        month = add_months(first, index)
        month_total = 0
        lines = [(month.replace(day=8), 10.99, "Spotify AB", "")]
        for day in range(1, month_end(month).day + 1):
            for shop, low, high, chance in shops:
                if rng.random() < chance:
                    lines.append((month.replace(day=day), rng.uniform(low, high), shop, ""))
        if month.month == 8:
            lines += [(month.replace(day=4), 486.0, "Airbnb Lissabon", ""), (month.replace(day=5), 214.6, "TAP Air Portugal Hotel", ""),
                      (month.replace(day=9), 92.4, "Restaurante Ribeira", "")]
        for when, euros, who, what in lines:
            if when <= today:
                cents = -round(euros * 100)
                month_total += cents
                purchases.append(RawTransaction(booking_date=when, value_date=when, amount_cents=cents, counterparty=who,
                                                purpose=what, booking_type="Im Geschäft"))
        settle = _due(add_months(month, 1), 2)
        if settle <= today and month_total:
            purchases.append(RawTransaction(booking_date=settle, value_date=settle, amount_cents=-month_total,
                                            counterparty="Ausgleich Kreditkarte", purpose="Ausgleich Kreditkarte",
                                            booking_type="Ausgleich"))
            settlements.append(RawTransaction(booking_date=settle, value_date=settle, amount_cents=month_total,
                                              counterparty="DKB AG", purpose=f"Kreditkartenabrechnung {month:%m/%Y}",
                                              booking_type="Kreditkartenabrechnung"))
    return purchases, settlements


def _savings(giro: list[RawTransaction]) -> list[RawTransaction]:
    return [
        RawTransaction(booking_date=t.booking_date, value_date=t.booking_date, amount_cents=-t.amount_cents,
                       counterparty="Alex Beispiel", counterparty_iban=GIRO_IBAN, purpose=t.purpose, booking_type="Eingang")
        for t in giro if t.counterparty_iban == SAVINGS_IBAN
    ]


def load(conn: sqlite3.Connection, today: date | None = None) -> None:
    """Demodaten anlegen, falls die Datenbank noch leer ist."""
    if conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
        return
    today = today or date.today()
    rng = random.Random(20)
    giro = _giro(today, rng)
    card, settlements = _card(today, rng)
    giro += settlements
    statements = [
        ParsedStatement(format="Demo", institution="DKB", account_name="DKB Girokonto", iban=GIRO_IBAN,
                        transactions=sorted(giro, key=lambda t: t.booking_date), balance_cents=412_318, balance_date=today),
        ParsedStatement(format="Demo", institution="DKB", account_name="DKB Visa", account_type="credit_card", card_last4="4711",
                        transactions=sorted(card, key=lambda t: t.booking_date), balance_date=today,
                        balance_cents=sum(t.amount_cents for t in card)),
        ParsedStatement(format="Demo", institution="DKB", account_name="DKB Tagesgeld", account_type="savings",
                        iban=SAVINGS_IBAN, transactions=_savings(giro), balance_cents=1_284_000, balance_date=today),
    ]
    ids = [ingest.create_account(conn, s) for s in statements]
    for account_id, statement in zip(ids, statements, strict=True):
        ingest.ingest(conn, account_id, statement, "csv", "Demodaten")
    conn.execute("UPDATE accounts SET include_in_forecast = 0 WHERE id = ?", (ids[2],))

    depot = ingest.create_account(conn, ParsedStatement(format="Demo", account_name="ETF-Depot", account_type="depot",
                                                        institution="Beispiel Broker"))
    value = 9_800_00
    for index in range(MONTHS, -1, -1):
        day = min(today, month_end(add_months(month_start(today), -index)))
        value = round(value * (1 + rng.gauss(0.006, 0.022))) + 150_00
        ledger.set_anchor(conn, depot, day, value, "manual")
    cash = ingest.create_account(conn, ParsedStatement(format="Demo", account_name="Bargeld", account_type="cash"))
    ledger.set_anchor(conn, cash, today, 64_50, "manual")

    slug = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories WHERE slug IS NOT NULL")}
    conn.executemany("INSERT INTO budgets(category_id, amount_cents) VALUES (?, ?)", [
        (slug["groceries_group"], 450_00), (slug["restaurants"], 200_00), (slug["shopping"], 180_00), (slug["mobility"], 300_00)])
    recurring.refresh(conn, today)
    conn.execute("UPDATE recurring SET status = 'active' WHERE status = 'suggested' AND name NOT LIKE 'FitWerk%'")
    conn.execute(
        """INSERT INTO recurring(name, account_id, category_id, amount_cents, interval, anchor_date, status, source, created_at)
           VALUES ('Sommerurlaub (Anzahlung)', ?, ?, ?, 'once', ?, 'active', 'manual', ?)""",
        (ids[0], slug["travel"], -900_00, (month_start(add_months(today, 2)) + timedelta(days=14)).isoformat(), db.now_iso()),
    )
    conn.execute(
        """INSERT INTO bank_connections(name, provider, bank_code, url, login_name, created_at)
           VALUES ('DKB (simuliert)', 'demo', '12030000', 'https://demo.invalid', 'demo', ?)""", (db.now_iso(),))


class DemoConnector:
    """Spielt einen Abruf mit App-Freigabe durch, ohne Netzwerkverbindung."""

    def __init__(self) -> None:
        self.diagnostics = {"demo": True}

    def fetch(self, interaction: Interaction, since: date) -> FetchResult:
        interaction.progress("Verbindung zur Bank wird aufgebaut …")
        time.sleep(0.8)
        polls = iter([False, True])
        interaction.await_app_approval(
            Challenge("Bitte bestätige die Anmeldung in deiner DKB-App."), lambda: next(polls, True),
            first_wait=2, next_wait=2, automatic=True,
        )
        interaction.progress("DKB Girokonto wird abgerufen …")
        time.sleep(0.8)
        today = date.today()
        transactions = [
            RawTransaction(booking_date=today, amount_cents=-1890, counterparty="Bäckerei Sonnenkorn", purpose="Kartenzahlung", booking_type="Kartenzahlung"),
            RawTransaction(booking_date=today, amount_cents=-4315, counterparty="REWE Markt GmbH", purpose="Kartenzahlung Filiale 204", booking_type="Kartenzahlung"),
            RawTransaction(booking_date=today, amount_cents=2500, counterparty="Kim Muster", purpose="Kino und Pizza", booking_type="Eingang"),
        ]
        statement = ParsedStatement(format="Demo", institution="DKB", account_name="DKB Girokonto", iban=GIRO_IBAN,
                                    transactions=transactions)
        return FetchResult(accounts=[FetchedAccount(ref=GIRO_IBAN, statement=statement)])
