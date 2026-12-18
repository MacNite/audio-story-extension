"""Anmeldung: Argon2-Passwörter, serverseitige Sitzungen, CSRF-Schutz, Login-Bremse."""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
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
    if user is None or user.disabled:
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
    db.add(
        User(
            username=s.admin_user,
            password_hash=hash_password(s.admin_password),
            is_admin=True,
            allow_external_ai=True,
        )
    )
    db.flush()


def end_sessions(db: Session, user_id: str) -> None:
    """Meldet ein Konto auf allen Geräten ab (Sperren, Rollenwechsel, Passwort zurücksetzen, Löschen)."""
    db.execute(delete(AuthSession).where(AuthSession.user_id == user_id))


# --- Login-Bremse (Valkey, mit lokaler Ersatzzählung) --------------------------
MAX_ATTEMPTS = 10
WINDOW_S = 15 * 60
_LOCAL_MAX_KEYS = 5000
_local: dict[str, tuple[int, float]] = {}  # Schlüssel -> (Fehlversuche, gültig bis)
_local_lock = threading.Lock()


def _local_count(client_key: str) -> int:
    with _local_lock:
        n, until = _local.get(client_key, (0, 0.0))
        if until < time.monotonic():
            _local.pop(client_key, None)
            return 0
        return n


def _local_incr(client_key: str) -> None:
    now = time.monotonic()
    with _local_lock:
        n, until = _local.get(client_key, (0, 0.0))
        if until < now:
            n = 0
        if client_key not in _local and len(_local) >= _LOCAL_MAX_KEYS:
            for k in [k for k, (_, u) in _local.items() if u < now]:
                del _local[k]
            if len(_local) >= _LOCAL_MAX_KEYS:
                _local.pop(next(iter(_local)))
        _local[client_key] = (n + 1, now + WINDOW_S)


def login_allowed(client_key: str) -> bool:
    """Gesperrt, sobald Valkey oder die lokale Zählung (dieses Prozesses) die Grenze erreicht.

    Ist Valkey nicht erreichbar, greift die lokale Zählung allein – die Bremse fällt nicht aus.
    """
    n_local = _local_count(client_key)
    try:
        n = int(get_redis().get(f"hoerwerk:login:{client_key}") or 0)
    except Exception:
        n = 0
    return max(n, n_local) < MAX_ATTEMPTS


def register_failed_login(client_key: str) -> None:
    _local_incr(client_key)
    try:
        r = get_redis()
        key = f"hoerwerk:login:{client_key}"
        r.incr(key)
        r.expire(key, WINDOW_S)
    except Exception:
        return


def reset_login(client_key: str) -> None:
    with _local_lock:
        _local.pop(client_key, None)
    try:
        get_redis().delete(f"hoerwerk:login:{client_key}")
    except Exception:
        return
