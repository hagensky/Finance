from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from ..services import receipts
from .deps import Db, require

router = APIRouter(prefix="/api", tags=["Belege"])
# Strenger als für die Oberfläche: Ein Beleg braucht weder Skripte noch Verbindungen.
_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


async def file_content(request: Request) -> bytes:
    """Datei direkt aus der Anfrage. Ein Formular würde größere Dateien lesbar auf der Festplatte zwischenlagern."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > receipts.MAX_BYTES:
            raise HTTPException(413, "Der Beleg ist größer als 10 MB.")
    return bytes(content)


@router.get("/transactions/{transaction_id}/receipts")
def list_receipts(transaction_id: int, conn: Db) -> list[dict]:
    require(conn, "transactions", transaction_id, "Umsatz")
    return receipts.by_transaction(conn, [transaction_id])[transaction_id]


# Der Inhalt steht vor der Datenbank: Sie soll nicht offen sein, solange die Datei noch übertragen wird.
@router.post("/transactions/{transaction_id}/receipts", status_code=201)
def add_receipt(transaction_id: int, content: Annotated[bytes, Depends(file_content)], conn: Db,
                name: Annotated[str, Query(max_length=1000)] = "") -> dict:
    require(conn, "transactions", transaction_id, "Umsatz")
    try:
        return {"id": receipts.store(conn, transaction_id, name, content)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/receipts/{receipt_id}")
def show_receipt(receipt_id: int, conn: Db) -> Response:
    receipt = require(conn, "receipts", receipt_id, "Beleg")
    return Response(receipt["content"], media_type=receipt["media_type"], headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(receipt['name'], safe='')}",
        "Content-Security-Policy": _CSP, "Cross-Origin-Resource-Policy": "same-origin"})


@router.delete("/receipts/{receipt_id}")
def delete_receipt(receipt_id: int, conn: Db) -> dict:
    require(conn, "receipts", receipt_id, "Beleg")
    conn.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
    return {"ok": True}
