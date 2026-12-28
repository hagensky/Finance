"""„Mein Plan“: Wo stehe ich, was würde ein guter Berater ändern, und was wird daraus?

Die Reihenfolge ist fest und für jeden nachvollziehbar: Rücklage, teure Schulden, ein Betrag für freie Wünsche, dann Ziele, dann Vermögen.
Empfohlen werden nur Reihenfolgen und Beträge aus den eigenen Zahlen, nie Produkte oder Anbieter. Gespeichert sind nur Antworten und
Entscheidungen, alles andere entsteht bei jedem Aufruf neu.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from statistics import mean

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso
from . import projection
from .amortization import schedule
from .household import Household
from .projection import NEAR_MONTHS, Rules, Start
from .schedule import add_months, month_end, month_start
from .spending import MIN_MONTHS, spent

YEARS = 10
SHOWN = 3  # Mehr Entscheidungen auf einmal nimmt sich niemand vor.
CHECK_MONTHS = 3
MIN_POT_EFFECT = 20_00
MIN_SPARE = 1000_00
FIXED_GOOD, FIXED_TIGHT = 50, 60  # Prozent der Einnahmen
KINDS = ("reserve", "loan", "pot", "spare", "payday")


class PlanError(ValueError):
    pass


# --- Antworten --------------------------------------------------------------------------------------


def answers(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute("SELECT * FROM plan").fetchone()
    return dict(row) if row else None


def advised_months(income_safe: bool, dependants: bool) -> int:
    """Drei bis sechs Monate nötiger Ausgaben: mehr, wenn das Einkommen ausfallen kann oder andere davon leben."""
    return 3 + (0 if income_safe else 2) + (1 if dependants else 0)


def save_answers(conn: sqlite3.Connection, today: date, *, income_safe: bool, dependants: bool, reserve_goal_id: int | None,
                 reserve_cents: int, account_id: int | None, first_goal_id: int | None) -> None:
    """Die Rücklage ist immer ein Sparziel an oberster Stelle. So steht auf der Seite „Sparziele“ dasselbe wie hier."""
    goal = conn.execute("SELECT * FROM goals WHERE id = ?", (reserve_goal_id,)).fetchone() if reserve_goal_id else None
    if reserve_goal_id and goal is None:
        raise PlanError("Dieses Sparziel gibt es nicht mehr.")
    if goal is None:
        forget_deleted_goals(conn)
        reserve_goal_id = conn.execute(
            "INSERT INTO goals(name, amount_cents, account_id, position, created_at) VALUES ('Notgroschen', ?, ?, 1, ?)",
            (reserve_cents, account_id, now_iso())).lastrowid
    else:
        account_id = goal["account_id"]
        conn.execute("UPDATE goals SET amount_cents = ?, target_date = NULL WHERE id = ?", (reserve_cents, reserve_goal_id))
    conn.execute("UPDATE goals SET position = (SELECT MIN(position) FROM goals WHERE account_id = ?) - 1 WHERE id = ?",
                 (account_id, reserve_goal_id))
    if first_goal_id == reserve_goal_id:
        first_goal_id = None
    conn.execute(
        """INSERT INTO plan(id, reserve_goal_id, first_goal_id, income_safe, dependants, created_at, checked_at) VALUES (1, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET reserve_goal_id = excluded.reserve_goal_id, first_goal_id = excluded.first_goal_id,
               income_safe = excluded.income_safe, dependants = excluded.dependants""",
        (reserve_goal_id, first_goal_id, income_safe, dependants, now_iso(), today.isoformat()))


def decide(conn: sqlite3.Connection, kind: str, accepted: bool, amount_cents: int | None) -> None:
    conn.execute("INSERT OR REPLACE INTO plan_decisions(kind, accepted, amount_cents, decided_at) VALUES (?, ?, ?, ?)",
                 (kind, accepted, amount_cents, now_iso()))


def forget_deleted_goals(conn: sqlite3.Connection) -> None:
    """Entscheidungen zu gelöschten Zielen entfernen. SQLite vergibt deren Nummern neu, sie gälten sonst für ein anderes Ziel."""
    conn.execute("DELETE FROM plan_decisions WHERE kind LIKE 'date:%' AND CAST(substr(kind, 6) AS INTEGER) NOT IN (SELECT id FROM goals)")


# --- Rechnen ----------------------------------------------------------------------------------------


class _Plan:
    def __init__(self, conn: sqlite3.Connection, today: date) -> None:
        self.home = home = Household(conn, today)
        self.today = today
        self.answers = answers(conn) or {}
        existing = {f"date:{g['id']}" for g in home.goals["goals"]}
        self.decisions = {r["kind"]: dict(r) for r in conn.execute("SELECT * FROM plan_decisions")
                          if r["kind"] in existing or not r["kind"].startswith("date:")}
        # Übriges Geld einzusetzen ist einmalig. Sammelt sich später wieder etwas an, ist neu zu entscheiden.
        if self.accepted("spare") and self.decisions["spare"]["decided_at"][:10] <= add_months(today, -CHECK_MONTHS).isoformat():
            del self.decisions["spare"]
        self.pot = _Pot(home, self.decisions.get("pot"))
        self.reserve_goal = next((g for g in home.goals["goals"] if g["id"] == self.answers.get("reserve_goal_id")), None)
        self.advised_months = advised_months(self.answers["income_safe"], self.answers["dependants"]) if self.answers else None
        self.advised_cents = home.needed_cents * (self.advised_months or 3)
        self.start = Start(today=today, free_cents=home.free_cents, deposit_cents=home.deposit_cents, loans=home.loans,
                           **home.split(self.answers.get("reserve_goal_id"), self.answers.get("first_goal_id")))
        self.has_depot = any(a["type"] == "depot" and not a["archived"] for a in home.accounts.values())
        rest = self.answers.get("rest_to_depot")
        self.base = Rules(growth_permille=self.answers.get("growth_permille", 30), rest_to_depot=self.has_depot if rest is None else bool(rest))

    # --- Was gilt -----------------------------------------------------------------------------------

    def declined(self, kind: str) -> bool:
        return kind in self.decisions and not self.decisions[kind]["accepted"]

    def accepted(self, kind: str) -> bool:
        return kind in self.decisions and bool(self.decisions[kind]["accepted"])

    @property
    def early_loans(self) -> list:
        return [loan for loan in self.start.loans if loan.early]

    @property
    def spare_cents(self) -> int:
        """Geld auf den Konten, das weder für Notfälle noch für Ziele gedacht ist und über die Ausgaben eines Monats hinausgeht."""
        spare = self.start.cash_cents - self.home.expense_cents
        return spare // 100_00 * 100_00 if spare >= MIN_SPARE else 0

    def steps(self) -> list[tuple[str, Rules]]:
        """Die Regeln nach jedem Schritt, der gilt oder noch offen ist, in der Reihenfolge der Vorschläge."""
        return self._steps(lambda kind: not self.declined(kind))

    def _steps(self, applies) -> list[tuple[str, Rules]]:
        rules, result = self.base, []
        for kind, values in (("loan", {"loans_first": True} if self.early_loans else None),
                             ("pot", {"more_cents": self.pot.effect_cents} if self.pot.effect_cents else None),
                             ("spare", {"spare_cents": self.spare_cents} if self.spare_cents else None)):
            if values and applies(kind):
                rules = replace(rules, **values)
                result.append((kind, rules))
        return result

    @property
    def rules(self) -> Rules:
        steps = self.steps()
        return steps[-1][1] if steps else self.base

    # --- Entscheidungen -----------------------------------------------------------------------------

    def suggestions(self, drift: projection.Result, plan: projection.Result) -> list[dict]:
        """Alles, was zu entscheiden ist, das Dringendste zuerst."""
        found = []
        if self.home.free_cents + self.rules.more_cents < 0:
            found.append({"kind": "balance", "missing_cents": -self.home.free_cents, "after_cents": -self.home.free_cents - self.rules.more_cents})
        target = self.start.reserve_target_cents
        if target < self.home.needed_cents * self.advised_months:
            found.append({"kind": "reserve", "target_cents": target, "advised_cents": self.advised_cents, "advised_months": self.advised_months,
                          "needed_cents": self.home.needed_cents, "goal_id": self.reserve_goal["id"] if self.reserve_goal else None})
        found += [{"kind": kind} | getattr(self, f"_{kind}")(plan) for kind, _ in self.steps()]
        payday = self._payday(plan)
        if payday["amounts"]:
            found.append({"kind": "payday"} | payday)
        for goal in self.start.goals:
            reached = plan.reached.get(goal.id)
            if goal.due and (reached is None or reached > month_end(goal.due)):
                found.append({"kind": f"date:{goal.id}", "goal_id": goal.id, "name": goal.name, "amount_cents": goal.amount_cents,
                              "due": goal.due.isoformat(), "expected": _iso(reached), "drift": _iso(drift.reached.get(goal.id)),
                              "at_due_cents": plan.at_due.get(goal.id, 0)})
        # Was abgelehnt ist, bleibt sichtbar, sonst ließe es sich nicht zurücknehmen.
        known = {f["kind"] for f in found}
        found += [{"kind": kind} for kind in self.decisions if kind not in known and (kind in KINDS or self.declined(kind))]
        found = [f | {"state": self._state(f["kind"]), "chosen_cents": (self.decisions.get(f["kind"]) or {}).get("amount_cents")} for f in found]
        short = self.home.free_cents + (self.pot.effect_cents if self.accepted("pot") else 0) < 0
        return [f for f in found if f["state"] != "open" or self._helps(f, short)]

    @staticmethod
    def _helps(step: dict, short: bool) -> bool:
        """Fehlt jeden Monat Geld, ist es zu früh für alles, was Geld braucht. Ein Kredit ist nur dran, wenn etwas zum Tilgen da ist."""
        if step["kind"] == "loan" and step["saved_cents"] <= 0:
            return False
        return not short or step["kind"] in ("balance", "pot")

    def _state(self, kind: str) -> str:
        return "open" if kind not in self.decisions else "accepted" if self.accepted(kind) else "declined"

    def _loan(self, plan: projection.Result) -> dict:
        # Ohne diesen Schritt bliebe es bei den Raten. Was er bringt, gilt zusammen mit den anderen Schritten.
        before = projection.run(self.start, replace(self.rules, loans_first=False), 12 * YEARS)
        goals = [g for g in self.start.goals if g.saved_cents < g.amount_cents and (g.due is None or g.due > add_months(self.today, NEAR_MONTHS))]
        late = next((g for g in goals if g.id in plan.at_due), None)
        return {"loans": [{"account_id": loan.id, "name": loan.name, "rate_millis": loan.terms.rate_millis} for loan in self.early_loans],
                "saved_cents": before.interest_cents - plan.interest_cents, "before": _iso(before.paid_off), "after": _iso(plan.paid_off),
                "near": [g.name for g in self.start.goals if g not in goals and g.saved_cents < g.amount_cents],
                "goal": {"id": goals[0].id, "name": goals[0].name} if goals else None,
                "late": {"id": late.id, "name": late.name, "due": late.due.isoformat(), "at_due_cents": plan.at_due[late.id]} if late else None}

    def _pot(self, plan: projection.Result) -> dict:
        return {"effect_cents": self.pot.effect_cents, "average_cents": self.home.wishes_cents, "calm_cents": self.pot.calm_cents,
                "calm_months": self.pot.calm_months, "suggested_cents": self.pot.suggested_cents, "limit_cents": self.pot.limit_cents,
                "week_cents": self.pot.limit_cents * 12 // 52, "names": [line.name for line in self.home.wishes[:4]]}

    def _spare(self, plan: projection.Result) -> dict:
        targets = [self._target(target) | {"cents": cents} for target, cents in _first_use(plan)[0].items()]
        return {"amount_cents": self.spare_cents, "buffer_cents": self.home.expense_cents, "targets": targets}

    def _target(self, target: tuple[str, int | None]) -> dict:
        kind, number = target
        goal = next((g for g in self.home.goals["goals"] if kind == "goal" and g["id"] == number), None)
        loan = next((loan for loan in self.start.loans if kind == "loan" and loan.id == number), None)
        reserve = self.reserve_goal if kind == "reserve" else None
        named = goal or reserve
        return {"target": kind, "id": number, "name": named["name"] if named else loan.name if loan else None,
                "account": named["account_name"] if named else None}

    def _payday(self, plan: projection.Result) -> dict:
        """Was am Tag nach dem Gehalt weggehen soll: der Reihe nach, wofür das freie Geld gebraucht wird."""
        phases: list[dict] = []
        full = 0 if self.today == month_end(self.today) else 1  # Der angebrochene Monat taugt nicht als Betrag.
        for day, used in list(zip(plan.days[1:], [_first_use(plan)[1], *plan.used[1:]], strict=True))[full:]:
            if not used:
                continue
            target, _ = max(used.items(), key=lambda item: item[1])
            total = sum(used.values())
            if phases and phases[-1]["key"] == target:
                phases[-1]["cents"] = max(phases[-1]["cents"], total)
            else:
                phases.append({"key": target, "from": day.replace(day=1).isoformat(), "cents": total} | self._target(target))
        amounts = []
        for phase in phases:
            phase.pop("key")
            # Der Dauerauftrag darf nur so hoch sein, wie es das regelmäßige Einkommen hergibt. Sonderzahlungen kommen obendrauf.
            regular = max(0, phase["cents"] - self.home.special_cents)
            amounts.append(phase | {"standing_cents": regular // 5_00 * 5_00})
        day = self.home.salary_day()
        return {"amounts": amounts[:4], "deposit_cents": self.home.deposit_cents, "day": day.isoformat() if day else None,
                "special": self.home.special[:3], "current_cents": self.home.put_away_cents,
                "wanted_cents": self.home.deposit_cents + (amounts[0]["standing_cents"] if amounts else 0),
                "status": self._status(amounts[0]) if amounts else None}

    def _status(self, now: dict) -> str:
        """Ob schon jeden Monat weggeht, was vorgesehen ist, und zwar dorthin, wo es hin soll."""
        home = self.home
        to_depot, standing = now["target"] == "depot", now["standing_cents"]
        placed = home.deposit_cents if to_depot else sum(x.cents for x in (home.extra_repayments if now["target"] == "loan" else home.savings))
        wanted, away = home.deposit_cents + standing, home.put_away_cents
        if away * 10 < wanted * 9:
            return "less"
        if placed * 10 < (wanted if to_depot else standing) * 9:
            return "elsewhere"
        return "more" if away * 10 > wanted * 11 else "running"

    # --- Bestandsaufnahme ---------------------------------------------------------------------------

    def checks(self, drift: projection.Result) -> list[dict]:
        return [self._check_reserve(), self._check_fixed(), self._check_month(drift), self._check_debts(), self._check_goals()]

    def _check_reserve(self) -> dict:
        home, needed = self.home, self.home.needed_cents
        saved = self.start.reserve_cents
        result = {"id": "reserve", "saved_cents": saved, "needed_cents": needed, "advised_months": self.advised_months,
                  "name": self.reserve_goal["name"] if self.reserve_goal else None,
                  "tenths": saved * 10 // needed if needed else None, "lines": [line.as_dict() for line in home.needed if line.cents]}
        if not self.reserve_goal:
            return result | {"level": "open"}
        advised = needed * self.advised_months
        return result | {"level": "good" if saved >= advised else "tight" if saved * 2 >= advised else "bad"}

    def _check_fixed(self) -> dict:
        home = self.home
        fixed = home.contracts_cents + home.rates_cents
        percent = fixed * 100 // home.income_cents if home.income_cents > 0 else None
        level = "open" if percent is None else "good" if percent <= FIXED_GOOD else "tight" if percent <= FIXED_TIGHT else "bad"
        return {"id": "fixed", "level": level, "fixed_cents": fixed, "percent": percent,
                "lines": [line.as_dict() for line in sorted((*home.contracts, *home.rates), key=lambda line: -line.cents)]}

    def _check_month(self, drift: projection.Result) -> dict:
        home = self.home
        left = home.regular_cents - home.expense_cents
        level = ("open" if not home.income_cents else "bad" if home.free_cents < 0 else "watch" if home.free_cents < home.put_away_cents
                 else "tight" if left < home.put_away_cents else "good")
        return {"id": "month", "level": level, "regular_cents": home.regular_cents, "special_cents": home.special_cents, "left_cents": left,
                "free_cents": home.free_cents, "put_away_cents": home.put_away_cents, "special": home.special[:3], "once": home.once,
                "empty_on": _iso(drift.empty_on), "away": [line.as_dict() for line in (*home.deposits, *home.savings, *home.extra_repayments)],
                "lines": [{"name": name, "cents": cents} for name, cents in (
                    ("Regelmäßige Einnahmen", home.regular_cents), ("Verträge", -home.contracts_cents), ("Kreditraten", -home.rates_cents),
                    ("Nötiger Alltag", -home.everyday_cents), ("Freie Wünsche", -home.wishes_cents)) if cents]}

    def _check_debts(self) -> dict:
        home = self.home
        loans = []
        for loan in home.loans:
            plan = schedule(loan.debt_cents, loan.terms, self.today)
            loans.append({"account_id": loan.id, "name": loan.name, "debt_cents": loan.debt_cents, "rate_millis": loan.terms.rate_millis,
                          "payment_cents": loan.terms.payment_cents, "interest_cents": plan.interest_cents, "fixed_until": _iso(loan.terms.fixed_until),
                          "paid_off_on": _iso(plan.rows[-1].date) if plan.paid_off and plan.rows else None, "stuck": plan.stuck_since is not None})
        level = ("bad" if home.overdrawn or any(loan["stuck"] for loan in loans) else "open" if home.unknown_loans or home.unlinked
                 else "watch" if any(loan.early for loan in home.loans) else "good")
        return {"id": "debts", "level": level, "loans": loans, "unknown": [line.as_dict() for line in home.unknown_loans],
                "unlinked": [line.as_dict() for line in home.unlinked],
                "overdrawn": [line.as_dict() for line in home.overdrawn]}

    def _check_goals(self) -> dict:
        found = [g for g in self.home.goals["goals"] if g["id"] != self.answers.get("reserve_goal_id")]
        monthly = sum(max(0, a["monthly_cents"]) for a in self.home.goals["accounts"])
        waiting = [g for g in found if g["missing_cents"]]
        level = ("none" if not found else "bad" if any(g["status"] in ("behind", "overdue") for g in waiting)
                 else "tight" if any(g["expected_date"] is None for g in waiting) else "good")
        planned = self._planned(waiting) if level in ("bad", "tight") else None
        if planned:
            level = "good" if planned["running"] else "watch"
        loan = next((loan for loan in self.early_loans), None)
        return {"id": "goals", "level": level, "planned": planned,
                "needed_cents": sum(g["needed_monthly_cents"] or 0 for g in waiting), "monthly_cents": monthly,
                "names": [g["name"] for g in waiting], "beside_loan": loan.name if loan and any(
                    not g["target_date"] or g["target_date"] > add_months(self.today, NEAR_MONTHS).isoformat() for g in waiting) else None,
                "lines": [{"name": g["name"], "goal_id": g["id"], "missing_cents": g["missing_cents"], "cents": g["needed_monthly_cents"],
                           "due": g["target_date"], "expected": g["expected_date"], "status": g["status"]} for g in found]}

    def _planned(self, waiting: list[dict]) -> dict | None:
        """Ob alle Ziele rechtzeitig erreicht werden, wenn das Beschlossene eintritt. Offene Vorschläge zählen hier nicht."""
        steps = self._steps(self.accepted)
        if not steps and not self.accepted("payday"):
            return None
        course = projection.run(self.start, steps[-1][1] if steps else self.base, 12 * YEARS)
        reached = {g["id"]: course.reached.get(g["id"]) for g in waiting}
        if any(day is None or (g["target_date"] and day > month_end(date.fromisoformat(g["target_date"]))) for g in waiting for day in [reached[g["id"]]]):
            return None
        amounts = self._payday(course)
        return {"running": amounts["status"] in ("running", "more"), "goals": [{"name": g["name"], "reached": _iso(reached[g["id"]])} for g in waiting]}

    # --- Verlauf ------------------------------------------------------------------------------------

    def drift(self, months: int) -> projection.Result:
        accounts = self.home.goals["accounts"]
        expected = {g["id"]: date.fromisoformat(g["expected_date"]) if g["expected_date"] else self.today if not g["missing_cents"] else None
                    for g in self.home.goals["goals"]}
        return projection.drift(self.start, self.base.growth_permille, sum(max(0, a["monthly_cents"]) for a in accounts), expected, months)

    def course(self, result: projection.Result, more_cents: int) -> dict:
        income = self.home.income_cents
        return {"wealth": result.wealth, "interest_cents": result.interest_cents, "paid_off": _iso(result.paid_off),
                "goals": {g.id: _iso(result.reached.get(g.id)) for g in self.start.goals},
                "future_cents": self.home.free_cents + more_cents,
                "future_percent": round((self.home.free_cents + more_cents) * 100 / income) if income > 0 else None}

    def retirement(self) -> dict | None:
        """Wie lange das Geld reicht, wenn ab einem Jahr nicht mehr gearbeitet wird."""
        year = self.answers.get("stop_year")
        if not year or year <= self.today.year:
            return None
        months = (year - self.today.year) * 12 - self.today.month
        spending = self.home.expense_cents - self.home.rates_cents
        result = {"year": year, "pension_cents": self.answers["pension_cents"]}
        for name, course, more in (("drift", self.drift(months), 0), ("plan", projection.run(self.start, self.rules, months), self.rules.more_cents)):
            need = spending - more - self.answers["pension_cents"]
            lasts = projection.lasts(course.cash_cents, course.depot_cents, need, self.base.growth_permille, course.loans)
            result[name] = {"wealth_cents": course.wealth[-1], "debt_cents": sum(loan.debt_cents for loan in course.loans),
                            "monthly_cents": max(0, need), "years": lasts // 12 if lasts is not None else None}
        return result


def _first_use(course: projection.Result) -> tuple[dict, dict]:
    """Wofür der erste Zeitraum verwendet wird, getrennt nach einmal übrigem Geld vom Konto und dem, was der Monat selbst übrig lässt."""
    once, monthly, left = {}, {}, course.spare_cents
    for target, cents in course.used[0].items():
        part = min(cents, left)
        left -= part
        if part:
            once[target] = part
        if cents > part:
            monthly[target] = cents - part
    return once, monthly


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day else None


class _Pot:
    """Ein einziger Betrag im Monat für alles, worauf sich verzichten ließe."""

    def __init__(self, home: Household, decision: dict | None) -> None:
        self.home = home
        facts = home.facts
        self.by_month = home.wishes_by_month()
        months = [m.isoformat()[:7] for m in facts.months[-12:]]
        self.history = [{"month": m, "cents": spent(self.by_month.get(m, []))} for m in months]
        calm = sorted(h["cents"] for h in self.history)[:max(1, len(self.history) // 2)]
        self.calm_cents, self.calm_months = round(mean(calm)) if calm else 0, len(calm)
        self.suggested_cents = self._suggest()
        self.decision = decision if decision and decision["accepted"] and decision["amount_cents"] is not None else None
        self.limit_cents = self.decision["amount_cents"] if self.decision else self.suggested_cents
        effect = home.wishes_cents - self.limit_cents
        self.effect_cents = effect if effect >= MIN_POT_EFFECT or self.decision and effect > 0 else 0

    def _suggest(self) -> int:
        step = 10_00 if self.calm_cents < 1000_00 else 50_00
        amount = -(-self.calm_cents // step) * step
        # Reicht das Geld im Monat nicht, muss der Topf kleiner sein, damit es aufgeht.
        most = (self.home.wishes_cents + self.home.free_cents) // step * step
        return most if 0 < most < amount else amount

    def view(self, today: date) -> dict:
        """Stand im laufenden Monat und in dieser Woche."""
        month = today.isoformat()[:7]
        purchases = [p for p in self.by_month.get(month, []) if p["booking_date"] <= today.isoformat()]
        first = max(today - timedelta(days=today.weekday()), month_start(today))
        last = min(today + timedelta(days=6 - today.weekday()), month_end(today))
        before = spent([p for p in purchases if p["booking_date"] < first.isoformat()])
        remaining = max(0, self.limit_cents - before)
        allowance = remaining * ((last - first).days + 1) // ((month_end(today) - first).days + 1)
        since = self.decision["decided_at"][:7] if self.decision else None
        kept = [h for h in self.history if since and h["month"] > since]
        latest = self.home.conn.execute("SELECT MAX(booking_date) FROM transactions WHERE booking_date <= ?", (today.isoformat(),)).fetchone()[0]
        return {"limit_cents": self.limit_cents, "spent_cents": spent(purchases), "month": month, "week_from": first.isoformat(), "week_to": last.isoformat(),
                "week_cents": allowance, "week_spent_cents": spent(purchases) - before, "month_end": month_end(today).isoformat(),
                "active": self.decision is not None, "history": self.history, "kept_count": sum(h["cents"] <= self.limit_cents for h in kept),
                "month_count": len(kept), "latest": latest}

    def purchases(self, today: date) -> list[dict]:
        """Was im laufenden und im letzten Monat zählt oder ausdrücklich nicht zählt."""
        start = add_months(month_start(today), -1).isoformat()
        facts = self.home.facts
        counted = [p for month in self.by_month.values() for p in month if start <= p["booking_date"] <= today.isoformat()]
        skipped = [p for p in facts.spending if p["tx_id"] in self.home.excluded and start <= p["booking_date"]]
        names = {i: c["name"] for i, c in facts.categories.items()}
        return [{"id": p["tx_id"], "date": p["booking_date"], "name": p["counterparty"], "category": names.get(p["category_id"]), "cents": p["cents"],
                 "counts": p["tx_id"] not in self.home.excluded}
                for p in sorted(counted + skipped, key=lambda p: (p["booking_date"], p["cents"]), reverse=True)]


# --- Für die Oberfläche -----------------------------------------------------------------------------


def overview(conn: sqlite3.Connection, today: date) -> dict:
    plan = _Plan(conn, today)
    home, available = plan.home, len(plan.home.facts.months)
    result = {"ready": available >= MIN_MONTHS and home.income_cents > 0, "months_available": available, "min_months": MIN_MONTHS,
              "answers": plan.answers or None, "goals": [{"id": g["id"], "name": g["name"], "amount_cents": g["amount_cents"], "saved_cents": g["saved_cents"],
                                                          "account_id": g["account_id"]} for g in home.goals["goals"]]}
    if not result["ready"]:
        return result
    months = 12 * YEARS
    drift = plan.drift(months)
    wealth, debt = home.wealth_on(today)
    result |= {
        "window": home.facts.window, "wealth_cents": wealth, "debt_cents": debt, "has_depot": plan.has_depot,
        "month": {"income_cents": home.income_cents, "regular_cents": home.regular_cents, "special_cents": home.special_cents,
                  "expense_cents": home.expense_cents, "contracts_cents": home.contracts_cents, "rates_cents": home.rates_cents,
                  "everyday_cents": home.everyday_cents, "wishes_cents": home.wishes_cents, "free_cents": home.free_cents},
        "advice": {"needed_cents": home.needed_cents, "months": {f"{int(safe)}{int(others)}": advised_months(safe, others)
                                                                for safe in (True, False) for others in (True, False)}},
        "checks": plan.checks(drift)}
    if not plan.answers:
        return result
    course = projection.run(plan.start, plan.rules, months)
    suggestions = plan.suggestions(drift, course)
    waiting = [s for s in suggestions if s["state"] == "open"]
    return result | {
        "open": waiting[:SHOWN], "more": max(0, len(waiting) - SHOWN), "decided": [s for s in suggestions if s["state"] != "open"],
        "days": [day.isoformat() for day in course.days], "drift": plan.course(drift, 0), "plan": plan.course(course, plan.rules.more_cents),
        "assumptions": {"growth_permille": plan.base.growth_permille, "rest_to_depot": plan.base.rest_to_depot,
                        "stop_year": plan.answers["stop_year"], "pension_cents": plan.answers["pension_cents"]},
        "loans": [loan.name for loan in plan.start.loans], "goal_names": {g.id: g.name for g in plan.start.goals},
        "goal_amounts": {g.id: g.amount_cents for g in plan.start.goals},
        "retirement": plan.retirement(), "pot": plan.pot.view(today) | {"purchases": plan.pot.purchases(today)} if not plan.declined("pot") else None,
        "review": _review(plan)}


def _review(plan: _Plan) -> dict | None:
    """Was sich seit dem letzten Blick getan hat, einmal im Vierteljahr."""
    since = date.fromisoformat(plan.answers["checked_at"])
    if add_months(since, CHECK_MONTHS) > plan.today:
        return None
    before, now = plan.home.wealth_on(since), plan.home.wealth_on(plan.today)
    pot = plan.pot.view(plan.today)
    facts, start = plan.home.facts, month_start(since)
    rising = [facts.categories[i]["name"] for i, found in facts.trends.items()
              if i and found and found[0].cents > 0 and facts.history([p for p in facts.spending if p["category_id"] == i])[0][found[0].start] >= start]
    return {"since": since.isoformat(), "wealth_before_cents": before[0], "wealth_cents": now[0], "debt_before_cents": before[1], "debt_cents": now[1],
            "kept_count": pot["kept_count"], "month_count": pot["month_count"], "rising": rising}


def week(conn: sqlite3.Connection, today: date) -> dict:
    """Für die Übersicht: was diese Woche noch frei ist. Nur, wenn der Benutzer einen Betrag beschlossen hat."""
    saved = answers(conn)
    decision = conn.execute("SELECT * FROM plan_decisions WHERE kind = 'pot' AND accepted = 1 AND amount_cents IS NOT NULL").fetchone()
    due = bool(saved) and add_months(date.fromisoformat(saved["checked_at"]), CHECK_MONTHS) <= today
    if not saved or decision is None:
        return {"active": False, "set_up": bool(saved), "review_due": due}
    view = _Pot(Household(conn, today), dict(decision)).view(today)
    view.pop("history")
    return view | {"set_up": True, "review_due": due}


def preview(conn: sqlite3.Connection, today: date, goal_id: int, amount_cents: int) -> dict:
    """Wann ein Ziel mit einem anderen Betrag erreicht wäre."""
    plan = _Plan(conn, today)
    if goal_id not in {g.id for g in plan.start.goals}:
        raise PlanError("Dieses Sparziel gibt es nicht mehr.")
    course = projection.run(projection.with_amount(plan.start, goal_id, amount_cents), plan.rules, 12 * 30)
    return {"expected": _iso(course.reached.get(goal_id))}
