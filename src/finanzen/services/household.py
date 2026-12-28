"""Wo ein Haushalt steht: ein typischer Monat nach vorn gerechnet, dazu Geld, Schulden und Ziele.

Verträge zählen mit ihrem heutigen Preis, alles andere mit dem Durchschnitt der letzten vollen Monate. Sehr große
Beträge, die nur einmal vorkamen, zählen nicht mit, die Oberfläche nennt sie.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

from sqlcipher3 import dbapi2 as sqlite3

from . import goals, variable
from .amortization import Terms
from .ledger import load_ledgers
from .projection import Goal, Loan
from .spending import Facts, by, need_of, per_year, yearly_cost

SAME_RATE_PERCENT = 10  # So weit darf eine Abbuchung von der eingetragenen Rate abweichen, etwa wegen einer Versicherung.
BONUS_PERCENT = 130


@dataclass(frozen=True)
class Line:
    name: str
    cents: int
    recurring_id: int | None = None
    category_id: int | None = None
    account_id: int | None = None
    day: str | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in vars(self).items() if v is not None}


def _total(lines: list[Line]) -> int:
    return sum(line.cents for line in lines)


class Household:
    def __init__(self, conn: sqlite3.Connection, today: date) -> None:
        self.conn, self.today = conn, today
        self.facts = Facts(conn, today)
        # Aus einem Sparziel bezahlt: Das Geld dafür ist schon zurückgelegt und fehlt nicht im Monat.
        self.excluded = {r[0] for r in conn.execute("SELECT transaction_id FROM pot_exclusions")}
        # Geld für ein Ziel zählt auch dann, wenn das Konto dazu stillgelegt ist.
        self.accounts = {r["id"]: r for r in conn.execute("SELECT * FROM accounts WHERE archived = 0 OR id IN (SELECT account_id FROM goals)")}
        balances = {i: ledger.balance(today) for i, ledger in load_ledgers(conn, list(self.accounts)).items()}
        self.goals = goals.overview(conn, today)
        # Was nicht zum Vermögen zählt, bleibt auch hier außen vor, es sei denn, dort wird auf ein Ziel gespart.
        counted = {i for i, a in self.accounts.items() if a["include_in_total"]} | {a["account_id"] for a in self.goals["accounts"]}
        self.balances = {i: cents for i, cents in balances.items() if i in counted}
        self._loans()
        self._month()
        self._put_away()

    def _of(self, *types: str) -> list[int]:
        return [i for i in self.balances if self.accounts[i]["type"] in types]

    def _running(self) -> list[dict]:
        return [c for c in self.facts.contracts if c["interval"] != "once" and c["status"] in ("active", "suggested") and not c["mirror"]]

    # --- Schulden -----------------------------------------------------------------------------------

    def _loans(self) -> None:
        terms = {r["account_id"]: Terms.from_row(r) for r in self.conn.execute("SELECT * FROM loans")}
        owing = [i for i in self._of("loan") if self.balances[i] < 0]
        self.loans = tuple(Loan(i, self.accounts[i]["name"], -self.balances[i], terms[i]) for i in owing if i in terms)
        self.unknown_loans = [Line(self.accounts[i]["name"], -self.balances[i], account_id=i) for i in owing if i not in terms]
        self.overdrawn = [Line(self.accounts[i]["name"], -self.balances[i], account_id=i) for i in self._of("giro") if self.balances[i] < 0]
        self.debt_cents = sum(loan.debt_cents for loan in self.loans) + _total(self.unknown_loans)
        # Die Rate steht oft auch unter den Verträgen. Sie darf nicht doppelt zählen.
        self.rate_contracts: set[int] = set()
        slug = {c["id"] for c in self.facts.categories.values() if c["slug"] == "loan"}
        mortgage = {c["id"] for c in self.facts.categories.values() if c["slug"] == "mortgage"}
        for loan in self.loans:
            rate = loan.terms.payment_cents
            options = [c for c in self._running() if c["amount_cents"] < 0 and c["id"] not in self.rate_contracts and (
                c["counter_account_id"] == loan.id or -c["amount_cents"] == rate
                or c["category_id"] in slug and abs(-c["amount_cents"] - rate) * 100 <= rate * SAME_RATE_PERCENT)]
            if options:
                best = min(options, key=lambda c: (c["counter_account_id"] != loan.id, abs(-c["amount_cents"] - rate)))
                self.rate_contracts.add(best["id"])
        # Raten, zu denen es kein Kreditkonto gibt. Ohne Restschuld und Zinssatz lässt sich damit nicht rechnen.
        self.unlinked = [] if self.unknown_loans else [
            Line(c["name"], -c["monthly_cents"], c["id"]) for c in self._running()
            if c["amount_cents"] < 0 and c["id"] not in self.rate_contracts and c["category_id"] in (mortgage if owing else mortgage | slug)]
        # Was sonst noch an Kredite geht, ist freiwillig und damit Zukunft, solange alle Raten bekannt sind.
        self._extra = slug if self.loans and not self.unknown_loans else set()

    # --- Einnahmen und Ausgaben ---------------------------------------------------------------------

    def _month(self) -> None:
        facts = self.facts
        self.income = [Line(c["name"], c["monthly_cents"], c["id"], day=c["next_date"]) for c in self._running()
                       if c["amount_cents"] > 0 and c["category_kind"] != "transfer" and c["counter_account_id"] is None]
        self.regular_cents = _total(self.income)
        self.once: list[dict] = []
        self.special = self._special_income()
        contracts = [c for c in facts.running if c["id"] not in self.rate_contracts and c["category_id"] not in self._extra]
        self.contracts = [Line(c["name"], round(yearly_cost(c) / 12), c["id"]) for c in sorted(contracts, key=lambda c: -yearly_cost(c))]
        needed_contracts = [c for c in contracts if need_of(facts, c["category_id"]) != "optional"]
        self.rates = [Line(loan.name, loan.terms.payment_cents, account_id=loan.id) for loan in self.loans]

        everyday, wishes = [], []
        for category_id, purchases in by([p for p in facts.spending if p["tx_id"] not in self.excluded], "category_id").items():
            if category_id in self._extra:
                continue
            name = self._category(category_id)
            usual = [p for p in purchases if not self._only_once(p["cents"], [q["cents"] for q in purchases])]
            self.once += [{"name": p["counterparty"] or name, "cents": -p["cents"], "month": p["booking_date"][:7]}
                          for p in facts.recent(purchases, facts.window) if p not in usual]
            line = Line(name, round(facts.yearly(usual) / 12), category_id=category_id)
            if line.cents:
                (wishes if need_of(facts, category_id) == "optional" else everyday).append(line)
        self.everyday, self.wishes = (sorted(lines, key=lambda line: -line.cents) for lines in (everyday, wishes))

        self.special_cents = round(sum(s["cents"] for s in self.special) / 12)
        self.income_cents = self.regular_cents + self.special_cents
        self.contracts_cents, self.rates_cents = _total(self.contracts), _total(self.rates)
        self.everyday_cents, self.wishes_cents = _total(self.everyday), _total(self.wishes)
        self.expense_cents = self.contracts_cents + self.rates_cents + self.everyday_cents + self.wishes_cents
        self.free_cents = self.income_cents - self.expense_cents
        self.needed = [Line("Nötige Verträge", sum(round(yearly_cost(c) / 12) for c in needed_contracts)), *self.rates,
                       Line("Nötiger Alltag", self.everyday_cents)]
        self.needed_cents = _total(self.needed)

    def _category(self, category_id: int | None) -> str:
        return self.facts.categories[category_id]["name"] if category_id else "Ohne Kategorie"

    def _only_once(self, cents: int, same_category: list[int]) -> bool:
        """Mehr als eine Monatseinnahme und ohne Gegenstück in zwei Jahren, etwa ein Autokauf oder ein Erbe.

        In einen typischen Monat gehört so etwas nicht, sonst wiederholte es sich in der Rechnung jedes Jahr.
        """
        return 0 < self.regular_cents < cents and sum(2 * other >= cents for other in same_category) == 1

    def _special_income(self) -> list[dict]:
        """Einnahmen außerhalb der laufenden Verträge auf ein Jahr gerechnet, etwa Weihnachtsgeld und Steuererstattung."""
        facts = self.facts
        if not facts.window:
            return []
        accounts = [i for i in facts.covered if i in self.accounts]
        found = [e for e in variable.entries(self.conn, accounts, facts.ago(24), facts.this_month) if e["kind"] == "income" and e["recurring_id"] is None
                 ] if accounts else []
        result = self._bonuses()
        for category_id, entries in by(found, "category_id").items():
            name, cents, months = self._category(category_id), 0, set()
            for entry in entries:
                covered, month = min(12, facts.covered[entry["account_id"]]), entry["booking_date"][:7]
                if entry["booking_date"] < facts.ago(covered).isoformat():
                    continue
                if self._only_once(entry["amount_cents"], [e["amount_cents"] for e in entries]):
                    self.once.append({"name": entry["counterparty"] or name, "cents": entry["amount_cents"], "month": month})
                    continue
                cents += per_year(entry["amount_cents"], covered)
                months.add(month)
            result.append({"name": name, "category_id": category_id, "cents": cents, "months": sorted(months) if len(months) <= 2 else []})
        return sorted((r for r in result if r["cents"] > 0), key=lambda r: -r["cents"])

    def _bonuses(self) -> list[dict]:
        """Monate, in denen ein Arbeitgeber deutlich mehr überwiesen hat als sonst. Die Zahlung steckt im Gehalt, nicht daneben."""
        facts, result = self.facts, []
        for line in self.income:
            months: dict[str, int] = defaultdict(int)
            for row in self.conn.execute("SELECT booking_date, amount_cents FROM transactions WHERE recurring_id = ? AND booking_date >= ? AND booking_date < ?",
                                         (line.recurring_id, facts.ago(facts.window).isoformat(), facts.this_month.isoformat())):
                months[row["booking_date"][:7]] += row["amount_cents"]
            if len(months) < 6:
                continue
            usual = round(median(months.values()))
            extra = {m: cents - usual for m, cents in months.items() if cents * 100 > usual * BONUS_PERCENT}
            # Bei schwankendem Lohn gleichen schwache Monate starke aus.
            cents = min(sum(extra.values()), sum(months.values()) - usual * len(months)) if len(extra) <= 3 else 0
            if cents > 0:
                result.append({"name": line.name, "recurring_id": line.recurring_id, "bonus": True, "cents": per_year(cents, facts.window), "months": sorted(extra)})
        return result

    # --- Was zurückgelegt wird ----------------------------------------------------------------------

    def _put_away(self) -> None:
        """Daueraufträge auf Sparkonten und ins Depot, dazu was sonst regelmäßig dorthin geht."""
        everyday = set(variable.forecast_accounts(self.conn))
        saving = {c["id"] for c in self.facts.categories.values() if c["slug"] == "saving"}
        depots = set(self._of("depot"))
        self.deposits, self.savings, self.extra_repayments = [], [], []
        for c in self._running():
            target = c["counter_account_id"]
            if c["amount_cents"] >= 0 or c["id"] in self.rate_contracts or target in everyday:
                continue
            line = Line(c["name"], -c["monthly_cents"], c["id"], account_id=target, day=c["next_date"])
            if target in depots or target is None and c["category_id"] in saving and depots:
                self.deposits.append(line)
            elif c["category_id"] in self._extra or target in {loan.id for loan in self.loans}:
                self.extra_repayments.append(line)
            elif target is not None or c["category_id"] in saving:
                self.savings.append(line)
        window = self.facts.window
        if window and everyday:
            others = {i for i, a in self.accounts.items() if a["type"] in ("savings", "depot", "other")} - everyday
            moved = -sum(e["amount_cents"] for e in variable.entries(self.conn, list(everyday), self.facts.ago(window), self.facts.this_month)
                         if e["recurring_id"] is None and e["kind"] == "transfer" and (e["peer_account_id"] in others or e["category_id"] in saving))
            if moved // window >= 10_00:
                self.savings.append(Line("Einzelne Überweisungen im Schnitt", moved // window))
        self.deposit_cents = _total(self.deposits)
        self.put_away_cents = self.deposit_cents + _total(self.savings) + _total(self.extra_repayments)

    # --- Vermögen und Ziele -------------------------------------------------------------------------

    def split(self, reserve_goal_id: int | None, first_goal_id: int | None) -> dict:
        """Vermögen nach Aufgabe: Rücklage, Gespartes je Ziel, Depot und was sonst auf den Konten liegt."""
        found = {g["id"]: g for g in self.goals["goals"]}
        saved: dict[int, int] = defaultdict(int)
        for g in found.values():
            saved[g["account_id"]] += g["saved_cents"]

        def unassigned(*types: str) -> int:
            return sum(self.balances[i] - saved[i] for i in self._of(*types))

        others = [g for g in found.values() if g["id"] != reserve_goal_id]
        others.sort(key=lambda g: (g["id"] != first_goal_id, g["target_date"] or "9999", g["id"]))
        reserve = found.get(reserve_goal_id)
        return {
            "cash_cents": unassigned("giro", "savings", "credit_card", "cash"),
            "reserve_cents": reserve["saved_cents"] if reserve else 0,
            "reserve_target_cents": reserve["amount_cents"] if reserve else 0,
            "depot_cents": unassigned("depot"),
            "other_cents": unassigned("other") - _total(self.unknown_loans),
            "goals": tuple(Goal(g["id"], g["name"], g["amount_cents"], g["saved_cents"],
                                date.fromisoformat(g["target_date"]) if g["target_date"] else None) for g in others)}

    def wealth_on(self, day: date) -> tuple[int, int]:
        """Vermögen und Schulden an einem Tag."""
        balances = {i: ledger.balance(day) for i, ledger in load_ledgers(self.conn, list(self.balances)).items()}
        return sum(balances.values()), -sum(min(0, balances[i]) for i in self._of("loan"))

    def salary_day(self) -> date | None:
        """Tag nach der nächsten größten regelmäßigen Einnahme."""
        salary = max((line for line in self.income if line.day), key=lambda line: line.cents, default=None)
        return date.fromisoformat(salary.day) + timedelta(days=1) if salary else None

    def wishes_by_month(self) -> dict[str, list[dict]]:
        """Käufe für freie Wünsche je Monat, ohne Verträge und ohne das, was nicht zählen soll."""
        result: dict[str, list[dict]] = {}
        for purchase in self.facts.spending:
            if purchase["tx_id"] not in self.excluded and need_of(self.facts, purchase["category_id"]) == "optional":
                result.setdefault(purchase["booking_date"][:7], []).append(purchase)
        return result
