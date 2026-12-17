"""Gemeinsame Abhängigkeiten: Anmeldung, CSRF, Projektzugriff."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..errors import NotFound
from ..models import AuthSession, Project, User
from ..security import CSRF_HEADER, SESSION_COOKIE, lookup_session

DB = Annotated[Session, Depends(get_db, scope="function")]
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class Auth:
    user: User
    session: AuthSession


def _origin_ok(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True  # Same-Origin-Fetches senden bei GET/HEAD kein Origin; CSRF-Token schützt zusätzlich
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    allowed = {f"http://{host}", f"https://{host}", *get_settings().trusted_origins}
    return origin in allowed


def require_auth(request: Request, db: DB) -> Auth:
    found = lookup_session(db, request.cookies.get(SESSION_COOKIE))
    if found is None:
        raise HTTPException(status_code=401, detail={"message": "Bitte anmelden.", "hint": None})
    user, sess = found
    if request.method in UNSAFE:
        if not _origin_ok(request):
            raise HTTPException(
                status_code=403, detail={"message": "Anfrage von fremder Herkunft abgelehnt."}
            )
        if request.headers.get(CSRF_HEADER) != sess.csrf_token:
            raise HTTPException(
                status_code=403,
                detail={"message": "Sicherheitsprüfung fehlgeschlagen (CSRF).", "hint": "Seite neu laden."},
            )
    return Auth(user, sess)


AuthDep = Annotated[Auth, Depends(require_auth)]


def get_project(db: Session, project_id: str) -> Project:
    p = db.get(Project, project_id)
    if p is None:
        raise NotFound("Projekt")
    return p
