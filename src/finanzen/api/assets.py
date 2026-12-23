"""Depotpositionen und Kreditkonditionen."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..db import now_iso
from ..importers.base import Position
from ..services import amortization, holdings, ledger, loans
from ..textnorm import clean
from .deps import Db, require

router = APIRouter(prefix="/api/accounts/{account_id}", tags=["Depot und Kredit"])
Number = Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=10)]


def _account(conn, account_id: int, kind: str, message: str) -> None:
    if require(conn, "accounts", account_id, "Konto")["type"] != kind:
        raise HTTPException(422, message)


# --- Depot ------------------------------------------------------------------------------------------


class PositionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    isin: str = Field("", max_length=20)
    quantity: Annotated[Number, Field(gt=0)]
    price: Number
    cost_cents: int | None = Field(None, ge=0)


class HoldingsIn(BaseModel):
    date: date
    positions: list[PositionIn] = Field(max_length=500)


@router.get("/holdings")
def get_holdings(account_id: int, conn: Db) -> dict:
    _account(conn, account_id, "depot", "Positionen gibt es nur bei Depots.")
    return holdings.overview(conn, account_id, date.today())


@router.put("/holdings")
def save_holdings(account_id: int, body: HoldingsIn, conn: Db) -> dict:
    """Vollständigen Bestand eines Tages speichern. Seine Summe wird zum Kontostand."""
    _account(conn, account_id, "depot", "Positionen gibt es nur bei Depots.")
    if body.date > date.today():
        raise HTTPException(422, "Der Bestand darf nicht in der Zukunft liegen.")
    positions = [Position(clean(p.name), p.isin, p.quantity, p.price, holdings.value_cents(p.quantity, p.price), p.cost_cents)
                 for p in body.positions]
    total = holdings.store(conn, account_id, body.date, positions)
    ledger.set_anchor(conn, account_id, body.date, total, "manual")
    return {"ok": True, "sum_cents": total}


# --- Kredit -----------------------------------------------------------------------------------------


class LoanIn(BaseModel):
    rate_millis: int = Field(ge=0, le=100_000)
    payment_cents: int = Field(gt=0, le=10**12)
    payment_day: int = Field(1, ge=1, le=31)
    fixed_until: date | None = None
    debt_cents: int | None = Field(None, ge=0, le=10**14)  # Restschuld heute, falls sie sich ändern soll


@router.get("/loan")
def get_loan(
    account_id: int, conn: Db,
    once: Annotated[int, Query(ge=0, le=10**14, description="Einmalige Sondertilgung in Cent")] = 0,
    once_date: date | None = None,
    yearly: Annotated[int, Query(ge=0, le=10**14, description="Sondertilgung jedes Jahr in Cent")] = 0,
    follow_rate: Annotated[int | None, Query(ge=0, le=100_000, description="Anschlusszins in tausendstel Prozent")] = None,
    follow_payment: Annotated[int | None, Query(gt=0, le=10**12, description="Rate nach der Zinsbindung in Cent")] = None,
) -> dict:
    _account(conn, account_id, "loan", "Einen Tilgungsplan gibt es nur bei Krediten.")
    changes = amortization.Changes(once, once_date if once else None, yearly, follow_rate, follow_payment)
    return loans.overview(conn, account_id, date.today(), changes)


@router.put("/loan")
def save_loan(account_id: int, body: LoanIn, conn: Db) -> dict:
    _account(conn, account_id, "loan", "Konditionen gibt es nur bei Krediten.")
    balance = _balance(conn, account_id) if body.debt_cents is None else -body.debt_cents
    debt = -balance
    if body.payment_cents <= amortization.monthly_interest(max(0, debt), body.rate_millis):
        raise HTTPException(422, "Diese Rate deckt nicht einmal die Zinsen, die Schuld würde wachsen. Bitte Rate und Zinssatz prüfen.")
    conn.execute(
        """INSERT INTO loans(account_id, rate_millis, payment_cents, payment_day, fixed_until, created_at)
           VALUES (:account_id, :rate_millis, :payment_cents, :payment_day, :fixed_until, :created_at)
           ON CONFLICT(account_id) DO UPDATE SET rate_millis = excluded.rate_millis, payment_cents = excluded.payment_cents,
               payment_day = excluded.payment_day, fixed_until = excluded.fixed_until""",
        {**body.model_dump(mode="json", exclude={"debt_cents"}), "account_id": account_id, "created_at": now_iso()})
    _keep_balance(conn, account_id, balance)
    return {"ok": True}


@router.delete("/loan")
def delete_loan(account_id: int, conn: Db) -> dict:
    balance = _balance(conn, account_id)
    conn.execute("DELETE FROM loans WHERE account_id = ?", (account_id,))
    _keep_balance(conn, account_id, balance)
    return {"ok": True}


def _balance(conn, account_id: int) -> int:
    return ledger.load_ledgers(conn, [account_id])[account_id].balance(date.today())


def _keep_balance(conn, account_id: int, balance: int) -> None:
    """Neue Konditionen gelten ab heute. Ohne festgehaltenen Stand würden sie auch die Raten der Vergangenheit ändern."""
    if _balance(conn, account_id) != balance:
        ledger.set_anchor(conn, account_id, date.today(), balance, "manual")
