from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from ..config import get_settings
from ..models import AuthSession, User, utcnow
from ..security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    create_session,
    destroy_session,
    hash_password,
    login_allowed,
    lookup_session,
    register_failed_login,
    reset_login,
    verify_password,
)
from .deps import DB, AuthDep

router = APIRouter(prefix="/api/auth", tags=["Anmeldung"])


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=10, max_length=200)


def _client_key(request: Request) -> str:
    """Clientadresse für die Login-Bremse.

    Die API ist nur über das eigene nginx erreichbar; es hängt die gesehene Adresse an
    ``X-Forwarded-For`` an. Nur dieser letzte Eintrag ist vertrauenswürdig – frühere Einträge kann
    der Browser selbst mitschicken und so die Bremse umgehen.
    """
    fwd = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    return (fwd[-1] if fwd else (request.client.host if request.client else "unbekannt"))[:64]


def me_dict(user: User, csrf: str) -> dict[str, object]:
    return {
        "id": user.id,
        "username": user.username,
        "csrf_token": csrf,
        "is_admin": bool(user.is_admin),
        "allow_external_ai": bool(user.is_admin or user.allow_external_ai),
        "allow_online_sound": bool(user.is_admin or user.allow_online_sound),
        "must_change_password": bool(user.must_change_password),
    }


def _set_cookies(resp: Response, token: str, csrf: str) -> None:
    s = get_settings()
    max_age = s.session_hours * 3600
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=s.cookie_secure,
        max_age=max_age,
        path="/",
    )
    resp.set_cookie(
        CSRF_COOKIE,
        csrf,
        httponly=False,
        samesite="strict",
        secure=s.cookie_secure,
        max_age=max_age,
        path="/",
    )


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: DB) -> dict[str, object]:
    key = _client_key(request)
    if not login_allowed(key):
        raise HTTPException(429, {"message": "Zu viele Fehlversuche. Bitte 15 Minuten warten."})
    user = db.scalar(select(User).where(User.username == body.username))
    if user is None or not verify_password(user.password_hash, body.password):
        register_failed_login(key)
        raise HTTPException(401, {"message": "Benutzername oder Passwort falsch."})
    reset_login(key)
    if user.disabled:
        # Erst nach korrektem Passwort verraten, damit sich Konten nicht ausprobieren lassen
        raise HTTPException(
            403, {"message": "Dieses Konto ist gesperrt.", "hint": "Bitte die Administration ansprechen."}
        )
    user.last_login_at = utcnow()
    token, sess = create_session(db, user)
    _set_cookies(response, token, sess.csrf_token)
    return me_dict(user, sess.csrf_token)


@router.post("/logout")
def logout(request: Request, response: Response, db: DB) -> dict[str, bool]:
    destroy_session(db, request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request, db: DB) -> dict[str, object]:
    found = lookup_session(db, request.cookies.get(SESSION_COOKIE))
    if found is None:
        raise HTTPException(401, {"message": "Bitte anmelden."})
    user, sess = found
    return me_dict(user, sess.csrf_token)


@router.post("/password")
def change_password(body: PasswordIn, response: Response, auth: AuthDep, db: DB) -> dict[str, object]:
    """Ändert das Passwort, beendet alle Sitzungen des Kontos und stellt die aktuelle neu aus."""
    if not verify_password(auth.user.password_hash, body.current):
        raise HTTPException(400, {"message": "Das aktuelle Passwort ist falsch."})
    if body.new == body.current:
        raise HTTPException(
            400, {"message": "Das neue Passwort muss sich vom bisherigen unterscheiden.", "hint": None}
        )
    auth.user.password_hash = hash_password(body.new)
    auth.user.password_changed_at = utcnow()
    auth.user.must_change_password = False
    # Andere Geräte verlieren den Zugang sofort; dieses Gerät bekommt eine frische Sitzung
    db.execute(delete(AuthSession).where(AuthSession.user_id == auth.user.id))
    token, sess = create_session(db, auth.user)
    _set_cookies(response, token, sess.csrf_token)
    return {"ok": True, "csrf_token": sess.csrf_token, "other_sessions_ended": True}
