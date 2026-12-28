"""Vermögen Monat für Monat weitergerechnet, ohne Datenbank.

Einnahmen und Ausgaben bleiben, wie sie sind. Was übrig bleibt, bekommt der Reihe nach eine Aufgabe: Konto ausgleichen, Rücklage füllen,
Ziele der nächsten zwölf Monate, auf Wunsch Kredite, übrige Ziele, danach das Depot. Erreichte Ziele werden gekauft, sobald ihr Termin da ist.
Das Konto bringt keine Zinsen.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date

from .amortization import Terms, monthly_interest, payment_dates
from .schedule import add_months, month_end, month_start

NEAR_MONTHS = 12
MAX_MONTHS = 60 * 12
MIN_LOAN_RATE = 1_000  # tausendstel Prozent. Darunter bringt schnelleres Tilgen fast nichts.


@dataclass(frozen=True)
class Loan:
    id: int
    name: str
    debt_cents: int
    terms: Terms

    @property
    def early(self) -> bool:
        """Ob sich vorzeitiges Zurückzahlen lohnt. Während einer Zinsbindung ist es meist nur begrenzt erlaubt."""
        return self.terms.fixed_until is None and self.terms.rate_millis >= MIN_LOAN_RATE


@dataclass(frozen=True)
class Goal:
    id: int
    name: str
    amount_cents: int
    saved_cents: int
    due: date | None = None


@dataclass(frozen=True)
class Start:
    today: date
    free_cents: int  # bleibt im Monat nach allen Ausgaben und Raten übrig
    deposit_cents: int = 0  # davon gehen monatlich ins Depot
    cash_cents: int = 0  # auf Konten, ohne Rücklage und Gespartes für Ziele
    reserve_cents: int = 0
    reserve_target_cents: int = 0
    depot_cents: int = 0
    other_cents: int = 0  # bleibt unverändert
    loans: tuple[Loan, ...] = ()
    goals: tuple[Goal, ...] = ()  # das wichtigste zuerst


@dataclass(frozen=True)
class Rules:
    growth_permille: int = 0
    rest_to_depot: bool = False
    loans_first: bool = False
    more_cents: int = 0  # zusätzlich frei im Monat
    spare_cents: int = 0  # liegt ohne Aufgabe auf dem Konto und wird gleich eingesetzt


@dataclass
class Result:
    days: list[date] = field(default_factory=list)
    wealth: list[int] = field(default_factory=list)
    interest_cents: int = 0
    paid_off: date | None = None  # letzte Rate des letzten Kredits
    reached: dict[int, date] = field(default_factory=dict)  # Ziel → Monat, in dem das Geld beisammen ist
    at_due: dict[int, int] = field(default_factory=dict)  # Ziel → Erspartes am Termin, wenn es dann nicht reicht
    used: list[dict] = field(default_factory=list)  # je Monat: wofür das freie Geld verwendet wurde
    empty_on: date | None = None  # ab hier reicht das Geld auf dem Konto nicht mehr
    spare_cents: int = 0  # davon im ersten Zeitraum: was schon vorher ohne Aufgabe auf dem Konto lag
    cash_cents: int = 0  # am Ende, mit Rücklage und Gespartem
    depot_cents: int = 0
    loans: tuple[Loan, ...] = ()  # am Ende noch offen, mit der Restschuld von dann


class _Money:
    """Kredite und Depot, die in beiden Rechnungen gleich laufen."""

    def __init__(self, start: Start, rules: Rules, result: Result) -> None:
        self.start, self.result = start, result
        self.debts = [loan.debt_cents for loan in start.loans]
        self.depot = start.depot_cents
        self.factor = (1 + rules.growth_permille / 1000) ** (1 / 12) - 1

    def grow(self, days: int, of: int) -> None:
        self.depot += round(max(0, self.depot) * self.factor * days / of)

    def pay_rates(self, after: date, until: date) -> int:
        """Fällige Raten zahlen. Liefert, was gegenüber der vollen Rate frei wird, weil ein Kredit bezahlt ist."""
        freed = 0
        for index, loan in enumerate(self.start.loans):
            for day in payment_dates(after, until, loan.terms.payment_day):
                interest = monthly_interest(self.debts[index], loan.terms.rate_millis)
                paid = min(loan.terms.payment_cents, self.debts[index] + interest)
                freed += loan.terms.payment_cents - paid
                self.repay(index, paid - interest, day)
                self.result.interest_cents += interest
        return freed

    def repay(self, index: int, cents: int, day: date) -> None:
        owed = sum(self.debts)
        self.debts[index] -= cents
        if owed and not sum(self.debts):
            self.result.paid_off = day

    def finish(self, cash_cents: int) -> Result:
        self.result.cash_cents, self.result.depot_cents = cash_cents, self.depot
        self.result.loans = tuple(replace(loan, debt_cents=debt) for loan, debt in zip(self.start.loans, self.debts, strict=True) if debt > 0)
        return self.result


def _periods(today: date, months: int):
    """Rest des laufenden Monats und danach volle Monate: (Tag davor, letzter Tag, Tage, Tage des ganzen Monats)."""
    last = month_end(today)
    if today < last:
        yield today, last, (last - today).days, last.day
    for offset in range(1, months + 1):
        end = month_end(add_months(month_start(today), offset))
        yield last, end, end.day, end.day
        last = end


def run(start: Start, rules: Rules, months: int) -> Result:
    """Alles, was übrig bleibt, bekommt eine Aufgabe."""
    result = Result([start.today], [_wealth(start)])
    money = _Money(start, rules, result)
    spare = result.spare_cents = min(rules.spare_cents, max(0, start.cash_cents))
    cash, reserve = start.cash_cents - spare, start.reserve_cents
    saved = {g.id: g.saved_cents for g in start.goals}
    open_goals = list(start.goals)
    soon = add_months(start.today, NEAR_MONTHS)
    near = sorted((g for g in open_goals if g.due and g.due <= soon), key=lambda g: g.due)
    order = near + [g for g in open_goals if g not in near]
    by_rate = sorted(range(len(start.loans)), key=lambda i: -start.loans[i].terms.rate_millis)

    for before, last, days, of in _periods(start.today, months):
        money.grow(days, of)
        left = (start.free_cents + rules.more_cents) * days // of + money.pay_rates(before, last)
        deposit = min(start.deposit_cents * days // of, max(0, left))
        money.depot += deposit
        left += spare - deposit
        spare = 0
        used: dict = defaultdict(int)
        if left < 0:
            cash, left = cash + left, 0

        def give(target: tuple, wanted: int, used=used) -> int:
            nonlocal left
            part = max(0, min(left, wanted))
            if part:
                left -= part
                used[target] += part
            return part

        cash += give(("cash", None), -cash)
        reserve += give(("reserve", None), start.reserve_target_cents - reserve)
        for goal in near:
            if goal in open_goals:
                saved[goal.id] += give(("goal", goal.id), goal.amount_cents - saved[goal.id])
        if rules.loans_first:
            for index in by_rate:
                if start.loans[index].early:
                    money.repay(index, give(("loan", start.loans[index].id), money.debts[index]), last)
        for goal in order:
            if goal in open_goals:
                saved[goal.id] += give(("goal", goal.id), goal.amount_cents - saved[goal.id])
        rest = give(("depot" if rules.rest_to_depot else "rest", None), left)
        if rules.rest_to_depot:
            money.depot += rest
        else:
            cash += rest

        for goal in list(open_goals):
            if saved[goal.id] >= goal.amount_cents:
                result.reached.setdefault(goal.id, last)
            if goal.due and goal.due <= last and goal.id not in result.reached:
                result.at_due.setdefault(goal.id, saved[goal.id])
            if goal.id in result.reached and (goal.due is None or goal.due <= last):
                open_goals.remove(goal)  # gekauft
                saved[goal.id] = 0
        if cash < 0 and result.empty_on is None and start.cash_cents >= 0:
            result.empty_on = last
        result.used.append(dict(used))
        result.days.append(last)
        result.wealth.append(cash + reserve + sum(saved.values()) + money.depot + start.other_cents - sum(money.debts))
    return money.finish(cash + reserve + sum(saved.values()))


def drift(start: Start, growth_permille: int, saving_cents: int, expected: dict[int, date | None], months: int) -> Result:
    """So weiter wie bisher: gleiche Sparraten, keine Sondertilgung.

    `saving_cents` geht monatlich auf die Sparkonten. `expected` nennt für jedes Ziel den Tag, an dem es nach der Seite „Sparziele“
    erreicht ist, damit hier nichts anderes steht als dort.
    """
    result = Result([start.today], [_wealth(start)], reached={i: day for i, day in expected.items() if day})
    money = _Money(start, Rules(growth_permille), result)
    # Zusammen gerechnet: Beim Vermögen ist gleich, auf welchem Konto das Geld liegt. Das laufende Konto wird nur auf Ebbe geprüft.
    total, running = start.cash_cents + start.reserve_cents + sum(g.saved_cents for g in start.goals), start.cash_cents
    waiting = list(start.goals)
    for before, last, days, of in _periods(start.today, months):
        money.grow(days, of)
        left = start.free_cents * days // of + money.pay_rates(before, last)
        deposit = start.deposit_cents * days // of
        money.depot += deposit
        total += left - deposit
        running += left - deposit - saving_cents * days // of
        for goal in list(waiting):
            if start.free_cents < 0 and (running < 0 or result.empty_on) and result.reached.get(goal.id, date.min) > last:
                # Ohne Überschuss kommt nach dem letzten Euro nichts mehr dazu, auch wenn der Dauerauftrag bisher lief.
                result.reached.pop(goal.id, None)
            elif goal.id in result.reached and max(result.reached[goal.id], goal.due or date.min) <= last:
                waiting.remove(goal)
                total -= goal.amount_cents
        if running < 0 and result.empty_on is None and start.cash_cents >= 0:
            result.empty_on = last
        result.days.append(last)
        result.wealth.append(total + money.depot + start.other_cents - sum(money.debts))
    return money.finish(total)


def _wealth(start: Start) -> int:
    return (start.cash_cents + start.reserve_cents + sum(g.saved_cents for g in start.goals) + start.depot_cents + start.other_cents
            - sum(loan.debt_cents for loan in start.loans))


def lasts(cash_cents: int, depot_cents: int, monthly_cents: int, growth_permille: int, loans: tuple[Loan, ...] = ()) -> int | None:
    """Volle Monate, die das Geld bei dieser Entnahme reicht. None: länger als sechzig Jahre.

    Die Raten noch offener Kredite kommen dazu, bis sie bezahlt sind. Eine negative Entnahme heißt, dass jeden Monat etwas übrig bleibt.
    """
    factor = (1 + growth_permille / 1000) ** (1 / 12) - 1
    debts = [loan.debt_cents for loan in loans]
    depot_cents += min(0, cash_cents)  # Ein Minus auf den Konten ist zuerst auszugleichen.
    cash_cents = max(0, cash_cents)
    for month in range(MAX_MONTHS):
        if monthly_cents <= 0 and not any(debts):
            return None
        needed = monthly_cents
        for index, loan in enumerate(loans):
            owed = debts[index] + monthly_interest(debts[index], loan.terms.rate_millis)
            paid = min(loan.terms.payment_cents, owed)
            debts[index] = owed - paid
            needed += paid
        depot_cents += round(max(0, depot_cents) * factor)
        from_cash = min(needed, cash_cents)
        cash_cents -= from_cash
        depot_cents -= needed - from_cash
        if depot_cents < 0:
            return month
    return None


def with_amount(start: Start, goal_id: int, amount_cents: int) -> Start:
    """Dasselbe mit einem anderen Betrag für ein Ziel. Was dafür schon zu viel gespart ist, wird frei."""
    changed = tuple(replace(g, amount_cents=amount_cents, saved_cents=min(g.saved_cents, amount_cents)) if g.id == goal_id else g
                    for g in start.goals)
    freed = sum(g.saved_cents for g in start.goals) - sum(g.saved_cents for g in changed)
    return replace(start, goals=changed, cash_cents=start.cash_cents + freed)
