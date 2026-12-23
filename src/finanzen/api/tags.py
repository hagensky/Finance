from __future__ import annotations

import csv
import io
from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from ..services import marks, rules
from ..textnorm import clean
from .deps import Db, csv_amount, csv_download, csv_safe, require

router = APIRouter(prefix="/api", tags=["Schlagwörter und Steuer"])


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=marks.MAX_TAG_LENGTH)


@router.get("/tags")
def list_tags(conn: Db) -> list[dict]:
    return marks.list_tags(conn)


@router.patch("/tags/{tag_id}")
def rename_tag(tag_id: int, body: TagIn, conn: Db) -> dict:
    require(conn, "tags", tag_id, "Schlagwort")
    name = clean(body.name)
    if not name:
        raise HTTPException(422, "Bitte einen Namen angeben.")
    if conn.execute("SELECT 1 FROM tags WHERE name_key = ? AND id <> ?", (name.casefold(), tag_id)).fetchone():
        raise HTTPException(409, "Dieses Schlagwort gibt es schon.")
    conn.execute("UPDATE tags SET name = ?, name_key = ? WHERE id = ?", (name, name.casefold(), tag_id))
    return {"ok": True}


@router.delete("/tags/{tag_id}")
def delete_tag(tag_id: int, conn: Db) -> dict:
    conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
    rules.remove_empty(conn)
    return {"ok": True}


# --- Steuer -----------------------------------------------------------------------------------------

Year = Annotated[int | None, Query(ge=1990, le=2100)]


@router.get("/tax/types")
def tax_types() -> list[dict]:
    return [{"id": key, "name": name} for key, name in marks.TAX_TYPES.items()]


@router.get("/tax/report")
def tax_report(conn: Db, year: Year = None) -> dict:
    return marks.tax_report(conn, year, date.today())


@router.get("/tax/report.csv")
def tax_report_csv(conn: Db, year: Year = None) -> Response:
    report = marks.tax_report(conn, year, date.today())
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(["Art", "Buchungsdatum", "Konto", "Empfänger/Auftraggeber", "Verwendungszweck", "Artikel", "Kategorie",
                     "Notiz", "Belege", "Betrag des Umsatzes", "Davon steuerlich relevant"])
    for group in report["groups"]:
        for t in group["items"]:
            writer.writerow([group["label"], t["booking_date"], t["account_name"], csv_safe(t["counterparty"]),
                             csv_safe(t["purpose"]), csv_safe(t["merchant_items"]), t["category_name"] or "",
                             csv_safe(t["note"]), csv_safe(", ".join(r["name"] for r in t["receipts"])), csv_amount(t["amount_cents"]), csv_amount(t["tax_amount_cents"])])
        writer.writerow([group["label"], "", "", "Summe", "", "", "", "", "", "", csv_amount(group["total_cents"])])
    return csv_download(buffer.getvalue(), f"steuer-{report['year']}.csv")
