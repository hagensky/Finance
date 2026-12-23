"""Beispieldateien zum Ausprobieren des Datei-Imports. Sie entstehen passend zum Stand der Demo und sind erfunden."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from . import db
from .demo import AMAZON_ITEMS, GIRO_IBAN, PAYPAL_SHOPS
from .services import ledger
from .services.schedule import add_months, month_start

OWNER = "Alex Beispiel"


@dataclass(frozen=True)
class SampleFile:
    name: str
    title: str
    text: str
    build: Callable[[sqlite3.Connection, date], str]


def _table(rows: list[list], delimiter: str) -> str:
    out = io.StringIO()
    csv.writer(out, delimiter=delimiter, quoting=csv.QUOTE_ALL, lineterminator="\n").writerows(rows)
    return out.getvalue()


def _amount(cents: int) -> str:
    whole, rest = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{whole:,}".replace(",", ".") + f",{rest:02}"


def _dkb(conn: sqlite3.Connection, today: date) -> str:
    """Die letzten drei Wochen des Girokontos und ein paar Umsätze, die noch fehlen."""
    account = conn.execute("SELECT id FROM accounts WHERE iban = ? ORDER BY id", (GIRO_IBAN,)).fetchone()
    present = db.rows(conn.execute(
        "SELECT * FROM transactions WHERE account_id = ? AND booking_date >= ?",
        (account["id"], (today - timedelta(days=21)).isoformat()))) if account else []
    known = {(t["booking_date"], t["amount_cents"], t["counterparty"]) for t in present}
    missing = [
        {"booking_date": (today - timedelta(days=days)).isoformat(), "amount_cents": cents, "counterparty": who, "purpose": what, "booking_type": kind}
        for days, cents, who, what, kind in (
            (1, -23_80, "Getränkemarkt Quelle", "Kartenzahlung", "Ausgang"),
            (2, -31_27, "REWE Markt GmbH", "Kartenzahlung Filiale 311", "Ausgang"),
            (2, 42_50, "Kim Muster", "Anteil Konzertkarten", "Eingang"),
            (4, -18_00, "Buchladen am Rathaus", "Kartenzahlung", "Ausgang"),
            (5, -20_00, "Stadtbücherei Musterstadt", "Jahresgebühr", "Ausgang"),
        )
    ]
    missing = [t for t in missing if (t["booking_date"], t["amount_cents"], t["counterparty"]) not in known]
    balance = sum(t["amount_cents"] for t in missing)
    if account:
        balance += ledger.load_ledgers(conn, [account["id"]])[account["id"]].balance(today)

    def line(t: dict) -> list[str]:
        day = f"{date.fromisoformat(t['booking_date']):%d.%m.%y}"
        sides = [t["counterparty"], OWNER] if t["amount_cents"] > 0 else [OWNER, t["counterparty"]]
        return [day, day, "Gebucht", *sides, t["purpose"], t["booking_type"], t.get("counterparty_iban", ""), _amount(t["amount_cents"]),
                t.get("creditor_id", ""), t.get("mandate_ref", ""), t.get("end_to_end_ref", "")]

    return _table([
        ["Girokonto", GIRO_IBAN], [""], [f"Kontostand vom {today:%d.%m.%Y}:", f"{_amount(balance)} €"], [""],
        ["Buchungsdatum", "Wertstellung", "Status", "Zahlungspflichtige*r", "Zahlungsempfänger*in", "Verwendungszweck", "Umsatztyp", "IBAN",
         "Betrag (€)", "Gläubiger-ID", "Mandatsreferenz", "Kundenreferenz"],
        ["", "", "Vorgemerkt", OWNER, "Kiosk am Markt", "Kartenzahlung", "Ausgang", "", "-3,50", "", "", ""],
        *(line(t) for t in sorted([*present, *missing], key=lambda t: t["booking_date"], reverse=True)),
    ], ";")


def _other_bank(_: sqlite3.Connection, today: date) -> str:
    rows = []
    for back in range(5, -1, -1):
        month = add_months(month_start(today), -back)
        rows += [(month.replace(day=2), 250_00, OWNER, "Haushaltsgeld"), (month.replace(day=7), -14_99, "Mobilfunk Beispiel GmbH", "Handyvertrag"),
                 (month.replace(day=16), -8_50 - back * 75, "Wochenmarkt Musterstadt", "Kartenzahlung")]
    rows = [r for r in rows if r[0] <= today]
    return _table([["Umsatzanzeige"], ["Buchungstag", "Valuta", "Name Zahlungsbeteiligter", "Verwendungszweck", "Betrag"],
                   *([f"{day:%d.%m.%Y}", f"{day:%d.%m.%Y}", who, what, _amount(cents)] for day, cents, who, what in reversed(rows))], ";")


def _latest(conn: sqlite3.Connection, counterparty: str, limit: int) -> list[dict]:
    return db.rows(conn.execute("SELECT id, booking_date, amount_cents, purpose FROM transactions WHERE counterparty LIKE ? "
                                "ORDER BY booking_date DESC, id DESC LIMIT ?", (counterparty, limit)))


def _ordered_on(t: dict) -> date:
    return date.fromisoformat(t["booking_date"]) - timedelta(days=1)


def _paypal(conn: sqlite3.Connection, _: date) -> str:
    goods = {shop: item for shop, item, *_ in PAYPAL_SHOPS}
    rows = [["Datum", "Uhrzeit", "Zeitzone", "Name", "Typ", "Status", "Währung", "Brutto", "Entgelt", "Netto", "Transaktionscode",
             "Artikelbezeichnung", "Zugehöriger Transaktionscode", "Auswirkung auf Guthaben"]]
    for t in _latest(conn, "PayPal%", 4):
        shop = t["purpose"].partition(" bei ")[2]
        day, code, paid, back = f"{_ordered_on(t):%d.%m.%Y}", f"DEMO-{t['id']}", _amount(t["amount_cents"]), _amount(-t["amount_cents"])
        rows += [[day, "18:20:00", "CET", shop, "PayPal Express-Zahlung", "Abgeschlossen", "EUR", paid, "0,00", paid, code, goods.get(shop, ""), "", "Soll"],
                 [day, "18:20:00", "CET", "", "Bankgutschrift auf PayPal-Konto", "Abgeschlossen", "EUR", back, "0,00", back, f"{code}-B", "", code, "Haben"]]
    return _table(rows, ",")


def _amazon(conn: sqlite3.Connection, _: date) -> str:
    rows = [["Website", "Order ID", "Order Date", "Currency", "Total Owed", "Order Status", "Ship Date", "Product Name", "Carrier Name & Tracking Number"]]
    for t in _latest(conn, "AMZN%", 4):
        code, total = f"DEMO-{t['id']}", t["amount_cents"]
        stored = conn.execute("SELECT items FROM orders WHERE provider = 'amazon' AND reference = ?", (code,)).fetchone()
        first = total * 2 // 5
        items = json.loads(stored["items"]) if stored else [
            {"name": AMAZON_ITEMS[0], "amount_cents": first}, {"name": AMAZON_ITEMS[1], "amount_cents": total - first}]
        for item in items:
            cents = -(item["amount_cents"] or total)
            rows.append(["Amazon.de", code, f"{_ordered_on(t)}T10:00:00Z", "EUR", f"{cents // 100}.{cents % 100:02}", "Closed", "Not Available",
                         item["name"], "Not Available"])
    return _table(rows, ",")


FILES = [
    SampleFile("DKB-Umsatzliste.csv", "Girokonto der DKB", "Fünf neue Umsätze. Was schon da ist, wird erkannt und nicht doppelt übernommen.", _dkb),
    SampleFile("Musterbank-Umsatzliste.csv", "Konto bei einer anderen Bank", "Ein halbes Jahr Umsätze, daraus entsteht ein neues Konto.", _other_bank),
    SampleFile("PayPal-Bericht.csv", "Zahlungen mit PayPal", "Zeigt am Umsatz den eigentlichen Händler statt nur „PayPal“.", _paypal),
    SampleFile("Amazon-Bestellungen.csv", "Bestellungen bei Amazon", "Zeigt am Umsatz, was gekauft wurde.", _amazon),
]
