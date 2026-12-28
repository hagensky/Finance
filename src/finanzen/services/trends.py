"""Hat sich bei einer Ausgabe wirklich etwas geändert, seit wann, und woran liegt es?

Ausgaben schwanken von allein. Zwei Zeiträume zu vergleichen, meldet deshalb oft Veränderungen, die keine sind. Hier zählt nur,
was sich belegen lässt: ein neuer oder weggefallener Empfänger ist eine Tatsache, bei Anzahl und Preis der Einkäufe muss der
Unterschied deutlich größer sein als die übliche Schwankung. Der Beginn ist geschätzt und kann um ein, zwei Monate danebenliegen.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from math import log, sqrt
from statistics import mean, pvariance

MIN_BEFORE = 6  # So viele Monate braucht es vor einer Veränderung …
MIN_AFTER = 3  # … und so viele seitdem.
MIN_MONTHS = MIN_BEFORE + MIN_AFTER
YEAR = 12
# Kleinere Veränderungen sind keine Nachricht wert.
MIN_CENTS = 15_00
# So viele Standardabweichungen muss der Unterschied betragen. Weil viele Anfangsmonate ausprobiert werden, sind es mehr als zwei.
CERTAIN = 3.4
MIN_PURCHASES = 6
MISSED = 6  # So viele Einkäufe müssen ausgeblieben sein, damit ein Empfänger als weggefallen gilt.
REGULAR_PERCENT = 60


@dataclass(frozen=True)
class Change:
    kind: str  # 'new' und 'gone': ein Empfänger, 'often': Anzahl der Einkäufe, 'price': Betrag je Einkauf
    start: int  # erster Monat danach, gezählt ab dem ältesten
    cents: int  # Unterschied im Monat, der darauf zurückgeht. Positiv: Es ist mehr geworden.
    payee: str | None = None


@dataclass(frozen=True)
class _Purchase:
    month: int
    cents: int
    payee: str


def before(start: int) -> range:
    """Womit verglichen wird: höchstens das Jahr vor der Veränderung."""
    return range(max(0, start - YEAR), start)


def per_month(cents: int, months: int) -> int:
    return (2 * cents + months) // (2 * months)


def indexed(purchases: list[dict], months: list[date]) -> list[tuple[int, dict]]:
    position = {m.isoformat()[:7]: i for i, m in enumerate(months)}
    return [(position[p["booking_date"][:7]], p) for p in purchases if p["booking_date"][:7] in position]


def changes(purchases: list[dict], months: list[date]) -> list[Change]:
    """Belegbare Veränderungen, die in dieselbe Richtung gehen wie die Summe. Die größte zuerst."""
    count = len(months)
    if count < MIN_MONTHS:
        return []
    items = [_Purchase(i, p["cents"], p["counterparty_key"]) for i, p in indexed(purchases, months)]
    moved = _payees(items, count)
    rest = [p for p in items if p.payee not in {c.payee for c in moved}]
    found = [*moved, _often(rest, count), _price(rest, count)]
    totals = [0] * count
    for p in items:
        totals[p.month] += p.cents
    return sorted((c for c in found if c and _confirmed(c, totals)), key=lambda c: -abs(c.cents))


def _confirmed(change: Change, totals: list[int]) -> bool:
    """Die Summe muss mitziehen, auch gegenüber denselben Monaten im Vorjahr. Sonst wäre jeder Sommer ein Trend."""
    if abs(change.cents) < MIN_CENTS:
        return False
    sign, after = (1 if change.cents > 0 else -1), range(change.start, len(totals))
    past = before(change.start)
    difference = sign * (per_month(sum(totals[i] for i in after), len(after)) - per_month(sum(totals[i] for i in past), len(past)))
    if difference < MIN_CENTS:
        return False
    season = [i for i in after if 0 <= i - YEAR < change.start]
    if change.kind in ("new", "gone") or len(season) < MIN_AFTER:
        return True
    return sign * per_month(sum(totals[i] - totals[i - YEAR] for i in season), len(season)) * 2 >= difference


def _payees(items: list[_Purchase], count: int) -> list[Change]:
    """Empfänger, die im letzten Jahr dazugekommen oder weggefallen sind, sofern dort regelmäßig bezahlt wird."""
    paid: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    times: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for p in items:
        if p.payee:
            paid[p.payee][p.month] += p.cents
            times[p.payee][p.month] += 1
    found = []
    possible = range(max(MIN_BEFORE, count - YEAR), count - MIN_AFTER + 1)
    for payee, months in paid.items():
        start, end = min(months), max(months) + 1
        if start in possible and _regular(len(months), count - start):
            found.append(Change("new", start, per_month(sum(months.values()), count - start), payee))
            continue
        known, length = [m for m in months if m in before(end)], len(before(end))
        # Wer nur ab und zu dort einkauft, war auch früher schon einmal drei Monate nicht da.
        if end in possible and _regular(len(known), length) and sum(times[payee][m] for m in known) * (count - end) >= MISSED * length:
            found.append(Change("gone", end, -per_month(sum(months[m] for m in known), length), payee))
    return found


def _regular(paid: int, months: int) -> bool:
    return paid >= 3 and paid * 100 >= months * REGULAR_PERCENT


def _scan(count: int, test: Callable[[int], tuple[float, int] | None], kind: str) -> Change | None:
    """Alle möglichen Anfangsmonate ausprobieren und den deutlichsten nehmen."""
    results = [(abs(r[0]), k, r[1]) for k in range(MIN_BEFORE, count - MIN_AFTER + 1) if (r := test(k))]
    if not results:
        return None
    certainty, start, cents = max(results)
    return Change(kind, start, cents) if certainty >= CERTAIN else None


def _often(items: list[_Purchase], count: int) -> Change | None:
    per = [0] * count
    for p in items:
        per[p.month] += 1
    average = sum(p.cents for p in items) / max(1, len(items))

    def test(start: int) -> tuple[float, int] | None:
        old, new = per[before(start).start:start], per[start:]
        rate = mean(old + new)
        if not rate:
            return None
        # Zufällige Einkäufe streuen wie ihre mittlere Anzahl. Wer mal viel und mal wenig kauft, streut mehr.
        spread = max(rate, (pvariance(old) * len(old) + pvariance(new) * len(new)) / (len(old) + len(new) - 2))
        difference = mean(new) - mean(old)
        return difference / sqrt(spread * (1 / len(old) + 1 / len(new))), round(difference * average)

    return _scan(count, test, "often")


def _price(items: list[_Purchase], count: int) -> Change | None:
    """Betrag je Einkauf, verglichen nur innerhalb desselben Empfängers.

    Sonst sähe es nach höheren Preisen aus, wenn jemand öfter ins Restaurant geht und seltener ins Café.
    """
    def test(start: int) -> tuple[float, int] | None:
        sides: dict[str, tuple[list[float], list[float]]] = defaultdict(lambda: ([], []))
        spent = 0
        for p in items:
            if p.month >= before(start).start and p.payee:
                sides[p.payee][p.month >= start].append(log(p.cents))
                spent += p.cents if p.month >= start else 0
        both = [(old, new) for old, new in sides.values() if old and new]
        if min(sum(len(s[side]) for s in both) if both else 0 for side in (0, 1)) < MIN_PURCHASES:
            return None
        weights = [len(old) * len(new) / (len(old) + len(new)) for old, new in both]
        shift = sum(w * (mean(new) - mean(old)) for w, (old, new) in zip(weights, both, strict=True)) / sum(weights)
        freedom = sum(len(old) + len(new) - 2 for old, new in both)
        if freedom <= 0:
            return None
        spread = sum(pvariance(old) * len(old) + pvariance(new) * len(new) for old, new in both) / freedom
        now = spent / (count - start)
        return shift * sqrt(sum(weights) / max(spread, 1e-4)), round(now - now / 2.718281828459045 ** shift)

    return _scan(count, test, "price")
