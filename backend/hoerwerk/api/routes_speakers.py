"""Schritt 3: Sprecher, Hörproben, Stimmvergleich zwischen Büchern, Rollen."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import jobs
from ..errors import NotFound, UserFacingError
from ..models import Role, Segment, Source, Speaker, SpeakerClip, SpeakerMatch, VoiceProfile, utcnow
from ..serializers import job_to_dict
from ..services import casting
from ..services import speakers as spk
from ..services.purpose import require_source
from .deps import DB, AuthDep, get_project
from .routes_sources import get_source

router = APIRouter(prefix="/api", tags=["Sprecher"])


def clip_to_dict(c: SpeakerClip) -> dict[str, Any]:
    return {
        "id": c.id,
        "speaker_id": c.speaker_id,
        "source_id": c.source_id,
        "start": c.start_s,
        "end": c.end_s,
        "duration": round(c.end_s - c.start_s, 2),
        "ref_text": c.ref_text,
        "ref_text_edited": c.ref_text_edited,
        "score": round(c.score, 3),
        "metrics": c.metrics or {},
        "warnings": c.warnings or [],
        "favorite": c.favorite,
        "manual": c.manual,
    }


def speaker_to_dict(
    s: Speaker, stats: dict[str, Any], clips: list[SpeakerClip], source_name: str
) -> dict[str, Any]:
    return {
        "id": s.id,
        "label": s.label,
        "name": s.name,
        "color": s.color,
        "source_id": s.source_id,
        "source_name": source_name,
        "speech_seconds": round(stats.get("seconds", s.speech_seconds), 1),
        "segments": stats.get("segments", 0),
        "ambiguous": stats.get("ambiguous", 0),
        "overlap": stats.get("overlap", 0),
        "manual": s.manual,
        "clips": [clip_to_dict(c) for c in sorted(clips, key=lambda c: (not c.favorite, -c.score))],
        "has_embedding": bool(s.embedding),
    }


def role_to_dict(r: Role) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "description": r.description,
        "kind": r.kind,
        "color": r.color,
        "speaker_ids": r.speaker_ids or [],
        "voice_id": r.voice_id,
        "suggested": r.suggested,
        "confirmed": r.confirmed,
        "confidence": r.confidence,
        "evidence": r.evidence or [],
        "origin": r.origin or "",
        "bible_name": r.bible_name,
        "voice_instruct": r.voice_instruct or "",
        "voice_sample": r.voice_sample or "",
        "voice_brief_origin": r.voice_brief_origin or "",
    }


def get_speaker(db: Any, speaker_id: str) -> Speaker:
    s = db.get(Speaker, speaker_id)
    if s is None:
        raise NotFound("Sprecher")
    return s


class DiarizeIn(BaseModel):
    # Höchstzahl erkannter Sprecher je Quelle; wird am Projekt gespeichert
    max_speakers: int | None = Field(default=None, ge=1, le=spk.MAX_SPEAKERS_LIMIT)


@router.post("/projects/{project_id}/diarize")
def start_diarization(
    project_id: str, _: AuthDep, db: DB, force: bool = False, body: DiarizeIn | None = None
) -> dict[str, Any]:
    p = get_project(db, project_id)
    if not db.scalar(
        select(Source.id).where(
            Source.project_id == project_id, Source.transcript_status.in_(("ready", "approved"))
        )
    ):
        raise UserFacingError("Es gibt noch kein Transkript.", "Starte zuerst die Transkription.")
    p.last_step = max(p.last_step, 3)
    if body is not None and body.max_speakers is not None:
        p.max_speakers = body.max_speakers
    params = {"force": force, "max_speakers": spk.max_speakers(p.max_speakers)}
    return job_to_dict(jobs.create_job(db, "diarize", project_id, params))


@router.get("/projects/{project_id}/speakers")
def list_speakers(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    project = get_project(db, project_id)
    speakers = db.scalars(
        select(Speaker)
        .where(Speaker.project_id == project_id, Speaker.merged_into_id.is_(None))
        .order_by(Speaker.created_at)
    ).all()
    ids = [s.id for s in speakers]
    stats = spk.speaker_stats(db, ids)
    clips = db.scalars(select(SpeakerClip).where(SpeakerClip.speaker_id.in_(ids))).all() if ids else []
    names = {s.id: s.display_name for s in db.scalars(select(Source).where(Source.project_id == project_id))}
    by: dict[str, list[SpeakerClip]] = {}
    for c in clips:
        by.setdefault(c.speaker_id, []).append(c)
    matches = db.scalars(
        select(SpeakerMatch).where(SpeakerMatch.project_id == project_id, SpeakerMatch.status == "pending")
    ).all()
    roles = db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.created_at)).all()
    return {
        "speakers": [
            speaker_to_dict(s, stats.get(s.id, {}), by.get(s.id, []), names.get(s.source_id, ""))
            for s in speakers
        ],
        "matches": [
            {"id": m.id, "a": m.speaker_a_id, "b": m.speaker_b_id, "similarity": m.similarity}
            for m in matches
            if m.speaker_a_id in ids and m.speaker_b_id in ids
        ],
        "roles": [role_to_dict(r) for r in roles],
        "limits": {
            "max_speakers": spk.max_speakers(project.max_speakers),
            "default": spk.max_speakers(),
            "upper": spk.MAX_SPEAKERS_LIMIT,
        },
    }


@router.get("/speakers/{speaker_id}/segments")
def speaker_segments(speaker_id: str, _: AuthDep, db: DB, limit: int = 200) -> list[dict[str, Any]]:
    from ..services.transcript import segment_to_dict

    segs = db.scalars(
        select(Segment)
        .where(Segment.speaker_id == speaker_id)
        .order_by(Segment.source_id, Segment.chapter_idx, Segment.position)
        .limit(min(limit, 2000))
    ).all()
    return [segment_to_dict(s) for s in segs]


class SpeakerPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")


@router.patch("/speakers/{speaker_id}")
def patch_speaker(speaker_id: str, body: SpeakerPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_speaker(db, speaker_id)
    if body.name is not None:
        s.name = spk.clean_name(body.name)
    if body.color is not None:
        s.color = body.color
    return {"ok": True}


class MergeIn(BaseModel):
    target_id: str
    other_ids: list[str] = Field(min_length=1)


@router.post("/speakers/merge")
def merge(body: MergeIn, _: AuthDep, db: DB) -> dict[str, bool]:
    target = get_speaker(db, body.target_id)
    others = [get_speaker(db, i) for i in body.other_ids]
    if any(o.project_id != target.project_id for o in others):
        raise UserFacingError("Sprecher verschiedener Projekte können nicht zusammengeführt werden.")
    spk.merge_speakers(db, target, others)
    return {"ok": True}


class SplitIn(BaseModel):
    segment_ids: list[str] = Field(min_length=1)
    name: str | None = None


@router.post("/speakers/{speaker_id}/split")
def split(speaker_id: str, body: SplitIn, _: AuthDep, db: DB) -> dict[str, Any]:
    new = spk.split_speaker(db, get_speaker(db, speaker_id), body.segment_ids, body.name)
    return {"id": new.id, "name": new.name}


@router.post("/speakers/{speaker_id}/clips/suggest")
def resuggest_clips(speaker_id: str, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    return [clip_to_dict(c) for c in spk.select_clips(db, get_speaker(db, speaker_id))]


class ClipIn(BaseModel):
    source_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    ref_text: str = Field(default="", max_length=2000)


@router.post("/speakers/{speaker_id}/clips")
def add_clip(speaker_id: str, body: ClipIn, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_speaker(db, speaker_id)
    src = get_source(db, body.source_id)
    if src.project_id != s.project_id:
        raise UserFacingError("Die Quelle gehört nicht zum Projekt dieses Sprechers.")
    require_source(src, "voice")  # Hörproben nur aus Stimmquellen mit bestätigten Rechten
    text = body.ref_text
    if not text:
        segs = db.scalars(
            select(Segment)
            .where(Segment.source_id == src.id, Segment.end_s > body.start, Segment.start_s < body.end)
            .order_by(Segment.start_s)
        ).all()
        text = " ".join(x.text for x in segs)
    clip = spk.create_clip(
        db,
        s,
        src,
        body.start,
        body.end,
        text,
        manual=True,
        warnings=["Manuell gewählt – Referenztext prüfen"] if not body.ref_text else [],
    )
    return clip_to_dict(clip)


class ClipPatch(BaseModel):
    start: float | None = Field(default=None, ge=0)
    end: float | None = Field(default=None, gt=0)
    ref_text: str | None = Field(default=None, max_length=2000)
    favorite: bool | None = None


@router.patch("/clips/{clip_id}")
def patch_clip(clip_id: str, body: ClipPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    c = db.get(SpeakerClip, clip_id)
    if c is None:
        raise NotFound("Hörprobe")
    if body.start is not None or body.end is not None:
        spk.retrim_clip(
            db,
            c,
            body.start if body.start is not None else c.start_s,
            body.end if body.end is not None else c.end_s,
            body.ref_text,
        )
    elif body.ref_text is not None:
        c.ref_text = body.ref_text.strip()
        c.ref_text_edited = True
        c.warnings = [w for w in (c.warnings or []) if "Referenztext" not in w]
    if body.favorite is not None:
        c.favorite = body.favorite
    return clip_to_dict(c)


@router.delete("/clips/{clip_id}")
def delete_clip(clip_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    from .. import storage

    c = db.get(SpeakerClip, clip_id)
    if c is None:
        raise NotFound("Hörprobe")
    storage.resolve(c.path).unlink(missing_ok=True)
    db.delete(c)
    return {"ok": True}


@router.post("/speaker-matches/{match_id}/{decision}")
def decide_match(match_id: str, decision: str, _: AuthDep, db: DB) -> dict[str, Any]:
    m = db.get(SpeakerMatch, match_id)
    if m is None:
        raise NotFound("Vorschlag")
    if decision == "accept":
        spk.merge_speakers(db, get_speaker(db, m.speaker_a_id), [get_speaker(db, m.speaker_b_id)])
        m.status = "accepted"
    elif decision == "reject":
        m.status = "rejected"
    else:
        raise UserFacingError("Entscheidung muss accept oder reject sein.")
    return {"ok": True, "status": m.status}


# ---------------------------------------------------------------------------
# Rollen (erzählte Figuren) – getrennt von Sprechern und Ausgabestimmen
# ---------------------------------------------------------------------------
class RoleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="character", pattern="^(character|narrator)$")
    description: str = Field(default="", max_length=2000)
    speaker_ids: list[str] = Field(default_factory=list)


class RolePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: str | None = Field(default=None, pattern="^(character|narrator)$")
    description: str | None = Field(default=None, max_length=2000)
    speaker_ids: list[str] | None = None
    confirmed: bool | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    voice_id: str | None = None
    # Verknüpfung mit einer Figur der Serienbibel (leer = lösen)
    bible_name: str | None = Field(default=None, max_length=120)
    # Textvorgabe für das Stimmdesign (manuelle Bearbeitung)
    voice_instruct: str | None = Field(default=None, max_length=1000)
    voice_sample: str | None = Field(default=None, max_length=500)


def _check_speakers(db: Any, project_id: str, speaker_ids: list[str] | None) -> None:
    """Rollen dürfen nur Sprecher desselben Projekts verknüpfen (gesamte Auswahl vor dem Schreiben)."""
    ids = set(speaker_ids or [])
    if not ids:
        return
    found = set(
        db.scalars(select(Speaker.id).where(Speaker.id.in_(ids), Speaker.project_id == project_id)).all()
    )
    if found != ids:
        raise UserFacingError("Mindestens ein Sprecher gehört nicht zu diesem Projekt.")


@router.post("/projects/{project_id}/roles")
def create_role(project_id: str, body: RoleIn, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    _check_speakers(db, project_id, body.speaker_ids)
    n = len(db.scalars(select(Role.id).where(Role.project_id == project_id)).all())
    r = Role(
        project_id=project_id,
        name=spk.clean_name(body.name),
        kind=body.kind,
        description=body.description,
        speaker_ids=body.speaker_ids,
        color=spk.color_for(n),
        confirmed=True,
        origin="manual",
    )
    db.add(r)
    db.flush()
    return role_to_dict(r)


@router.patch("/roles/{role_id}")
def patch_role(role_id: str, body: RolePatch, _: AuthDep, db: DB) -> dict[str, Any]:
    r = db.get(Role, role_id)
    if r is None:
        raise NotFound("Rolle")
    data = body.model_dump(exclude_unset=True)
    if data.get("speaker_ids"):
        _check_speakers(db, r.project_id, data["speaker_ids"])
    if "name" in data:
        r.name = spk.clean_name(data["name"])
    for k in ("kind", "description", "speaker_ids", "confirmed", "color"):
        if k in data and data[k] is not None:
            setattr(r, k, data[k])
    if "bible_name" in data:
        r.bible_name = (data["bible_name"] or "").strip()[:120] or None
    brief = {k: data[k] for k in ("voice_instruct", "voice_sample") if data.get(k) is not None}
    if brief:
        if "voice_instruct" in brief:
            r.voice_instruct = brief["voice_instruct"].strip()
        if "voice_sample" in brief:
            r.voice_sample = casting.clean_sample(brief["voice_sample"])
        r.voice_brief_origin = "manual"
    if "voice_id" in data:
        if data["voice_id"]:
            v = db.get(VoiceProfile, data["voice_id"])
            if v is None or v.project_id != r.project_id:
                raise UserFacingError("Stimme gehört nicht zu diesem Projekt.")
        r.voice_id = data["voice_id"] or None
    return role_to_dict(r)


@router.delete("/roles/{role_id}")
def delete_role(role_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    r = db.get(Role, role_id)
    if r is None:
        raise NotFound("Rolle")
    for s in db.scalars(select(Segment).where(Segment.role_id == role_id)).all():
        s.role_id = None
    db.delete(r)
    return {"ok": True}


@router.post("/projects/{project_id}/roles/suggest")
def suggest(project_id: str, _: AuthDep, db: DB, plan_id: str | None = None) -> dict[str, Any]:
    from ..textai.plan import start_text_job

    get_project(db, project_id)
    return job_to_dict(start_text_job(db, project_id, "suggest_roles", {}, plan_id=plan_id))


@router.post("/projects/{project_id}/speakers/confirm")
def confirm_speakers(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    p = get_project(db, project_id)
    roles = db.scalars(select(Role).where(Role.project_id == project_id)).all()
    if not roles:
        raise UserFacingError("Lege mindestens eine Rolle an (z. B. „Erzähler“).")
    unconfirmed = [r.name for r in roles if not r.confirmed]
    if unconfirmed:
        raise UserFacingError(
            "Offene Rollenvorschläge: " + ", ".join(unconfirmed), "Bestätige oder lösche die Vorschläge."
        )
    p.speakers_confirmed_at = utcnow()
    p.last_step = max(p.last_step, 4)
    return {"ok": True}
