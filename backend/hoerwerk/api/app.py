"""FastAPI-Anwendung: Router, einheitliche Fehlerantworten, Sicherheitsheader, Start-Prüfungen."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import __version__
from ..config import apply_thread_limits, get_settings
from ..errors import UserFacingError
from . import (
    routes_auth,
    routes_casting,
    routes_jobs,
    routes_media,
    routes_production,
    routes_projects,
    routes_resources,
    routes_script,
    routes_sound,
    routes_sources,
    routes_speaker_editor,
    routes_speakers,
    routes_system,
    routes_textai,
    routes_transcript,
    routes_users,
    routes_voices,
)

log = logging.getLogger("hoerwerk.api")

FIELD_NAMES = {"body": "Eingabe", "query": "Parameter", "path": "Pfad"}


def _startup() -> None:
    from ..db import session_scope
    from ..jobs import start_watchdog
    from ..security import bootstrap_admin

    s = get_settings()
    s.validate_secrets()
    apply_thread_limits(s)
    with session_scope() as db:
        bootstrap_admin(db)
    from ..textai.bootstrap import run_bootstrap

    run_bootstrap()  # bisherige Ollama-Einstellung idempotent als Profil übernehmen
    if os.environ.get("HOERWERK_WATCHDOG", "true").lower() != "false":
        start_watchdog()
    if s.test_mode:
        log.warning(
            "TESTMODUS aktiv: deterministische Test-Engines statt echter Modelle. Nicht produktiv nutzen!"
        )


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    _startup()
    yield


def _error(status: int, message: str, hint: str | None = None, **extra: Any) -> JSONResponse:
    return JSONResponse({"message": message, "hint": hint, **extra}, status_code=status)


def create_app(*, run_startup: bool = True) -> FastAPI:
    s = get_settings()
    logging.basicConfig(level=s.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app = FastAPI(
        title="Hörwerk Studio API",
        version=__version__,
        description="REST-API für Hörwerk Studio. Alle Endpunkte außer Anmeldung und Healthcheck erfordern "
        "eine Sitzung; schreibende Anfragen zusätzlich den CSRF-Header `X-CSRF-Token`.",
        docs_url=None,  # Swagger-UI lädt Skripte von einem CDN – bewusst aus; Schema unter /api/openapi.json
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan if run_startup else None,
    )

    @app.exception_handler(UserFacingError)
    async def _user_error(_r: Request, exc: UserFacingError) -> JSONResponse:
        code = getattr(exc, "kind", None)
        if code:
            from ..textai.errors import REMEDY

            return _error(exc.status_code, exc.message, exc.hint, code=code, remedy=REMEDY.get(code))
        return _error(exc.status_code, exc.message, exc.hint)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_r: Request, exc: StarletteHTTPException) -> JSONResponse:
        d = exc.detail
        if isinstance(d, dict):
            return _error(exc.status_code, str(d.get("message", "Fehler")), d.get("hint"))
        default = {404: "Nicht gefunden.", 405: "Methode nicht erlaubt.", 413: "Anfrage zu groß."}
        msg = (
            d
            if isinstance(d, str) and exc.status_code not in default
            else default.get(exc.status_code, str(d))
        )
        return _error(exc.status_code, msg)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_r: Request, exc: RequestValidationError) -> JSONResponse:
        errs = exc.errors()
        first = errs[0] if errs else {}
        loc = ".".join(str(x) for x in first.get("loc", ())[1:]) or FIELD_NAMES.get(
            str((first.get("loc") or [""])[0]), ""
        )
        hint = f"Feld „{loc}“: {first.get('msg', '')}" if loc else str(first.get("msg", ""))
        return _error(422, "Ungültige Eingabe.", hint[:300])

    @app.exception_handler(Exception)
    async def _unhandled(r: Request, exc: Exception) -> JSONResponse:
        # Keine Inhalte (Texte, Dateinamen) ins Log – nur Fehlerart und Route.
        route = r.scope.get("route")
        log.error(
            "Unbehandelter Fehler %s bei %s %s",
            type(exc).__name__,
            r.method,
            getattr(route, "path", "?"),
            exc_info=s.log_level.upper() == "DEBUG",
        )
        return _error(500, "Interner Fehler.", "Bitte erneut versuchen; Details stehen im Server-Log.")

    @app.middleware("http")
    async def _security_headers(request: Request, call_next: Any) -> Any:
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if request.url.path.startswith("/api/") and "cache-control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-store"
        if s.test_mode:
            resp.headers["X-Hoerwerk-Test-Mode"] = "1"
        return resp

    for r in (
        routes_auth,
        routes_users,
        routes_system,
        routes_textai,
        routes_projects,
        routes_sources,
        routes_resources,
        routes_transcript,
        routes_speaker_editor,
        routes_speakers,
        routes_voices,
        routes_casting,
        routes_script,
        routes_production,
        routes_sound,
        routes_jobs,
        routes_media,
    ):
        app.include_router(r.router)

    @app.api_route(
        "/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False
    )
    async def _api_404(rest: str) -> None:
        raise HTTPException(404)

    return app


app = create_app()
