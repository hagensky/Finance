from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .. import __version__, auth
from .deps import Cfg, Db

router = APIRouter(prefix="/api", tags=["Anmeldung"])
PUBLIC_PATHS = {"/api/session", "/api/setup", "/api/login"}


class Password(BaseModel):
    password: str


class PasswordChange(BaseModel):
    current: str
    new: str


def _start_session(response: Response, conn, config) -> None:
    response.set_cookie(
        auth.COOKIE, auth.create_session(conn), max_age=auth.SESSION_DAYS * 86400,
        httponly=True, samesite="strict", secure=config.https, path="/",
    )


@router.get("/session")
def session(request: Request, conn: Db, config: Cfg) -> dict:
    return {
        "version": __version__,
        "demo": config.demo,
        "setup_required": not config.demo and not auth.has_password(conn),
        "authenticated": config.demo or auth.session_valid(conn, request.cookies.get(auth.COOKIE)),
    }


@router.post("/setup")
def setup(body: Password, response: Response, conn: Db, config: Cfg) -> dict:
    if auth.has_password(conn):
        raise HTTPException(409, "Es ist bereits ein Passwort eingerichtet.")
    try:
        auth.set_password(conn, body.password)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    _start_session(response, conn, config)
    return {"ok": True}


@router.post("/login")
def login(body: Password, request: Request, response: Response, conn: Db, config: Cfg) -> dict:
    throttle: auth.LoginThrottle = request.app.state.throttle
    wait = throttle.seconds_blocked()
    if wait:
        raise HTTPException(429, f"Zu viele Fehlversuche. Bitte {wait} Sekunden warten.")
    stored = auth.get_setting(conn, "password_hash")
    if not stored or not auth.verify_password(body.password, stored):
        throttle.failed()
        raise HTTPException(401, "Das Passwort ist falsch.")
    throttle.succeeded()
    _start_session(response, conn, config)
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response, conn: Db) -> dict:
    auth.end_session(conn, request.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@router.post("/password")
def change_password(body: PasswordChange, response: Response, conn: Db, config: Cfg) -> dict:
    if not auth.verify_password(body.current, auth.get_setting(conn, "password_hash")):
        raise HTTPException(403, "Das bisherige Passwort ist falsch.")
    try:
        auth.set_password(conn, body.new)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    _start_session(response, conn, config)
    return {"ok": True}
