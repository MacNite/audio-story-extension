"""Projektzugriff je Benutzer.

Regeln
------
* Ein Projekt ist **privat** (nur der Eigentümer sieht es) oder **geteilt** (alle angemeldeten Benutzer
  sehen und bearbeiten es). Auch die Administration sieht fremde private Projekte nicht.
* Eigentümer und Administration (bei sichtbaren Projekten) verwalten ein Projekt: Sichtbarkeit,
  Text-KI-Datenumfang und -Budget, Löschen.

Durchsetzung
------------
Jede API-Anfrage bindet den angemeldeten Benutzer an ihre Datenbanksitzung (``bind_actor``). Ein
Sitzungs-Ereignis prüft danach **jede** aus der Datenbank geladene Zeile, die zu einem Projekt gehört –
direkt über ``project_id`` oder über die Elternzeile (Segment → Quelle, Stimmversion → Stimme,
Skriptblock → Skriptfassung, Export → Produktion). Gehört sie zu einem nicht sichtbaren Projekt, endet
die Anfrage mit „nicht gefunden“ (404) – genau wie bei einer unbekannten ID. Listen müssen deshalb
im SQL auf sichtbare Projekte filtern (``visible_project_ids``); vergessene Filter fallen als Fehler
auf, nicht als Datenleck.

Worker und Hintergrundcode haben keinen gebundenen Benutzer und sind nicht betroffen.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import ColumnElement, event, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key

from .errors import NotFound, UserFacingError
from .models import (
    AsrChunk,
    DiarizationTurn,
    ExportFile,
    Production,
    Project,
    ScriptBlock,
    ScriptChapter,
    ScriptVersion,
    Segment,
    Source,
    SourceChapter,
    SpeakerClip,
    TranscriptOp,
    User,
    VoiceDesignCandidate,
    VoiceProfile,
    VoiceVersion,
)

ACTOR_KEY = "hoerwerk_actor"

# Zeilen ohne eigene project_id: (Fremdschlüssel-Attribut, Elternmodell mit project_id)
PARENT: dict[type, tuple[str, Any]] = {
    Segment: ("source_id", Source),
    SourceChapter: ("source_id", Source),
    AsrChunk: ("source_id", Source),
    TranscriptOp: ("source_id", Source),
    DiarizationTurn: ("source_id", Source),
    SpeakerClip: ("source_id", Source),
    VoiceDesignCandidate: ("voice_id", VoiceProfile),
    VoiceVersion: ("voice_id", VoiceProfile),
    ScriptChapter: ("version_id", ScriptVersion),
    ScriptBlock: ("version_id", ScriptVersion),
    ExportFile: ("production_id", Production),
}


@dataclass
class Actor:
    user_id: str
    is_admin: bool
    allow_external_ai: bool
    allowed: set[str] = field(default_factory=set)
    parents: dict[tuple[Any, str], str | None] = field(default_factory=dict)


def visible_clause(user_id: str) -> ColumnElement[bool]:
    """SQL-Bedingung: Projekte, die dieser Benutzer sehen darf."""
    return or_(Project.visibility == "shared", Project.owner_id == user_id)


def visible_project_ids(db: Session, user_id: str) -> set[str]:
    return set(db.scalars(select(Project.id).where(visible_clause(user_id))).all())


def bind_actor(db: Session, user: User) -> Actor:
    actor = Actor(
        user_id=user.id,
        is_admin=bool(user.is_admin),
        allow_external_ai=bool(user.is_admin or user.allow_external_ai),
        allowed=visible_project_ids(db, user.id),
    )
    db.info[ACTOR_KEY] = actor
    return actor


def actor_of(db: Session) -> Actor | None:
    a = db.info.get(ACTOR_KEY)
    return a if isinstance(a, Actor) else None


def allow_project(db: Session, project_id: str) -> None:
    """Ein in dieser Anfrage angelegtes Projekt ist für den Anleger sichtbar."""
    a = actor_of(db)
    if a is not None:
        a.allowed.add(project_id)


def visible_ids(db: Session) -> set[str] | None:
    """Sichtbare Projekt-IDs der Anfrage (``None`` = ohne Benutzerbindung, z. B. Worker)."""
    a = actor_of(db)
    return None if a is None else set(a.allowed)


@contextmanager
def unguarded(db: Session) -> Iterator[None]:
    """Nur für bewusst projektübergreifende Verwaltungsabfragen (z. B. Benutzer löschen)."""
    saved = db.info.pop(ACTOR_KEY, None)
    try:
        yield
    finally:
        if saved is not None:
            db.info[ACTOR_KEY] = saved


def can_manage(user: User, p: Project) -> bool:
    return p.owner_id == user.id or bool(user.is_admin)


def require_manage(user: User, p: Project) -> None:
    if not can_manage(user, p):
        raise UserFacingError(
            "Das darf nur, wem das Projekt gehört, oder die Administration.",
            "Bitte die Person fragen, der das Projekt gehört.",
            403,
        )


def require_external_ai(db: Session) -> None:
    """Externe Text-KI freigeben/starten nur mit Berechtigung (Administration immer)."""
    a = actor_of(db)
    if a is not None and not a.allow_external_ai:
        raise UserFacingError(
            "Dein Konto darf keine Übertragungen an externe Text-KI freigeben.",
            "Führe die Aufgabe lokal aus oder bitte die Administration um die Berechtigung "
            "„Externe Text-KI“.",
            403,
        )


def _parent_project(session: Session, actor: Actor, model: Any, parent_id: str | None) -> str | None:
    if parent_id is None:
        return None
    key = (model, parent_id)
    if key in actor.parents:
        return actor.parents[key]
    obj = session.identity_map.get(identity_key(model, parent_id))
    if obj is None:
        obj = next(
            (o for o in session.new if isinstance(o, model) and getattr(o, "id", None) == parent_id), None
        )
    if obj is not None:
        pid = obj.project_id
    else:
        # Eigene Verbindung: keine Abfrage innerhalb des laufenden Ladevorgangs dieser Sitzung
        with session.get_bind().engine.connect() as conn:
            pid = conn.scalar(select(model.project_id).where(model.id == parent_id))
    actor.parents[key] = pid
    return pid


@event.listens_for(Session, "loaded_as_persistent")
def _guard_loaded(session: Session, instance: Any) -> None:
    actor = session.info.get(ACTOR_KEY)
    if not isinstance(actor, Actor):
        return
    if isinstance(instance, Project):
        if instance.id not in actor.allowed:
            raise NotFound("Projekt")
        return
    parent = PARENT.get(type(instance))
    if parent is not None:
        attr, model = parent
        pid = _parent_project(session, actor, model, getattr(instance, attr, None))
        if pid is None or pid not in actor.allowed:
            raise NotFound("Eintrag")
        return
    pid = instance.__dict__.get("project_id")
    if pid is not None and pid not in actor.allowed:
        raise NotFound("Eintrag")
