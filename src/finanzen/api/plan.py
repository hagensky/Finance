from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..services import plan
from .deps import Db, require
from .goals import check_account

router = APIRouter(prefix="/api/plan", tags=["Mein Plan"])
Amount = Annotated[int, Field(gt=0, le=10**13)]
Kind = Annotated[str, Field(pattern=r"^(reserve|loan|pot|spare|payday|date:\d{1,18})$")]


class AnswersIn(BaseModel):
    income_safe: bool
    dependants: bool
    reserve_goal_id: int | None = None
    reserve_cents: Amount
    account_id: int | None = None  # nur ohne vorhandenes Sparziel
    first_goal_id: int | None = None


class AssumptionsIn(BaseModel):
    growth_permille: int = Field(ge=0, le=100)
    rest_to_depot: bool
    stop_year: int | None = Field(None, ge=2000, le=2200)
    pension_cents: int = Field(0, ge=0, le=10**10)


class DecisionIn(BaseModel):
    accepted: bool
    amount_cents: int | None = Field(None, ge=0, le=10**13)


def _require_plan(conn) -> None:
    if plan.answers(conn) is None:
        raise HTTPException(409, "Bitte beantworte zuerst die Fragen zu deinem Plan.")


@router.get("")
def overview(conn: Db) -> dict:
    return plan.overview(conn, date.today())


@router.get("/week")
def week(conn: Db) -> dict:
    return plan.week(conn, date.today())


@router.get("/preview")
def preview(conn: Db, goal_id: int, amount_cents: Annotated[int, Query(gt=0, le=10**13)]) -> dict:
    try:
        return plan.preview(conn, date.today(), goal_id, amount_cents)
    except plan.PlanError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.put("")
def save_answers(body: AnswersIn, conn: Db) -> dict:
    if body.reserve_goal_id is None:
        if body.account_id is None:
            raise HTTPException(422, "Bitte wähle das Konto, auf dem das Geld für Notfälle liegt.")
        check_account(conn, body.account_id)
    if body.first_goal_id is not None:
        require(conn, "goals", body.first_goal_id, "Sparziel")
    try:
        plan.save_answers(conn, date.today(), **body.model_dump())
    except plan.PlanError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"ok": True}


@router.put("/assumptions")
def save_assumptions(body: AssumptionsIn, conn: Db) -> dict:
    _require_plan(conn)
    if body.stop_year is not None and body.stop_year <= date.today().year:
        raise HTTPException(422, "Bitte ein Jahr in der Zukunft eingeben.")
    conn.execute("""UPDATE plan SET growth_permille = :growth_permille, rest_to_depot = :rest_to_depot, stop_year = :stop_year,
                        pension_cents = :pension_cents""", body.model_dump())
    return {"ok": True}


@router.put("/decisions/{kind}")
def decide(kind: Kind, body: DecisionIn, conn: Db) -> dict:
    _require_plan(conn)
    if kind == "pot" and body.accepted and body.amount_cents is None:
        raise HTTPException(422, "Bitte einen Betrag im Monat eingeben.")
    plan.decide(conn, kind, body.accepted, body.amount_cents)
    return {"ok": True}


@router.delete("/decisions/{kind}")
def undo(kind: Kind, conn: Db) -> dict:
    conn.execute("DELETE FROM plan_decisions WHERE kind = ?", (kind,))
    return {"ok": True}


@router.post("/checked")
def checked(conn: Db) -> dict:
    conn.execute("UPDATE plan SET checked_at = ?", (date.today().isoformat(),))
    return {"ok": True}


@router.put("/pot/{transaction_id}")
def leave_out(transaction_id: int, conn: Db) -> dict:
    """Zählt nicht zu den freien Wünschen, weil es aus einem Sparziel bezahlt ist."""
    require(conn, "transactions", transaction_id, "Umsatz")
    conn.execute("INSERT OR IGNORE INTO pot_exclusions(transaction_id) VALUES (?)", (transaction_id,))
    return {"ok": True}


@router.delete("/pot/{transaction_id}")
def count_again(transaction_id: int, conn: Db) -> dict:
    conn.execute("DELETE FROM pot_exclusions WHERE transaction_id = ?", (transaction_id,))
    return {"ok": True}
