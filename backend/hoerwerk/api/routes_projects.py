"""Projekte: Übersicht, Anlegen, Bearbeiten, Cover, Schrittstatus, Löschen inkl. Stimmdateien."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .. import events, storage
from ..access import allow_project, can_manage, require_manage, visible_clause
from ..config import get_settings
from ..errors import Conflict, UserFacingError
from ..jobs import request_control
from ..models import ACTIVE_JOB_STATES, Job, Project, SoundSettings, Source, Upload, User, utcnow
from ..services.steps import compute_steps
from ..sound import settings as sound_settings
from .deps import DB, AuthDep, get_project

router = APIRouter(prefix="/api/projects", tags=["Projekte"])

COVER_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


Visibility = Literal["private", "shared"]
ProjectKind = Literal["audiobook", "radio_play"]
SourceMode = Literal["separate_books", "same_book_chapters"]


class SoundOptionsIn(BaseModel):
    """Soundstudio-Optionen beim Anlegen (Online-Zugriffe bleiben trotzdem bis zur Freigabe gesperrt)."""

    enabled: bool | None = None
    use_sfx: bool | None = None
    use_ambience: bool | None = None
    use_music: bool | None = None
    auto_plan: bool | None = None
    auto_search: bool | None = None
    auto_import: bool | None = None
    require_confirmation: bool | None = None


class ProjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    visibility: Visibility = "private"
    kind: ProjectKind = "audiobook"
    source_mode: SourceMode = "separate_books"
    existing_roles_only: bool = False
    sound: SoundOptionsIn | None = None


class ProjectPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    meta: dict[str, Any] | None = None
    last_step: int | None = Field(default=None, ge=1, le=7)
    # Nur Eigentümer oder Administration
    visibility: Visibility | None = None
    kind: ProjectKind | None = None
    source_mode: SourceMode | None = None
    existing_roles_only: bool | None = None


def project_to_dict(
    db: Any, p: Project, with_steps: bool = False, viewer: User | None = None
) -> dict[str, Any]:
    duration = db.scalar(
        select(func.coalesce(func.sum(Source.duration_s), 0)).where(Source.project_id == p.id)
    )
    n_sources = db.scalar(select(func.count()).select_from(Source).where(Source.project_id == p.id))
    d: dict[str, Any] = {
        "id": p.id,
        "title": p.title,
        "description": p.description,
        "meta": p.meta or {},
        "has_cover": bool(p.cover_path),
        "last_step": p.last_step,
        "sources": n_sources,
        "duration_s": float(duration or 0),
        "created_at": p.created_at.isoformat(),
        "updated_at": p.updated_at.isoformat(),
        "voices_adopted_at": p.voices_adopted_at.isoformat() if p.voices_adopted_at else None,
        "speakers_confirmed_at": p.speakers_confirmed_at.isoformat() if p.speakers_confirmed_at else None,
        "speaker_mode": p.speaker_mode or "separate",
        "visibility": p.visibility,
        "kind": p.kind,
        "source_mode": p.source_mode,
        "existing_roles_only": p.existing_roles_only,
        "sound_enabled": bool(sound.enabled) if (sound := db.get(SoundSettings, p.id)) else False,
        "owner": _owner(db, p.owner_id),
        "is_owner": bool(viewer and p.owner_id == viewer.id),
        "can_manage": bool(viewer and can_manage(viewer, p)),
    }
    if with_steps:
        d["steps"] = compute_steps(db, p)
    return d


def _owner(db: Any, owner_id: str | None) -> dict[str, str] | None:
    if not owner_id:
        return None
    name = db.scalar(select(User.username).where(User.id == owner_id))
    return {"id": owner_id, "username": name} if name else None


@router.get("")
def list_projects(auth: AuthDep, db: DB) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(Project).where(visible_clause(auth.user.id)).order_by(Project.updated_at.desc())
    ).all()
    out = []
    for p in rows:
        d = project_to_dict(db, p, viewer=auth.user)
        steps = compute_steps(db, p)
        current = next(
            (s for s in steps if s["status"] not in ("fertig", "freigegeben", "optional")), steps[-1]
        )
        d["current_step"] = {"n": current["n"], "title": current["title"], "status": current["status"]}
        d["active_jobs"] = db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.project_id == p.id, Job.status.in_(ACTIVE_JOB_STATES))
        )
        out.append(d)
    return out


@router.post("")
def create_project(body: ProjectIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    p = Project(
        title=body.title.strip(),
        description=body.description.strip(),
        meta={},
        owner_id=auth.user.id,
        visibility=body.visibility,
        kind=body.kind,
        source_mode=body.source_mode,
        existing_roles_only=body.existing_roles_only,
    )
    db.add(p)
    db.flush()
    allow_project(db, p.id)
    sound = sound_settings.defaults_for(p.id, body.kind)
    if body.sound is not None:
        for k, v in body.sound.model_dump(exclude_none=True).items():
            setattr(sound, k, v)
    db.add(sound)
    db.flush()
    storage.ensure_dir(storage.project_dir(p.id))
    return project_to_dict(db, p, with_steps=True, viewer=auth.user)


@router.get("/{project_id}")
def get_one(project_id: str, auth: AuthDep, db: DB) -> dict[str, Any]:
    return project_to_dict(db, get_project(db, project_id), with_steps=True, viewer=auth.user)


@router.get("/{project_id}/steps")
def steps(project_id: str, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    return compute_steps(db, get_project(db, project_id))


@router.patch("/{project_id}")
def patch(project_id: str, body: ProjectPatch, auth: AuthDep, db: DB) -> dict[str, Any]:
    p = get_project(db, project_id)
    if body.visibility is not None and body.visibility != p.visibility:
        require_manage(auth.user, p)
        if p.owner_id is None:
            p.owner_id = auth.user.id  # Altprojekt ohne Eigentümer: wer es privat stellt, übernimmt es
        if body.visibility == "private" and p.owner_id != auth.user.id:
            raise UserFacingError(
                "Privat stellen kann nur, wem das Projekt gehört.",
                "Die Administration kann das Projekt zuerst übertragen (Benutzerverwaltung).",
                403,
            )
        p.visibility = body.visibility
    if body.title is not None:
        p.title = body.title.strip()
    if body.description is not None:
        p.description = body.description
    if body.meta is not None:
        allowed = {"author", "narrator", "series", "year", "sentence_pause_ms"}
        p.meta = {**(p.meta or {}), **{k: str(v)[:200] for k, v in body.meta.items() if k in allowed}}
    if body.last_step is not None:
        p.last_step = body.last_step
    if body.kind is not None and body.kind != p.kind:
        # Typwechsel ändert keine Daten; Hörspiel schaltet das Soundstudio ein, Hörbuch lässt es wie es ist
        p.kind = body.kind
        ss = sound_settings.project_settings(db, p)
        if body.kind == "radio_play" and not ss.enabled:
            # Erstmals eingeschaltet: Hörspiel-Voreinstellungen (Online-Zugriffe bleiben gesperrt)
            ss.enabled = True
            ss.use_sfx = ss.use_ambience = True
            ss.auto_plan = ss.auto_search = True
    # Beide Einstellungen ändern keine vorhandenen Inhalte: Serienbibel und Entwürfe werden nur als
    # veraltet gekennzeichnet, laufende Aufträge verwerfen Ergebnisse mit altem Rollenstand.
    context_changed = False
    if body.source_mode is not None and body.source_mode != p.source_mode:
        p.source_mode, context_changed = body.source_mode, True
    if body.existing_roles_only is not None and body.existing_roles_only != p.existing_roles_only:
        p.existing_roles_only, context_changed = body.existing_roles_only, True
    p.updated_at = utcnow()
    if context_changed:
        events.project_changed(db, p.id, "script")
    return project_to_dict(db, p, with_steps=True, viewer=auth.user)


@router.post("/{project_id}/cover")
async def upload_cover(project_id: str, file: UploadFile, auth: AuthDep, db: DB) -> dict[str, Any]:
    p = get_project(db, project_id)
    ext = COVER_TYPES.get(file.content_type or "")
    if not ext:
        raise UserFacingError("Cover muss JPG, PNG oder WebP sein.")
    data = await file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise UserFacingError("Cover ist größer als 10 MB.")
    magic = {"jpg": b"\xff\xd8", "png": b"\x89PNG", "webp": b"RIFF"}[ext]
    if not data.startswith(magic):
        raise UserFacingError("Die Bilddatei ist ungültig.")
    target = storage.project_dir(p.id) / f"cover.{ext}"
    if p.cover_path:
        storage.resolve(p.cover_path).unlink(missing_ok=True)
    storage.atomic_write_bytes(target, data)
    p.cover_path = storage.rel(target)
    p.updated_at = utcnow()
    return project_to_dict(db, p, viewer=auth.user)


@router.delete("/{project_id}")
def delete_project(project_id: str, auth: AuthDep, db: DB) -> dict[str, Any]:
    """Löscht Projekt, Originale, Analysen, Hörproben, Stimmprofile, Synthesen und Exporte."""
    p = get_project(db, project_id)
    require_manage(auth.user, p)
    # Erst löschen, wenn kein Worker mehr für das Projekt rechnet – sonst könnten Dateien nach dem Löschen
    # zurückkehren. Wartende Aufträge werden sofort beendet, laufende erhalten die Abbruchanforderung.
    cutoff = utcnow() - timedelta(seconds=get_settings().job_stale_seconds)
    busy = 0
    for job in db.scalars(select(Job).where(Job.project_id == p.id, Job.status.in_(ACTIVE_JOB_STATES))).all():
        request_control(db, job, "cancel")
        db.refresh(job)
        if job.status in ACTIVE_JOB_STATES and job.heartbeat_at is not None and job.heartbeat_at > cutoff:
            busy += 1
    if busy:
        db.commit()  # Abbruchanforderungen bestätigen
        raise Conflict(
            f"{busy} laufende Aufträge werden gerade beendet.",
            "In einigen Sekunden erneut löschen – gelöscht wird erst, wenn kein Auftrag mehr rechnet.",
        )
    pdir = storage.project_dir(p.id)
    size = storage.dir_size(pdir)
    upload_ids = list(db.scalars(select(Upload.id).where(Upload.project_id == p.id)).all())
    db.delete(p)
    db.commit()
    storage.remove_tree(pdir)
    # Teildateien offener Uploads liegen außerhalb des Projektordners
    for uid in upload_ids:
        if uid.isalnum():
            (storage.uploads_dir() / f"{uid}.part").unlink(missing_ok=True)
    return {"deleted": True, "bytes_freed": size}
