"""Benutzerverwaltung (nur Administration): Konten, Rollen, Sperren, Passwort zurücksetzen, Löschen."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update

from ..errors import Conflict, NotFound, UserFacingError
from ..models import Project, User, utcnow
from ..security import end_sessions, hash_password
from .deps import DB, AdminDep

router = APIRouter(prefix="/api/users", tags=["Benutzer"])

USERNAME_PATTERN = r"^[\w.@-]+$"


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=80, pattern=USERNAME_PATTERN)
    password: str = Field(min_length=10, max_length=200)
    is_admin: bool = False
    allow_external_ai: bool = False
    allow_online_sound: bool = False
    # Standard: beim ersten Anmelden ein eigenes Passwort festlegen
    must_change_password: bool = True


class UserPatch(BaseModel):
    username: str | None = Field(default=None, min_length=2, max_length=80, pattern=USERNAME_PATTERN)
    is_admin: bool | None = None
    disabled: bool | None = None
    allow_external_ai: bool | None = None
    allow_online_sound: bool | None = None


class PasswordResetIn(BaseModel):
    password: str = Field(min_length=10, max_length=200)
    must_change_password: bool = True


def _owned_counts(db: Any) -> dict[str, int]:
    rows = db.execute(
        select(Project.owner_id, func.count()).where(Project.owner_id.is_not(None)).group_by(Project.owner_id)
    ).all()
    return {str(owner): int(n) for owner, n in rows}


def user_to_dict(u: User, me: User, owned: int) -> dict[str, Any]:
    return {
        "id": u.id,
        "username": u.username,
        "is_admin": bool(u.is_admin),
        "disabled": bool(u.disabled),
        "allow_external_ai": bool(u.is_admin or u.allow_external_ai),
        "allow_online_sound": bool(u.is_admin or u.allow_online_sound),
        "must_change_password": bool(u.must_change_password),
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        "projects_owned": owned,
        "is_self": u.id == me.id,
    }


def _get(db: Any, user_id: str) -> User:
    u = db.get(User, user_id)
    if u is None:
        raise NotFound("Benutzer")
    return u


def _name_taken(db: Any, name: str, except_id: str | None = None) -> bool:
    q = select(User.id).where(func.lower(User.username) == name.lower())
    if except_id:
        q = q.where(User.id != except_id)
    return db.scalar(q) is not None


def _active_admins(db: Any, except_id: str | None = None) -> int:
    q = select(func.count()).select_from(User).where(User.is_admin.is_(True), User.disabled.is_(False))
    if except_id:
        q = q.where(User.id != except_id)
    return int(db.scalar(q) or 0)


def _keep_one_admin(db: Any, u: User) -> None:
    if u.is_admin and not u.disabled and _active_admins(db, except_id=u.id) == 0:
        raise Conflict(
            "Es muss mindestens ein aktives Administrationskonto geben.",
            "Zuerst einem anderen Konto Administrationsrechte geben.",
        )


@router.get("")
def list_users(auth: AdminDep, db: DB) -> list[dict[str, Any]]:
    owned = _owned_counts(db)
    users = db.scalars(select(User).order_by(func.lower(User.username))).all()
    return [user_to_dict(u, auth.user, owned.get(u.id, 0)) for u in users]


@router.post("")
def create_user(body: UserIn, auth: AdminDep, db: DB) -> dict[str, Any]:
    name = body.username.strip()
    if _name_taken(db, name):
        raise Conflict("Dieser Benutzername ist bereits vergeben.", "Einen anderen Namen wählen.")
    u = User(
        username=name,
        password_hash=hash_password(body.password),
        is_admin=body.is_admin,
        allow_external_ai=body.allow_external_ai or body.is_admin,
        allow_online_sound=body.allow_online_sound or body.is_admin,
        must_change_password=body.must_change_password,
        password_changed_at=utcnow(),
    )
    db.add(u)
    db.flush()
    return user_to_dict(u, auth.user, 0)


@router.patch("/{user_id}")
def patch_user(user_id: str, body: UserPatch, auth: AdminDep, db: DB) -> dict[str, Any]:
    u = _get(db, user_id)
    is_self = u.id == auth.user.id
    if body.username is not None and body.username.strip() != u.username:
        name = body.username.strip()
        if _name_taken(db, name, except_id=u.id):
            raise Conflict("Dieser Benutzername ist bereits vergeben.", "Einen anderen Namen wählen.")
        u.username = name
    if body.is_admin is False and u.is_admin:
        if is_self:
            raise UserFacingError(
                "Du kannst dir die Administrationsrechte nicht selbst entziehen.",
                "Ein anderes Administrationskonto muss das tun.",
                409,
            )
        _keep_one_admin(db, u)
        u.is_admin = False
    elif body.is_admin is True:
        u.is_admin = True
        u.allow_external_ai = True
        u.allow_online_sound = True
    if body.allow_external_ai is not None:
        if not body.allow_external_ai and u.is_admin:
            raise UserFacingError(
                "Administrationskonten dürfen externe Text-KI immer freigeben.",
                "Zuerst die Administrationsrechte entziehen.",
                409,
            )
        u.allow_external_ai = body.allow_external_ai
    if body.allow_online_sound is not None:
        if not body.allow_online_sound and u.is_admin:
            raise UserFacingError(
                "Administrationskonten dürfen die Online-Geräuschsuche immer nutzen.",
                "Zuerst die Administrationsrechte entziehen.",
                409,
            )
        u.allow_online_sound = body.allow_online_sound
    if body.disabled is not None and body.disabled != u.disabled:
        if body.disabled:
            if is_self:
                raise UserFacingError("Du kannst dein eigenes Konto nicht sperren.", None, 409)
            _keep_one_admin(db, u)
            u.disabled = True
            end_sessions(db, u.id)  # sofort auf allen Geräten abmelden
        else:
            u.disabled = False
    db.flush()
    return user_to_dict(u, auth.user, _owned_counts(db).get(u.id, 0))


@router.post("/{user_id}/password")
def reset_password(user_id: str, body: PasswordResetIn, auth: AdminDep, db: DB) -> dict[str, Any]:
    """Setzt ein neues Passwort und meldet das Konto überall ab (das eigene: „Passwort ändern“)."""
    u = _get(db, user_id)
    if u.id == auth.user.id:
        raise UserFacingError(
            "Das eigene Passwort bitte über „Passwort ändern“ setzen.", "Benutzermenü → Passwort ändern.", 409
        )
    u.password_hash = hash_password(body.password)
    u.password_changed_at = utcnow()
    u.must_change_password = body.must_change_password
    end_sessions(db, u.id)
    db.flush()
    return user_to_dict(u, auth.user, _owned_counts(db).get(u.id, 0))


@router.delete("/{user_id}")
def delete_user(user_id: str, auth: AdminDep, db: DB, transfer_to: str | None = None) -> dict[str, Any]:
    """Löscht ein Konto. Eigene Projekte gehen an ``transfer_to`` (Sichtbarkeit bleibt erhalten)."""
    u = _get(db, user_id)
    if u.id == auth.user.id:
        raise UserFacingError("Du kannst dein eigenes Konto nicht löschen.", None, 409)
    _keep_one_admin(db, u)
    owned = _owned_counts(db).get(u.id, 0)
    target: User | None = None
    if owned:
        if not transfer_to:
            raise Conflict(
                f"Dem Konto gehören {owned} Projekte.",
                "Ein Konto wählen, das die Projekte übernimmt – oder das Konto stattdessen sperren.",
            )
        target = _get(db, transfer_to)
        if target.id == u.id:
            raise UserFacingError("Die Projekte können nicht an das zu löschende Konto gehen.")
        db.execute(update(Project).where(Project.owner_id == u.id).values(owner_id=target.id))
    end_sessions(db, u.id)
    db.delete(u)
    db.flush()
    return {
        "deleted": True,
        "projects_transferred": owned,
        "transferred_to": target.username if target else None,
    }
