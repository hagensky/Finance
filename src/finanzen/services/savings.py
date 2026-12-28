"""Sparpotenzial: was sich an den eigenen Ausgaben verändert hat, warum, und was sich dagegen tun lässt.

Die Vorschläge folgen festen Regeln und stützen sich nur auf die eigenen Umsätze: Neues halbieren, bei Teurerem den halben Weg zurück,
Verträge kündigen. Den Nutzen eines Abos oder Preise anderer Anbieter kennt die Anwendung nicht. Der Benutzer entscheidet:
ausblenden oder vormerken.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlcipher3 import dbapi2 as sqlite3

from ..db import now_iso
from . import comparison, goals, reports, trends
from .schedule import PER_MONTH, add_months, month_end
from .spending import (
    MIN_MONTHS,
    Facts,
    by,
    main_value,
    need_of,
    spent,
    yearly_cost,
)
from .trends import per_month

MIN_YEARLY_CENTS = 100_00
MIN_PRICE_CENTS = 12_00
SMALL_CENTS = 25_00
MAX_FREQUENT = 5
MAX_LEVERS = 3
# Ein Vorschlag soll sich lohnen: So viel muss er im Monat bringen.
MIN_EFFECT_CENTS = 5_00
# So weit zurück gilt eine Preiserhöhung noch als neu.
PRICE_MONTHS = 15
UNCHANGED_MONTHS = 23
# Ab so vielen vollen Monaten seit dem Vormerken zeigt sich, was sich geändert hat.
SETTLED_MONTHS = 3
SHOWN_RESULTS = 12
# Hier gibt es kaum etwas zu entscheiden, ein Hinweis wäre nur lästig.
_FIXED = {"rent", "mortgage", "broadcast", "health", "childcare", "loan", "taxes"}
# Hier lohnt ein Vergleich, und ein Wechsel ist unbedenklich. Bei Kranken- und Lebensversicherungen ist er das nicht.
_COMPARABLE = {"energy", "internet", "insurance", "insurance_general", "insurance_car", "bank_fees"}


class SavingsError(ValueError):
    pass


def _contract(contract: dict) -> dict:
    return {"id": contract["id"], "name": contract["name"], "yearly_cents": yearly_cost(contract), "cancel_by": contract["cancel_by"]}


# --- Was auffällt -----------------------------------------------------------------------------------


def _finding(facts: Facts, kind: str, key: str, category_id: int | None, **rest) -> dict:
    """`effect_cents`: was der Vorschlag im Monat bringt. `limit_cents`: der Höchstbetrag dazu."""
    return {"kind": kind, "key": f"{kind}:{key}", "category_id": category_id, "effect_cents": 0, "limit_cents": None} | rest


def _round_up(cents: int, step: int) -> int:
    return -(-cents // step) * step


def _halved(purchases: list[dict], months: int, yearly_cents: int) -> dict:
    """Halb so oft wie bisher, sonst halb so viel Geld. Der Höchstbetrag ist auf fünf Euro aufgerundet."""
    count, cost = len({p["tx_id"] for p in purchases}), spent(purchases)
    times = count // (2 * months)
    limit = _round_up(times * cost // count if times else yearly_cents // 24, 5_00)
    return {"count": count, "months": months, "average_cents": per_month(cost, count), "times": times or None, "limit_cents": limit,
            "effect_cents": max(0, yearly_cents // 12 - limit)}


def _risen(facts: Facts) -> list[dict]:
    """Kategorien, die belegbar mehr kosten. Liegt es an einem neuen Empfänger, geht es nur um ihn."""
    found = []
    groups = by(facts.spending, "category_id")
    for category_id, changes in facts.trends.items():
        if category_id is None or not changes or changes[0].cents < 0 or facts.slugs(category_id) & _FIXED:
            continue
        change = changes[0]
        months, known = facts.history(groups[category_id])
        since = months[change.start].isoformat()
        if change.kind == "new":
            own = [p for p in known if p["counterparty_key"] == change.payee]
            cost = facts.level(own)
            found.append(_finding(facts, "new", change.payee, category_id, payee_key=change.payee, name=own[-1]["counterparty"],
                                  bank_key=main_value(own, "bank_key"), category_name=facts.categories[category_id]["name"], since=since,
                                  basis=str(cost), weight=cost, yearly_cents=cost, **_halved(own, len(months) - change.start, cost)))
            continue
        before, now = _before_and_now(months, known, change.start)
        cost = facts.level(groups[category_id])
        limit = per_month((before["month_cents"] + now["month_cents"]) // 2, 10_00) * 10_00
        found.append(_finding(facts, "category", category_id, category_id, name=facts.categories[category_id]["name"], cause=change.kind,
                              since=since, basis=str(cost), weight=12 * change.cents, yearly_cents=cost, before=before, now=now,
                              limit_cents=limit, effect_cents=max(0, cost // 12 - limit)))
    return found


def _before_and_now(months: list[date], purchases: list[dict], start: int) -> tuple[dict, dict]:
    """Ausgaben im Monat, Anzahl der Käufe und Betrag je Kauf vor und nach einer Veränderung."""
    items = trends.indexed(purchases, months)
    sides = []
    for part in (trends.before(start), range(start, len(months))):
        own = [p for i, p in items if i in part]
        count = len({p["tx_id"] for p in own})
        sides.append({"months": len(part), "month_cents": per_month(spent(own), len(part)), "count": count,
                      "average_cents": per_month(spent(own), count) if count else 0})
    return sides[0], sides[1]


def _calmer_months(facts: Facts) -> list[dict]:
    """Verzichtbares ohne Veränderung: Der Schnitt der sechs günstigeren Monate zeigt, was schon einmal gereicht hat."""
    found = []
    for category_id, purchases in by(facts.spending, "category_id").items():
        if need_of(facts, category_id) != "optional" or facts.trends[category_id]:
            continue
        months, known = facts.history(purchases)
        if len(months) < 12:
            continue
        per = [0] * len(months)
        for i, p in trends.indexed(known, months):
            per[i] += p["cents"]
        year = sorted(per[-12:])
        cost = facts.yearly(purchases)
        limit = _round_up(per_month(sum(year[:6]), 6), 10_00)
        if sum(1 for cents in year if cents) < 9 or cost // 12 - limit < 10_00:
            continue
        found.append(_finding(facts, "calm", category_id, category_id, name=facts.categories[category_id]["name"], basis=str(cost),
                              weight=0, yearly_cents=cost, calm_cents=per_month(sum(year[:6]), 6), limit_cents=limit,
                              effect_cents=cost // 12 - limit))
    return found


def _new_contracts(facts: Facts, grouped: set[int]) -> list[dict]:
    """Im letzten Jahr dazugekommen und nicht unbedingt nötig."""
    found = []
    for contract in facts.lasting:
        first, covered = contract["first_date"], facts.covered.get(contract["account_id"], 0)
        # Reichen die Umsätze kaum weiter zurück als die erste Zahlung, kann es den Vertrag schon länger geben.
        if (not first or contract["id"] in grouped or need_of(facts, contract["category_id"]) == "needed"
                or first < max(facts.ago(12), facts.ago(max(0, covered - MIN_MONTHS))).isoformat()):
            continue
        cost = yearly_cost(contract)
        if cost >= MIN_PRICE_CENTS:
            found.append(_finding(facts, "contract", contract["id"], contract["category_id"], name=contract["name"], basis=first,
                                  weight=cost, since=first, yearly_cents=cost, contracts=[_contract(contract)], effect_cents=cost // 12))
    return found


def _similar_contracts(facts: Facts) -> list[dict]:
    """Mehrere laufende Verträge in derselben Freizeitkategorie, etwa zwei Streamingdienste."""
    groups = defaultdict(list)
    for contract in facts.lasting:
        if "leisure" in facts.slugs(contract["category_id"]):
            groups[contract["category_id"]].append(contract)
    return [{
        "kind": "similar", "key": f"similar:{category_id}", "limit_cents": None,
        # Eines davon zu kündigen, bringt mindestens so viel.
        "effect_cents": min(yearly_cost(c) for c in group) // 12,
        "basis": ",".join(f"{c['id']}@{(c['price_change'] or {}).get('date', '')}" for c in group),
        "weight": min(yearly_cost(c) for c in group), "name": facts.categories[category_id]["name"], "category_id": category_id,
        "yearly_cents": sum(yearly_cost(c) for c in group),
        "contracts": [_contract(c) | {"price_change": _increase(facts, c)} for c in group],
    } for category_id, group in groups.items() if len(group) > 1]


def _increase(facts: Facts, contract: dict) -> dict | None:
    """Preiserhöhung aus letzter Zeit, mit den Mehrkosten im Jahr."""
    change = contract["price_change"]
    if not change or change["date"] < add_months(facts.today, -PRICE_MONTHS).isoformat():
        return None
    extra = round((abs(change["to_cents"]) - abs(change["from_cents"])) * PER_MONTH[contract["interval"]] * 12)
    return change | {"extra_cents": extra} if extra >= MIN_PRICE_CENTS else None


def _single_contracts(facts: Facts, grouped: set[int]) -> list[dict]:
    """Teurer geworden oder lange unverändert. Verträge aus einer Gruppe ähnlicher stehen schon dort."""
    found = []
    long_ago = add_months(facts.today, -UNCHANGED_MONTHS).isoformat()
    for contract in facts.lasting:
        slugs = facts.slugs(contract["category_id"])
        if contract["id"] in grouped or slugs & _FIXED:
            continue
        cost = yearly_cost(contract)
        item = {"name": contract["name"], "category_id": contract["category_id"], "category_name": contract["category_name"],
                "yearly_cents": cost, "contracts": [_contract(contract)],
                "effect_cents": 0, "limit_cents": None}
        if change := _increase(facts, contract):
            found.append(item | {"kind": "price", "key": f"price:{contract['id']}", "basis": change["date"],
                                 "weight": change["extra_cents"], "effect_cents": change["extra_cents"] // 12, "price_change": change})
            continue
        since = contract["price_change"]["date"] if contract["price_change"] else contract["first_date"]
        own = facts.categories[contract["category_id"]]["slug"] if contract["category_id"] else None
        if own in _COMPARABLE and not contract["variable_amount"] and since and since <= long_ago and cost >= MIN_YEARLY_CENTS:
            found.append(item | {"kind": "compare", "key": f"compare:{contract['id']}", "basis": str(contract["amount_cents"]),
                                 # Wie viel ein Wechsel bringt, ist unbekannt. Der Anteil bestimmt nur den Platz in der Liste.
                                 "weight": cost // 7, "since": since, "since_exact": contract["price_change"] is not None})
    return found


def _frequent_payees(facts: Facts) -> list[dict]:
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
        count, cost = len({p["tx_id"] for p in purchases}), spent(purchases)
        months = max(min(12, facts.covered[p["account_id"]]) for p in purchases)
        if count < max(months, MIN_MONTHS) or cost > count * SMALL_CENTS:
            continue
        yearly, category_id = facts.level(purchases), main_value(purchases, "category_id")
        if yearly < MIN_YEARLY_CENTS or facts.slugs(category_id) & _FIXED:
            continue
        finding = _finding(facts, "payee", key, category_id, basis=str(yearly), weight=yearly, payee_key=key, yearly_cents=yearly,
                           bank_key=main_value(purchases, "bank_key"), name=own[-1]["counterparty"]) | _halved(purchases, months, yearly)
        finding["from"] = facts.ago(months).isoformat()
        # Beim Bäcker um die Ecke ist weniger oft kein Vorschlag, den die Anwendung machen sollte.
        found.append(finding if need_of(facts, category_id) != "needed" else finding | {"effect_cents": 0, "limit_cents": None})
    return found


def _findings(facts: Facts) -> list[dict]:
    """Alle Hinweise, das voraussichtlich Lohnendste zuerst, auch ausgeblendete und vorgemerkte."""
    if len(facts.months) < MIN_MONTHS:
        return []
    similar = _similar_contracts(facts)
    grouped = {c["id"] for s in similar for c in s["contracts"]}
    new = _new_contracts(facts, grouped)
    single = _single_contracts(facts, grouped | {c["id"] for f in new for c in f["contracts"]})
    risen = _risen(facts)
    # Wer als neu auffällt, steht nicht noch einmal unter den vielen kleinen Zahlungen.
    known = {f["payee_key"] for f in risen if f["kind"] == "new"}
    found = risen + similar + new + single + [f for f in _frequent_payees(facts) if f["payee_key"] not in known] + _calmer_months(facts)
    return sorted(found, key=lambda f: -f["weight"])


def _levers(facts: Facts, findings: list[dict]) -> list[dict]:
    """Die drei Vorschläge, die am meisten bringen. Zuerst zählt, was neu oder teurer geworden ist, dann, was oft vorkommt."""
    ranked = sorted((f for f in findings if f["effect_cents"] >= MIN_EFFECT_CENTS),
                    key=lambda f: (f["kind"] in ("payee", "calm"), -f["effect_cents"]))
    chosen, categories = [], set()
    for finding in ranked:
        # Zwei Vorschläge zur selben Kategorie überschneiden sich. Verträge sind in den Ausgaben der Kategorien nicht enthalten.
        overlap = None if "contracts" in finding else finding["category_id"]
        if overlap in categories or len(chosen) == MAX_LEVERS:
            continue
        chosen.append(finding)
        if overlap is not None:
            categories.add(overlap)
    return chosen


class _GoalEffect:
    """Um wie viele Monate ein Sparziel früher erreicht ist, wenn jeden Monat mehr übrig bleibt."""

    def __init__(self, conn: sqlite3.Connection, today: date) -> None:
        self.name, self.missing, self.monthly = None, 0, 0
        overview = goals.overview(conn, today)
        chosen = conn.execute("SELECT first_goal_id FROM plan").fetchone()
        for account in overview["accounts"]:
            total = 0
            for goal in (g for g in overview["goals"] if g["account_id"] == account["account_id"]):
                total += goal["amount_cents"]
                missing = total - account["balance_cents"]
                if not goal["missing_cents"] or account["monthly_cents"] <= 0:
                    continue
                if chosen and goal["id"] == chosen["first_goal_id"]:
                    self.name, self.missing, self.monthly = goal["name"], missing, account["monthly_cents"]
                    return
                # Ohne wichtigstes Ziel: Das, auf das am längsten gespart wird, hat am meisten davon.
                if missing * self.monthly >= self.missing * account["monthly_cents"]:
                    self.name, self.missing, self.monthly = goal["name"], missing, account["monthly_cents"]

    def earlier(self, extra_cents: int) -> int:
        if not self.name:
            return 0
        return -(-self.missing // self.monthly) + self.missing // -(self.monthly + extra_cents)


def _still_hidden(finding: dict, basis: str) -> bool:
    if finding["kind"] in ("category", "payee", "new", "calm"):
        return int(finding["basis"]) * 5 < int(basis) * 6
    return set(finding["basis"].split(",")) <= set(basis.split(","))


def hide(conn: sqlite3.Connection, key: str, today: date) -> bool:
    """„Passt so“: ausblenden, bis sich daran etwas ändert."""
    finding = next((f for f in _findings(Facts(conn, today)) if f["key"] == key), None)
    if finding is None:
        return False
    conn.execute("INSERT OR REPLACE INTO savings_hidden(key, basis, created_at) VALUES (?, ?, ?)", (key, finding["basis"], now_iso()))
    return True


# --- Nötig oder verzichtbar -------------------------------------------------------------------------


def _needs(facts: Facts, tree: list[dict]) -> dict:
    """Ausgaben je Einordnung und die Kategorien dahinter."""
    result = {need: {"amount_cents": 0, "items": []} for need in ("needed", "optional", "open")}
    categories = []
    for group in tree:
        lines = [{**c, "need": need_of(facts, c["category_id"])} for c in group["children"] or [{**group, "children": None}]]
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
    facts = Facts(conn, today)
    if target["recurring_id"] is not None:
        contract = next((c for c in facts.running if c["id"] == target["recurring_id"]), None)
        if contract is None:
            raise SavingsError("Dieser Vertrag läuft nicht mehr.")
        return contract["name"], yearly_cost(contract)
    everything = [p for p in facts.spending if _belongs(target, p)]
    purchases, cost = facts.recent(everything), facts.level(everything)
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
    facts = Facts(conn, today)
    cost = facts.yearly([p for p in facts.spending if p["category_id"] == new])
    conn.execute("""UPDATE OR IGNORE savings_plans SET category_id = ?, limit_cents = limit_cents + ?, before_cents = before_cents + ?
                     WHERE category_id = ?""", (new, round(cost / 12), cost, old))


def _plans(facts: Facts) -> dict:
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
            after = [m.isoformat()[:7] for m in facts.months if m > date.fromisoformat(plan["created_at"][:10])]
            per = {m: spent([p for p in purchases if p["booking_date"][:7] == m]) for m in after}
            settled = len(after)
            # Monat für Monat, was daraus geworden ist
            plan |= {"results": [{"month": m, "cents": cents} for m, cents in per.items()][-SHOWN_RESULTS:],
                     "kept_count": sum(cents <= plan["limit_cents"] for cents in per.values()), "result_count": settled,
                     "total_saved_cents": per_month(plan["before_cents"] * settled, 12) - sum(per.values())}
            plan |= {"missing": not purchases, "since_months": settled if settled >= SETTLED_MONTHS else 0,
                     "month_cents": spent([p for p in purchases if p["booking_date"] >= facts.this_month.isoformat()])}
            if plan["category_id"] is not None:
                plan["name"] = facts.categories[plan["category_id"]]["name"]
            current = facts.yearly(purchases, min(12, settled)) if settled >= SETTLED_MONTHS else facts.level(purchases)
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
        around = categories.get(main_value(purchases, "category_id")) or payees.get(main_value(purchases, "bank_key"))
        if around and around is not plan:
            plan["part_of"] = around["name"]
            inside[around["id"]].append(plan)

    def together(plan: dict) -> int:
        return max(plan["effect_cents"], sum(together(p) for p in inside[plan["id"]]))

    return {"items": items, "open_count": sum(not p["done"] and not p["missing"] for p in items),
            "yearly_cents": sum(together(p) for p in items if not p["part_of"])}


def overview(conn: sqlite3.Connection, today: date) -> dict:
    facts = Facts(conn, today)
    months = len(facts.months)
    result = {"ready": months >= MIN_MONTHS, "months_available": months, "min_months": MIN_MONTHS, "plans": _plans(facts)}
    if not result["ready"]:
        return result
    hidden = {r["key"]: r["basis"] for r in conn.execute("SELECT key, basis FROM savings_hidden")}
    # Vorgemerkte Verträge sind schon in `lasting` ausgenommen, damit aus ihrer Gruppe die übrigen bleiben.
    planned = {(column, p[column]) for p in result["plans"]["items"] for column in ("category_id", "payee_key")}
    findings, hidden_count = [], 0
    for finding in _findings(facts):
        if finding["kind"] in ("category", "calm") and ("category_id", finding["category_id"]) in planned:
            continue
        if "payee_key" in finding and planned & {("payee_key", finding["payee_key"]), ("payee_key", finding["bank_key"]),
                                                 ("category_id", finding["category_id"])}:
            continue
        if finding["key"] in hidden and _still_hidden(finding, hidden[finding["key"]]):
            hidden_count += 1
            continue
        findings.append(finding)
    levers = _levers(facts, findings)
    chosen = {f["key"] for f in levers}
    others = [f for f in findings if f["key"] not in chosen and f["kind"] != "calm"]
    frequent = [f["key"] for f in others if f["kind"] == "payee"][MAX_FREQUENT:]
    effect = _GoalEffect(conn, today) if levers else None

    def public(finding: dict) -> dict:
        return {k: v for k, v in finding.items() if k not in ("basis", "weight", "bank_key")}

    first, last = facts.months[-facts.window], month_end(facts.months[-1])
    summary = reports.summary(conn, first, last)
    return result | {
        "from": first.isoformat(), "to": last.isoformat(), "months": facts.window,
        "expense_cents": summary["totals"]["expense_cents"], "needs": _needs(facts, summary["expense_categories"]),
        "uncategorized_count": summary["uncategorized_count"], "trend_months": trends.MIN_MONTHS,
        "levers": [public(f) | {"earlier_months": effect.earlier(f["effect_cents"])} for f in levers], "goal": effect.name if effect else None,
        "findings": [public(f) for f in others if f["key"] not in frequent], "hidden_count": hidden_count,
        "balance": comparison.balance(facts), "quarters": comparison.quarters(facts),
        "details": {"none" if c is None else str(c): comparison.detail(facts, group, next(iter(facts.trends[c]), None))
                    for c, group in by(facts.spending, "category_id").items()}}
