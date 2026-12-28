"""Trends in den Ausgaben: Was sich dauerhaft geändert hat, soll auffallen, was nur schwankt, nicht."""

from __future__ import annotations

import random
from datetime import date

import pytest

from finanzen.services import trends
from finanzen.services.schedule import add_months

MONTHS = [add_months(date(2024, 12, 1), i) for i in range(24)]


def purchases(per_month, price, seed=1, payee="Laden", months=MONTHS, spread=0.35):
    """`per_month` und `price` je Monat als Funktion. Zufall mit festem Startwert, damit der Test immer dasselbe prüft."""
    rng, result = random.Random(seed), []
    for i, month in enumerate(months):
        wanted = per_month(i)
        count = int(wanted) + (rng.random() < wanted % 1)
        for _ in range(count):
            result.append({"booking_date": month.replace(day=rng.randint(1, 28)).isoformat(), "cents": round(price(i) * rng.uniform(1 - spread, 1 + spread)),
                           "counterparty": payee, "counterparty_key": payee.lower(), "bank_key": payee.lower(), "tx_id": rng.random()})
    return result


def found(items, months=MONTHS):
    return [(c.kind, c.start, c.cents > 0) for c in trends.changes(items, months)]


def test_steady_spending_shows_no_trend():
    alarms = sum(bool(found(purchases(lambda i: 5.5, lambda i: 45_00, seed))) for seed in range(60))
    assert alarms <= 3  # höchstens einer von zwanzig


def test_yearly_season_is_no_trend():
    # Jeden Sommer das Doppelte: Vom Frühling zum Sommer sieht das wie ein Anstieg aus.
    alarms = sum(bool(found(purchases(lambda i: 8 if (i - 1) % 12 in (5, 6, 7, 8) else 4, lambda i: 30_00, seed))) for seed in range(60))
    assert alarms <= 3


def test_new_payee_is_found_with_its_first_month():
    new = purchases(lambda i: 5 if i >= 17 else 0, lambda i: 22_00, 2, "Lieferdienst")
    [change, *_] = trends.changes(purchases(lambda i: 5, lambda i: 40_00) + new, MONTHS)
    assert (change.kind, MONTHS[change.start].isoformat(), change.payee) == ("new", "2026-05-01", "lieferdienst")
    assert change.cents == pytest.approx(5 * 22_00, rel=0.2)


def test_payee_that_stopped_is_good_news():
    old = purchases(lambda i: 4 if i < 14 else 0, lambda i: 25_00, 3, "Kiosk")
    [change, *_] = trends.changes(purchases(lambda i: 5, lambda i: 40_00) + old, MONTHS)
    assert (change.kind, change.payee) == ("gone", "kiosk") and change.cents < 0 and change.start in (14, 15)


def test_more_often_and_dearer_are_told_apart():
    often = purchases(lambda i: 12 if i >= 14 else 5, lambda i: 30_00)
    [change] = trends.changes(often, MONTHS)
    assert change.kind == "often" and change.cents > 0 and abs(change.start - 14) <= 1
    dearer = purchases(lambda i: 8, lambda i: 52_00 if i >= 14 else 35_00, spread=0.2)
    [change] = trends.changes(dearer, MONTHS)
    assert change.kind == "price" and change.cents > 0 and abs(change.start - 14) <= 1


def test_too_little_to_say_anything():
    short = MONTHS[-8:]
    assert found(purchases(lambda i: 12 if i > 3 else 3, lambda i: 30_00, months=short), short) == []
    # Ein neuer Empfänger für ein paar Euro ist keine Nachricht wert, auch wenn er zweifelsfrei neu ist.
    small = purchases(lambda i: 3 if i >= 14 else 0, lambda i: 2_50, 4, "Automat")
    assert found(purchases(lambda i: 5, lambda i: 40_00) + small) == []
