"""PayPal- und Amazon-Dateien einlesen und den Bankumsätzen zuordnen."""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from .. import db
from ..importers import StatementError
from ..importers import orders as files
from ..services import orders
from ..services.backup import create_backup
from ..textnorm import clean
from .deps import Db, OpenVault, require
from .imports import read_upload

router = APIRouter(prefix="/api/orders", tags=["PayPal und Amazon"])


class LinkIn(BaseModel):
    transaction_id: int
    order_ids: list[int] = Field(min_length=1, max_length=100)


class OrderIds(BaseModel):
    order_ids: list[int] = Field(min_length=1, max_length=5000)


def _mapping(raw: str) -> files.OrderMapping | None:
    if not raw:
        return None
    try:
        mapping = files.OrderMapping(**json.loads(raw))
        mapping.check()
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Die Spaltenzuordnung ist ungültig.") from exc
    return mapping


def _parse(conn, data: bytes, provider: str, mapping: files.OrderMapping | None
           ) -> tuple[str, files.OrderMapping, files.OrderFile | None]:
    """(Text, Zuordnung, Inhalt). Inhalt None: die Zuordnung ist noch unvollständig."""
    if provider and provider not in files.PROVIDERS:
        raise HTTPException(422, "Unbekannte Herkunft der Datei.")
    try:
        text = files.read_text(data)
        if mapping is None:
            mapping = files.guess_mapping(text, provider)
            if mapping is None:
                raise StatementError("Die Datei sieht nicht nach einem Export von PayPal oder Amazon aus.")
            saved = conn.execute("SELECT mapping FROM csv_profiles WHERE header_key = ?",
                                 (files.header_key(text, mapping),)).fetchone()
            if saved:
                mapping = files.OrderMapping(**{**json.loads(saved["mapping"]), "header_row": mapping.header_row})
        return text, mapping, files.parse(text, mapping) if mapping.usable else None
    except StatementError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/preview")
def preview(conn: Db, file: Annotated[UploadFile, File()], provider: Annotated[str, Form()] = "",
            mapping: Annotated[str, Form()] = "") -> dict:
    """Datei auswerten, ohne etwas zu speichern."""
    text, used, content = _parse(conn, read_upload(file), provider, _mapping(mapping))
    known = {r[0] for r in conn.execute("SELECT reference FROM orders WHERE provider = ?", (used.provider,))}
    return {
        "provider": used.provider, "provider_name": files.PROVIDERS[used.provider],
        "mapping": used.as_dict(), "table": files.table_preview(text, used), "complete": content is not None,
        "unreadable": content.unreadable if content else 0, "foreign": content.foreign if content else 0,
        "orders": [{"date": o.date.isoformat(), "amount_cents": o.amount_cents, "merchant": o.merchant,
                    "items": [i.name for i in o.items], "known": o.reference in known}
                   for o in sorted(content.orders, key=lambda o: o.date, reverse=True)] if content else [],
    }


@router.post("/commit")
def commit(conn: Db, vault: OpenVault, file: Annotated[UploadFile, File()], provider: Annotated[str, Form()] = "",
           mapping: Annotated[str, Form()] = "") -> dict:
    text, used, content = _parse(conn, read_upload(file), provider, _mapping(mapping))
    if content is None:
        raise HTTPException(422, "Bitte zuerst die Spalten für Datum, Betrag und Name zuordnen.")
    if not content.orders:
        raise HTTPException(422, "Die Datei enthält keine Zahlungen.")
    create_backup(vault, "vor-import")
    result = orders.store(conn, content, clean(file.filename) or files.PROVIDERS[used.provider])
    conn.execute(
        "INSERT INTO csv_profiles(name, header_key, mapping, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(header_key) DO UPDATE SET mapping = excluded.mapping",
        (clean(file.filename), files.header_key(text, used), json.dumps(used.as_dict()), db.now_iso()))
    return {"import_id": result.import_id, "new": result.new_count, "known": result.known_count,
            "linked": result.linked_count, "unclear": len(orders.unclear(conn))}


@router.get("/imports")
def list_imports(conn: Db) -> list[dict]:
    return orders.list_imports(conn)


@router.delete("/imports/{import_id}")
def undo(import_id: int, conn: Db, vault: OpenVault) -> dict:
    require(conn, "order_imports", import_id, "Import")
    create_backup(vault, "vor-ruecknahme")
    orders.undo(conn, import_id)
    return {"ok": True}


@router.get("/unclear")
def list_unclear(conn: Db) -> list[dict]:
    return orders.unclear(conn)


@router.post("/link")
def link(body: LinkIn, conn: Db) -> dict:
    require(conn, "transactions", body.transaction_id, "Umsatz")
    for order_id in body.order_ids:
        require(conn, "orders", order_id, "Zahlung")
    orders.link(conn, body.transaction_id, body.order_ids)
    return {"ok": True}


@router.post("/ignore")
def ignore(body: OrderIds, conn: Db) -> dict:
    for order_id in body.order_ids:
        require(conn, "orders", order_id, "Zahlung")
    orders.ignore(conn, body.order_ids)
    return {"ok": True}
