from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from ..db import now_iso
from ..services import savings
from .deps import Db, require, update_row

router = APIRouter(prefix="/api/savings", tags=["Sparpotenzial"])
Limit = Annotated[int, Field(ge=0, le=10**13)]


class FindingKey(BaseModel):
    key: str = Field(min_length=1, max_length=300)


Need = Literal["needed", "optional", "open"]


class NeedsIn(BaseModel):
    groups: dict[int, Need] = Field({}, max_length=2000)  # Hauptkategorien, gilt für alles darunter
    needs: dict[int, Need] = Field({}, max_length=2000)  # einzelne Kategorien, geht vor


class PlanIn(BaseModel):
    """Genau eines von Vertrag, Kategorie und Empfänger. Ohne Höchstbetrag soll ein Vertrag gekündigt werden."""

    recurring_id: int | None = None
    category_id: int | None = None
    payee_key: str | None = Field(None, min_length=1, max_length=300)
    limit_cents: Limit | None = None

    @model_validator(mode="after")
    def one_target(self) -> PlanIn:
        if sum(v is not None for v in (self.recurring_id, self.category_id, self.payee_key)) != 1:
            raise ValueError("Bitte genau einen Vertrag, eine Kategorie oder einen Empfänger angeben.")
        return self


class PlanPatch(BaseModel):
    limit_cents: Limit | None


def _check(limit_cents: int | None, before_cents: int, is_contract: bool) -> None:
    if limit_cents is None and not is_contract:
        raise HTTPException(422, "Bitte einen Höchstbetrag im Monat eingeben.")
    try:
        savings.check_limit(limit_cents, before_cents)
    except savings.SavingsError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def overview(conn: Db) -> dict:
    return savings.overview(conn, date.today())


@router.post("/hide")
def hide(body: FindingKey, conn: Db) -> dict:
    """„Passt so“: ausblenden, bis sich daran etwas ändert."""
    if not savings.hide(conn, body.key, date.today()):
        raise HTTPException(404, "Dieser Hinweis ist nicht mehr aktuell.")
    return {"ok": True}


@router.post("/show")
def show(body: FindingKey, conn: Db) -> dict:
    conn.execute("DELETE FROM savings_hidden WHERE key = ?", (body.key,))
    return {"ok": True}


@router.delete("/hidden")
def show_all(conn: Db) -> dict:
    conn.execute("DELETE FROM savings_hidden")
    return {"ok": True}


@router.put("/needs")
def set_needs(body: NeedsIn, conn: Db) -> dict:
    # Auch Unterkategorien ohne Ausgaben: Sonst behielten sie eine frühere Festlegung, von der im Dialog nichts zu sehen war.
    conn.executemany("UPDATE categories SET need = ? WHERE (id = ? OR parent_id = ?) AND kind = 'expense'",
                     [(n, i, i) for i, n in body.groups.items()])
    conn.executemany("UPDATE categories SET need = ? WHERE id = ? AND kind = 'expense'", [(n, i) for i, n in body.needs.items()])
    return {"ok": True}


@router.post("/plans", status_code=201)
def create_plan(body: PlanIn, conn: Db) -> dict:
    """Zum Ändern vormerken. Der bisherige Jahresbetrag wird festgehalten, damit sich die Wirkung später messen lässt."""
    values = body.model_dump()
    if body.category_id is not None and require(conn, "categories", body.category_id, "Kategorie")["kind"] != "expense":
        raise HTTPException(422, "Das geht nur bei Ausgaben.")
    try:
        name, before = savings.cost_of(conn, values, date.today())
    except savings.SavingsError as exc:
        raise HTTPException(422, str(exc)) from exc
    _check(body.limit_cents, before, body.recurring_id is not None)
    if body.recurring_id is not None:
        # Wer einen erkannten Vertrag ändern will, hat ihn damit bestätigt.
        conn.execute("UPDATE recurring SET status = 'active' WHERE id = ? AND status = 'suggested'", (body.recurring_id,))
    return {"id": conn.execute(
        """INSERT INTO savings_plans(recurring_id, category_id, payee_key, name, limit_cents, before_cents, created_at)
           VALUES (:recurring_id, :category_id, :payee_key, :name, :limit_cents, :before_cents, :created_at)""",
        {**values, "name": name, "before_cents": before, "created_at": now_iso()}).lastrowid}


@router.patch("/plans/{plan_id}")
def change_plan(plan_id: int, body: PlanPatch, conn: Db) -> dict:
    plan = require(conn, "savings_plans", plan_id, "Eintrag")
    _check(body.limit_cents, plan["before_cents"], plan["recurring_id"] is not None)
    update_row(conn, "savings_plans", plan_id, body.model_dump())
    return {"ok": True}


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: int, conn: Db) -> dict:
    conn.execute("DELETE FROM savings_plans WHERE id = ?", (plan_id,))
    return {"ok": True}
