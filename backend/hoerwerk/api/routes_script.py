"""Schritt 5: Serienbibel, Skriptversionen, Kapitel, Blöcke, Text-KI-Aufträge, Freigabe, Assets."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import audio, jobs, storage
from ..errors import Conflict, NotFound, UserFacingError
from ..models import Asset, Role, ScriptBlock, ScriptChapter, ScriptVersion, SeriesBible, utcnow
from ..serializers import job_to_dict
from ..services import role_policy, voice_basis
from ..services import script as ss
from ..services.production import latest_benchmarks
from ..services.source_context import bible_fingerprint, bible_stale_reasons, context_stamp
from ..textai.plan import start_text_job
from .deps import DB, AuthDep, get_project

router = APIRouter(prefix="/api", tags=["Skript"])


# ---------------------------------------------------------------------------
# Serienbibel
# ---------------------------------------------------------------------------
@router.get("/projects/{project_id}/bible")
def get_bible(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    current_fp = bible_fingerprint(db, project_id)
    if b is None:
        return {"content": None, "version": 0, "edited": False, "stale": False}
    return {
        "content": b.content,
        "version": b.version,
        "edited": b.edited,
        "stale": bool(b.content) and b.input_fingerprint != current_fp,
        "stale_reasons": bible_stale_reasons(db, project_id, b),
        # mit „Nur vorhandene Rollen verwenden“: warum diese Bibel keine Schreibgrundlage ist
        "role_problem": role_policy.bible_problem(db, project_id, b),
        "updated_at": b.updated_at.isoformat(),
        "provenance": b.provenance or {},
        "candidate": b.candidate,
        "refs": _refs(db, project_id),
    }


def _refs(db: Any, project_id: str) -> dict[str, str]:
    """Neutrale Quellenbezüge (Q1-K2) → lokale Anzeigenamen (nur für die Anzeige)."""
    from ..models import Source
    from ..textai.inputs import neutral_refs

    names = {s.id: s.display_name for s in db.scalars(select(Source).where(Source.project_id == project_id))}
    return {ref: names.get(sid, "") for sid, ref in neutral_refs(db, project_id).items()}


class BibleIn(BaseModel):
    content: dict[str, Any]


class CandidateIn(BaseModel):
    action: Literal["accept", "discard"]


@router.put("/projects/{project_id}/bible")
def put_bible(project_id: str, body: BibleIn, _: AuthDep, db: DB) -> dict[str, Any]:
    from ..services.writing import Bible

    get_project(db, project_id)
    Bible.model_validate(body.content)  # strukturierte Validierung auch für manuelle Bearbeitung
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    if b is None:
        b = SeriesBible(project_id=project_id, input_fingerprint=bible_fingerprint(db, project_id))
        b.provenance = {"sources": context_stamp(db, project_id)}
        db.add(b)
    stamp = role_policy.check_manual(db, project_id, dict(b.content or {}), body.content)
    b.content = body.content
    b.version = (b.version or 0) + 1
    b.edited = True
    b.provenance = role_policy.with_stamp({**(b.provenance or {}), "manual": True}, stamp)
    b.updated_at = utcnow()
    return {"ok": True, "version": b.version}


@router.post("/projects/{project_id}/bible/generate")
def generate_bible(
    project_id: str, _: AuthDep, db: DB, force: bool = False, plan_id: str | None = None
) -> dict[str, Any]:
    get_project(db, project_id)
    params = {"force": True} if force else {}
    return job_to_dict(start_text_job(db, project_id, "bible", params, plan_id=plan_id))


@router.post("/projects/{project_id}/bible/candidate")
def bible_candidate(project_id: str, body: CandidateIn, _: AuthDep, db: DB) -> dict[str, Any]:
    """Spätes Ergebnis nach Konflikt übernehmen oder verwerfen (der bearbeitete Stand blieb erhalten)."""
    get_project(db, project_id)
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id).with_for_update())
    if b is None or not b.candidate:
        raise UserFacingError("Kein offenes Ergebnis zur Prüfung.")
    if body.action == "accept":
        b.content = dict(b.candidate.get("content") or {})
        b.provenance = dict(b.candidate.get("provenance") or {})
        role_policy.require_bible_content(db, project_id, b)
        b.version = (b.version or 0) + 1
        b.edited = False
        b.input_fingerprint = str(b.candidate.get("input_fingerprint") or bible_fingerprint(db, project_id))
        b.updated_at = utcnow()
    b.candidate = None
    return {"ok": True, "version": b.version}


# ---------------------------------------------------------------------------
# Versionen
# ---------------------------------------------------------------------------
def version_summary(v: ScriptVersion) -> dict[str, Any]:
    return {
        "id": v.id,
        "number": v.number,
        "status": v.status,
        "mode": v.mode,
        "title": v.title,
        "note": v.note,
        "created_at": v.created_at.isoformat(),
        "updated_at": v.updated_at.isoformat(),
        "approved_at": v.approved_at.isoformat() if v.approved_at else None,
        "parent_id": v.parent_id,
    }


def _cps_by_voice(db: Any, project_id: str) -> dict[str, float]:
    from ..models import VoiceProfile, VoiceVersion

    bench = latest_benchmarks(db)
    out = {}
    for vp in db.scalars(select(VoiceProfile).where(VoiceProfile.project_id == project_id)).all():
        vv = db.get(VoiceVersion, vp.current_version_id) if vp.current_version_id else None
        if vv and vv.engine in bench and bench[vv.engine].chars_per_audio_second:
            out[vp.id] = bench[vv.engine].chars_per_audio_second
    return out


def version_detail(db: Any, v: ScriptVersion) -> dict[str, Any]:
    chs = ss.chapters(db, v.id)
    bl = ss.blocks(db, v.id)
    return {
        **version_summary(v),
        "settings": v.settings or {},
        "outline": v.outline or {},
        "bible_version": v.bible_version,
        "chapters": [
            {"id": c.id, "idx": c.idx, "title": c.title, "summary": c.summary, "stable_id": c.stable_id}
            for c in chs
        ],
        "blocks": [ss.block_to_dict(b) for b in bl],
        "stats": ss.stats(db, v, _cps_by_voice(db, v.project_id)),
        # dieselbe Prüfung wie bei der Freigabe – die Oberfläche zeigt genau diese Liste
        "stale_reasons": ss.version_stale_reasons(db, v),
        "approval_problems": ss.approval_problems(db, v) if v.status == "draft" else [],
    }


@router.get("/projects/{project_id}/script")
def list_versions(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    rows = db.scalars(
        select(ScriptVersion)
        .where(ScriptVersion.project_id == project_id)
        .order_by(ScriptVersion.number.desc())
    ).all()
    draft = next((v for v in rows if v.status == "draft"), None)
    return {
        "versions": [version_summary(v) for v in rows],
        "draft_id": draft.id if draft else None,
        "approved_ids": [v.id for v in rows if v.status == "approved"],
        "role_policy": role_policy.summary(db, project_id),
    }


class VersionIn(BaseModel):
    mode: str = Field(pattern="^(template|import|transcript)$")
    title: str = Field(default="Fortsetzung", max_length=200)
    settings: dict[str, Any] = Field(default_factory=dict)
    text: str | None = Field(default=None, max_length=2_000_000)
    # „transcript“: Passagen ohne eindeutige Rolle bewusst dem Erzähler geben (sonst Rückfrage)
    unclear_to_narrator: bool = False


TEMPLATE_KEYS = {
    "plot",
    "questions",
    "audience",
    "perspective",
    "tone",
    "target_minutes",
    "chapters",
    "roles",
}


def _clean_settings(d: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if k not in TEMPLATE_KEYS:
            continue
        if k in ("target_minutes", "chapters"):
            try:
                out[k] = max(1, min(600 if k == "target_minutes" else 60, int(float(v))))
            except (TypeError, ValueError):
                continue
        elif k == "roles":
            out[k] = [str(x)[:120] for x in v][:40] if isinstance(v, list) else []
        else:
            out[k] = str(v)[:4000]
    return out


@router.post("/projects/{project_id}/script/versions")
def create_version(project_id: str, body: VersionIn, _: AuthDep, db: DB) -> dict[str, Any]:
    p = get_project(db, project_id)
    settings = role_policy.bind_selection(db, project_id, _clean_settings(body.settings))
    v = ss.create_version(db, project_id, body.mode, settings, body.title)
    if body.mode == "import":
        if not body.text:
            raise UserFacingError("Bitte ein Manuskript einfügen oder hochladen.")
        ss.import_manuscript(db, v, body.text)
    elif body.mode == "transcript":
        ss.import_transcripts(db, v, unclear_to_narrator=body.unclear_to_narrator)
    elif not role_policy.is_strict(db, project_id):
        ss.ensure_narrator(db, project_id)
    p.last_step = max(p.last_step, 5)
    return version_detail(db, v)


@router.get("/script-versions/{version_id}")
def get_version(version_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    return version_detail(db, ss.get_version(db, version_id))


class VersionPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=2000)
    settings: dict[str, Any] | None = None


@router.patch("/script-versions/{version_id}")
def patch_version(version_id: str, body: VersionPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    v = ss.get_version(db, version_id)
    if body.note is not None:
        v.note = body.note
    if body.title is not None or body.settings is not None:
        ss.ensure_editable(v)
        if body.title is not None:
            v.title = body.title
        if body.settings is not None:
            changes = role_policy.bind_selection(db, v.project_id, _clean_settings(body.settings))
            v.settings = {**(v.settings or {}), **changes}
    v.updated_at = utcnow()
    return version_summary(v)


@router.delete("/script-versions/{version_id}")
def delete_version(version_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    v = ss.get_version(db, version_id)
    ss.ensure_editable(v)
    db.delete(v)
    return {"ok": True}


class ImportIn(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)


@router.post("/script-versions/{version_id}/import")
def import_text(version_id: str, body: ImportIn, _: AuthDep, db: DB) -> dict[str, Any]:
    v = ss.get_version(db, version_id)
    res = ss.import_manuscript(db, v, body.text)
    return {**res, "version": version_detail(db, v)}


@router.post("/script-versions/{version_id}/outline")
def gen_outline(version_id: str, _: AuthDep, db: DB, plan_id: str | None = None) -> dict[str, Any]:
    v = ss.get_version(db, version_id)
    ss.ensure_editable(v)
    return job_to_dict(
        start_text_job(db, v.project_id, "outline", {"version_id": v.id}, dedupe=v.id, plan_id=plan_id)
    )


class OutlineIn(BaseModel):
    outline: dict[str, Any]


@router.put("/script-versions/{version_id}/outline")
def put_outline(version_id: str, body: OutlineIn, _: AuthDep, db: DB) -> dict[str, Any]:
    from ..services.writing import Outline

    v = ss.get_version(db, version_id, lock=True)
    ss.ensure_editable(v)
    # serverseitig geführte Schlüssel (Zusammenfassungen, Kapitelzuordnung) nicht vom Client übernehmen
    clean = {k: val for k, val in body.outline.items() if k not in ss.SERVER_OUTLINE_KEYS}
    parsed = Outline.model_validate(clean)
    ids = [sc.id for ch in parsed.chapters for sc in ch.scenes]
    if len(ids) != len(set(ids)):
        raise UserFacingError("Jede Szene braucht eine eindeutige Kennung.", "Doppelte Szenen-ID umbenennen.")
    keep = {k: (v.outline or {}).get(k) for k in ss.SERVER_OUTLINE_KEYS if k in (v.outline or {})}
    stamp = role_policy.check_manual(db, v.project_id, dict(v.outline or {}), clean, dict(v.settings or {}))
    keep["provenance"] = role_policy.with_stamp(keep.get("provenance"), stamp)
    v.outline = {**clean, **keep}
    v.updated_at = utcnow()
    return {"ok": True}


@router.post("/script-versions/{version_id}/scenes")
def gen_scenes(version_id: str, _: AuthDep, db: DB, plan_id: str | None = None) -> dict[str, Any]:
    v = ss.get_version(db, version_id)
    ss.ensure_editable(v)
    return job_to_dict(
        start_text_job(db, v.project_id, "scenes", {"version_id": v.id}, dedupe=v.id, plan_id=plan_id)
    )


class RewriteIn(BaseModel):
    instruction: str = Field(default="", max_length=1000)


@router.post("/script-versions/{version_id}/scenes/{scene_id}/rewrite")
def rewrite(
    version_id: str, scene_id: str, body: RewriteIn, _: AuthDep, db: DB, plan_id: str | None = None
) -> dict[str, Any]:
    v = ss.get_version(db, version_id)
    ss.ensure_editable(v)
    return job_to_dict(
        start_text_job(
            db,
            v.project_id,
            "rewrite_scene",
            {"version_id": v.id, "scene_id": scene_id, "instruction": body.instruction},
            dedupe=f"{v.id}:{scene_id}",
            plan_id=plan_id,
        )
    )


@router.post("/script-versions/{version_id}/approve")
def approve(version_id: str, auth: AuthDep, db: DB) -> dict[str, Any]:
    v = ss.approve(db, ss.get_version(db, version_id))
    out = version_summary(v)
    # Soundstudio: automatische Planung (nur lokal, nur wenn im Projekt eingeschaltet)
    from .routes_sound import start_auto_plan

    job = start_auto_plan(db, get_project(db, v.project_id), v, auth.user)
    if job is not None:
        out["sound_job"] = job_to_dict(job)
    return out


@router.post("/script-versions/{version_id}/fork")
def fork(version_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    src = ss.get_version(db, version_id)
    return version_detail(db, ss.fork(db, src))


@router.post("/script-versions/{version_id}/restore")
def restore(version_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Stellt eine ältere Version als neuen Entwurf wieder her (freigegebene bleiben erhalten)."""
    src = ss.get_version(db, version_id)
    draft = db.scalar(
        select(ScriptVersion).where(
            ScriptVersion.project_id == src.project_id, ScriptVersion.status == "draft"
        )
    )
    if draft is not None:
        draft.status = "archived"
        draft.note = (draft.note + " (archiviert bei Wiederherstellung)").strip()
        db.flush()
    return version_detail(db, ss.fork(db, src, note=f"Wiederhergestellt aus Version {src.number}"))


@router.get("/script-versions/{a_id}/diff/{b_id}")
def diff(a_id: str, b_id: str, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    return ss.diff(db, ss.get_version(db, a_id), ss.get_version(db, b_id))


# ---------------------------------------------------------------------------
# Kapitel und Blöcke
# ---------------------------------------------------------------------------
class ChapterIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=2000)


@router.post("/script-versions/{version_id}/chapters")
def add_chapter(version_id: str, body: ChapterIn, _: AuthDep, db: DB) -> dict[str, Any]:
    v = ss.get_version(db, version_id)
    ss.ensure_editable(v)
    c = ss.add_chapter(db, v, body.title, body.summary)
    return {"id": c.id, "idx": c.idx, "title": c.title, "summary": c.summary}


def _chapter(db: Any, cid: str) -> tuple[ScriptChapter, ScriptVersion]:
    c = db.get(ScriptChapter, cid)
    if c is None:
        raise NotFound("Kapitel")
    v = ss.get_version(db, c.version_id, lock=True)
    ss.ensure_editable(v)
    return c, v


@router.patch("/script-chapters/{chapter_id}")
def patch_chapter(chapter_id: str, body: ChapterIn, _: AuthDep, db: DB) -> dict[str, bool]:
    c, _v = _chapter(db, chapter_id)
    c.title, c.summary = body.title, body.summary
    return {"ok": True}


@router.delete("/script-chapters/{chapter_id}")
def delete_chapter(chapter_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    c, v = _chapter(db, chapter_id)
    db.delete(c)
    db.flush()
    for i, ch in enumerate(ss.chapters(db, v.id)):
        ch.idx = i
    return {"ok": True}


class BlockIn(BaseModel):
    chapter_id: str
    after_block_id: str | None = None
    role_id: str | None = None
    voice_id: str | None = None
    text: str = Field(default="", max_length=5000)
    direction: str = Field(default="", max_length=1000)
    pause_ms: int = Field(default=400, ge=0, le=20000)


class BlockPatch(BaseModel):
    role_id: str | None = None
    voice_id: str | None = None
    clear_voice: bool = False
    text: str | None = Field(default=None, max_length=5000)
    direction: str | None = Field(default=None, max_length=1000)
    pause_ms: int | None = Field(default=None, ge=0, le=20000)
    sfx: list[dict[str, Any]] | None = None
    music: dict[str, Any] | None = None
    clear_music: bool = False


def _block(db: Any, bid: str) -> tuple[ScriptBlock, ScriptVersion]:
    b = db.get(ScriptBlock, bid)
    if b is None:
        raise NotFound("Textblock")
    v = ss.get_version(db, b.version_id, lock=True)  # Bearbeitung und Freigabe nacheinander
    ss.ensure_editable(v)
    return b, v


def _check_refs(
    db: Any, project_id: str, role_id: str | None, voice_id: str | None, voice_role_id: str | None = None
) -> None:
    """Rollen und Stimmen müssen zum Projekt der Fassung gehören (Rollen ggf. bestätigt sein)."""
    from ..models import VoiceProfile

    if role_id:
        r = db.get(Role, role_id)
        if r is None or r.project_id != project_id:
            raise UserFacingError("Rolle nicht gefunden.")
        if not r.confirmed and role_policy.is_strict(db, project_id):
            raise role_policy.RoleLimit(f"Die Rolle „{r.name}“ ist nicht bestätigt.", role_policy.STEP3)
    if voice_id:
        vp = db.get(VoiceProfile, voice_id)
        if vp is None or vp.project_id != project_id:
            raise UserFacingError("Stimme nicht gefunden.")
        speaker_role = db.get(Role, voice_role_id or role_id or "")
        if speaker_role is not None:
            voice_basis.ensure_role_voice(db, speaker_role, vp)


EDITORIAL_FIELDS = (
    "text",
    "direction",
    "role_id",
    "voice_id",
    "clear_voice",
    "pause_ms",
    "sfx",
    "music",
    "clear_music",
)


def _validate_media(
    db: Any, project_id: str, sfx: list[dict[str, Any]] | None, music: dict[str, Any] | None
) -> None:
    ids = {a.id for a in db.scalars(select(Asset).where(Asset.project_id == project_id))}
    for ev in sfx or []:
        if ev.get("asset_id") not in ids:
            raise UserFacingError("Geräusch nicht gefunden.")
    if music and not music.get("stop") and music.get("asset_id") not in ids:
        raise UserFacingError("Musik nicht gefunden.")


@router.post("/script-versions/{version_id}/blocks")
def add_block(version_id: str, body: BlockIn, _: AuthDep, db: DB) -> dict[str, Any]:
    v = ss.get_version(db, version_id, lock=True)
    ss.ensure_editable(v)
    ch = db.get(ScriptChapter, body.chapter_id)
    if ch is None or ch.version_id != v.id:
        raise NotFound("Kapitel")
    _check_refs(db, v.project_id, body.role_id, body.voice_id)
    pos = None
    if body.after_block_id:
        after = db.get(ScriptBlock, body.after_block_id)
        if after is not None and after.chapter_id == ch.id:
            pos = after.position + 5
    b = ss.add_block(
        db,
        v,
        ch,
        role_id=body.role_id,
        text=ss.spoken_text(body.text) if body.text else "",
        direction=body.direction,
        pause_ms=body.pause_ms,
        position=pos,
        voice_id=body.voice_id,
    )
    ss.renumber(db, ch.id)
    return ss.block_to_dict(b)


@router.patch("/blocks/{block_id}")
def patch_block(block_id: str, body: BlockPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    b, v = _block(db, block_id)
    data = body.model_dump(exclude_unset=True)
    _validate_media(db, v.project_id, data.get("sfx"), data.get("music"))
    new_role = data.get("role_id") if data.get("role_id") != b.role_id else None
    new_voice = data.get("voice_id") if data.get("voice_id") != b.voice_id else None
    _check_refs(db, v.project_id, new_role, new_voice, new_role or b.role_id)
    if data.get("role_id"):
        b.role_id = data["role_id"]
    if data.get("clear_voice"):
        b.voice_id = None
    elif data.get("voice_id"):
        b.voice_id = data["voice_id"]
    for k in ("text", "direction", "pause_ms", "sfx", "music"):
        if k in data and data[k] is not None:
            setattr(b, k, data[k])
    if data.get("clear_music"):
        b.music = None
    if any(data.get(k) not in (None, False) for k in EDITORIAL_FIELDS):
        # jede redaktionelle Entscheidung (auch Pause, Ton, Musik, entfernte Stimme) ist vor dem
        # Neuschreiben der Szene geschützt
        b.manual = True
    v.updated_at = utcnow()
    return ss.block_to_dict(b)


@router.delete("/blocks/{block_id}")
def delete_block(block_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    b, v = _block(db, block_id)
    ss.note_removed_block(v, b)  # bewusst entfernter Modelltext kommt beim Neuschreiben nicht wieder
    db.delete(b)
    v.updated_at = utcnow()
    return {"ok": True}


class MoveIn(BaseModel):
    block_id: str
    chapter_id: str
    index: int = Field(ge=0)


@router.post("/script-versions/{version_id}/blocks/move")
def move_block(version_id: str, body: MoveIn, _: AuthDep, db: DB) -> dict[str, bool]:
    b, v = _block(db, body.block_id)
    if v.id != version_id:
        raise UserFacingError("Block gehört nicht zu dieser Version.")
    target = db.get(ScriptChapter, body.chapter_id)
    if target is None or target.version_id != v.id:
        raise NotFound("Kapitel")
    old_chapter = b.chapter_id
    siblings = [
        x
        for x in db.scalars(
            select(ScriptBlock).where(ScriptBlock.chapter_id == target.id).order_by(ScriptBlock.position)
        ).all()
        if x.id != b.id
    ]
    siblings.insert(min(body.index, len(siblings)), b)
    b.chapter_id = target.id
    b.manual = True  # verschobene Blöcke bleiben beim Neuschreiben an ihrer Stelle
    for i, x in enumerate(siblings):
        x.position = (i + 1) * 10
    if old_chapter != target.id:
        db.flush()
        ss.renumber(db, old_chapter)
    return {"ok": True}


@router.post("/blocks/{block_id}/preview")
def preview_block(block_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    b = db.get(ScriptBlock, block_id)
    if b is None:
        raise NotFound("Textblock")
    v = ss.get_version(db, b.version_id)
    return job_to_dict(jobs.create_job(db, "block_preview", v.project_id, {"block_id": b.id}, dedupe=b.id))


# ---------------------------------------------------------------------------
# Musik und Geräusche (eigene oder lizenzierte Dateien)
# ---------------------------------------------------------------------------
def asset_to_dict(a: Asset) -> dict[str, Any]:
    return {
        "id": a.id,
        "kind": a.kind,
        "name": a.name,
        "duration": a.duration_s,
        "license_note": a.license_note,
    }


@router.get("/projects/{project_id}/assets")
def list_assets(project_id: str, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    return [asset_to_dict(a) for a in db.scalars(select(Asset).where(Asset.project_id == project_id))]


@router.post("/projects/{project_id}/assets")
async def upload_asset(
    project_id: str,
    file: UploadFile,
    _: AuthDep,
    db: DB,
    kind: str = Form(...),
    license_note: str = Form(...),
) -> dict[str, Any]:
    get_project(db, project_id)
    if kind not in ("music", "sfx"):
        raise UserFacingError("Art muss Musik oder Geräusch sein.")
    if len(license_note.strip()) < 3:
        raise UserFacingError("Bitte Herkunft/Lizenz angeben (z. B. „eigene Aufnahme“).")
    ext = Path(file.filename or "").suffix.lower().lstrip(".")
    if ext not in audio.ALLOWED_EXTENSIONS:
        raise UserFacingError("Nur MP3, M4A, WAV, FLAC oder OGG.")
    a = Asset(
        project_id=project_id,
        kind=kind,
        name=Path(file.filename or "asset").stem[:200],
        path="",
        license_note=license_note.strip()[:500],
    )
    db.add(a)
    db.flush()
    target = storage.project_dir(project_id) / "assets" / f"{a.id}.{ext}"
    storage.ensure_dir(target.parent)
    size = 0
    with storage.atomic_path(target) as tmp:
        with open(tmp, "wb") as f:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > 300 * 1024 * 1024:
                    raise UserFacingError("Datei größer als 300 MB.")
                f.write(chunk)
        info = audio.validate_audio_file(tmp, ext)
    a.path = storage.rel(target)
    a.duration_s = info["duration"]
    return asset_to_dict(a)


@router.delete("/assets/{asset_id}")
def delete_asset(asset_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    a = db.get(Asset, asset_id)
    if a is None:
        raise NotFound("Datei")
    # Verwendete Töne nicht still verschwinden lassen: erst ersetzen oder bewusst aus den Blöcken entfernen
    used: dict[int, int] = {}
    for b, number in db.execute(
        select(ScriptBlock, ScriptVersion.number)
        .join(ScriptVersion, ScriptVersion.id == ScriptBlock.version_id)
        .where(ScriptVersion.project_id == a.project_id)
    ).all():
        if (b.music or {}).get("asset_id") == a.id or any(ev.get("asset_id") == a.id for ev in b.sfx or []):
            used[number] = used.get(number, 0) + 1
    if used:
        where = ", ".join(f"Version {n} ({k} Blöcke)" for n, k in sorted(used.items()))
        raise Conflict(
            f"„{a.name}“ wird noch verwendet: {where}.",
            "Entferne oder ersetze den Ton zuerst in den Blöcken. Freigegebene Versionen behalten ihn; "
            "lösche dafür zuerst die betroffenen Fassungen oder behalte die Datei.",
        )
    storage.resolve(a.path).unlink(missing_ok=True)
    db.delete(a)
    os.sync()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Externer Chat (Auftragspaket exportieren, JSON-Antwort geprüft übernehmen)
# ---------------------------------------------------------------------------
class ExternalExportIn(BaseModel):
    task: Literal["outline", "chapter", "scene", "bible"]
    chapter_index: int | None = Field(default=None, ge=0, le=500)
    scene_id: str | None = Field(default=None, max_length=40)
    instruction: str = Field(default="", max_length=1000)
    only_missing: bool = True
    # Ausdrückliche Bestätigung der angezeigten Datenarten (serverseitig erzwungen)
    ack: bool = False


class ExternalImportIn(BaseModel):
    task: Literal["outline", "chapter", "scene", "bible"]
    chapter_index: int | None = Field(default=None, ge=0, le=500)
    scene_id: str | None = Field(default=None, max_length=40)
    text: str = Field(min_length=1, max_length=400_000)
    replace_existing: bool = False


def _require_export(db: Any, body: ExternalExportIn) -> None:
    from ..access import require_external_ai

    # Gleiche Kontoberechtigung wie für externe Text-KI: Das Paket ist für einen externen Dienst gedacht
    require_external_ai(db)
    if not body.ack:
        raise UserFacingError(
            "Bitte bestätige, dass du diese Daten in einen externen Chat kopieren möchtest.",
            "Setze das Häkchen bei den angezeigten Datenarten und erstelle das Paket erneut.",
        )


@router.get("/external-chat/tasks")
def external_tasks(_: AuthDep) -> dict[str, Any]:
    from ..services import external_chat as xc
    from ..textai.catalog import CATEGORY_LABEL

    return {
        "tasks": [
            {"id": t, "label": xc.TASK_LABEL[t], "categories": [CATEGORY_LABEL[c] for c in cats]}
            for t, cats in xc.TASK_CATEGORIES.items()
        ]
    }


@router.post("/script-versions/{version_id}/external/export")
def external_export(version_id: str, body: ExternalExportIn, _: AuthDep, db: DB) -> dict[str, Any]:
    from ..services import external_chat as xc

    if body.task == "bible":
        raise UserFacingError("Die Serienbibel wird über das Projekt exportiert.")
    _require_export(db, body)
    v = ss.get_version(db, version_id)
    pkg = xc.export_package(
        db,
        v.project_id,
        body.task,
        version=v,
        chapter_index=body.chapter_index,
        scene_id=body.scene_id,
        instruction=body.instruction,
        only_missing=body.only_missing,
    )
    return pkg.to_dict()


@router.post("/script-versions/{version_id}/external/import")
def external_import(version_id: str, body: ExternalImportIn, _: AuthDep, db: DB) -> dict[str, Any]:
    from ..services import external_chat as xc

    if body.task == "bible":
        raise UserFacingError("Die Serienbibel wird über das Projekt importiert.")
    v = ss.get_version(db, version_id, lock=True)
    res = xc.import_reply(
        db,
        v.project_id,
        body.task,
        body.text,
        version=v,
        chapter_index=body.chapter_index,
        scene_id=body.scene_id,
        replace_existing=body.replace_existing,
    )
    if res["ok"]:
        from .. import events

        events.project_event(v.project_id, "script")
        if res.get("new_role_ids"):
            events.project_event(v.project_id, "roles")
        res["version"] = version_detail(db, v)
    return res


@router.post("/projects/{project_id}/bible/external/export")
def bible_external_export(project_id: str, body: ExternalExportIn, _: AuthDep, db: DB) -> dict[str, Any]:
    from ..services import external_chat as xc

    get_project(db, project_id)
    _require_export(db, body)
    return xc.export_package(db, project_id, "bible", instruction=body.instruction).to_dict()


@router.post("/projects/{project_id}/bible/external/import")
def bible_external_import(project_id: str, body: ExternalImportIn, _: AuthDep, db: DB) -> dict[str, Any]:
    from ..services import external_chat as xc

    get_project(db, project_id)
    res = xc.import_reply(db, project_id, "bible", body.text)
    if res["ok"]:
        from .. import events

        events.project_event(project_id, "bible")
    return res
