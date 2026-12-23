from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .. import __version__, auth, db
from ..keyfile import RECOVERY, WrongSecret
from ..vault import Locked, Vault, VaultError
from .deps import Cfg, Db, OpenVault

router = APIRouter(prefix="/api", tags=["Anmeldung"])
PUBLIC_PATHS = {"/api/session", "/api/setup", "/api/login", "/api/recover"}


class Password(BaseModel):
    password: str


class PasswordChange(BaseModel):
    current: str
    new: str


class Recovery(BaseModel):
    recovery_key: str
    password: str


def logged_in(request: Request) -> bool:
    try:
        with request.app.state.vault.session() as conn:
            return auth.session_valid(conn, request.cookies.get(auth.COOKIE))
    except Locked:
        return False


def _start_session(response: Response, vault: Vault, config) -> None:
    with vault.session() as conn:
        token = auth.create_session(conn)
    response.set_cookie(
        auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400,
        httponly=True, samesite="strict", secure=config.https, path="/",
    )


@contextmanager
def _guarded(request: Request, wrong: str) -> Iterator[None]:
    """Geheimnis prüfen: Fehlversuche bremsen, Fehler verständlich melden."""
    throttle: auth.LoginThrottle = request.app.state.throttle
    wait = throttle.seconds_blocked()
    if wait:
        raise HTTPException(429, f"Zu viele Fehlversuche. Bitte {wait} Sekunden warten.")
    try:
        yield
    except WrongSecret as exc:
        throttle.failed()
        raise HTTPException(401, wrong) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except VaultError as exc:
        raise HTTPException(409, str(exc)) from exc
    throttle.succeeded()


@router.get("/session")
def session(request: Request, config: Cfg, vault: OpenVault) -> dict:
    state = {"version": __version__, "demo": config.demo, "setup_required": False, "authenticated": True,
             "recovery_pending": False, "encrypts_on_login": False}
    if config.demo:
        return state
    if logged_in(request):
        with vault.session() as conn:
            state["recovery_pending"] = db.get_setting(conn, "recovery_confirmed") != "1"
        return state
    return {**state, "authenticated": False, "setup_required": vault.needs_setup, "encrypts_on_login": vault.is_plain}


@router.post("/setup")
def setup(body: Password, request: Request, response: Response, vault: OpenVault, config: Cfg) -> dict:
    if config.demo or not vault.needs_setup:
        raise HTTPException(409, "Es ist bereits ein Passwort eingerichtet.")
    with _guarded(request, ""):
        recovery_key = vault.create(body.password)
    _start_session(response, vault, config)
    return {"recovery_key": recovery_key}


@router.post("/login")
def login(body: Password, request: Request, response: Response, vault: OpenVault, config: Cfg) -> dict:
    """Entsperrt die Datenbank. `recovery_key` ist nur gesetzt, wenn dabei eine ältere Datenbank verschlüsselt wurde."""
    if vault.needs_setup:
        raise HTTPException(409, "Es ist noch kein Passwort eingerichtet.")
    with _guarded(request, "Das Passwort ist falsch."):
        recovery_key = vault.unlock(body.password)
    _start_session(response, vault, config)
    return {"recovery_key": recovery_key}


@router.post("/recover")
def recover(body: Recovery, request: Request, response: Response, vault: OpenVault, config: Cfg) -> dict:
    """Passwort vergessen: mit dem Wiederherstellungsschlüssel ein neues setzen."""
    if vault.needs_setup or vault.is_plain:
        raise HTTPException(409, "Zu dieser Datenbank gibt es noch keinen Wiederherstellungsschlüssel.")
    with _guarded(request, "Der Wiederherstellungsschlüssel ist falsch."):
        vault.set_password(body.recovery_key, body.password, RECOVERY)
    _start_session(response, vault, config)
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, conn: Db) -> dict:
    auth.end_session(conn, request.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


# Hier 403 statt 401: 401 bedeutet für die Oberfläche, dass die Anmeldung abgelaufen ist.


@router.post("/password")
def change_password(body: PasswordChange, response: Response, vault: OpenVault, config: Cfg) -> dict:
    try:
        vault.set_password(body.current, body.new)
    except WrongSecret as exc:
        raise HTTPException(403, "Das bisherige Passwort ist falsch.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    _start_session(response, vault, config)
    return {"ok": True}


@router.post("/recovery-key")
def new_recovery_key(body: Password, vault: OpenVault) -> dict:
    try:
        return {"recovery_key": vault.replace_recovery_key(body.password)}
    except WrongSecret as exc:
        raise HTTPException(403, "Das Passwort ist falsch.") from exc


@router.post("/recovery-key/confirm")
def confirm_recovery_key(vault: OpenVault) -> dict:
    vault.confirm_recovery_key()
    return {"ok": True}
