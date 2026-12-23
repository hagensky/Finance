"""Ablaufsteuerung eines Bankabrufs: läuft im Hintergrund, Rückfragen beantwortet die Oberfläche."""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime

from .. import db
from ..services import holdings, ingest, recurring
from ..vault import Vault
from .base import BankConnector, BankError, Challenge, Choice, FetchedAccount, FetchResult, SyncCancelled

log = logging.getLogger(__name__)
ANSWER_TIMEOUT = 300  # Sekunden, bis ein unbeantworteter Abruf abbricht


class SyncSession:
    """Ein laufender Abruf. Implementiert `Interaction` für den Connector."""

    def __init__(self, connection_id: int) -> None:
        self.id = secrets.token_urlsafe(12)
        self.connection_id = connection_id
        self._condition = threading.Condition()
        self._answer: str | None = None
        self._cancelled = False
        self._state: dict = {"status": "running", "message": "Abruf wird vorbereitet …"}

    # --- Sicht der Oberfläche ---

    def snapshot(self) -> dict:
        with self._condition:
            return {"id": self.id, "connection_id": self.connection_id, **self._state}

    def answer(self, value: str) -> None:
        with self._condition:
            self._answer = value
            self._condition.notify_all()

    def cancel(self) -> None:
        with self._condition:
            self._cancelled = True
            self._condition.notify_all()

    @property
    def finished(self) -> bool:
        with self._condition:
            return self._state["status"] in ("done", "error", "cancelled")

    # --- Sicht des Connectors ---

    def _set(self, **state) -> None:
        with self._condition:
            if self._cancelled and state["status"] not in ("done", "error", "cancelled"):
                raise SyncCancelled
            self._answer = None  # verspätete Antworten auf die vorige Rückfrage verwerfen
            self._state = state

    def _wait_for_answer(self) -> str:
        with self._condition:
            arrived = self._condition.wait_for(lambda: self._answer is not None or self._cancelled, ANSWER_TIMEOUT)
            if self._cancelled or not arrived:
                raise SyncCancelled
            value, self._answer = self._answer, None
            return value or ""

    def progress(self, message: str) -> None:
        self._set(status="running", message=message)

    def choose(self, title: str, options: list[Choice]) -> str:
        ids = {o.id for o in options}
        while True:
            self._set(status="choose", message=title, options=[{"id": o.id, "label": o.label} for o in options])
            value = self._wait_for_answer()
            if value in ids:
                self.progress("Auswahl wird übernommen …")
                return value

    def enter_tan(self, challenge: Challenge) -> str:
        self._set(status="tan", message=challenge.text, image=challenge.image_data_uri)
        value = self._wait_for_answer().strip()
        self.progress("TAN wird geprüft …")
        return value

    def await_app_approval(self, challenge: Challenge, is_approved: Callable[[], bool], first_wait: float,
                           next_wait: float, automatic: bool) -> None:
        self._set(status="app", message=challenge.text, manual=not automatic)
        deadline = time.monotonic() + ANSWER_TIMEOUT
        wait = first_wait
        while time.monotonic() < deadline:
            with self._condition:
                # „Ich habe freigegeben“ in der Oberfläche verkürzt die Wartezeit.
                self._condition.wait_for(
                    lambda: self._answer is not None or self._cancelled, wait if automatic else ANSWER_TIMEOUT
                )
                if self._cancelled:
                    raise SyncCancelled
                self._answer = None
            if is_approved():
                self.progress("Freigabe erhalten …")
                return
            wait = next_wait
        raise SyncCancelled


class SyncManager:
    def __init__(self, vault: Vault) -> None:
        self._vault = vault
        self._lock = threading.Lock()
        self._sessions: dict[str, SyncSession] = {}
        self._pins: dict[int, str] = {}  # nur im Arbeitsspeicher, nur auf Wunsch

    def remembered_pin(self, connection_id: int) -> str | None:
        return self._pins.get(connection_id)

    def forget_pin(self, connection_id: int) -> None:
        self._pins.pop(connection_id, None)

    def forget_all_pins(self) -> None:
        self._pins.clear()

    def busy(self) -> bool:
        return any(not s.finished for s in list(self._sessions.values()))

    def get(self, session_id: str) -> SyncSession | None:
        return self._sessions.get(session_id)

    def start(self, connection_id: int, connector: BankConnector, since: date, pin_to_remember: str | None = None,
              before_store: Callable[[], None] | None = None) -> SyncSession:
        with self._lock:
            if any(s.connection_id == connection_id and not s.finished for s in self._sessions.values()):
                raise BankError("Für diese Bankverbindung läuft bereits ein Abruf.")
            self._sessions = {k: s for k, s in self._sessions.items() if not s.finished}
            session = SyncSession(connection_id)
            self._sessions[session.id] = session
        thread = threading.Thread(
            target=self._run, args=(session, connector, since, pin_to_remember, before_store),
            name=f"sync-{connection_id}", daemon=True,
        )
        thread.start()
        return session

    def _run(self, session: SyncSession, connector: BankConnector, since: date, pin: str | None,
             before_store: Callable[[], None] | None) -> None:
        connection_id = session.connection_id
        extra: dict = {}
        started = db.now_iso()
        complete = False
        try:
            result = connector.fetch(session, since)
            if before_store:
                before_store()
            with self._vault.session() as conn:
                summary = store_result(conn, connection_id, result)
            if pin:
                self._pins[connection_id] = pin
            status, message, extra = "done", _summary_text(summary), {"accounts": summary}
            complete = all(a.error is None or a.unsupported for a in result.accounts)
        except SyncCancelled:
            status, message = "cancelled", "Der Abruf wurde abgebrochen oder nicht rechtzeitig freigegeben."
        except BankError as exc:
            if exc.forget_pin:
                self.forget_pin(connection_id)
            status, message = "error", str(exc)
        except Exception as exc:  # noqa: BLE001 – die Oberfläche braucht in jedem Fall ein Ende
            status, message = "error", f"Die abgerufenen Umsätze konnten nicht gespeichert werden ({type(exc).__name__})."
        try:
            with self._vault.session() as conn:
                _store_outcome(conn, connection_id, status, message, connector.diagnostics)
                if complete:
                    _mark_complete(conn, connection_id, since, started)
        except Exception as exc:  # noqa: BLE001 – die Umsätze sind schon gespeichert, der nächste Abruf holt nur mehr als nötig
            log.warning("Stand des Bankabrufs nicht gespeichert (%s)", type(exc).__name__)
        finally:
            # In jedem Fall abschließen, sonst wäre bis zum Neustart kein weiterer Abruf möglich.
            session._set(status=status, message=message, **extra)


def _store_outcome(conn, connection_id: int, status: str, message: str, diagnostics: dict) -> None:
    conn.execute(
        "UPDATE bank_connections SET last_status = ?, last_message = ?, diagnostics = ?, "
        "last_sync_at = CASE WHEN ? = 'done' THEN ? ELSE last_sync_at END WHERE id = ?",
        (status, message, json.dumps(diagnostics, ensure_ascii=False), status, db.now_iso(), connection_id),
    )


def _mark_complete(conn, connection_id: int, since: date, until: str) -> None:
    """Alle Konten sind bis `until` abgerufen, sofern der Abruf an den vorigen lückenlos anschließt."""
    conn.execute(
        "UPDATE bank_connections SET complete_until = ? "
        "WHERE id = ? AND (complete_until IS NULL OR substr(complete_until, 1, 10) >= ?)",
        (until, connection_id, since.isoformat()),
    )


def _summary_text(summary: list[dict]) -> str:
    count = sum(a["new_count"] for a in summary)
    if count == 0:
        return "Alles aktuell, keine neuen Umsätze."
    return "1 neuer Umsatz übernommen." if count == 1 else f"{count} neue Umsätze übernommen."


def store_result(conn, connection_id: int, result: FetchResult) -> list[dict]:
    """Abgerufene Konten zuordnen oder anlegen und ihre Umsätze übernehmen."""
    summary = []
    for fetched in result.accounts:
        account_id = _match_account(conn, connection_id, fetched, result)
        created = False
        if account_id is None:
            if fetched.error:
                # Nicht abrufbares Konto nicht ungefragt anlegen, nur melden.
                summary.append({"name": fetched.statement.account_name, "account_id": None, "new_count": 0,
                                "duplicate_count": 0, "created": False, "error": fetched.error})
                continue
            account_id = ingest.create_account(conn, fetched.statement)
            created = True
        conn.execute(
            "UPDATE accounts SET connection_id = ?, bank_ref = ?, iban = CASE WHEN iban = '' THEN ? ELSE iban END, "
            "card_last4 = CASE WHEN card_last4 = '' THEN ? ELSE card_last4 END WHERE id = ?",
            (connection_id, fetched.ref, fetched.statement.iban, fetched.statement.card_last4, account_id),
        )
        name = conn.execute("SELECT name FROM accounts WHERE id = ?", (account_id,)).fetchone()["name"]
        entry = {"name": name, "account_id": account_id, "created": created, "error": fetched.error,
                 "new_count": 0, "duplicate_count": 0}
        if not fetched.error:
            outcome = ingest.ingest(conn, account_id, fetched.statement, "fints",
                                    f"Bankabruf {datetime.now():%d.%m.%Y %H:%M}")
            if fetched.statement.positions is not None:
                holdings.store(conn, account_id, fetched.statement.balance_date, fetched.statement.positions, keep_cost=True)
            entry["new_count"] = outcome.new_count + outcome.merged_count
            entry["duplicate_count"] = outcome.duplicate_count
            conn.execute("UPDATE accounts SET last_sync_at = ? WHERE id = ?", (db.now_iso(), account_id))
            if entry["new_count"] == 0:
                conn.execute("DELETE FROM imports WHERE id = ?", (outcome.import_id,))
        summary.append(entry)
    conn.execute(
        "UPDATE bank_connections SET client_state = COALESCE(?, client_state), tan_mechanism = COALESCE(?, tan_mechanism), "
        "tan_medium = COALESCE(?, tan_medium) WHERE id = ?",
        (result.client_state, result.tan_mechanism, result.tan_medium, connection_id),
    )
    recurring.refresh(conn, datetime.now(UTC).astimezone().date())
    return summary


def _match_account(conn, connection_id: int, fetched: FetchedAccount, result: FetchResult) -> int | None:
    row = conn.execute(
        "SELECT id FROM accounts WHERE connection_id = ? AND bank_ref = ?", (connection_id, fetched.ref)
    ).fetchone()
    if row:
        return row["id"]
    account_id = ingest.find_account(conn, fetched.statement)
    if account_id:
        return account_id
    # Per CSV angelegte Karte ohne gemeinsame Nummer: nur zuordnen, wenn es auf beiden Seiten genau eine gibt.
    # Sind beide Nummern bekannt und verschieden, ist es eine andere Karte.
    statement = fetched.statement
    if statement.account_type in ("credit_card", "depot") and statement.institution:
        local = conn.execute(
            "SELECT id FROM accounts WHERE type = ? AND institution = ? AND bank_ref IS NULL AND archived = 0 "
            "AND (card_last4 = '' OR ? = '')",
            (statement.account_type, statement.institution, statement.card_last4),
        ).fetchall()
        remote = [a for a in result.accounts if a.statement.account_type == statement.account_type]
        if len(local) == 1 and len(remote) == 1:
            return local[0]["id"]
    return None
