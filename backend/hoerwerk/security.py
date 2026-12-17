"""Anmeldung: Argon2-Passwörter, serverseitige Sitzungen, CSRF-Schutz, Login-Bremse."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import AuthSession, User, utcnow
from .redis_client import get_redis

SESSION_COOKIE = "hoerwerk_session"
CSRF_COOKIE = "hoerwerk_csrf"
CSRF_HEADER = "x-csrf-token"
_hasher = PasswordHasher()


def hash_password(pw: str) -> str:
    return _hasher.hash(pw)


def verify_password(hashed: str, pw: str) -> bool:
    try:
        return _hasher.verify(hashed, pw)
    except VerificationError:
        return False
    except Exception:
        return False


def _token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User) -> tuple[str, AuthSession]:
    token = secrets.token_urlsafe(32)
    sess = AuthSession(
        id=_token_id(token),
        user_id=user.id,
        csrf_token=secrets.token_urlsafe(24),
        expires_at=utcnow() + timedelta(hours=get_settings().session_hours),
    )
    db.add(sess)
    db.execute(delete(AuthSession).where(AuthSession.expires_at < utcnow()))
    db.flush()
    return token, sess


def lookup_session(db: Session, token: str | None) -> tuple[User, AuthSession] | None:
    if not token or len(token) > 200:
        return None
    sess = db.get(AuthSession, _token_id(token))
    if sess is None or sess.expires_at < utcnow():
        return None
    user = db.get(User, sess.user_id)
    if user is None:
        return None
    return user, sess


def destroy_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(AuthSession).where(AuthSession.id == _token_id(token)))


def bootstrap_admin(db: Session) -> None:
    """Legt beim ersten Start den Admin aus HOERWERK_ADMIN_USER/HOERWERK_ADMIN_PASSWORD an.

    Später im Browser geänderte Passwörter werden durch Neustarts nicht überschrieben.
    """
    s = get_settings()
    if db.scalar(select(User).limit(1)) is not None:
        return
    db.add(User(username=s.admin_user, password_hash=hash_password(s.admin_password)))
    db.flush()


# --- Login-Bremse (Redis) -----------------------------------------------------
MAX_ATTEMPTS = 10
WINDOW_S = 15 * 60


def login_allowed(client_key: str) -> bool:
    try:
        n = get_redis().get(f"hoerwerk:login:{client_key}")
        return int(n or 0) < MAX_ATTEMPTS
    except Exception:
        return True


def register_failed_login(client_key: str) -> None:
    try:
        r = get_redis()
        key = f"hoerwerk:login:{client_key}"
        r.incr(key)
        r.expire(key, WINDOW_S)
    except Exception:
        return


def reset_login(client_key: str) -> None:
    try:
        get_redis().delete(f"hoerwerk:login:{client_key}")
    except Exception:
        return
