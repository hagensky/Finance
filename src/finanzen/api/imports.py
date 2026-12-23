from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from .. import db
from ..importers import ParsedStatement, StatementError, generic_csv, orders, parse_file
from ..importers.base import decode
from ..services import ingest, recurring
from ..services.backup import create_backup
from ..textnorm import clean
from .deps import Db, OpenVault, require

router = APIRouter(prefix="/api/imports", tags=["Import"])
MAX_BYTES = 20 * 1024 * 1024


def read_upload(file: UploadFile) -> bytes:
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Die Datei ist größer als 20 MB.")
    return data


def _mapping(raw: str) -> generic_csv.CsvMapping | None:
    if not raw:
        return None
    try:
        mapping = generic_csv.CsvMapping(**json.loads(raw))
        mapping.check()
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Die Spaltenzuordnung ist ungültig.") from exc
    return mapping


def _parse(conn, data: bytes, filename: str, mapping: generic_csv.CsvMapping | None
           ) -> tuple[ParsedStatement | None, generic_csv.CsvMapping | None]:
    """(Auszug, Zuordnung). Auszug None: die Zuordnung ist noch unvollständig."""
    try:
        statement = parse_file(data, filename) if mapping is None else None
        if statement is not None:
            return statement, None
        text = decode(data)
        if mapping is None:
            mapping = generic_csv.guess_mapping(text)
            saved = conn.execute("SELECT mapping FROM csv_profiles WHERE header_key = ?",
                                 (generic_csv.header_key(text, mapping),)).fetchone()
            if saved:
                mapping = generic_csv.CsvMapping(**{**json.loads(saved["mapping"]), "header_row": mapping.header_row})
        return (generic_csv.parse(text, mapping) if mapping.usable else None), mapping
    except StatementError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def list_imports(conn: Db) -> list[dict]:
    return db.rows(conn.execute(
        """SELECT i.id, i.account_id, i.source, i.label, i.new_count, i.duplicate_count, i.created_at, a.name AS account_name,
                  (SELECT COUNT(*) FROM transactions t WHERE t.import_id = i.id) AS current_count,
                  -- Nur was beim Zurücknehmen verschwindet. Von Hand erfasste Umsätze bleiben samt Beleg, siehe `ingest.undo_import`.
                  (SELECT COUNT(*) FROM receipts b JOIN transactions t ON t.id = b.transaction_id
                    WHERE t.import_id = i.id AND t.merged_original IS NULL AND t.created_at >= i.created_at) AS receipt_count,
                  EXISTS (SELECT 1 FROM balance_anchors b WHERE b.import_id = i.id) AS has_balance
             FROM imports i LEFT JOIN accounts a ON a.id = i.account_id ORDER BY i.id DESC LIMIT 100"""))


@router.post("/preview")
def preview(conn: Db, file: Annotated[UploadFile, File()], account_id: Annotated[int | None, Form()] = None,
            mapping: Annotated[str, Form()] = "", new_account: Annotated[bool, Form()] = False,
            as_statement: Annotated[bool, Form()] = False) -> dict:
    """Datei auswerten, ohne etwas zu speichern. `new_account`: nicht mit einem bekannten Konto vergleichen.

    Dateien von PayPal und Amazon liest `/api/orders`, außer `as_statement` verlangt sie als eigenes Konto.
    """
    data = read_upload(file)
    if not as_statement and not mapping and (provider := orders.detect(data)):
        return {"provider": provider}
    statement, used_mapping = _parse(conn, data, file.filename or "", _mapping(mapping))
    result: dict = {"format": statement.format if statement else "CSV", "mapping": None, "table": None, "items": []}
    if used_mapping:
        result["mapping"] = used_mapping.as_dict()
        result["table"] = generic_csv.table_preview(decode(data), used_mapping)
    if statement is None:
        return result
    if new_account:
        account_id = None
    elif account_id is None:
        account_id = ingest.find_account(conn, statement)
    items = (ingest.plan(conn, account_id, statement.transactions, "csv", statement.format) if account_id
             else [ingest.PlannedItem(t, ingest.NEW) for t in statement.transactions])
    result.update(
        account_id=account_id,
        suggested_account={"name": statement.account_name, "type": statement.account_type, "iban": statement.iban,
                           "card_last4": statement.card_last4, "institution": statement.institution},
        balance_cents=statement.balance_cents,
        balance_date=statement.balance_date.isoformat() if statement.balance_date else None,
        pending_skipped=statement.pending_skipped,
        warnings=statement.warnings,
        items=[{"index": i, "state": item.state, "booking_date": item.tx.booking_date.isoformat(),
                "amount_cents": item.tx.amount_cents, "counterparty": item.tx.counterparty, "purpose": item.tx.purpose}
               for i, item in enumerate(items)],
    )
    return result


@router.post("/commit")
def commit(conn: Db, vault: OpenVault, file: Annotated[UploadFile, File()], account_id: Annotated[int | None, Form()] = None,
           account_name: Annotated[str, Form()] = "", mapping: Annotated[str, Form()] = "",
           skip: Annotated[str, Form()] = "[]", force_new: Annotated[str, Form()] = "[]") -> dict:
    data = read_upload(file)
    chosen_mapping = _mapping(mapping)
    statement, used_mapping = _parse(conn, data, file.filename or "", chosen_mapping)
    if statement is None:
        raise HTTPException(422, "Bitte zuerst die Spalten für Datum und Betrag zuordnen.")
    if not statement.transactions and statement.balance_cents is None:
        raise HTTPException(422, "Die Datei enthält keine Umsätze.")
    try:
        skipped, forced = {int(i) for i in json.loads(skip)}, {int(i) for i in json.loads(force_new)}
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Ungültige Auswahl.") from exc
    create_backup(vault, "vor-import")
    account_name = clean(account_name)
    if account_id is None and not account_name:
        # Ohne ausdrücklichen Wunsch nach einem neuen Konto nie ein bekanntes Konto doppelt anlegen.
        account_id = ingest.find_account(conn, statement)
    if account_id is None:
        if ingest.find_account(conn, statement) is not None:
            # Ausdrücklich ein zweites Konto zur selben Nummer: Erkannt wird weiterhin nur das erste.
            statement.iban = statement.card_last4 = ""
        account_id = ingest.create_account(conn, statement, account_name or None)
    else:
        require(conn, "accounts", account_id, "Konto")
    outcome = ingest.ingest(conn, account_id, statement, "csv", clean(file.filename) or statement.format,
                            force_new=forced, skip=skipped)
    if used_mapping:
        conn.execute(
            "INSERT INTO csv_profiles(name, header_key, mapping, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(header_key) DO UPDATE SET mapping = excluded.mapping",
            (clean(file.filename), generic_csv.header_key(decode(data), used_mapping),
             json.dumps(used_mapping.as_dict()), db.now_iso()))
    recurring.refresh(conn)
    return {"import_id": outcome.import_id, "account_id": account_id, "new": outcome.new_count, "merged": outcome.merged_count,
            "duplicates": outcome.duplicate_count, "transfers": outcome.transfers_found}


@router.delete("/{import_id}")
def undo(import_id: int, conn: Db, vault: OpenVault) -> dict:
    require(conn, "imports", import_id, "Import")
    create_backup(vault, "vor-ruecknahme")
    result = ingest.undo_import(conn, import_id)
    recurring.refresh(conn)
    return {"deleted": result.deleted, "restored": result.restored}
