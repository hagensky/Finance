from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel

from .. import __version__, auth, db
from ..keyfile import RECOVERY, WrongSecret
from ..services.backup import list_backups, work_folder
from ..services.restore import restore
from ..vault import Locked, Vault, VaultError
from .deps import Cfg, Db, OpenVault

router = APIRouter(prefix="/api", tags=["Anmeldung"])
RESTORE_AT_SETUP = "/api/setup/restore"
PUBLIC_PATHS = {"/api/session", "/api/setup", "/api/login", "/api/recover", RESTORE_AT_SETUP, "/api/quit", "/api/demo"}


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
def _guarded(request: Request, wrong: str, status: int = 401) -> Iterator[None]:
    """Geheimnis prüfen: Fehlversuche bremsen, Fehler verständlich melden."""
    throttle: auth.LoginThrottle = request.app.state.throttle
    wait = throttle.seconds_blocked()
    if wait:
        raise HTTPException(429, f"Zu viele Fehlversuche. Bitte {wait} Sekunden warten.")
    try:
        yield
    except WrongSecret as exc:
        throttle.failed()
        raise HTTPException(status, wrong) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except VaultError as exc:
        raise HTTPException(409, str(exc)) from exc
    throttle.succeeded()


@router.get("/session")
def session(request: Request, config: Cfg, vault: OpenVault) -> dict:
    state = {"version": __version__, "demo": config.demo, "setup_required": False, "authenticated": True,
             "recovery_pending": False, "encrypts_on_login": False, "damaged": False, "backups": [],
             "desktop": config.desktop, "instance": request.app.state.instance_id,
             "demo_offered": request.app.state.demo is not None, "embedded": request.app.state.embedded}
    if config.demo:
        return state
    if logged_in(request):
        with vault.session() as conn:
            state["recovery_pending"] = db.get_setting(conn, "recovery_confirmed") != "1"
        return state
    damaged = vault.is_damaged
    # Ohne Anmeldung nur die Namen, also Zeitpunkte: Sonst müsste man die Dateien selbst im Datenverzeichnis suchen.
    backups = [p.name for p in list_backups(config.backup_dir, config.db_path.stem)] if damaged else []
    return {**state, "authenticated": False, "setup_required": vault.needs_setup, "encrypts_on_login": vault.is_plain,
            "damaged": damaged, "backups": backups}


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


# --- Sicherung einspielen -------------------------------------------------------------------------

BackupFile = Annotated[UploadFile | None, File()]
BackupSecret = Annotated[str, Form()]


def nothing_to_protect(vault: Vault, config) -> bool:
    """Vor der Einrichtung, oder wenn sich nichts mehr öffnen lässt. app.py prüft das, bevor es eine Datei annimmt."""
    return not config.demo and (vault.needs_setup or vault.is_damaged)


@router.post("/setup/restore")
def restore_at_setup(request: Request, response: Response, vault: OpenVault, config: Cfg, file: BackupFile = None,
                     name: Annotated[str, Form()] = "", secret: BackupSecret = "") -> dict:
    """Ohne Anmeldung, siehe `nothing_to_protect`."""
    return _restore(request, response, vault, config, file, name, secret)


@router.post("/restore")
def restore_backup(request: Request, response: Response, vault: OpenVault, config: Cfg, file: BackupFile = None,
                   name: Annotated[str, Form()] = "", secret: BackupSecret = "") -> dict:
    if config.demo:
        raise HTTPException(409, "Im Demo-Modus lassen sich keine Sicherungen einspielen.")
    return _restore(request, response, vault, config, file, name, secret)


def _restore(request: Request, response: Response, vault: Vault, config, file: UploadFile | None, name: str, secret: str) -> dict:
    """Aus der Liste (`name`) oder als hochgeladene Datei."""
    if request.app.state.sync.busy():
        raise HTTPException(409, "Gerade läuft ein Bankabruf. Bitte warte, bis er fertig ist.")
    with _guarded(request, "Das Passwort passt nicht zu dieser Sicherung.", status=403), work_folder(config.data_dir) as folder:
        if file is not None:
            source = folder / "hochgeladen"
            with source.open("wb") as target:
                shutil.copyfileobj(file.file, target)
        else:
            source = next((p for p in list_backups(config.backup_dir, config.db_path.stem) if p.name == name), None)
            if source is None:
                raise HTTPException(404, "Sicherung nicht gefunden.")
        result = restore(vault, source, secret)
    request.app.state.sync.forget_all_pins()  # gehören zu den Bankverbindungen des vorigen Stands
    _start_session(response, vault, config)
    return {"recovery_key": result.recovery_key}


@router.post("/quit")
def quit_app(request: Request, config: Cfg) -> dict:
    """Nur nach Start per Doppelklick. Auch ohne Anmeldung: Beenden sperrt die Daten, es legt nichts offen."""
    if not config.desktop or request.app.state.quit is None:
        raise HTTPException(404, "Nicht verfügbar.")
    request.app.state.quit()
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
