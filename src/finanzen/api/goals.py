from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import AfterValidator, BaseModel, Field

from ..db import now_iso
from ..services import goals, plan, seasonal
from .deps import Db, require, update_row

router = APIRouter(prefix="/api", tags=["Sparziele und Saisonales"])


class GoalIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    amount_cents: int = Field(gt=0, le=10**13)
    target_date: date | None = None
    account_id: int


class GoalOrder(BaseModel):
    ids: list[int] = Field(max_length=500)


def check_account(conn, account_id: int) -> None:
    if require(conn, "accounts", account_id, "Konto")["type"] in ("credit_card", "loan"):
        raise HTTPException(422, "Auf Kreditkarten und Kreditkonten lässt sich nicht sparen. Bitte ein anderes Konto wählen.")


@router.get("/goals")
def list_goals(conn: Db) -> dict:
    return goals.overview(conn, date.today())


@router.post("/goals", status_code=201)
def create_goal(body: GoalIn, conn: Db) -> dict:
    check_account(conn, body.account_id)
    plan.forget_deleted_goals(conn)  # Frühere Fassungen haben beim Löschen eines Kontos welche übrig gelassen.
    return {"id": conn.execute(
        """INSERT INTO goals(name, amount_cents, target_date, account_id, position, created_at)
           VALUES (:name, :amount_cents, :target_date, :account_id,
                   (SELECT COALESCE(MAX(position), 0) + 1 FROM goals WHERE account_id = :account_id), :created_at)""",
        {**body.model_dump(mode="json"), "created_at": now_iso()}).lastrowid}


@router.put("/goals/{goal_id}")
def update_goal(goal_id: int, body: GoalIn, conn: Db) -> dict:
    current = require(conn, "goals", goal_id, "Sparziel")
    values = body.model_dump(mode="json")
    if body.account_id != current["account_id"]:
        check_account(conn, body.account_id)
        values["position"] = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM goals WHERE account_id = ?",
                                          (body.account_id,)).fetchone()[0]
    update_row(conn, "goals", goal_id, values)
    return {"ok": True}


@router.post("/goals/order")
def order_goals(body: GoalOrder, conn: Db) -> dict:
    """Reihenfolge der Ziele, das wichtigste zuerst."""
    conn.executemany("UPDATE goals SET position = ? WHERE id = ?", [(i, goal_id) for i, goal_id in enumerate(body.ids, 1)])
    return {"ok": True}


@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: int, conn: Db) -> dict:
    conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
    plan.forget_deleted_goals(conn)
    return {"ok": True}


# --- Saisonales -------------------------------------------------------------------------------------


def _not_zero(amount: int) -> int:
    if not amount:
        raise ValueError("Bitte einen Betrag angeben.")
    return amount


SeasonalAmount = Annotated[int, Field(ge=-(10**13), le=10**13), AfterValidator(_not_zero)]  # Ausgaben negativ


class SeasonalIn(BaseModel):
    category_id: int
    month: int = Field(ge=1, le=12)
    amount_cents: SeasonalAmount
    based_on: str = Field(pattern=r"^\d{4}-\d{2}$")
    status: Literal["accepted", "rejected"]


class SeasonalPatch(BaseModel):
    amount_cents: SeasonalAmount


@router.get("/seasonal")
def list_seasonal(conn: Db) -> dict:
    rejected = conn.execute("SELECT COUNT(*) FROM seasonal_items WHERE status = 'rejected'").fetchone()[0]
    suggestions = seasonal.suggestions(conn, date.today())
    return {"accepted": seasonal.accepted(conn), "automatic": suggestions.pop("automatic"), "suggestions": suggestions,
            "rejected_count": rejected}


@router.post("/seasonal", status_code=201)
def decide_seasonal(body: SeasonalIn, conn: Db) -> dict:
    """Vorschlag annehmen oder ablehnen."""
    require(conn, "categories", body.category_id, "Kategorie")
    conn.execute(
        """INSERT INTO seasonal_items(category_id, month, amount_cents, based_on, status, created_at)
           VALUES (:category_id, :month, :amount_cents, :based_on, :status, :created_at)
           ON CONFLICT(category_id, month) DO UPDATE SET amount_cents = excluded.amount_cents, based_on = excluded.based_on,
               status = excluded.status, created_at = excluded.created_at""", {**body.model_dump(), "created_at": now_iso()})
    return {"ok": True}


@router.patch("/seasonal/{item_id}")
def change_seasonal(item_id: int, body: SeasonalPatch, conn: Db) -> dict:
    require(conn, "seasonal_items", item_id, "Posten")
    update_row(conn, "seasonal_items", item_id, body.model_dump())
    return {"ok": True}


@router.delete("/seasonal/{item_id}")
def delete_seasonal(item_id: int, conn: Db) -> dict:
    """Entscheidung vergessen. Ist der Monat weiterhin auffällig, erscheint der Vorschlag wieder."""
    conn.execute("DELETE FROM seasonal_items WHERE id = ?", (item_id,))
    return {"ok": True}


@router.delete("/seasonal")
def forget_rejected(conn: Db) -> dict:
    """Abgelehnte Vorschläge wieder anzeigen."""
    conn.execute("DELETE FROM seasonal_items WHERE status = 'rejected'")
    return {"ok": True}
