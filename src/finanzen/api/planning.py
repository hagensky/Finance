from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .. import db
from ..services import categories, first_steps, recurring, reports, review
from ..services import forecast as forecast_service
from .accounts import account_overview
from .deps import Accounts, Db, require, update_row

router = APIRouter(prefix="/api", tags=["Auswertung und Planung"])
Interval = Literal["once", "weekly", "biweekly", "monthly", "bimonthly", "quarterly", "halfyearly", "yearly"]
FromDate = Annotated[date, Query(alias="from")]
ToDate = Annotated[date, Query(alias="to")]


# --- Auswertungen -----------------------------------------------------------------------------------


def _check_range(start: date, end: date) -> None:
    if start > end:
        raise HTTPException(422, "Der Beginn liegt nach dem Ende des Zeitraums.")
    if (end - start).days > 366 * 15:
        raise HTTPException(422, "Bitte einen Zeitraum von höchstens 15 Jahren wählen.")


@router.get("/reports/summary")
def report_summary(conn: Db, start: FromDate, end: ToDate, accounts: Accounts) -> dict:
    _check_range(start, end)
    return reports.summary(conn, start, end, accounts)


@router.get("/reports/matrix")
def report_matrix(conn: Db, start: FromDate, end: ToDate, accounts: Accounts) -> dict:
    _check_range(start, end)
    return reports.matrix(conn, start, end, accounts)


@router.get("/reports/years")
def report_years(conn: Db, accounts: Accounts, year: Annotated[int | None, Query(ge=1991, le=2100)] = None) -> dict:
    today = date.today()
    return reports.year_comparison(conn, min(year or today.year, today.year), accounts, today)


@router.get("/reports/tags")
def report_tags(conn: Db, start: FromDate, end: ToDate, accounts: Accounts) -> list[dict]:
    _check_range(start, end)
    return reports.tags(conn, start, end, accounts)


@router.get("/reports/balance")
def report_balance(conn: Db, start: FromDate, end: ToDate, accounts: Accounts) -> dict:
    _check_range(start, end)
    return reports.net_worth(conn, start, end, accounts)


@router.get("/reports/pace")
def report_pace(conn: Db, accounts: Accounts) -> dict:
    return reports.month_pace(conn, date.today(), accounts)


def _day_after(day: str | None) -> str:
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat() if day else ""


@router.get("/dashboard")
def dashboard(conn: Db) -> dict:
    """Zeitraumunabhängiger Teil der Übersicht: Konten, nächste Buchungen, Hinweise."""
    today = date.today()
    accounts = [a for a in account_overview(conn) if not a["archived"]]
    contracts = [c for c in recurring.list_contracts(conn, today) if c["status"] in ("active", "suggested") and not c["mirror"]]
    horizon = today + timedelta(days=14)
    upcoming = sorted(
        ({"date": day.isoformat(), "name": c["name"], "amount_cents": c["amount_cents"], "recurring_id": c["id"],
          "category_name": c["category_name"], "transfer": c["category_kind"] == "transfer",
          "counter_account_name": c["counter_account_name"]}
         for c in contracts for day in recurring.upcoming(c, today, horizon)),
        key=lambda u: (u["date"], u["amount_cents"]))
    uncategorized = conn.execute(
        "SELECT COUNT(*) FROM transactions t WHERE category_id IS NULL AND excluded = 0 AND review <> 1 "
        "AND NOT EXISTS (SELECT 1 FROM transaction_splits s WHERE s.transaction_id = t.id)").fetchone()[0]
    recent = (today - timedelta(days=60)).isoformat()
    return {
        "accounts": accounts,
        "total_cents": sum(a["balance_cents"] for a in accounts if a["include_in_total"]),
        "total_month_ago_cents": sum(a["balance_month_ago_cents"] for a in accounts if a["include_in_total"]),
        "liquid_cents": sum(a["balance_cents"] for a in accounts if a["include_in_forecast"]),
        "upcoming": upcoming,
        "budgets": reports.budget_status(conn, today),
        "uncategorized_count": uncategorized,
        "review": review.open_count(conn),
        "new_categories": categories.notices(conn),
        "first_steps": first_steps.state(conn) if first_steps.is_visible(conn) else None,
        "suggested_count": sum(c["status"] == "suggested" for c in contracts),
        "price_changes": [
            {"name": c["name"], "recurring_id": c["id"], **c["price_change"]} for c in contracts
            if c["price_change"] and c["price_change"]["date"] >= max(recent, _day_after(c["seen_price_change"]))],
        "cancel_reminders": [
            {"name": c["name"], "recurring_id": c["id"], "cancel_by": c["cancel_by"]} for c in contracts
            if c["cancel_by"] and c["cancel_by"] != c["seen_cancel_by"] and today.isoformat() <= c["cancel_by"] <= (today + timedelta(days=45)).isoformat()],
        "gaps": [{"account": a["name"], "account_id": a["id"], **g} for a in accounts for g in a["gaps"]],
    }


# --- Budgets ----------------------------------------------------------------------------------------


class BudgetIn(BaseModel):
    amount_cents: int = Field(gt=0)


@router.get("/budgets")
def list_budgets(conn: Db) -> list[dict]:
    return reports.budget_status(conn, date.today())


@router.get("/budgets/averages")
def budget_averages(conn: Db) -> dict:
    return reports.category_averages(conn, date.today())


@router.put("/budgets/{category_id}")
def set_budget(category_id: int, body: BudgetIn, conn: Db) -> dict:
    category = require(conn, "categories", category_id, "Kategorie")
    if category["kind"] != "expense":
        raise HTTPException(422, "Budgets gibt es nur für Ausgabenkategorien.")
    conn.execute("INSERT INTO budgets(category_id, amount_cents) VALUES (?, ?) "
                 "ON CONFLICT(category_id) DO UPDATE SET amount_cents = excluded.amount_cents",
                 (category_id, body.amount_cents))
    return {"ok": True}


@router.delete("/budgets/{category_id}")
def delete_budget(category_id: int, conn: Db) -> dict:
    conn.execute("DELETE FROM budgets WHERE category_id = ?", (category_id,))
    return {"ok": True}


# --- Verträge und geplante Zahlungen ----------------------------------------------------------------


class RecurringIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    account_id: int | None = None
    category_id: int | None = None
    amount_cents: int
    interval: Interval = "monthly"
    anchor_date: date
    end_date: date | None = None
    match_text: str = Field("", max_length=100)
    cancel_by: date | None = None
    note: str = ""


class RecurringPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    account_id: int | None = None
    category_id: int | None = None
    amount_cents: int | None = None
    interval: Interval | None = None
    anchor_date: date | None = None
    end_date: date | None = None
    match_text: str | None = Field(None, max_length=100)
    status: Literal["active", "ignored", "ended"] | None = None
    cancel_by: date | None = None
    note: str | None = None


@router.get("/recurring")
def list_recurring(conn: Db) -> list[dict]:
    return recurring.list_contracts(conn)


@router.post("/recurring/refresh")
def refresh_recurring(conn: Db) -> dict:
    return recurring.refresh(conn)


@router.post("/recurring", status_code=201)
def create_recurring(body: RecurringIn, conn: Db) -> dict:
    if body.amount_cents == 0:
        raise HTTPException(422, "Bitte einen Betrag angeben.")
    contract_id = conn.execute(
        """INSERT INTO recurring(name, account_id, category_id, amount_cents, amount_locked, interval, anchor_date, end_date,
               match_text, cancel_by, note, status, source, created_at)
           VALUES (:name, :account_id, :category_id, :amount_cents, 1, :interval, :anchor_date, :end_date,
               :match_text, :cancel_by, :note, 'active', 'manual', :created_at)""",
        {**body.model_dump(mode="json"), "created_at": db.now_iso()}).lastrowid
    recurring.refresh(conn)
    return {"id": contract_id}


@router.patch("/recurring/{contract_id}")
def update_recurring(contract_id: int, body: RecurringPatch, conn: Db) -> dict:
    current = require(conn, "recurring", contract_id, "Vertrag")
    values = body.model_dump(exclude_unset=True, mode="json")
    if any(k in values and values[k] != current[k] for k in ("amount_cents", "interval", "category_id")):
        values["amount_locked"] = 1
    if "status" in values:
        # Merken, dass der Benutzer beendet hat. Sonst gälte der Vertrag nach der nächsten Erkennung wieder als laufend.
        values["ended_on"] = date.today().isoformat() if values["status"] == "ended" else None
    update_row(conn, "recurring", contract_id, values)
    recurring.refresh(conn)
    return {"ok": True}


class HintSeen(BaseModel):
    hint: Literal["price_change", "cancel_by"]
    date: date


@router.post("/recurring/{contract_id}/seen")
def hide_hint(contract_id: int, body: HintSeen, conn: Db) -> dict:
    """Hinweis auf der Übersicht ausblenden, bis sich der Betrag oder die Frist wieder ändert."""
    require(conn, "recurring", contract_id, "Vertrag")
    update_row(conn, "recurring", contract_id, {f"seen_{body.hint}": body.date.isoformat()})
    return {"ok": True}


@router.delete("/recurring/{contract_id}")
def delete_recurring(contract_id: int, conn: Db) -> dict:
    current = require(conn, "recurring", contract_id, "Vertrag")
    if current["source"] == "detected":
        # Gelöschtes würde bei der nächsten Erkennung wieder auftauchen, deshalb nur ausblenden.
        conn.execute("UPDATE recurring SET status = 'ignored' WHERE id = ?", (contract_id,))
        conn.execute("UPDATE transactions SET recurring_id = NULL WHERE recurring_id = ?", (contract_id,))
    else:
        conn.execute("DELETE FROM recurring WHERE id = ?", (contract_id,))
        recurring.refresh(conn)
    return {"ok": True}


# --- Forecast ---------------------------------------------------------------------------------------


@router.get("/forecast")
def get_forecast(
    conn: Db, accounts: Accounts,
    months: Annotated[int, Query(ge=1, le=36)] = 6,
    variable: Annotated[int, Query(ge=-100, le=200, description="Variable Ausgaben um x % ändern")] = 0,
    extra: Annotated[int, Query(description="Zusätzlicher Betrag je Monat in Cent")] = 0,
    growth: Annotated[int, Query(ge=-500, le=500, description="Wertentwicklung der Depots in Promille im Jahr")] = 0,
    wealth: Annotated[bool, Query(description="Ganzes Vermögen statt der Alltagskonten")] = False,
) -> dict:
    return forecast_service.forecast(
        conn, months, accounts, forecast_service.Scenario(variable, extra, growth), wealth=wealth)
