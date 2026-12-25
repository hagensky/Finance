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
# Ab so vielen vollen Monaten seit dem Vormerken zeigt sich, was sich geändert hat.
SETTLED_MONTHS = 3
# Hier gibt es kaum etwas zu entscheiden, ein Hinweis wäre nur lästig.
_FIXED = {"rent", "mortgage", "broadcast", "health", "childcare", "loan", "taxes"}
# Hier lohnt ein Vergleich, und ein Wechsel ist unbedenklich. Bei Kranken- und Lebensversicherungen ist er das nicht.
_COMPARABLE = {"energy", "internet", "insurance", "insurance_general", "insurance_car", "bank_fees"}


class SavingsError(ValueError):
    pass


class _Facts:
    """Alles, woraus Hinweise und Vorgemerktes entstehen."""

    def __init__(self, conn: sqlite3.Connection, today: date) -> None:
        self.conn, self.today, self.this_month = conn, today, month_start(today)
        self.categories = {r["id"]: r for r in conn.execute("SELECT id, slug, name, parent_id, need FROM categories")}
        self.contracts = recurring.list_contracts(conn, today)
        costly = [c for c in self.contracts if c["interval"] != "once" and c["amount_cents"] < 0
                  and c["category_kind"] != "transfer" and c["counter_account_id"] is None]
        self.running = [c for c in costly if c["status"] in ("active", "suggested")]
        planned = {r[0] for r in conn.execute("SELECT recurring_id FROM savings_plans")}
        # Was ohnehin ausläuft oder schon vorgemerkt ist, braucht keinen Hinweis mehr.
        self.lasting = [c for c in self.running if not c["end_date"] and c["id"] not in planned]
        # Kategorien, aus deren Ausgaben Verträge herausgenommen sind, auch inzwischen beendete.
        self.with_contract = {c["category_id"] for c in costly
                              if c["status"] != "ignored" and (c["last_seen"] or "") >= self._ago(24).isoformat()}

        self.covered = _covered_months(conn, today)
        accounts = list(self.covered)
        # Zahlungen beendeter Verträge sind keine Gewohnheit und fallen von allein weg.
        entries = [e for e in variable.entries(conn, accounts, self._ago(24), today + timedelta(days=1))
                   if e["kind"] == "expense" and e["recurring_id"] is None] if accounts else []
        self.spending = _purchases(entries)
        # Ein Tagesgeldkonto ohne Ausgaben sagt nichts darüber, wie weit die Ausgaben zurückreichen.
        self.accounts = {e["account_id"] for e in self.spending} | {c["account_id"] for c in self.running if c["account_id"]}
        months = max((self.covered.get(a, 0) for a in self.accounts), default=0)
        self.months = [self._ago(n) for n in range(months, 0, -1)]
        self.window = min(12, months)  # Monate, aus denen Jahreswerte entstehen

    def _ago(self, months: int) -> date:
        return add_months(self.this_month, -months)

    def slugs(self, category_id: int | None) -> set[str]:
        """Kennung der Kategorie und ihrer Hauptkategorie."""
        category = self.categories.get(category_id)
        parent = self.categories.get(category["parent_id"]) if category else None
        return {c["slug"] for c in (category, parent) if c and c["slug"]}

    def recent(self, purchases: list[dict], months: int = 12) -> list[dict]:
        """Käufe der letzten vollen Monate, je Konto nur aus Monaten, die seine Umsätze ganz abdecken."""
        start = {a: self._ago(min(months, covered)).isoformat() for a, covered in self.covered.items()}
        return [p for p in purchases if start[p["account_id"]] <= p["booking_date"] < self.this_month.isoformat()]

    def yearly(self, purchases: list[dict], months: int = 12) -> int:
        """Kosten im Jahr aus den letzten vollen Monaten.

        Hochgerechnet wird je Konto. Ein erst kürzlich verbundenes zählte sonst viel zu wenig.
        """
        return sum(_per_year(_spent(group), min(months, self.covered[account]))
                   for account, group in _by(self.recent(purchases, months), "account_id").items())

    def compared(self, account_id: int) -> int:
        """So viele Monate werden bei einem Konto mit ebenso vielen davor verglichen. 0: Dafür ist es zu neu."""
        covered = self.covered[account_id]
        return min(12, covered // 2) if covered >= MIN_MONTHS else 0

    def comparison(self, purchases: list[dict]) -> tuple[int, list[dict], list[dict]]:
        """Monate, Käufe zuletzt und in der gleich langen Zeit davor.

        Wie weit der Vergleich reicht, bestimmt das Konto mit den meisten dieser Ausgaben. Konten, deren Umsätze nicht beides
        abdecken, bleiben außen vor. Sonst sähe es bei ihnen so aus, als wäre alles teurer geworden.
        """
        spent = {a: _spent(group) for a, group in _by(purchases, "account_id").items() if self.compared(a)}
        if not spent:
            return 0, [], []
        months = self.compared(max(spent, key=spent.get))
        start, middle, end = (self._ago(n).isoformat() for n in (2 * months, months, 0))
        known = [p for p in purchases if self.covered[p["account_id"]] >= 2 * months]
        return (months, [p for p in known if middle <= p["booking_date"] < end],
                [p for p in known if start <= p["booking_date"] < middle])


def _covered_months(conn: sqlite3.Connection, today: date) -> dict[int, int]:
    """Volle Monate je Konto, für die es Umsätze gibt, höchstens 24.

    Löst ein Konto ein stillgelegtes derselben Art ab, etwa bei einer neuen Karte, übernimmt es dessen Vorgeschichte.
    Sonst zählten die Ausgaben aus der Zeit vor dem Wechsel doppelt.
    """
    spans = conn.execute("""SELECT t.account_id AS id, a.type, MIN(t.booking_date) AS first, MAX(t.booking_date) AS last
                              FROM transactions t JOIN accounts a ON a.id = t.account_id GROUP BY t.account_id""").fetchall()
    unused_since = add_months(month_start(today), -1).isoformat()
    covered = {}
    for span in spans:
        switched = min(unused_since, (date.fromisoformat(span["first"]) + timedelta(days=31)).isoformat())
        replaced = [s["id"] for s in spans if s["id"] != span["id"] and s["type"] == span["type"]
                    and s["first"] < span["first"] and s["last"] < switched]
        covered[span["id"]] = len(variable.full_months(conn, [span["id"], *replaced], today, 24))
    return covered


def _purchases(entries: list[sqlite3.Row]) -> list[dict]:
    """Käufe mit ihren Kosten in `cents`, älteste zuerst. Erstattungen mindern den Kauf, zu dem sie gehören.

    Als eigene Bewegung würden sie das Bild verzerren: Kauf und Rückgabe können in verschiedene Zeiträume fallen, und ein
    zurückgegebener Kauf ist keine Ausgabe. Findet sich kein Kauf mehr, liegt er zu weit zurück und die Erstattung zählt nicht.
    """
    by_category: dict[int | None, list[dict]] = defaultdict(list)
    for entry in sorted(entries, key=lambda e: (e["booking_date"], e["amount_cents"] > 0, e["tx_id"])):
        earlier, left = by_category[entry["category_id"]], entry["amount_cents"]
        if left < 0:
            earlier.append(dict(entry) | {"cents": -left})
            continue
        # Am ehesten gehört sie zum jüngsten Kauf beim selben Empfänger, sonst zu einem über denselben Betrag.
        for purchase in sorted(reversed(earlier), reverse=True, key=lambda p, e=entry: (
                p["counterparty_key"] == e["counterparty_key"], p["cents"] == e["amount_cents"], p["cents"] > e["amount_cents"])):
            part = min(left, purchase["cents"])
            purchase["cents"] -= part
            left -= part
            if not left:
                break
    return sorted((p for group in by_category.values() for p in group if p["cents"] > 0), key=lambda p: (p["booking_date"], p["tx_id"]))


def _by(purchases: list[dict], column: str) -> dict:
    groups = defaultdict(list)
    for purchase in purchases:
        groups[purchase[column]].append(purchase)
    return groups


def _spent(purchases: list[dict]) -> int:
    return sum(p["cents"] for p in purchases)


def _main(purchases: list[dict], column: str):
    """Wohin das meiste Geld ging, etwa die Kategorie mit den höchsten Ausgaben."""
    groups = _by(purchases, column)
    return max(groups, key=lambda value: _spent(groups[value]), default=None)


def _per_year(cents: int, months: int) -> int:
    return (cents * 12 + months // 2) // months


def yearly_cost(contract: dict) -> int:
    return round(abs(contract["amount_cents"]) * PER_MONTH[contract["interval"]] * 12)


def _contract(contract: dict) -> dict:
    return {"id": contract["id"], "name": contract["name"], "yearly_cents": yearly_cost(contract), "cancel_by": contract["cancel_by"]}


# --- Was auffällt -----------------------------------------------------------------------------------


def _risen_categories(facts: _Facts) -> list[dict]:
    found = []
    for category_id, purchases in _by(facts.spending, "category_id").items():
        if category_id is None or facts.slugs(category_id) & _FIXED:
            continue
        months, recent, before = facts.comparison(purchases)
        now, then = _spent(recent), _spent(before)
        if not now:
            continue
        extra = _per_year(now - then, months)
        if extra < MIN_EXTRA_CENTS or (now - then) * 5 < then:
            continue
        # Eine einzelne große Anschaffung ist keine Gewohnheit: Ohne die jeweils größte Zahlung muss es auch mehr sein.
        largest = [max((p["cents"] for p in group), default=0) for group in (recent, before)]
        if ((now - largest[0]) - (then - largest[1])) * 2 < now - then:
            continue
        payees = Counter(p["counterparty_key"] for p in recent if p["counterparty_key"])
        payee, payee_count = payees.most_common(1)[0] if payees else (None, 0)
        cost = facts.yearly(purchases)
        found.append({
            "kind": "category", "key": f"category:{category_id}", "basis": str(cost), "weight": extra,
            "name": facts.categories[category_id]["name"], "category_id": category_id, "yearly_cents": cost,
            "extra_cents": extra, "compared_months": months, "count": len(recent), "payee_count": payee_count,
            "payee": next((p["counterparty"] for p in reversed(recent) if p["counterparty_key"] == payee), None),
            "without_contracts": category_id in facts.with_contract})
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
    groups = defaultdict(list)
    for purchase in facts.recent(facts.spending):
        for key in dict.fromkeys((purchase["counterparty_key"], purchase["bank_key"])):
            groups[key].append(purchase)
    found = []
    for key, purchases in groups.items():
        own = [p for p in purchases if p["counterparty_key"] == key]
        # Sind die Zahlungen an PayPal überwiegend erklärt, stehen sie hier schon unter den Händlern.
        if not key or len(own) * 2 < len(purchases):
            continue
        count, spent = len({p["tx_id"] for p in purchases}), _spent(purchases)
        months = max(min(12, facts.covered[p["account_id"]]) for p in purchases)
        if count < max(months, MIN_MONTHS) or spent > count * SMALL_CENTS:
            continue
        cost, category_id = facts.yearly(purchases), _main(purchases, "category_id")
        if cost < MIN_EXTRA_CENTS or facts.slugs(category_id) & _FIXED:
            continue
        found.append({"kind": "payee", "key": f"payee:{key}", "basis": str(cost), "weight": cost, "payee_key": key,
                      "bank_key": _main(purchases, "bank_key"), "name": own[-1]["counterparty"], "category_id": category_id,
                      "count": count, "average_cents": (spent + count // 2) // count, "yearly_cents": cost,
                      "from": facts._ago(months).isoformat()})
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


def _belongs(plan: dict | sqlite3.Row, purchase: dict) -> bool:
    if plan["category_id"] is not None:
        return purchase["category_id"] == plan["category_id"]
    # Auch der Empfänger laut Bank zählt: Erklärt eine Datei die Zahlungen an PayPal, bleiben es Zahlungen an PayPal.
    return plan["payee_key"] in (purchase["counterparty_key"], purchase["bank_key"])


def cost_of(conn: sqlite3.Connection, target: dict, today: date) -> tuple[str, int]:
    """Name und Ausgaben im Jahr für einen Vertrag, eine Kategorie oder einen Empfänger."""
    facts = _Facts(conn, today)
    if target["recurring_id"] is not None:
        contract = next((c for c in facts.running if c["id"] == target["recurring_id"]), None)
        if contract is None:
            raise SavingsError("Dieser Vertrag läuft nicht mehr.")
        return contract["name"], yearly_cost(contract)
    purchases = facts.recent([p for p in facts.spending if _belongs(target, p)])
    cost = facts.yearly(purchases)
    if cost <= 0:
        raise SavingsError("Dazu gibt es in den letzten Monaten keine Ausgaben.")
    if target["category_id"] is not None:
        return facts.categories[target["category_id"]]["name"], cost
    own = [p for p in purchases if p["counterparty_key"] == target["payee_key"]]
    return (own or purchases)[-1]["counterparty"], cost


def check_limit(limit_cents: int | None, before_cents: int) -> None:
    if limit_cents is not None and limit_cents * 12 >= before_cents:
        raise SavingsError("Das ist nicht weniger als bisher. Bitte einen kleineren Betrag eingeben.")


def move_category(conn: sqlite3.Connection, old: int, new: int, today: date) -> None:
    """Vor dem Zusammenlegen zweier Kategorien: Das Vorgemerkte zieht mit um.

    Die bisherigen Ausgaben der Zielkategorie kommen zum Höchstbetrag dazu, die Ersparnis bleibt also gleich.
    Ist die Zielkategorie selbst vorgemerkt, gilt das.
    """
    if not conn.execute("SELECT 1 FROM savings_plans WHERE category_id = ?", (old,)).fetchone():
        return
    facts = _Facts(conn, today)
    cost = facts.yearly([p for p in facts.spending if p["category_id"] == new])
    conn.execute("""UPDATE OR IGNORE savings_plans SET category_id = ?, limit_cents = limit_cents + ?, before_cents = before_cents + ?
                     WHERE category_id = ?""", (new, round(cost / 12), cost, old))


def _plans(facts: _Facts) -> dict:
    """Vorgemerkte Änderungen und was sie zusammen im Jahr noch bringen.

    Die Wirkung ergibt sich aus dem, was gerade ausgegeben wird. Was schon gespart ist, steckt auch im Forecast schon drin.
    """
    contracts = {c["id"]: c for c in facts.contracts}
    items, own = [], {}
    for row in facts.conn.execute("SELECT * FROM savings_plans ORDER BY created_at, id"):
        plan = dict(row) | {"part_of": None}
        if plan["recurring_id"] is not None:
            contract = contracts[plan["recurring_id"]]
            running = contract["status"] in ("active", "suggested")
            plan |= {"name": contract["name"], "cancel_by": contract["cancel_by"], "last_date": contract["last_seen"],
                     "ended": contract["status"] == "ended", "end_date": contract["end_date"] if running else None,
                     # Gelöscht heißt nur: Die Anwendung verfolgt ihn nicht mehr. Abgebucht wird vielleicht weiter.
                     "missing": contract["status"] == "ignored"}
            current = yearly_cost(contract) if running and not contract["end_date"] else 0
        else:
            own[plan["id"]] = purchases = [p for p in facts.spending if _belongs(plan, p)]
            settled = sum(m > date.fromisoformat(plan["created_at"][:10]) for m in facts.months)
            plan |= {"missing": not purchases, "since_months": settled if settled >= SETTLED_MONTHS else 0,
                     "month_cents": _spent([p for p in purchases if p["booking_date"] >= facts.this_month.isoformat()])}
            if plan["category_id"] is not None:
                plan["name"] = facts.categories[plan["category_id"]]["name"]
            current = facts.yearly(purchases, min(12, plan["since_months"] or 12))
        effect = 0 if plan["missing"] else max(0, current - 12 * (plan["limit_cents"] or 0))
        plan |= {"current_cents": current, "effect_cents": effect, "done": not effect and not plan["missing"],
                 "saved_cents": max(0, plan["before_cents"] - current)}
        items.append(plan)

    # Was in etwas anderem Vorgemerkten enthalten ist, zählt nicht doppelt.
    categories, payees = ({p[column]: p for p in items if p[column] is not None and not p["missing"]}
                          for column in ("category_id", "payee_key"))
    inside: dict[int, list[dict]] = defaultdict(list)
    for plan in payees.values():
        purchases = facts.recent(own[plan["id"]])
        around = categories.get(_main(purchases, "category_id")) or payees.get(_main(purchases, "bank_key"))
        if around and around is not plan:
            plan["part_of"] = around["name"]
            inside[around["id"]].append(plan)

    def together(plan: dict) -> int:
        return max(plan["effect_cents"], sum(together(p) for p in inside[plan["id"]]))

    return {"items": items, "open_count": sum(not p["done"] and not p["missing"] for p in items),
            "yearly_cents": sum(together(p) for p in items if not p["part_of"])}


def overview(conn: sqlite3.Connection, today: date) -> dict:
    facts = _Facts(conn, today)
    months = len(facts.months)
    result = {"ready": months >= MIN_MONTHS, "months_available": months, "min_months": MIN_MONTHS, "plans": _plans(facts)}
    if not result["ready"]:
        return result
    hidden = {r["key"]: r["basis"] for r in conn.execute("SELECT key, basis FROM savings_hidden")}
    # Vorgemerkte Verträge sind schon in `lasting` ausgenommen, damit aus ihrer Gruppe die übrigen bleiben.
    planned = {(column, p[column]) for p in result["plans"]["items"] for column in ("category_id", "payee_key")}
    findings, frequent, hidden_count = [], [], 0
    for finding in _findings(facts):
        if finding["kind"] == "category" and ("category_id", finding["category_id"]) in planned:
            continue
        if finding["kind"] == "payee" and planned & {("payee_key", finding["payee_key"]), ("payee_key", finding["bank_key"])}:
            continue
        if finding["key"] in hidden and _still_hidden(finding, hidden[finding["key"]]):
            hidden_count += 1
            continue
        public = {k: v for k, v in finding.items() if k not in ("basis", "weight", "bank_key")}
        (frequent if finding["kind"] == "payee" else findings).append(public)
    first, last = facts.months[-facts.window], month_end(facts.months[-1])
    summary = reports.summary(conn, first, last)
    names = dict(conn.execute("SELECT id, name FROM accounts").fetchall())
    compared = {a: facts.compared(a) for a in {p["account_id"] for p in facts.recent(facts.spending)}}
    return result | {
        "from": first.isoformat(), "to": last.isoformat(), "months": facts.window,
        "compared_months": min((n for n in compared.values() if n), default=0),
        "projected": any(facts.covered[a] < 12 for a in compared), "too_new": sorted(names[a] for a, n in compared.items() if not n),
        "expense_cents": summary["totals"]["expense_cents"], "needs": _needs(facts, summary["expense_categories"]),
        "uncategorized_count": summary["uncategorized_count"],
        "findings": findings, "frequent": frequent[:MAX_FREQUENT], "hidden_count": hidden_count}
