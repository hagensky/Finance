from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from ..services import categories, review
from .deps import Db, require

router = APIRouter(prefix="/api", tags=["Zuordnung prüfen"])
Mode = Literal["always", "learn", "once", "ask"]


class AnswerIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    category_id: int
    mode: Mode = "always"


class NewCategoryIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    parent_id: int | None = None
    mode: Mode = "always"


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class OlderIn(BaseModel):
    active: bool


class PayeeIn(BaseModel):
    payee_key: str = Field(min_length=1, max_length=1000)
    incoming: bool


class ChoiceIn(PayeeIn):
    mode: Literal["learn", "always", "ask"]


@router.get("/review")
def list_questions(conn: Db) -> dict:
    return {**review.questions(conn, propose=categories.proposer(conn)), "created": categories.notices(conn)}


@router.post("/review/answer")
def answer(body: AnswerIn, conn: Db) -> dict:
    require(conn, "categories", body.category_id, "Kategorie")
    for transaction_id in body.ids:
        require(conn, "transactions", transaction_id, "Umsatz")
    return {"also_cleared": review.answer(conn, body.ids, body.category_id, body.mode)}


@router.post("/review/new-category", status_code=201)
def answer_with_new_category(body: NewCategoryIn, conn: Db) -> dict:
    if body.parent_id is not None and require(conn, "categories", body.parent_id, "Hauptkategorie")["parent_id"] is not None:
        raise HTTPException(422, "Unterkategorien können nur unter einer Hauptkategorie liegen.")
    for transaction_id in body.ids:
        require(conn, "transactions", transaction_id, "Umsatz")
    try:
        category_id, cleared = categories.create_for(conn, body.ids, body.name, body.parent_id, body.mode)
    except categories.Duplicate as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"id": category_id, "also_cleared": cleared}


@router.post("/review/reject-category")
def reject_category(body: NameIn, conn: Db) -> dict:
    categories.reject(conn, body.name)
    return {"ok": True}


@router.post("/review/created/{notice_id}/seen")
def created_seen(notice_id: int, conn: Db) -> dict:
    conn.execute("UPDATE assignment_log SET seen = 1 WHERE id = ? AND kind = 'category'", (notice_id,))
    return {"ok": True}


@router.post("/review/created/{notice_id}/undo")
def created_undo(notice_id: int, conn: Db) -> dict:
    if not categories.undo_created(conn, notice_id):
        raise HTTPException(404, "Diese Kategorie gibt es nicht mehr.")
    return {"ok": True}


@router.post("/review/undo")
def undo(conn: Db) -> dict:
    if not categories.undo_answer(conn):
        raise HTTPException(409, "Es gibt keine Antwort, die sich zurücknehmen lässt.")
    return {"ok": True}


@router.post("/review/undo/{copy_id}")
def undo_copy(copy_id: int, conn: Db) -> dict:
    if review.undo_answer(conn, copy_id) is None:
        raise HTTPException(409, "Das lässt sich nicht mehr zurücknehmen.")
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
