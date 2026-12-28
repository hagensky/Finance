"""Erfundene Beispieldaten und eine simulierte Bank zum gefahrlosen Ausprobieren und Entwickeln."""

from __future__ import annotations

import random
import time
from datetime import date, timedelta
from decimal import Decimal

from sqlcipher3 import dbapi2 as sqlite3

from . import db
from .banking.base import Challenge, FetchedAccount, FetchResult, Interaction
from .importers.base import ParsedStatement, Position, RawTransaction
from .importers.orders import OrderFile, OrderItem, RawOrder
from .services import (
    first_steps,
    holdings,
    ingest,
    ledger,
    marks,
    orders,
    plan,
    receipts,
    recurring,
    review,
    savings,
    seasonal,
)
from .services.categorize import reconsider
from .services.schedule import add_months, month_end, month_start

GIRO_IBAN = "DE02120300000000202051"  # Beispiel-IBAN aus der Bundesbank-Dokumentation
SAVINGS_IBAN = "DE88120300001000222299"
MONTHS = 24  # damit auch das ganze Vorjahr zum Vergleich da ist
PAYPAL_SHOPS = [("Zweirad Nordstern", "Fahrradschlauch und Pumpe", 14, 48), ("Lesewelt Buchhandel", "Roman und Kochbuch", 12, 46),
                ("Spielekiste Online", "Brettspiel", 9, 39), ("Lieferdienst Pronto", "Pizza und Salat", 17, 34)]
AMAZON_ITEMS = ["USB-C-Ladekabel 2 m", "Kaffeebohnen 1 kg", "Druckerpatronen schwarz", "Schreibtischlampe LED", "Küchenwaage",
                "Laufsocken 3 Paar", "Monitorständer", "Gesellschaftsspiel"]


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
        add(_due(month, 10), -289.00, "Musterbank Autofinanz", "Autokredit Rate 4711", "Dauerauftrag",
            counterparty_iban="DE75100100100000000001")
        if month.month == 3:
            add(_due(month, 11), -100.00, "Tierheim Musterstadt e. V.", "Spende", "Überweisung")
            add(_due(month, 19), -357.00, "Sanitär Beispiel GmbH", "Rechnung 2207 Reparatur Therme", "Überweisung")
        if month.month == 5:
            add(_due(month, 7), -486.00, "Raumgestaltung Muster", "Rechnung 318 vermietete Wohnung Streichen", "Überweisung")
        if month.month == 9:
            add(_due(month, 8), -149.00, "Akademie Beispiel", "Online-Kurs Projektleitung", "Überweisung")
        if month.month == 2:
            add(_due(month, 16), -119.00, "Fachverlag Kompass", "Fachbuch Kundengewinnung Nebentätigkeit", "Überweisung")
        for shop, _, low, high in PAYPAL_SHOPS:
            if rng.random() < 0.3:
                add(_due(month, rng.randint(4, 26)), -rng.uniform(low, high), "PayPal Europe S.a.r.l. et Cie S.C.A",
                    f"PP.4711.PP Ihr Einkauf bei {shop}", "Lastschrift")
        if month.month == 6:
            add(_due(month, 18), 612.35, "Finanzamt Musterstadt", "Einkommensteuer Erstattung", "Eingang")

        for day in range(1, month_end(month).day + 1):
            when = month.replace(day=day)
            if when.weekday() == 5 or (when.weekday() == 2 and rng.random() < 0.55):
                shop = rng.choice(["REWE Markt GmbH", "EDEKA Neumann", "ALDI SE", "Lidl", "REWE Markt GmbH"])
                # Seit elf Monaten kostet ein Einkauf mehr, seit acht Monaten wird seltener getankt: zwei Trends für „Sparpotenzial“.
                add(when, -rng.uniform(18, 92) * (1.2 if index >= MONTHS - 11 else 1), shop, f"Kartenzahlung Filiale {rng.randint(100, 999)}", "Kartenzahlung")
            if rng.random() < 0.07:
                add(when, -rng.uniform(6, 34), "dm-drogerie markt", "Kartenzahlung", "Kartenzahlung")
            if rng.random() < (0.07 if index < MONTHS - 8 else 0.025):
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
                # Seit drei Monaten halb so oft ins Café, wie vorgemerkt (siehe `load`).
                if rng.random() < (chance / 2 if shop.startswith("Café") and index >= MONTHS - 3 else chance):
                    lines.append((month.replace(day=day), rng.uniform(low, high), shop, ""))
        if index >= MONTHS - 7:
            # Neue Gewohnheit seit sieben Monaten, ohne Zufall: Unter „Sparpotenzial“ soll es immer einen Vorschlag dazu geben.
            lines += [(month.replace(day=3 + 5 * n + index % 3), 19.5 + (index * 7 + n * 4) % 9, "Blitz Lieferdienst", "Bestellung") for n in range(4 + index % 2)]
        if month.month == 12:
            # Jedes Jahr andere Läden, sonst sähe es nach einem jährlichen Vertrag aus.
            toys, jeweller = [("Spielwaren Kunterbunt", "Juwelier Sommer"), ("Holzspielzeug Linde", "Uhren Winter"),
                              ("Buchhandlung Seite Eins", "Schmuckatelier Herbst")][month.year % 3]
            lines += [(month.replace(day=rng.randint(2, 8)), rng.uniform(140, 190), toys, "Geschenke"),
                      (month.replace(day=rng.randint(9, 17)), rng.uniform(90, 210), jeweller, "Geschenk")]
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


def _fill_depot(conn: sqlite3.Connection, depot: int, today: date, rng: random.Random) -> None:
    """Monatliche Bestände: ein ETF mit Sparplan, dazu zwei unveränderte Positionen."""
    cent = Decimal("0.01")
    price, shares, paid = 84.20, Decimal("92.4"), 7_350_00
    others = [["Muster Staatsanleihen EUR", "XF0000000002", Decimal(30), 98.4, 3_010_00, 0.0005, 0.004],
              ["Beispielwerke AG", "XF0000000003", Decimal(14), 61.5, 1_020_00, 0.002, 0.05]]
    for index in range(MONTHS, -1, -1):
        day = min(today, month_end(add_months(month_start(today), -index)))
        price *= 1 + rng.gauss(0.007, 0.024)
        bought = (Decimal(150) / Decimal(price)).quantize(Decimal("0.0001"))
        shares, paid = shares + bought, paid + 150_00
        rows = [("Beispiel ETF Welt", "XF0000000001", shares, Decimal(price).quantize(cent), paid)]
        for other in others:
            other[3] *= 1 + rng.gauss(other[5], other[6])
            rows.append((other[0], other[1], other[2], Decimal(other[3]).quantize(cent), other[4]))
        total = holdings.store(conn, depot, day, [
            Position(name, isin, quantity, rate, holdings.value_cents(quantity, rate), cost) for name, isin, quantity, rate, cost in rows])
        ledger.set_anchor(conn, depot, day, total, "manual")


def _explain_orders(conn: sqlite3.Connection, rng: random.Random) -> None:
    """Dateien von PayPal und Amazon, passend zu den Umsätzen. Die jeweils jüngste Zahlung bleibt offen, `demo_files` erklärt sie."""
    found = db.rows(conn.execute("SELECT id, booking_date, amount_cents, counterparty, purpose FROM transactions "
                                 "WHERE counterparty LIKE 'PayPal%' OR counterparty LIKE 'AMZN%' ORDER BY booking_date, id"))
    goods = {shop: item for shop, item, *_ in PAYPAL_SHOPS}
    paypal, amazon = [], []
    for t in found:
        reference, day = f"DEMO-{t['id']}", date.fromisoformat(t["booking_date"]) - timedelta(days=1)
        if t["counterparty"].startswith("PayPal"):
            shop = t["purpose"].partition(" bei ")[2]
            paypal.append(RawOrder(reference, reference, day, t["amount_cents"], shop, [OrderItem(goods[shop])]))
        else:
            first = t["amount_cents"] * rng.randint(30, 70) // 100
            names = rng.sample(AMAZON_ITEMS, 2)
            amounts = [first, t["amount_cents"] - first] if rng.random() < 0.4 else [t["amount_cents"]]
            amazon.append(RawOrder(reference, reference, day, t["amount_cents"], "Amazon",
                                   [OrderItem(n, a) for n, a in zip(names, amounts, strict=False)]))
    orders.store(conn, OrderFile("paypal", paypal[:-1]), "PayPal-Bericht.csv")
    orders.store(conn, OrderFile("amazon", amazon[:-1]), "Bestellungen.zip")


def _invoice(title: str, *lines: str) -> bytes:
    """Kleinstmögliches PDF mit ein paar Textzeilen."""
    def text(value: str) -> str:
        return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    page = f"BT /F1 20 Tf 60 760 Td ({text(title)}) Tj /F1 12 Tf " + " ".join(f"0 -28 Td ({text(line)}) Tj" for line in lines) + " ET"
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 5 0 R /Resources << /Font << /F1 4 0 R >> >> >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
               f"<< /Length {len(page.encode('cp1252'))} >>\nstream\n{page}\nendstream"]
    result, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(result))
        result += f"{number} 0 obj\n{body}\nendobj\n".encode("cp1252")
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    return result + (f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
                     f"startxref\n{len(result)}\n%%EOF\n").encode()


def _mark(conn: sqlite3.Connection, gifts: int, today: date) -> None:
    """Schlagwörter, Steuer-Merker und ein angenommener saisonaler Posten."""
    def ids(*names: str) -> list[int]:
        return [r[0] for name in names for r in conn.execute("SELECT id FROM transactions WHERE counterparty = ? OR merchant = ?",
                                                             (name, name))]

    presents = [r["id"] for r in conn.execute("SELECT id FROM transactions WHERE purpose IN ('Geschenk', 'Geschenke')")]
    review.assign(conn, presents, gifts)
    marks.add_tags(conn, presents, ["Weihnachten"])
    marks.add_tags(conn, ids("Airbnb Lissabon", "TAP Air Portugal Hotel", "Restaurante Ribeira"), ["Urlaub Lissabon"])
    marks.add_tags(conn, ids("Zweirad Nordstern"), ["Fahrrad"])
    for tx_id in ids("Sanitär Beispiel GmbH"):
        marks.set_tax(conn, tx_id, "craftsmen", -238_00)
        conn.execute("UPDATE transactions SET note = 'Nur Arbeitskosten und Anfahrt' WHERE id = ?", (tx_id,))
    for tx_id in ids("Akademie Beispiel"):
        marks.set_tax(conn, tx_id, "work", None)
    # Was der Benutzer schon beantwortet hat. Der Rest steht auf „Zuordnung prüfen“.
    for name, slug in (("Musterbank Autofinanz", "loan"), ("Beispiel Broker", "saving"), ("Tierheim Musterstadt e. V.", "donations"),
                       ("Akademie Beispiel", "education"), ("Raumgestaltung Muster", "rental_repairs"),
                       ("Fachverlag Kompass", "business_education"), ("Lesewelt Buchhandel", "education"),
                       ("Lieferdienst Pronto", "restaurants"), ("Blitz Lieferdienst", "restaurants"), ("Spielekiste Online", "hobby")):
        category = conn.execute("SELECT id FROM categories WHERE slug = ?", (slug,)).fetchone()[0]
        review.assign(conn, ids(name), category)
    reconsider(conn)
    for name, tax_type in (("Raumgestaltung Muster", "rental"), ("Fachverlag Kompass", "business")):
        for tx_id in ids(name):
            marks.set_tax(conn, tx_id, tax_type, None)
    for tx_id in ids("Akademie Beispiel", "Sanitär Beispiel GmbH"):
        tx = conn.execute("SELECT counterparty, booking_date, amount_cents FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        day, amount = date.fromisoformat(tx["booking_date"]), abs(tx["amount_cents"])
        receipts.store(conn, tx_id, f"Rechnung {tx['counterparty']}.pdf", _invoice(
            tx["counterparty"], f"Rechnung vom {day:%d.%m.%Y}", f"Gesamtbetrag: {amount // 100},{amount % 100:02} EUR",
            "Erfundene Rechnung aus den Demodaten"))
    conn.execute("INSERT INTO rules(field, match_type, pattern, tax_type, created_at) VALUES ('counterparty', 'contains', 'Tierheim', 'donations', ?)",
                 (db.now_iso(),))
    marks.apply_rules(conn)
    conn.executemany(
        "INSERT INTO seasonal_items(category_id, month, amount_cents, based_on, status, created_at) VALUES (?, ?, ?, ?, 'accepted', ?)",
        [(s["category_id"], s["month"], s["amount_cents"], s["based_on"], db.now_iso())
         for s in seasonal.suggestions(conn, today)["items"] if s["category_id"] == gifts])


def load(conn: sqlite3.Connection, today: date | None = None) -> None:
    """Demodaten anlegen, falls die Datenbank noch leer ist."""
    if conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
        return
    today = today or date.today()
    db.set_setting(conn, first_steps.VISIBLE, "0")  # in der Demo ist alles eingerichtet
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
    _fill_depot(conn, depot, today, rng)
    cash = ingest.create_account(conn, ParsedStatement(format="Demo", account_name="Bargeld", account_type="cash"))
    ledger.set_anchor(conn, cash, today, 64_50, "manual")
    loan = ingest.create_account(conn, ParsedStatement(format="Demo", account_name="Autokredit", account_type="loan",
                                                       institution="Musterbank Autofinanz"))
    ledger.set_anchor(conn, loan, add_months(month_start(today), -MONTHS), -17_900_00, "manual")
    conn.execute("INSERT INTO loans(account_id, rate_millis, payment_cents, payment_day, created_at) VALUES (?, 3990, 28900, 10, ?)",
                 (loan, db.now_iso()))
    _explain_orders(conn, rng)

    slug = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM categories WHERE slug IS NOT NULL")}
    conn.executemany("INSERT INTO budgets(category_id, amount_cents) VALUES (?, ?)", [
        (slug["groceries_group"], 450_00), (slug["restaurants"], 200_00), (slug["shopping"], 180_00), (slug["mobility"], 300_00)])
    _mark(conn, slug["gifts"], today)
    conn.executemany("INSERT INTO goals(name, amount_cents, target_date, account_id, position, created_at) VALUES (?, ?, ?, ?, ?, ?)", [
        ("Notgroschen", 10_000_00, None, ids[2], 1, db.now_iso()),
        ("Sommerurlaub", 3_600_00, add_months(month_start(today), 6).isoformat(), ids[2], 2, db.now_iso()),
        ("Neues Auto", 15_000_00, add_months(month_start(today), 26).isoformat(), ids[2], 3, db.now_iso())])
    recurring.refresh(conn, today)
    conn.execute("UPDATE recurring SET status = 'active' WHERE status = 'suggested' AND name NOT LIKE 'FitWerk%'")
    _decide_plan(conn, today)
    # Zwei vorgemerkte Änderungen, eine frische und eine von vor drei Monaten, bei der sich schon etwas zeigt.
    earlier = add_months(month_start(today), -3) - timedelta(days=2)
    for name, column, limit, since in (("FitWerk", "recurring_id", None, today), ("Café Morgenrot", "payee_key", 25_00, earlier)):
        source = "SELECT id FROM recurring WHERE name LIKE ?" if column == "recurring_id" else "SELECT counterparty_key FROM transactions WHERE counterparty LIKE ?"
        target = dict.fromkeys(("recurring_id", "category_id", "payee_key")) | {column: conn.execute(source, (f"{name}%",)).fetchone()[0]}
        title, before = savings.cost_of(conn, target, since)
        conn.execute(f"INSERT INTO savings_plans({column}, name, limit_cents, before_cents, created_at) VALUES (?, ?, ?, ?, ?)",
                     (target[column], title, limit, before, f"{since}T12:00:00+00:00"))
    conn.execute(
        """INSERT INTO recurring(name, account_id, category_id, amount_cents, interval, anchor_date, status, source, created_at)
           VALUES ('Sommerurlaub (Anzahlung)', ?, ?, ?, 'once', ?, 'active', 'manual', ?)""",
        (ids[0], slug["travel"], -900_00, (month_start(add_months(today, 2)) + timedelta(days=14)).isoformat(), db.now_iso()),
    )
    conn.execute(
        """INSERT INTO bank_connections(name, provider, bank_code, url, login_name, created_at)
           VALUES ('DKB (simuliert)', 'demo', '12030000', 'https://demo.invalid', 'demo', ?)""", (db.now_iso(),))


def _decide_plan(conn: sqlite3.Connection, today: date) -> None:
    """„Mein Plan“: Fragen beantwortet, der Topf für freie Wünsche seit drei Monaten beschlossen, der Rest noch offen."""
    since = add_months(today, -3)
    goal = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM goals")}
    plan.save_answers(conn, since, income_safe=True, dependants=False, reserve_goal_id=goal["Notgroschen"], reserve_cents=10_000_00,
                      account_id=None, first_goal_id=goal["Neues Auto"])
    plan.decide(conn, "pot", True, 500_00)
    conn.execute("UPDATE plan_decisions SET decided_at = ?", (f"{since}T12:00:00+00:00",))
    # Die letzte Reise ist aus dem Sparziel bezahlt.
    conn.execute("""INSERT INTO pot_exclusions SELECT id FROM transactions
                     WHERE counterparty IN ('Airbnb Lissabon', 'TAP Air Portugal Hotel', 'Restaurante Ribeira')""")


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
