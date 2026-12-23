from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import db
from ..services import holdings, ledger
from ..services.transfers import link_transfers, release_orphans
from ..textnorm import normalize_iban
from .deps import Db, require, update_row

router = APIRouter(prefix="/api/accounts", tags=["Konten"])
AccountType = Literal["giro", "savings", "credit_card", "depot", "cash", "loan", "other"]


class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: AccountType = "giro"
    institution: str = ""
    iban: str = ""
    card_last4: str = Field("", pattern=r"^(\d{4})?$")
    include_in_total: bool = True
    include_in_forecast: bool = True
    note: str = ""
    opening_balance_cents: int = 0
    opening_date: date | None = None


class AccountPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    type: AccountType | None = None
    institution: str | None = None
    iban: str | None = None
    card_last4: str | None = Field(None, pattern=r"^(\d{4})?$")
    include_in_total: bool | None = None
    include_in_forecast: bool | None = None
    archived: bool | None = None
    note: str | None = None


class BalanceIn(BaseModel):
    date: date
    amount_cents: int


def account_overview(conn) -> list[dict]:
    ledgers = ledger.load_ledgers(conn)
    today = date.today()
    accounts = db.rows(conn.execute(
        """SELECT a.*, b.name AS connection_name,
                  (SELECT COUNT(*) FROM transactions t WHERE t.account_id = a.id) AS transaction_count,
                  (SELECT COUNT(*) FROM receipts r JOIN transactions t ON t.id = r.transaction_id WHERE t.account_id = a.id) AS receipt_count,
                  (SELECT MAX(booking_date) FROM transactions t WHERE t.account_id = a.id) AS last_transaction
             FROM accounts a LEFT JOIN bank_connections b ON b.id = a.connection_id
            ORDER BY a.archived, a.sort_order, a.id"""))
    for account in accounts:
        entry = ledgers[account["id"]]
        account.pop("bank_ref")
        account["balance_cents"] = entry.balance(today)
        account["balance_month_ago_cents"] = entry.balance(today - timedelta(days=30))
        account["last_anchor"] = (
            {"date": entry.anchor_dates[-1], "amount_cents": entry.anchor_amounts[-1]} if entry.anchor_dates else None)
        # Bei Karten und Depots weichen Belegdatum bzw. Kurswerte naturgemäß ab.
        account["gaps"] = entry.gaps()[-3:] if account["type"] in ("giro", "savings") else []
    return accounts


@router.get("")
def list_accounts(conn: Db) -> list[dict]:
    return account_overview(conn)


@router.post("", status_code=201)
def create_account(body: AccountIn, conn: Db) -> dict:
    iban = normalize_iban(body.iban)
    if iban and conn.execute("SELECT 1 FROM accounts WHERE iban = ?", (iban,)).fetchone():
        raise HTTPException(409, "Ein Konto mit dieser IBAN gibt es bereits.")
    account_id = conn.execute(
        """INSERT INTO accounts(name, type, institution, iban, card_last4, include_in_total, include_in_forecast, note, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (body.name, body.type, body.institution, iban, body.card_last4, body.include_in_total, body.include_in_forecast,
         body.note, db.now_iso()),
    ).lastrowid
    # Anfangsbestand gilt zu Tagesbeginn, damit Umsätze vom selben Tag mitzählen.
    opening = (body.opening_date or date.today()) - timedelta(days=1)
    ledger.set_anchor(conn, account_id, opening, body.opening_balance_cents, "manual")
    link_transfers(conn)
    return {"id": account_id}


@router.patch("/{account_id}")
def update_account(account_id: int, body: AccountPatch, conn: Db) -> dict:
    require(conn, "accounts", account_id, "Konto")
    values = body.model_dump(exclude_unset=True)
    if "iban" in values:
        values["iban"] = normalize_iban(values["iban"])
    update_row(conn, "accounts", account_id, values)
    return {"ok": True}


@router.delete("/{account_id}")
def delete_account(account_id: int, conn: Db) -> dict:
    require(conn, "accounts", account_id, "Konto")
    conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    release_orphans(conn)
    return {"ok": True}


@router.put("/{account_id}/balance")
def set_balance(account_id: int, body: BalanceIn, conn: Db) -> dict:
    require(conn, "accounts", account_id, "Konto")
    if body.date > date.today():
        raise HTTPException(422, "Der Kontostand darf nicht in der Zukunft liegen.")
    if holdings.has_day(conn, account_id, body.date):
        raise HTTPException(409, "Für diesen Tag sind die Positionen des Depots gespeichert, sie ergeben den Kontostand. "
                                 "Bitte dort ändern.")
    ledger.set_anchor(conn, account_id, body.date, body.amount_cents, "manual")
    return {"ok": True}


@router.get("/{account_id}/anchors")
def list_anchors(account_id: int, conn: Db) -> list[dict]:
    require(conn, "accounts", account_id, "Konto")
    return db.rows(conn.execute(
        "SELECT id, date, amount_cents, source FROM current_anchors WHERE account_id = ? ORDER BY date DESC LIMIT 60",
        (account_id,)))


@router.delete("/{account_id}/anchors/{anchor_id}")
def delete_anchor(account_id: int, anchor_id: int, conn: Db) -> dict:
    anchor = require(conn, "balance_anchors", anchor_id, "Kontostand")
    if anchor["account_id"] != account_id:
        raise HTTPException(404, "Kontostand nicht gefunden.")
    # Auch verdrängte Meldungen desselben Tages entfernen, sonst käme eine davon wieder zum Vorschein.
    conn.execute("DELETE FROM balance_anchors WHERE account_id = ? AND date = ?", (account_id, anchor["date"]))
    holdings.remove_day(conn, account_id, anchor["date"])
    return {"ok": True}
