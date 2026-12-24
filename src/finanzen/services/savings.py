"""Sparpotenzial: was an den eigenen Ausgaben auffällt, aufs Jahr gerechnet.

Die Anwendung kennt weder den Nutzen eines Abos noch Preise anderer Anbieter. Sie zeigt deshalb nur, was sich ansehen lässt,
und der Benutzer entscheidet: ausblenden oder zum Ändern vormerken.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso
from ..seed import NEEDS
from . import recurring, reports, variable
from .schedule import PER_MONTH, add_months, month_end, month_start

MIN_MONTHS = 6
# Auffällig ist eine Kategorie, die mindestens ein Fünftel und 100 Euro im Jahr mehr kostet als vorher.
MIN_EXTRA_CENTS = 100_00
MIN_PRICE_CENTS = 12_00
SMALL_CENTS = 25_00
MAX_FREQUENT = 5
# So weit zurück gilt eine Preiserhöhung noch als neu.
PRICE_MONTHS = 15
UNCHANGED_MONTHS = 23
# Hier gibt es kaum etwas zu entscheiden, ein Hinweis wäre nur lästig.
_FIXED = {"rent", "mortgage", "broadcast", "health", "childcare", "loan", "taxes"}
# Hier lohnt ein Vergleich, und ein Wechsel ist unbedenklich. Bei Kranken- und Lebensversicherungen ist er das nicht.
_COMPARABLE = {"energy", "internet", "insurance", "insurance_general", "insurance_car", "bank_fees"}


class SavingsError(ValueError):
    pass


class _Facts:
    """Alles, woraus Hinweise und Vorgemerktes entstehen."""

    def __init__(self, conn: sqlite3.Connection, today: date) -> None:
        self.conn, self.today = conn, today
        self.categories = {r["id"]: r for r in conn.execute("SELECT id, slug, name, parent_id, need FROM categories")}
        self.account_ids = [r["id"] for r in conn.execute("SELECT id FROM accounts")]
        self.months = variable.full_months(conn, self.account_ids, today, 24) if self.account_ids else []
        self.this_month = month_start(today)
        self.window = min(12, len(self.months))  # Monate, aus denen Jahreswerte entstehen
        self.compared = min(12, len(self.months) // 2)  # So viele Monate werden mit ebenso vielen davor verglichen.
        self.contracts = recurring.list_contracts(conn, today)
        self.running = [c for c in self.contracts if c["status"] in ("active", "suggested") and c["interval"] != "once"
                        and c["amount_cents"] < 0 and c["category_kind"] != "transfer" and c["counter_account_id"] is None]
        self.lasting = [c for c in self.running if not c["end_date"]]  # Was ohnehin ausläuft, braucht keinen Hinweis mehr.
        entries = variable.entries(conn, self.account_ids, self._ago(max(self.window, 2 * self.compared)), today + timedelta(days=1))
        self.spending = sorted((e for e in entries if e["kind"] == "expense"), key=lambda e: (e["booking_date"], e["tx_id"]))

    def _ago(self, months: int) -> date:
        return add_months(self.this_month, -months)

    def slugs(self, category_id: int | None) -> set[str]:
        """Kennung der Kategorie und ihrer Hauptkategorie."""
        category = self.categories.get(category_id)
        parent = self.categories.get(category["parent_id"]) if category else None
        return {c["slug"] for c in (category, parent) if c and c["slug"]}

    def recent(self) -> list[sqlite3.Row]:
        """Ausgaben ohne Verträge in den Monaten, aus denen Jahreswerte entstehen."""
        start, end = self._ago(self.window).isoformat(), self.this_month.isoformat()
        return [e for e in self.spending if start <= e["booking_date"] < end]

    def yearly(self, cents: int, months: int) -> int:
        return (cents * 12 + months // 2) // months

    def comparison(self) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
        """Ausgaben zuletzt und in der gleich langen Zeit davor, nur für Konten, deren Umsätze beides abdecken.

        Sonst sähe es bei einem erst kürzlich verbundenen Konto so aus, als wäre alles teurer geworden.
        """
        start, middle, end = (self._ago(n).isoformat() for n in (2 * self.compared, self.compared, 0))
        limit = (self._ago(2 * self.compared) + timedelta(days=5)).isoformat()
        covered = {r["account_id"] for r in self.conn.execute(
            "SELECT account_id FROM transactions GROUP BY account_id HAVING MIN(booking_date) <= ?", (limit,))}
        known = [e for e in self.spending if e["account_id"] in covered]
        return ([e for e in known if middle <= e["booking_date"] < end], [e for e in known if start <= e["booking_date"] < middle])


def _by(entries: list[sqlite3.Row], column: str) -> dict:
    groups = defaultdict(list)
    for entry in entries:
        groups[entry[column]].append(entry)
    return groups


def _spent(entries: list[sqlite3.Row]) -> int:
    return -sum(e["amount_cents"] for e in entries)


def yearly_cost(contract: dict) -> int:
    return round(abs(contract["amount_cents"]) * PER_MONTH[contract["interval"]] * 12)


def _contract(contract: dict) -> dict:
    return {"id": contract["id"], "name": contract["name"], "yearly_cents": yearly_cost(contract), "cancel_by": contract["cancel_by"]}


# --- Was auffällt -----------------------------------------------------------------------------------


def _risen_categories(facts: _Facts) -> list[dict]:
    recent, before = facts.comparison()
    latest, previous, year = _by(recent, "category_id"), _by(before, "category_id"), _by(facts.recent(), "category_id")
    with_contract = {c["category_id"] for c in facts.running}
    found = []
    for category_id, entries in latest.items():
        if category_id is None or facts.slugs(category_id) & _FIXED:
            continue
        earlier = previous.get(category_id, [])
        now, then = _spent(entries), max(0, _spent(earlier))
        extra = facts.yearly(now - then, facts.compared)
        if extra < MIN_EXTRA_CENTS or (now - then) * 5 < then:
            continue
        # Eine einzelne große Anschaffung ist keine Gewohnheit: Ohne die jeweils größte Zahlung muss es auch mehr sein.
        largest = [max((-e["amount_cents"] for e in group), default=0) for group in (entries, earlier)]
        if ((now - largest[0]) - (then - largest[1])) * 2 < now - then:
            continue
        payments = [e for e in entries if e["amount_cents"] < 0]
        payees = Counter(e["counterparty_key"] for e in payments if e["counterparty_key"])
        payee, payee_count = payees.most_common(1)[0] if payees else (None, 0)
        cost = facts.yearly(_spent(year[category_id]), facts.window)
        found.append({
            "kind": "category", "key": f"category:{category_id}", "basis": str(cost), "weight": extra,
            "name": facts.categories[category_id]["name"], "category_id": category_id, "yearly_cents": cost,
            "extra_cents": extra, "count": len(payments), "payee_count": payee_count,
            "payee": next((e["counterparty"] for e in reversed(payments) if e["counterparty_key"] == payee), None),
            "without_contracts": category_id in with_contract})
    return found


def _similar_contracts(facts: _Facts) -> list[dict]:
    """Mehrere laufende Verträge in derselben Freizeitkategorie, etwa zwei Streamingdienste."""
    groups = defaultdict(list)
    for contract in facts.lasting:
        if "leisure" in facts.slugs(contract["category_id"]):
            groups[contract["category_id"]].append(contract)
    return [{
        "kind": "similar", "key": f"similar:{category_id}",
        "basis": ",".join(f"{c['id']}@{(c['price_change'] or {}).get('date', '')}" for c in group),
        "weight": min(yearly_cost(c) for c in group), "name": facts.categories[category_id]["name"], "category_id": category_id,
        "yearly_cents": sum(yearly_cost(c) for c in group),
        "contracts": [_contract(c) | {"price_change": _increase(facts, c)} for c in group],
    } for category_id, group in groups.items() if len(group) > 1]


def _increase(facts: _Facts, contract: dict) -> dict | None:
    """Preiserhöhung aus letzter Zeit, mit den Mehrkosten im Jahr."""
    change = contract["price_change"]
    if not change or change["date"] < add_months(facts.today, -PRICE_MONTHS).isoformat():
        return None
    extra = round((abs(change["to_cents"]) - abs(change["from_cents"])) * PER_MONTH[contract["interval"]] * 12)
    return change | {"extra_cents": extra} if extra >= MIN_PRICE_CENTS else None


def _single_contracts(facts: _Facts, grouped: set[int]) -> list[dict]:
    """Teurer geworden oder lange unverändert. Verträge aus einer Gruppe ähnlicher stehen schon dort."""
    found = []
    long_ago = add_months(facts.today, -UNCHANGED_MONTHS).isoformat()
    for contract in facts.lasting:
        slugs = facts.slugs(contract["category_id"])
        if contract["id"] in grouped or slugs & _FIXED:
            continue
        cost = yearly_cost(contract)
        item = {"name": contract["name"], "category_id": contract["category_id"], "category_name": contract["category_name"],
                "yearly_cents": cost, "contracts": [_contract(contract)]}
        if change := _increase(facts, contract):
            found.append(item | {"kind": "price", "key": f"price:{contract['id']}", "basis": change["date"],
                                 "weight": change["extra_cents"], "price_change": change})
            continue
        since = contract["price_change"]["date"] if contract["price_change"] else contract["first_date"]
        own = facts.categories[contract["category_id"]]["slug"] if contract["category_id"] else None
        if own in _COMPARABLE and not contract["variable_amount"] and since and since <= long_ago and cost >= MIN_EXTRA_CENTS:
            found.append(item | {"kind": "compare", "key": f"compare:{contract['id']}", "basis": str(contract["amount_cents"]),
                                 # Wie viel ein Wechsel bringt, ist unbekannt. Der Anteil bestimmt nur den Platz in der Liste.
                                 "weight": cost // 7, "since": since, "since_exact": contract["price_change"] is not None})
    return found


def _frequent_payees(facts: _Facts) -> list[dict]:
    """Viele kleine Zahlungen an denselben Empfänger."""
    found = []
    for key, entries in _by(facts.recent(), "counterparty_key").items():
        count = len({e["tx_id"] for e in entries if e["amount_cents"] < 0})
        spent = _spent(entries)
        if not key or count < facts.window or spent > count * SMALL_CENTS:
            continue
        cost = facts.yearly(spent, facts.window)
        category_id = max(((_spent(group), c) for c, group in _by(entries, "category_id").items()), key=lambda x: x[0])[1]
        if cost < MIN_EXTRA_CENTS or facts.slugs(category_id) & _FIXED:
            continue
        found.append({"kind": "payee", "key": f"payee:{key}", "basis": str(cost), "weight": cost, "payee_key": key,
                      "name": entries[-1]["counterparty"], "category_id": category_id, "count": count,
                      "average_cents": (spent + count // 2) // count, "yearly_cents": cost})
    return found


def _findings(facts: _Facts) -> list[dict]:
    """Alle Hinweise, das voraussichtlich Lohnendste zuerst, auch ausgeblendete und vorgemerkte."""
    if len(facts.months) < MIN_MONTHS:
        return []
    similar = _similar_contracts(facts)
    grouped = {c["id"] for s in similar for c in s["contracts"]}
    found = _risen_categories(facts) + similar + _single_contracts(facts, grouped) + _frequent_payees(facts)
    return sorted(found, key=lambda f: -f["weight"])


def _still_hidden(finding: dict, basis: str) -> bool:
    if finding["kind"] in ("category", "payee"):
        return int(finding["basis"]) * 5 < int(basis) * 6
    return set(finding["basis"].split(",")) <= set(basis.split(","))


def hide(conn: sqlite3.Connection, key: str, today: date) -> bool:
    """„Passt so“: ausblenden, bis sich daran etwas ändert."""
    finding = next((f for f in _findings(_Facts(conn, today)) if f["key"] == key), None)
    if finding is None:
        return False
    conn.execute("INSERT OR REPLACE INTO savings_hidden(key, basis, created_at) VALUES (?, ?, ?)", (key, finding["basis"], now_iso()))
    return True


# --- Nötig oder verzichtbar -------------------------------------------------------------------------


def _need(facts: _Facts, category_id: int | None) -> str:
    """Festlegung des Benutzers, sonst die der Hauptkategorie, sonst die Vorauswahl."""
    category = facts.categories.get(category_id)
    if category is None:
        return "open"
    line = [category, *([facts.categories[category["parent_id"]]] if category["parent_id"] else [])]
    chosen = next((c["need"] for c in line if c["need"]), None)
    preset = next((NEEDS[c["slug"]] for c in line if c["slug"] in NEEDS), None)
    return chosen or preset or ("needed" if any(c["slug"] for c in line) else "open")


def _needs(facts: _Facts, tree: list[dict]) -> dict:
    """Ausgaben je Einordnung und die Kategorien dahinter."""
    result = {need: {"amount_cents": 0, "items": []} for need in ("needed", "optional", "open")}
    categories = []
    for group in tree:
        lines = [{**c, "need": _need(facts, c["category_id"])} for c in group["children"] or [{**group, "children": None}]]
        for line in lines:
            line.pop("children", None)
        together = len(lines) > 1 and len({line["need"] for line in lines}) == 1
        for line in [{**lines[0], "name": group["name"], "amount_cents": group["amount_cents"]}] if together else lines:
            result[line["need"]]["amount_cents"] += line["amount_cents"]
            result[line["need"]]["items"].append({"name": line["name"], "amount_cents": line["amount_cents"]})
        if group["category_id"] is not None:
            categories.append({"category_id": group["category_id"], "name": group["name"], "amount_cents": group["amount_cents"],
                               "lines": lines})
    for part in result.values():
        part["items"].sort(key=lambda i: -i["amount_cents"])
    return result | {"categories": categories}


# --- Vorgemerkt -------------------------------------------------------------------------------------


def _belongs(plan: dict | sqlite3.Row, entry: sqlite3.Row) -> bool:
    if plan["category_id"] is not None:
        return entry["category_id"] == plan["category_id"]
    return entry["counterparty_key"] == plan["payee_key"]


def cost_of(conn: sqlite3.Connection, target: dict, today: date) -> tuple[str, int]:
    """Name und Ausgaben im Jahr für einen Vertrag, eine Kategorie oder einen Empfänger."""
    facts = _Facts(conn, today)
    if target["recurring_id"] is not None:
        contract = next((c for c in facts.running if c["id"] == target["recurring_id"]), None)
        if contract is None:
            raise SavingsError("Dieser Vertrag läuft nicht mehr.")
        return contract["name"], yearly_cost(contract)
    entries = [e for e in facts.recent() if _belongs(target, e)]
    cost = facts.yearly(_spent(entries), facts.window) if entries else 0
    if cost <= 0:
        raise SavingsError("Dazu gibt es in den letzten Monaten keine Ausgaben.")
    if target["category_id"] is not None:
        return facts.categories[target["category_id"]]["name"], cost
    return entries[-1]["counterparty"], cost


def check_limit(limit_cents: int | None, before_cents: int) -> None:
    if limit_cents is not None and limit_cents * 12 >= before_cents:
        raise SavingsError("Das ist nicht weniger als bisher. Bitte einen kleineren Betrag eingeben.")


def _plans(facts: _Facts) -> dict:
    """Vorgemerkte Änderungen und was sie zusammen im Jahr bringen."""
    contracts = {c["id"]: c for c in facts.contracts}
    this_month = [e for e in facts.spending if e["booking_date"] >= facts.this_month.isoformat()]
    items = []
    for row in facts.conn.execute("SELECT * FROM savings_plans ORDER BY created_at, id"):
        plan = dict(row) | {"effect_cents": row["before_cents"] - 12 * (row["limit_cents"] or 0), "done": False, "part_of": None}
        if plan["recurring_id"] is not None:
            contract = contracts.get(plan["recurring_id"])
            running = contract is not None and contract["status"] in ("active", "suggested")
            plan["last_date"] = contract["last_seen"] if contract else None
            plan["ended"] = not running
            if contract:
                plan |= {"name": contract["name"], "cancel_by": contract["cancel_by"]}
            plan["done"] = not running or (plan["limit_cents"] is not None and yearly_cost(contract) <= 12 * plan["limit_cents"])
        else:
            plan["month_cents"] = max(0, _spent([e for e in this_month if _belongs(plan, e)]))
            if plan["category_id"] is not None:
                plan["name"] = facts.categories[plan["category_id"]]["name"]
        items.append(plan)
    # Ein Empfänger, dessen Kategorie ebenfalls vorgemerkt ist, zählt nicht doppelt.
    limited = {p["category_id"]: p for p in items if p["category_id"] is not None}
    inside: dict[int, int] = defaultdict(int)
    for plan in items:
        if plan["payee_key"] is None or not limited:
            continue
        spent = {c: _spent(group) for c, group in _by([e for e in facts.recent() if _belongs(plan, e)], "category_id").items()}
        main = max(spent, key=spent.get, default=None)
        if main in limited:
            plan["part_of"] = limited[main]["name"]
            inside[main] += plan["effect_cents"]
    total = sum(p["effect_cents"] for p in items if not p["done"] and not p["part_of"])
    total += sum(max(0, cents - limited[c]["effect_cents"]) for c, cents in inside.items())
    return {"items": items, "open_count": sum(not p["done"] for p in items), "yearly_cents": total}


def overview(conn: sqlite3.Connection, today: date) -> dict:
    facts = _Facts(conn, today)
    months = len(facts.months)
    result = {"ready": months >= MIN_MONTHS, "months_available": months, "min_months": MIN_MONTHS, "plans": _plans(facts)}
    if not result["ready"]:
        return result
    hidden = {r["key"]: r["basis"] for r in conn.execute("SELECT key, basis FROM savings_hidden")}
    planned = {(kind, p[column]) for p in result["plans"]["items"]
               for kind, column in (("contract", "recurring_id"), ("category", "category_id"), ("payee", "payee_key"))
               if p[column] is not None}
    findings, frequent, hidden_count = [], [], 0
    for finding in _findings(facts):
        targets = {("contract", c["id"]) for c in finding.get("contracts", [])} or {
            (finding["kind"], finding["payee_key"] if finding["kind"] == "payee" else finding["category_id"])}
        if targets & planned:
            continue
        if finding["key"] in hidden and _still_hidden(finding, hidden[finding["key"]]):
            hidden_count += 1
            continue
        public = {k: v for k, v in finding.items() if k not in ("basis", "weight")}
        (frequent if finding["kind"] == "payee" else findings).append(public)
    first, last = facts.months[-facts.window], month_end(facts.months[-1])
    summary = reports.summary(conn, first, last)
    return result | {
        "from": first.isoformat(), "to": last.isoformat(), "months": facts.window, "compared_months": facts.compared,
        "expense_cents": summary["totals"]["expense_cents"], "needs": _needs(facts, summary["expense_categories"]),
        "uncategorized_count": summary["uncategorized_count"],
        "findings": findings, "frequent": frequent[:MAX_FREQUENT], "hidden_count": hidden_count}
