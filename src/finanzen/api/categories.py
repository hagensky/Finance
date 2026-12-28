from __future__ import annotations

import re
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import db
from ..services import categories as tree
from ..services import enrich, marks, recurring, rules, savings
from .deps import Db, TaxType, require, update_row

router = APIRouter(prefix="/api", tags=["Kategorien und Regeln"])


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    parent_id: int | None = None
    kind: Literal["income", "expense", "transfer"] = "expense"


class CategoryPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    parent_id: int | None = None


class RuleIn(BaseModel):
    field: Literal["any", "counterparty", "purpose", "iban", "creditor_id"] = "any"
    match_type: Literal["contains", "equals", "regex"] = "contains"
    pattern: str = Field(min_length=1, max_length=200)
    amount_min: int | None = None
    amount_max: int | None = None
    account_id: int | None = None
    category_id: int | None = None
    tag: str = Field("", max_length=marks.MAX_TAG_LENGTH)
    tax_type: TaxType | None = None
    priority: int = 100
    active: bool = True


@router.get("/categories")
def list_categories(conn: Db) -> list[dict]:
    return db.rows(conn.execute(
        """SELECT c.id, c.slug, c.name, c.parent_id, c.kind, p.name AS parent_name,
                  (SELECT COUNT(*) FROM transactions t WHERE t.category_id = c.id) AS transaction_count
             FROM categories c LEFT JOIN categories p ON p.id = c.parent_id ORDER BY c.sort_order, c.id"""))


@router.get("/categories/like")
def similar_category(conn: Db, name: str, kind: Literal["income", "expense", "transfer"] = "expense") -> dict:
    """Gibt es schon eine Kategorie, die mit diesem Namen gemeint sein könnte?"""
    return {"category": tree.like(conn, name, kind)}


def _check_parent(conn, parent_id: int | None, kind: str, own_id: int | None = None) -> None:
    if parent_id is None:
        return
    parent = require(conn, "categories", parent_id, "Hauptkategorie")
    if parent["parent_id"] is not None or parent_id == own_id:
        raise HTTPException(422, "Unterkategorien können nur unter einer Hauptkategorie liegen.")
    if parent["kind"] != kind:
        raise HTTPException(422, "Haupt- und Unterkategorie müssen dieselbe Art haben.")
    if own_id and conn.execute("SELECT 1 FROM categories WHERE parent_id = ?", (own_id,)).fetchone():
        raise HTTPException(422, "Diese Kategorie hat selbst Unterkategorien.")


@router.post("/categories", status_code=201)
def create_category(body: CategoryIn, conn: Db) -> dict:
    _check_parent(conn, body.parent_id, body.kind)
    category_id = tree.create(conn, body.name, body.parent_id, body.kind)
    return {"id": category_id}


@router.patch("/categories/{category_id}")
def update_category(category_id: int, body: CategoryPatch, conn: Db) -> dict:
    current = require(conn, "categories", category_id, "Kategorie")
    values = body.model_dump(exclude_unset=True)
    if "parent_id" in values:
        _check_parent(conn, values["parent_id"], current["kind"], category_id)
    if values.get("name", current["name"]) != current["name"]:
        tree.reject(conn, current["name"])  # Den alten Namen legt die Anwendung nicht von selbst wieder an.
    update_row(conn, "categories", category_id, values)
    return {"ok": True}


@router.delete("/categories/{category_id}")
def delete_category(category_id: int, conn: Db, move_to: int | None = None) -> dict:
    """Kategorie löschen; ihre Umsätze wandern nach `move_to` oder werden wieder unkategorisiert."""
    current = require(conn, "categories", category_id, "Kategorie")
    if current["kind"] == "transfer" and current["slug"]:
        raise HTTPException(422, "Diese Kategorie wird für erkannte Umbuchungen gebraucht.")
    if move_to is not None:
        if move_to == category_id:
            raise HTTPException(422, "Bitte eine andere Zielkategorie wählen.")
        target = require(conn, "categories", move_to, "Zielkategorie")
        if target["parent_id"] == category_id:
            raise HTTPException(422, "Die Zielkategorie würde als Unterkategorie mit gelöscht. Bitte eine andere wählen.")
        savings.move_category(conn, category_id, move_to, date.today())
        for table in ("transactions", "transaction_splits", "rules", "recurring", "payee_choices"):
            conn.execute(f"UPDATE {table} SET category_id = ? WHERE category_id = ?", (move_to, category_id))
        conn.execute("UPDATE transactions SET auto_category_id = ? WHERE auto_category_id = ?", (move_to, category_id))
        if target["kind"] == "expense":  # Budgets gibt es nur für Ausgaben. Hat die Zielkategorie schon eines, gilt das.
            conn.execute("UPDATE OR IGNORE budgets SET category_id = ? WHERE category_id = ?", (move_to, category_id))
        # Gibt es für die Zielkategorie im selben Monat schon einen saisonalen Posten, gilt der.
        conn.execute("UPDATE OR IGNORE seasonal_items SET category_id = ? WHERE category_id = ?", (move_to, category_id))
    tree.remove(conn, category_id)
    rules.remove_empty(conn)
    return {"ok": True}


# --- Regeln ---------------------------------------------------------------------------------------


@router.get("/rules")
def list_rules(conn: Db) -> list[dict]:
    return db.rows(conn.execute(
        """SELECT r.*, c.name AS category_name, a.name AS account_name, g.name AS tag FROM rules r
             LEFT JOIN categories c ON c.id = r.category_id LEFT JOIN accounts a ON a.id = r.account_id
             LEFT JOIN tags g ON g.id = r.tag_id
            ORDER BY r.priority, r.id"""))


def _validate_rule(conn, body: RuleIn) -> None:
    if body.category_id is not None:
        require(conn, "categories", body.category_id, "Kategorie")
    elif not body.tag.strip() and not body.tax_type:
        raise HTTPException(422, "Bitte eine Kategorie, ein Schlagwort oder eine Steuerart wählen.")
    if body.match_type == "regex":
        try:
            re.compile(body.pattern)
        except re.error as exc:
            raise HTTPException(422, f"Der reguläre Ausdruck ist ungültig: {exc}") from exc


def _values(conn, body: RuleIn) -> dict:
    return {**body.model_dump(exclude={"tag"}), "tag_id": marks.get_tag(conn, body.tag) if body.tag.strip() else None}


@router.post("/rules/preview")
def preview_rule(body: RuleIn, conn: Db) -> dict:
    """Welche vorhandenen Umsätze trifft die Regel?"""
    _validate_rule(conn, body)
    rule = rules.Rule(id=0, **body.model_dump(exclude={"priority", "active", "tag"}))
    hits = [dict(t) for t in conn.execute("SELECT * FROM transactions ORDER BY booking_date DESC") if rule.matches(dict(t))]
    keys = ("id", "booking_date", "counterparty", "purpose", "amount_cents")
    return {"count": len(hits), "examples": [{k: t[k] for k in keys} for t in hits[:5]]}


@router.post("/rules", status_code=201)
def create_rule(body: RuleIn, conn: Db) -> dict:
    _validate_rule(conn, body)
    rule_id = conn.execute(
        """INSERT INTO rules(field, match_type, pattern, amount_min, amount_max, account_id, category_id, tag_id, tax_type,
                             priority, active, created_at)
           VALUES (:field, :match_type, :pattern, :amount_min, :amount_max, :account_id, :category_id, :tag_id, :tax_type,
                   :priority, :active, :created_at)""",
        {**_values(conn, body), "created_at": db.now_iso()}).lastrowid
    return {"id": rule_id, "changed": enrich.rules_changed(conn)}


@router.put("/rules/{rule_id}")
def update_rule(rule_id: int, body: RuleIn, conn: Db) -> dict:
    require(conn, "rules", rule_id, "Regel")
    _validate_rule(conn, body)
    update_row(conn, "rules", rule_id, _values(conn, body))
    return {"ok": True, "changed": enrich.rules_changed(conn)}


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int, conn: Db) -> dict:
    conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
    return {"ok": True, "changed": enrich.rules_changed(conn)}


@router.post("/categorize")
def run_categorization(conn: Db) -> dict:
    changed, transfers = enrich.everything(conn)
    recurring.refresh(conn)
    return {"changed": changed, "transfers": transfers}
