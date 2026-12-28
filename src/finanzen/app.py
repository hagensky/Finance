"""FastAPI-Anwendung: Sicherheitsschicht, API und statische Oberfläche."""

from __future__ import annotations

import secrets
from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlcipher3 import dbapi2 as sqlite3
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, auth, db, demo
from .api import (
    accounts,
    assets,
    auth_routes,
    bank,
    categories,
    goals,
    imports,
    orders,
    plan,
    planning,
    receipts,
    review,
    savings,
    system,
    tags,
    transactions,
)
from .api import demo as demo_routes
from .banking.sync import SyncManager
from .config import Config
from .demo_space import DemoMiddleware, DemoSpace
from .vault import Locked, Vault

STATIC = Path(__file__).parent / "static"
# Eigene Dateien, sonst nichts: kein CDN, keine Inline-Skripte, keine Einbettung in fremde Seiten.
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
CSRF_HEADER = "x-finanzen"


def create_app(config: Config) -> FastAPI:
    config.validate()
    vault = Vault(config)
    if config.demo:
        # Auch die Demo ist verschlüsselt, mit einem Wegwerf-Passwort. Sie beginnt deshalb immer neu.
        db.remove(config.db_path)
        vault.create(secrets.token_urlsafe())
        with vault.session() as conn:
            demo.load(conn)

    app = FastAPI(title="Finanzen", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.throttle = auth.LoginThrottle()
    app.state.vault = vault
    app.state.instance_id = app.state.quit = app.state.idle = None  # setzt desktop.py beim Start per Doppelklick
    app.state.sync = SyncManager(vault)
    app.state.embedded = False  # Demo innerhalb der eigentlichen Anwendung
    app.state.demo = DemoSpace(lambda folder: _demo_beside(app, folder)) if config.local_only and not config.demo else None

    @app.middleware("http")
    async def protect(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/"):
            if app.state.idle:
                app.state.idle.touch()
            # Fremde Webseiten können diesen Header nicht setzen (CSRF-Schutz zusätzlich zu SameSite=Strict).
            if request.method not in ("GET", "HEAD") and request.headers.get(CSRF_HEADER) != "1":
                return JSONResponse({"detail": "Anfrage abgelehnt."}, 403)
            # In einem eigenen Thread: Wartet die Prüfung auf die Datenbank, müssen laufende Anfragen trotzdem fertig werden.
            if not config.demo and path not in auth_routes.PUBLIC_PATHS and not await run_in_threadpool(auth_routes.logged_in, request):
                return JSONResponse({"detail": "Bitte anmelden."}, 401)
            if path == auth_routes.RESTORE_AT_SETUP and not await run_in_threadpool(auth_routes.nothing_to_protect, vault, config):
                return JSONResponse({"detail": "Bitte zuerst anmelden. Danach geht es unter „Einstellungen“ bei „Sicherungen“."}, 409)
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else "no-cache"
        if config.https:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    if app.state.demo:
        app.add_middleware(DemoMiddleware, space=app.state.demo)
    # Schützt vor DNS-Rebinding: nur bekannte Hostnamen werden beantwortet.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.trusted_hosts)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Keine Eingabewerte zurückspiegeln: darunter könnten Passwörter sein.
        fields = ", ".join(sorted({str(e["loc"][-1]) for e in exc.errors()}))
        return JSONResponse({"detail": f"Eingabe unvollständig oder ungültig ({fields})."}, 422)

    @app.exception_handler(Locked)
    async def locked(_: Request, __: Locked) -> JSONResponse:
        return JSONResponse({"detail": "Bitte anmelden."}, 401)

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(_: Request, __: sqlite3.IntegrityError) -> JSONResponse:
        return JSONResponse({"detail": "Die Änderung passt nicht zu den vorhandenen Daten."}, 409)

    for module in (auth_routes, accounts, assets, transactions, receipts, orders, review, categories, tags, planning, savings, plan, goals, imports, bank, system, demo_routes):
        app.include_router(module.router)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/", StaticFiles(directory=STATIC), name="static")
    return app


def _demo_beside(main: FastAPI, folder: Path) -> FastAPI:
    app = create_app(replace(main.state.config, data_dir=folder, demo=True))
    app.state.embedded = True
    # Beenden und Leerlauf gelten für das ganze Programm.
    app.state.instance_id, app.state.quit, app.state.idle = main.state.instance_id, main.state.quit, main.state.idle
    return app
