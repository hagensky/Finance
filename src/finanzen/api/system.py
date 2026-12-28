from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, StringConstraints

from .. import db
from ..services import backup, categories
from .deps import Cfg, Db, OpenVault

router = APIRouter(prefix="/api", tags=["Einstellungen"])


class SettingsIn(BaseModel):
    fints_product_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] | None = None
    low_balance_cents: int | None = None
    new_categories_ask_first: bool | None = None


@router.get("/settings")
def read_settings(conn: Db, config: Cfg) -> dict:
    return {
        "fints_product_id": db.get_setting(conn, "fints_product_id"),
        "low_balance_cents": int(db.get_setting(conn, "low_balance_cents", "0")),
        "new_categories_ask_first": db.get_setting(conn, categories.ASK_FIRST) == "1",
        "data_dir": str(config.data_dir),
    }


@router.put("/settings")
def write_settings(body: SettingsIn, conn: Db) -> dict:
    for key, value in body.model_dump(exclude_unset=True, exclude_none=True).items():
        db.set_setting(conn, key, str(int(value)) if isinstance(value, bool) else str(value))
    return {"ok": True}


@router.get("/backups")
def list_backups(config: Cfg) -> list[dict]:
    return [{"name": p.name, "size": p.stat().st_size, "encrypted": p.suffix == backup.SUFFIX}
            for p in backup.list_backups(config.backup_dir, config.db_path.stem)]


@router.post("/backups", status_code=201)
def create_backup(vault: OpenVault) -> dict:
    return {"name": backup.create_backup(vault).name}


@router.get("/backups/{name}")
def download_backup(name: str, config: Cfg) -> FileResponse:
    # Nur Namen aus der eigenen Liste zulassen, nie freie Pfade.
    match = next((p for p in backup.list_backups(config.backup_dir, config.db_path.stem) if p.name == name), None)
    if match is None:
        raise HTTPException(404, "Sicherung nicht gefunden.")
    return FileResponse(match, filename=match.name, media_type="application/octet-stream")
