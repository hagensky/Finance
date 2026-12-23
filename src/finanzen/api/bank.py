from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from .. import db
from ..banking.base import BankError, ConnectionSettings
from ..banking.fints_connector import DKB, FinTSConnector
from ..banking.sync import SyncManager
from ..demo import DemoConnector
from ..services.backup import create_backup
from .deps import Cfg, Db, OpenVault, require, update_row

router = APIRouter(prefix="/api/bank", tags=["Bankverbindung"])
Trimmed = Annotated[str, StringConstraints(strip_whitespace=True)]


class ConnectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    bank_code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{8}$")] = DKB["bank_code"]
    url: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^https://\S+$")] = DKB["url"]
    login_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    customer_id: Trimmed = ""


class SyncIn(BaseModel):
    pin: str = ""
    remember_pin: bool = False
    since: date | None = None


class AnswerIn(BaseModel):
    value: str = ""


def _public(conn, row, manager: SyncManager) -> dict:
    accounts = db.rows(conn.execute(
        "SELECT id, name, last_sync_at FROM accounts WHERE connection_id = ? ORDER BY id", (row["id"],)))
    hidden = {"client_state", "diagnostics", "complete_until"}
    return {**{k: row[k] for k in row.keys() if k not in hidden}, "accounts": accounts,  # noqa: SIM118 – sqlite3.Row
            "pin_remembered": manager.remembered_pin(row["id"]) is not None,
            "has_diagnostics": bool(row["diagnostics"]),
            "default_since": _default_since(row).isoformat()}


def _default_since(row) -> date:
    """Ab dem letzten Abruf, bei dem alle Konten geklappt haben, sonst fehlten Umsätze des fehlgeschlagenen.

    Zehn Tage Überlappung, weil Banken manchmal nachbuchen.
    """
    if row["complete_until"]:
        return date.fromisoformat(row["complete_until"][:10]) - timedelta(days=10)
    return date.today() - timedelta(days=90)


@router.get("/connections")
def list_connections(conn: Db, request: Request) -> dict:
    manager = request.app.state.sync
    return {
        "product_id": db.get_setting(conn, "fints_product_id"),
        "presets": [DKB],
        "connections": [_public(conn, r, manager) for r in conn.execute("SELECT * FROM bank_connections ORDER BY id")],
    }


@router.post("/connections", status_code=201)
def create_connection(body: ConnectionIn, conn: Db) -> dict:
    connection_id = conn.execute(
        """INSERT INTO bank_connections(name, bank_code, url, login_name, customer_id, created_at)
           VALUES (:name, :bank_code, :url, :login_name, :customer_id, :created_at)""",
        {**body.model_dump(), "created_at": db.now_iso()}).lastrowid
    return {"id": connection_id}


@router.put("/connections/{connection_id}")
def update_connection(connection_id: int, body: ConnectionIn, conn: Db, request: Request) -> dict:
    current = require(conn, "bank_connections", connection_id, "Bankverbindung")
    values = body.model_dump()
    if any(values[k] != current[k] for k in ("bank_code", "url", "login_name", "customer_id")):
        # Gespeicherter Verbindungszustand gehört zum alten Zugang.
        values |= {"client_state": None, "tan_mechanism": None, "tan_medium": None}
        request.app.state.sync.forget_pin(connection_id)
    update_row(conn, "bank_connections", connection_id, values)
    return {"ok": True}


@router.post("/connections/{connection_id}/reset")
def reset_connection(connection_id: int, conn: Db, request: Request) -> dict:
    """Freigabeverfahren und gemerkten Zustand vergessen, z. B. nach einem Handywechsel."""
    require(conn, "bank_connections", connection_id, "Bankverbindung")
    update_row(conn, "bank_connections", connection_id, {"client_state": None, "tan_mechanism": None, "tan_medium": None})
    request.app.state.sync.forget_pin(connection_id)
    return {"ok": True}


@router.delete("/connections/{connection_id}")
def delete_connection(connection_id: int, conn: Db, request: Request) -> dict:
    """Entfernt nur den Zugang; Konten und Umsätze bleiben erhalten."""
    conn.execute("UPDATE accounts SET bank_ref = NULL WHERE connection_id = ?", (connection_id,))
    conn.execute("DELETE FROM bank_connections WHERE id = ?", (connection_id,))
    request.app.state.sync.forget_pin(connection_id)
    return {"ok": True}


@router.post("/connections/{connection_id}/sync")
def start_sync(connection_id: int, body: SyncIn, conn: Db, config: Cfg, vault: OpenVault, request: Request) -> dict:
    row = require(conn, "bank_connections", connection_id, "Bankverbindung")
    manager: SyncManager = request.app.state.sync
    since = body.since or _default_since(row)
    if since > date.today():
        raise HTTPException(422, "Das Startdatum liegt in der Zukunft.")
    pin = body.pin or manager.remembered_pin(connection_id) or ""
    try:
        if row["provider"] == "demo":
            if not config.demo:
                raise BankError("Die simulierte Bank gibt es nur im Demo-Modus.")
            connector = DemoConnector()
        else:
            if config.demo:
                raise BankError("Im Demo-Modus werden keine echten Banken abgefragt.")
            if not pin:
                raise BankError("Bitte das Passwort deines Online-Bankings eingeben.")
            connector = FinTSConnector(ConnectionSettings(
                bank_code=row["bank_code"], url=row["url"], login_name=row["login_name"], pin=pin,
                customer_id=row["customer_id"], product_id=db.get_setting(conn, "fints_product_id"),
                tan_mechanism=row["tan_mechanism"], tan_medium=row["tan_medium"], client_state=row["client_state"]))
        session = manager.start(
            connection_id, connector, since, pin_to_remember=pin if body.remember_pin else None,
            before_store=lambda: create_backup(vault, "vor-abruf"))
    except BankError as exc:
        raise HTTPException(422, str(exc)) from exc
    return session.snapshot()


def _session(request: Request, session_id: str):
    session = request.app.state.sync.get(session_id)
    if session is None:
        raise HTTPException(404, "Dieser Abruf ist nicht mehr aktiv.")
    return session


@router.get("/sync/{session_id}")
def sync_state(session_id: str, request: Request) -> dict:
    return _session(request, session_id).snapshot()


@router.post("/sync/{session_id}/answer")
def sync_answer(session_id: str, body: AnswerIn, request: Request) -> dict:
    session = _session(request, session_id)
    session.answer(body.value)
    return session.snapshot()


@router.post("/sync/{session_id}/cancel")
def sync_cancel(session_id: str, request: Request) -> dict:
    session = _session(request, session_id)
    session.cancel()
    return session.snapshot()


@router.get("/connections/{connection_id}/diagnostics")
def diagnostics(connection_id: int, conn: Db) -> JSONResponse:
    """Bericht zur Fehlersuche, ohne Kontonummern, Namen, Beträge oder Umsätze."""
    row = require(conn, "bank_connections", connection_id, "Bankverbindung")
    if not row["diagnostics"]:
        raise HTTPException(404, "Es gibt noch keinen Diagnosebericht.")
    report = {"status": row["last_status"], **json.loads(row["diagnostics"])}
    return JSONResponse(report)
