"""Demo öffnen und, innerhalb der Demo, Beispieldateien für den Import."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from ..demo_files import FILES
from ..demo_space import DemoBusy
from .deps import Cfg, Db

router = APIRouter(prefix="/api/demo", tags=["Demo"])


class DemoIn(BaseModel):
    fresh: bool = False


@router.post("")
def open_demo(body: DemoIn, request: Request) -> dict:
    """Auch ohne Anmeldung, siehe `Config.local_only`: Die Demo enthält nur erfundene Daten."""
    if request.app.state.demo is None:
        raise HTTPException(404, "Die Demo gibt es hier nicht.")
    try:
        request.app.state.demo.open(body.fresh)
    except DemoBusy as exc:
        raise HTTPException(409, "In der Demo läuft gerade ein Abruf. Bitte warte, bis er fertig ist.") from exc
    return {"ok": True}


@router.get("/files")
def list_files(config: Cfg) -> list[dict]:
    return [{"name": f.name, "title": f.title, "text": f.text} for f in FILES] if config.demo else []


@router.get("/files/{name}")
def sample_file(name: str, conn: Db, config: Cfg) -> Response:
    file = next((f for f in FILES if config.demo and f.name == name), None)
    if file is None:
        raise HTTPException(404, "Diese Beispieldatei gibt es nicht.")
    return Response("\ufeff" + file.build(conn, date.today()), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{file.name}"'})
