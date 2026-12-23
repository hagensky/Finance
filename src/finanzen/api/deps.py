"""Gemeinsame Abhängigkeiten: Datenbankverbindung je Anfrage und Hilfsfunktionen."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request
from sqlcipher3 import dbapi2 as sqlite3

from ..config import Config
from ..vault import Vault


def get_config(request: Request) -> Config:
    return request.app.state.config


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    with request.app.state.vault.session() as conn:
        if request.method == "GET":
            # Auswertungen lesen in mehreren Schritten. Alle sollen denselben Stand sehen, auch wenn gerade jemand speichert.
            conn.execute("BEGIN")
            conn.execute("PRAGMA query_only = ON")
        yield conn


def get_vault(request: Request) -> Vault:
    return request.app.state.vault


# scope="function": Commit passiert vor dem Senden der Antwort. Sonst könnte die Oberfläche
# direkt danach neu laden und noch den alten Stand sehen.
Db = Annotated[sqlite3.Connection, Depends(get_db, scope="function")]
Cfg = Annotated[Config, Depends(get_config)]
OpenVault = Annotated[Vault, Depends(get_vault)]


def account_filter(accounts: Annotated[str, Query(description="Konto-IDs, durch Komma getrennt")] = "") -> list[int] | None:
    try:
        return [int(a) for a in accounts.split(",") if a.strip()] or None
    except ValueError as exc:
        raise HTTPException(422, "Ungültige Kontoauswahl.") from exc


Accounts = Annotated[list[int] | None, Depends(account_filter)]


def require(conn: sqlite3.Connection, table: str, row_id: int, label: str) -> sqlite3.Row:
    """Zeile laden oder mit 404 abbrechen. `table` ist nie Benutzereingabe."""
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"{label} nicht gefunden.")
    return row


def update_row(conn: sqlite3.Connection, table: str, row_id: int, values: dict) -> None:
    """Felder ändern. Spaltennamen stammen aus Pydantic-Modellen, nie aus freien Eingaben."""
    if values:
        assignments = ", ".join(f"{c} = :{c}" for c in values)
        conn.execute(f"UPDATE {table} SET {assignments} WHERE id = :_id", {**values, "_id": row_id})
