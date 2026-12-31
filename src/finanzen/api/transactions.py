from __future__ import annotations

import csv
import io
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .. import db
from ..importers.base import RawTransaction
from ..services import enrich, marks, orders, receipts, recurring, review
from ..services.categorize import Categorizer, reconsider
from ..services.ingest import insert_transaction
from ..services.transfers import release_orphans
from ..textnorm import counterparty_key
from .deps import Accounts, Db, TaxType, csv_amount, csv_download, csv_safe, require, update_row

router = APIRouter(prefix="/api/transactions", tags=["Umsätze"])
TagNames = Annotated[list[Annotated[str, Field(max_length=marks.MAX_TAG_LENGTH)]], Field(max_length=30)]


class TransactionIn(BaseModel):
    account_id: int
    booking_date: date
    amount_cents: int
    counterparty: str = Field("", max_length=200)
    purpose: str = Field("", max_length=1000)
    category_id: int | None = None
    note: str = ""
    tags: TagNames = []
    tax_type: TaxType | None = None


class TransactionPatch(BaseModel):
    booking_date: date | None = None
    amount_cents: int | None = None
    counterparty: str | None = Field(None, max_length=200)
    purpose: str | None = Field(None, max_length=1000)
    note: str | None = None
    excluded: bool | None = None


class CategoryIn(BaseModel):
    category_id: int | None
    apply_to: Literal["same", "payee"] | None = None  # auch für weitere: mit demselben Zweck oder alle desselben Empfängers


class BulkIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    category_id: int | None = None
    set_category: bool = False
    excluded: bool | None = None
    add_tags: TagNames = []
    remove_tags: TagNames = []
    tax_type: TaxType | None = None
    set_tax: bool = False


class TagsIn(BaseModel):
    tags: TagNames


class TaxIn(BaseModel):
    tax_type: TaxType | None
    amount_cents: int | None = None  # nur dieser Teil des Umsatzes zählt


class OrdersIn(BaseModel):
    order_ids: list[int] = Field(max_length=100)


class SplitIn(BaseModel):
    category_id: int | None
    amount_cents: int
    note: str = ""


class Filters:
    """Suchfilter als SQL-Bedingung; alle Werte gehen als Parameter an SQLite."""

    def __init__(
        self,
        accounts: Accounts,
        q: str = "",
        category: str = "",
        direct: Annotated[bool, Query(description="Nur die Kategorie selbst, ohne ihre Unterkategorien")] = False,
        kind: Literal["", "income", "expense", "transfer"] = "",
        date_from: Annotated[date | None, Query(alias="from")] = None,
        date_to: Annotated[date | None, Query(alias="to")] = None,
        amount_min: int | None = None,
        amount_max: int | None = None,
        recurring_id: int | None = None,
        import_id: int | None = None,
        payee: Annotated[str, Query(description="Empfängerschlüssel ohne Filialnummern")] = "",
        tag: int | None = None,
        tax: str = "",
        receipt: Literal["", "yes", "no"] = "",
    ) -> None:
        conditions, self.parameters = ["1 = 1"], []

        def add(condition: str, *values) -> None:
            conditions.append(condition)
            self.parameters.extend(values)

        if accounts:
            add(f"t.account_id IN ({','.join('?' * len(accounts))})", *accounts)
        for word in q.split():
            add("instr(fold(t.counterparty || ' ' || t.merchant || ' ' || t.merchant_items || ' ' || t.purpose || ' ' || t.note || ' ' || t.booking_type || ' ' || "
                "t.counterparty_iban || ' ' || REPLACE(printf('%.2f', ABS(t.amount_cents) / 100.0), '.', ',')), ?) > 0",
                word.casefold())
        if category == "none":
            add("t.id IN (SELECT tx_id FROM entries WHERE category_id IS NULL)")
        elif category == "review":
            add("t.review = 1")
        elif category:
            try:
                category_id = int(category)
            except ValueError as exc:
                raise HTTPException(422, "Ungültige Kategorie.") from exc
            family = "SELECT id FROM categories WHERE id = ? OR parent_id = ?"
            chosen = (category_id, None if direct else category_id)
            add(f"(t.category_id IN ({family}) OR EXISTS (SELECT 1 FROM transaction_splits s "
                f"WHERE s.transaction_id = t.id AND s.category_id IN ({family})))", *chosen, *chosen)
        if kind:
            # Wie in den Auswertungen: Bei aufgeteilten Umsätzen zählt jeder Teil für sich.
            add("t.id IN (SELECT e.tx_id FROM entries e LEFT JOIN categories ec ON ec.id = e.category_id "
                "WHERE COALESCE(ec.kind, CASE WHEN e.amount_cents > 0 THEN 'income' ELSE 'expense' END) = ?)", kind)
        if date_from:
            add("t.booking_date >= ?", date_from.isoformat())
        if date_to:
            add("t.booking_date <= ?", date_to.isoformat())
        if amount_min is not None:
            add("ABS(t.amount_cents) >= ?", amount_min)
        if amount_max is not None:
            add("ABS(t.amount_cents) <= ?", amount_max)
        if recurring_id is not None:
            add("t.recurring_id = ?", recurring_id)
        if import_id is not None:
            add("t.import_id = ?", import_id)
        if payee:
            add("? IN (t.counterparty_key, t.merchant_key, full_key(t.counterparty), full_key(t.merchant))", payee)
        if tag is not None:
            add("t.id IN (SELECT transaction_id FROM current_tags WHERE tag_id = ?)", tag)
        if tax == "any":
            add("t.tax_type IS NOT NULL")
        elif tax:
            add("t.tax_type = ?", tax)
        if receipt:
            add(f"{'NOT ' if receipt == 'no' else ''}EXISTS (SELECT 1 FROM receipts b WHERE b.transaction_id = t.id)")
        self.where = " AND ".join(conditions)


FilterSet = Annotated[Filters, Depends()]
_FROM = """FROM transactions t
           JOIN accounts a ON a.id = t.account_id
           LEFT JOIN categories c ON c.id = t.category_id
           LEFT JOIN categories p ON p.id = c.parent_id
           LEFT JOIN transactions peer ON peer.id = t.transfer_peer_id
           LEFT JOIN accounts pa ON pa.id = peer.account_id
           LEFT JOIN recurring r ON r.id = t.recurring_id"""
_SELECT = """SELECT t.*, a.name AS account_name, a.type AS account_type, c.name AS category_name, c.kind AS category_kind,
                    p.name AS parent_name, pa.name AS peer_account_name, r.name AS recurring_name,
                    COALESCE(r.interval = 'once', 0) AS planned"""
_NAME = "CASE WHEN t.merchant <> '' THEN t.merchant ELSE t.counterparty END"
_SORT = {
    "date": "t.booking_date DESC, t.id DESC", "-date": "t.booking_date, t.id",
    "amount": "t.amount_cents DESC, t.id DESC", "-amount": "t.amount_cents, t.id DESC",
    "counterparty": f"{_NAME} COLLATE NOCASE, t.booking_date DESC",
    "-counterparty": f"{_NAME} COLLATE NOCASE DESC, t.booking_date DESC",
}


def _with_details(conn, items: list[dict]) -> list[dict]:
    """Aufteilung, Schlagwörter und Belege ergänzen."""
    by_id = {t["id"]: t for t in items}
    attached = receipts.by_transaction(conn, by_id)
    for item in items:
        item["splits"], item["tags"], item["receipts"] = [], [], attached[item["id"]]
        for internal in ("fingerprint", "merged_original", "auto_signal", "auto_category_id", "confirmed_at", "learn"):
            item.pop(internal, None)
    if by_id:
        for split in conn.execute(
            f"""SELECT s.*, c.name AS category_name FROM transaction_splits s LEFT JOIN categories c ON c.id = s.category_id
                 WHERE s.transaction_id IN ({','.join('?' * len(by_id))}) ORDER BY s.id""", list(by_id)):
            by_id[split["transaction_id"]]["splits"].append(dict(split))
        for row in conn.execute(
            f"""SELECT c.transaction_id, g.name FROM current_tags c JOIN tags g ON g.id = c.tag_id
                 WHERE c.transaction_id IN ({','.join('?' * len(by_id))}) ORDER BY g.name_key""", list(by_id)):
            by_id[row["transaction_id"]]["tags"].append(row["name"])
    return items


@router.get("")
def list_transactions(
    conn: Db, filters: FilterSet, sort: str = "date",
    limit: Annotated[int, Query(ge=1, le=500)] = 100, offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    totals = conn.execute(
        f"""SELECT COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN t.amount_cents > 0 THEN t.amount_cents END), 0) AS incoming_cents,
                   COALESCE(SUM(CASE WHEN t.amount_cents < 0 THEN t.amount_cents END), 0) AS outgoing_cents
              {_FROM} WHERE {filters.where}""", filters.parameters).fetchone()
    items = db.rows(conn.execute(
        f"{_SELECT} {_FROM} WHERE {filters.where} ORDER BY {_SORT.get(sort, _SORT['date'])} LIMIT ? OFFSET ?",
        [*filters.parameters, limit, offset]))
    return {**dict(totals), "items": _with_details(conn, items)}


@router.get("/export.csv")
def export_csv(conn: Db, filters: FilterSet) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(["Buchungsdatum", "Wertstellung", "Konto", "Empfänger/Auftraggeber", "Verwendungszweck", "IBAN",
                     "Hauptkategorie", "Kategorie", "Betrag", "Notiz", "Händler", "Artikel", "Schlagwörter", "Steuer", "Belege"])
    items = db.rows(conn.execute(f"{_SELECT} {_FROM} WHERE {filters.where} ORDER BY t.booking_date, t.id",
                                 filters.parameters))
    for start in range(0, len(items), 500):
        _with_details(conn, items[start:start + 500])
    for t in items:
        parts = t["splits"] or [{"amount_cents": t["amount_cents"], "category_name": t["category_name"], "note": ""}]
        for part in parts:
            amount = csv_amount(part["amount_cents"])
            writer.writerow([t["booking_date"], t["value_date"] or "", t["account_name"], csv_safe(t["counterparty"]),
                             csv_safe(t["purpose"]), t["counterparty_iban"], "" if t["splits"] else t["parent_name"] or "",
                             part["category_name"] or "", amount, csv_safe(part["note"] or t["note"]),
                             csv_safe(t["merchant"]), csv_safe(t["merchant_items"]), csv_safe(", ".join(t["tags"])),
                             marks.TAX_TYPES.get(t["tax_type"], ""), csv_safe(", ".join(r["name"] for r in t["receipts"]))])
    return csv_download(buffer.getvalue(), f"umsaetze-{date.today()}.csv")


@router.post("", status_code=201)
def create_transaction(body: TransactionIn, conn: Db) -> dict:
    require(conn, "accounts", body.account_id, "Konto")
    if body.amount_cents == 0:
        raise HTTPException(422, "Bitte einen Betrag angeben.")
    if body.category_id is not None:
        require(conn, "categories", body.category_id, "Kategorie")
    raw = RawTransaction(booking_date=body.booking_date, amount_cents=body.amount_cents, counterparty=body.counterparty,
                         purpose=body.purpose)
    transaction_id = insert_transaction(conn, raw, body.account_id, "manual", category_id=body.category_id,
                                        categorizer=Categorizer(conn))
    conn.execute("UPDATE transactions SET note = ? WHERE id = ?", (body.note, transaction_id))
    enrich.new_transactions(conn, [transaction_id])
    marks.add_tags(conn, [transaction_id], body.tags)
    if body.tax_type:
        marks.set_tax(conn, transaction_id, body.tax_type, None)
    recurring.refresh(conn)
    return {"id": transaction_id}


@router.patch("/{transaction_id}")
def update_transaction(transaction_id: int, body: TransactionPatch, conn: Db) -> dict:
    current = require(conn, "transactions", transaction_id, "Umsatz")
    values = body.model_dump(exclude_unset=True, mode="json")
    if current["source"] != "manual" and {"amount_cents", "booking_date"} & values.keys():
        raise HTTPException(422, "Datum und Betrag importierter Umsätze kommen von der Bank und sind nicht änderbar.")
    if values.get("amount_cents") == 0:
        raise HTTPException(422, "Bitte einen Betrag angeben.")
    if "counterparty" in values:
        values["counterparty_key"] = counterparty_key(values["counterparty"])
    changed = {name for name, value in values.items() if value != current[name]}
    if "amount_cents" in changed:
        conn.execute("DELETE FROM transaction_splits WHERE transaction_id = ?", (transaction_id,))
    if current["source"] == "manual":
        # Der Fingerabdruck muss zum Inhalt passen, sonst gilt eine spätere echte Buchung als schon vorhanden.
        merged = {**dict(current), **values}
        values["fingerprint"] = RawTransaction(
            booking_date=date.fromisoformat(merged["booking_date"]),
            **{k: merged[k] for k in ("amount_cents", "counterparty", "purpose", "end_to_end_ref")}).fingerprint
    update_row(conn, "transactions", transaction_id, values)
    marks.drop_invalid_tax_amount(conn, transaction_id)
    if changed & {"amount_cents", "booking_date", "counterparty", "purpose"}:
        enrich.changed_transaction(conn, transaction_id, moved=bool(changed & {"amount_cents", "booking_date"}))
    if changed - {"note"}:
        recurring.refresh(conn)
    return {"ok": True}


@router.put("/{transaction_id}/category")
def set_category(transaction_id: int, body: CategoryIn, conn: Db) -> dict:
    require(conn, "transactions", transaction_id, "Umsatz")
    cleared = _set_category(conn, [transaction_id], body.category_id)
    same, others = review.similar(conn, transaction_id)
    if body.apply_to:
        ids = same + others if body.apply_to == "payee" else same
        return {"ok": True, "copied": len(ids), "undo": review.copy_to(conn, transaction_id, ids) if ids else None}
    own = conn.execute(f"SELECT COUNT(*) FROM transactions WHERE category_source = 'manual' AND id IN ({','.join('?' * len(same + others))})",
                       same + others).fetchone()[0]
    return {"ok": True, "same": len(same), "payee": len(same) + len(others), "own": own, "changed": cleared}


def _set_category(conn, ids: list[int], category_id: int | None) -> int:
    """Kategorie von Hand setzen. Liefert, wie viele offene Rückfragen sich dadurch von selbst geklärt haben."""
    if category_id is not None:
        require(conn, "categories", category_id, "Kategorie")
    review.assign(conn, ids, category_id)
    return len(reconsider(conn)) if category_id is not None else 0


@router.post("/bulk")
def bulk_update(body: BulkIn, conn: Db) -> dict:
    if body.set_category:
        _set_category(conn, body.ids, body.category_id)
    if body.excluded is not None:
        conn.executemany("UPDATE transactions SET excluded = ? WHERE id = ?", [(body.excluded, i) for i in body.ids])
        recurring.refresh(conn)
    marks.add_tags(conn, body.ids, body.add_tags)
    marks.remove_tags(conn, body.ids, body.remove_tags)
    if body.set_tax:
        for row in conn.execute(f"SELECT id, tax_type FROM transactions WHERE id IN ({','.join('?' * len(body.ids))})",
                                body.ids).fetchall():
            if row["tax_type"] != body.tax_type:  # Ein schon eingetragener Teilbetrag bleibt sonst erhalten.
                marks.set_tax(conn, row["id"], body.tax_type, None)
    return {"ok": True}


@router.put("/{transaction_id}/tags")
def set_tags(transaction_id: int, body: TagsIn, conn: Db) -> dict:
    require(conn, "transactions", transaction_id, "Umsatz")
    marks.set_tags(conn, transaction_id, body.tags)
    return {"ok": True}


@router.put("/{transaction_id}/tax")
def set_tax(transaction_id: int, body: TaxIn, conn: Db) -> dict:
    require(conn, "transactions", transaction_id, "Umsatz")
    try:
        marks.set_tax(conn, transaction_id, body.tax_type, body.amount_cents)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": True}


@router.get("/{transaction_id}/orders")
def get_orders(transaction_id: int, conn: Db) -> dict:
    require(conn, "transactions", transaction_id, "Umsatz")
    return orders.for_transaction(conn, transaction_id)


@router.put("/{transaction_id}/orders")
def set_orders(transaction_id: int, body: OrdersIn, conn: Db) -> dict:
    require(conn, "transactions", transaction_id, "Umsatz")
    for order_id in body.order_ids:
        require(conn, "orders", order_id, "Zahlung")
    orders.link(conn, transaction_id, body.order_ids)
    return {"ok": True}


@router.put("/{transaction_id}/splits")
def set_splits(transaction_id: int, body: list[SplitIn], conn: Db) -> dict:
    current = require(conn, "transactions", transaction_id, "Umsatz")
    if body and len(body) < 2:
        raise HTTPException(422, "Eine Aufteilung braucht mindestens zwei Teile.")
    if body and sum(s.amount_cents for s in body) != current["amount_cents"]:
        raise HTTPException(422, "Die Teilbeträge ergeben zusammen nicht den Betrag des Umsatzes.")
    conn.execute("DELETE FROM transaction_splits WHERE transaction_id = ?", (transaction_id,))
    conn.executemany(
        "INSERT INTO transaction_splits(transaction_id, category_id, amount_cents, note) VALUES (?, ?, ?, ?)",
        [(transaction_id, s.category_id, s.amount_cents, s.note) for s in body])
    conn.execute("UPDATE transactions SET split_by_hand = 1, review = 0 WHERE id = ?", (transaction_id,))
    return {"ok": True}


@router.delete("/{transaction_id}")
def delete_transaction(transaction_id: int, conn: Db) -> dict:
    current = require(conn, "transactions", transaction_id, "Umsatz")
    if current["source"] != "manual":
        # Merken, damit der Umsatz weder aus derselben noch aus einer anderen Quelle zurückkommt.
        columns = ("account_id, fingerprint, booking_date, amount_cents, counterparty, counterparty_iban, purpose, "
                   "end_to_end_ref, source, origin")
        conn.execute(f"INSERT INTO deleted_fingerprints({columns}) SELECT {columns} FROM transactions WHERE id = ?",
                     (transaction_id,))
    conn.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))
    release_orphans(conn)
    recurring.refresh(conn)
    return {"ok": True}
