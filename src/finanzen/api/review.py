from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services import review
from .deps import Db, require

router = APIRouter(prefix="/api", tags=["Zuordnung prüfen"])


class AnswerIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    category_id: int
    mode: Literal["always", "learn", "once", "ask"] = "always"


class OlderIn(BaseModel):
    active: bool


class PayeeIn(BaseModel):
    payee_key: str = Field(min_length=1, max_length=200)
    incoming: bool


class ChoiceIn(PayeeIn):
    mode: Literal["learn", "always", "ask"]


@router.get("/review")
def list_questions(conn: Db) -> dict:
    return review.questions(conn)


@router.post("/review/answer")
def answer(body: AnswerIn, conn: Db) -> dict:
    require(conn, "categories", body.category_id, "Kategorie")
    for transaction_id in body.ids:
        require(conn, "transactions", transaction_id, "Umsatz")
    return {"also_cleared": review.answer(conn, body.ids, body.category_id, body.mode)}


@router.post("/review/undo")
def undo(conn: Db) -> dict:
    if not review.undo_answer(conn):
        raise HTTPException(409, "Es gibt keine Antwort, die sich zurücknehmen lässt.")
    return {"ok": True}


@router.post("/review/older")
def older(body: OlderIn, conn: Db) -> dict:
    return {"found": review.show_older(conn, body.active)}


@router.get("/learned")
def list_learned(conn: Db) -> dict:
    return {"entries": review.learned(conn), "statistics": review.statistics(conn)}


@router.put("/learned")
def change_learned(body: ChoiceIn, conn: Db) -> dict:
    entry = next((e for e in review.learned(conn) if (e["payee_key"], e["incoming"]) == (body.payee_key, body.incoming)), None)
    if entry is None:
        raise HTTPException(404, "Zu diesem Empfänger ist nichts gelernt.")
    if body.mode == "always" and not entry["categories"]:
        raise HTTPException(422, "Zu diesem Empfänger ist noch keine Kategorie bekannt.")
    review.set_choice(conn, body.payee_key, body.incoming, entry["name"], body.mode,
                      entry["categories"][0]["id"] if entry["categories"] else None)
    return {"ok": True}


@router.post("/learned/forget")
def forget(body: PayeeIn, conn: Db) -> dict:
    review.forget(conn, body.payee_key, body.incoming)
    return {"ok": True}
