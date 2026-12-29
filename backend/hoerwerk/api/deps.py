"""Gemeinsame Abhängigkeiten: Anmeldung, CSRF, Projektzugriff."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..access import bind_actor, visible_ids
from ..config import get_settings
from ..db import get_db
from ..errors import NotFound
from ..models import AuthSession, Project, User
from ..security import CSRF_HEADER, SESSION_COOKIE, lookup_session

DB = Annotated[Session, Depends(get_db, scope="function")]
CLIENT_HEADER = "x-client-id"  # zufällige Kennung des Browser-Tabs (nur für Live-Ereignisse)
CLIENT_ID_RE = re.compile(r"[A-Za-z0-9-]{8,64}")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
# Solange ein neues Passwort fällig ist, sind nur diese Endpunkte erlaubt
PASSWORD_CHANGE_PATHS = {"/api/auth/password", "/api/auth/logout", "/api/auth/me"}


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
    if user.must_change_password and request.url.path not in PASSWORD_CHANGE_PATHS:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Bitte zuerst ein eigenes Passwort festlegen.",
                "hint": "Benutzermenü → „Passwort ändern“.",
            },
        )
    # Ab hier prüft jede geladene Projektzeile die Sichtbarkeit für diesen Benutzer (access.py)
    bind_actor(db, user)
    client_id = request.headers.get(CLIENT_HEADER, "")
    if CLIENT_ID_RE.fullmatch(client_id):
        db.info["client_id"] = client_id
    return Auth(user, sess)


AuthDep = Annotated[Auth, Depends(require_auth)]


def require_admin(auth: AuthDep) -> Auth:
    if not auth.user.is_admin:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Nur die Administration darf das.",
                "hint": "Bitte eine Person mit Administrationsrechten fragen.",
            },
        )
    return auth


AdminDep = Annotated[Auth, Depends(require_admin)]


def get_project(db: Session, project_id: str) -> Project:
    """Projekt laden – nur, wenn es für den angemeldeten Benutzer sichtbar ist (sonst 404)."""
    allowed = visible_ids(db)
    if allowed is not None and project_id not in allowed:
        raise NotFound("Projekt")
    p = db.get(Project, project_id)
    if p is None:
        raise NotFound("Projekt")
    return p
