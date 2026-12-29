"""Schritt 4: Stimmenstudio – Design, Standardstimmen, autorisierte Referenzstimmen, Versionen, Tests."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import jobs, storage
from ..config import get_settings
from ..engines import test_mode
from ..engines.catalog import hf_revision, hf_snapshot_path
from ..errors import NotFound, UserFacingError
from ..models import (
    Role,
    Source,
    Speaker,
    SpeakerClip,
    VoiceConsent,
    VoiceDesignCandidate,
    VoiceProfile,
    VoiceVersion,
    utcnow,
)
from ..serializers import job_to_dict
from ..services import voice_basis
from ..services import voices as vs
from ..services.purpose import require_source
from .deps import DB, AuthDep, get_project

router = APIRouter(prefix="/api", tags=["Stimmen"])


def consent_to_dict(c: VoiceConsent) -> dict[str, Any]:
    return {
        "id": c.id,
        "scope": c.scope,
        "statement": c.statement,
        "confirmed_by": c.confirmed_by,
        "confirmed_at": c.confirmed_at.isoformat(),
        "speaker_id": c.speaker_id,
        "source_ids": c.source_ids,
        "revoked_at": c.revoked_at.isoformat() if c.revoked_at else None,
    }


def voice_to_dict(db: Any, v: VoiceProfile, index: voice_basis.Index | None = None) -> dict[str, Any]:
    index = index or voice_basis.Index.load(db, v.project_id)
    versions = db.scalars(
        select(VoiceVersion).where(VoiceVersion.voice_id == v.id).order_by(VoiceVersion.version)
    ).all()
    cands = db.scalars(
        select(VoiceDesignCandidate)
        .where(VoiceDesignCandidate.voice_id == v.id)
        .order_by(VoiceDesignCandidate.created_at)
    ).all()
    consents = db.scalars(
        select(VoiceConsent).where(VoiceConsent.voice_id == v.id).order_by(VoiceConsent.confirmed_at)
    ).all()
    roles = db.scalars(select(Role).where(Role.voice_id == v.id)).all()
    return {
        "id": v.id,
        "name": v.name,
        "kind": v.kind,
        "role_id": v.role_id,
        "locked": v.locked,
        "current_version_id": v.current_version_id,
        "roles": [r.id for r in roles],
        "versions": [
            {**vs.version_to_dict(x), "basis": voice_basis.version_basis(db, v, x, index)} for x in versions
        ],
        "candidates": [vs.candidate_to_dict(c) for c in cands],
        "consents": [consent_to_dict(c) for c in consents],
        "consent_active": any(c.revoked_at is None for c in consents),
    }


def clone_engine() -> tuple[str, str, str]:
    s = get_settings()
    if test_mode():
        return "test-tts", "test-clone", "test"
    return "qwen3-tts", s.tts_clone_model, hf_revision(hf_snapshot_path(s.tts_clone_model))


def clone_status() -> dict[str, Any]:
    """Ob Referenzstimmen erzeugt werden können – sonst Grund und nächster Schritt (kein Ersatz)."""
    engine, model, _ = clone_engine()
    if engine == "test-tts" or hf_snapshot_path(model) is not None:
        return {"ready": True, "message": None}
    return {
        "ready": False,
        "message": "Das Modell für Referenzstimmen ist nicht geladen. Lade es unter „Einrichtung“ und "
        "erzeuge die Stimme danach – es wird keine andere Stimme ersatzweise verwendet.",
    }


@router.get("/projects/{project_id}/voices")
def list_voices(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    voices = db.scalars(
        select(VoiceProfile).where(VoiceProfile.project_id == project_id).order_by(VoiceProfile.created_at)
    ).all()
    index = voice_basis.Index.load(db, project_id)
    return {
        "voices": [voice_to_dict(db, v, index) for v in voices],
        # Stimmgrundlage aus Schritt 3 je Rolle (Hörproben, Empfehlung, Hindernisse)
        "role_basis": voice_basis.role_basis(db, project_id),
        "clone_engine": clone_status(),
        "consent_statement": vs.CONSENT_STATEMENT,
        "test_mode": test_mode(),
    }


class VoiceIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(pattern="^(design|standard|reference)$")
    role_id: str | None = None


@router.post("/projects/{project_id}/voices")
def create_voice(project_id: str, body: VoiceIn, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    r = db.get(Role, body.role_id) if body.role_id else None
    if body.role_id and (r is None or r.project_id != project_id):
        raise UserFacingError("Rolle nicht gefunden.")
    voice_basis.ensure_kind_allowed(db, r, body.kind)
    v = VoiceProfile(project_id=project_id, name=body.name.strip(), kind=body.kind, role_id=body.role_id)
    db.add(v)
    db.flush()
    if r is not None:
        r.voice_id = v.id
    return voice_to_dict(db, v)


class VoicePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)


@router.patch("/voices/{voice_id}")
def patch_voice(voice_id: str, body: VoicePatch, _: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    if body.name:
        v.name = body.name.strip()
    return voice_to_dict(db, v)


@router.delete("/voices/{voice_id}")
def delete_voice(voice_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    res = vs.delete_reference_data(db, v)
    for r in db.scalars(select(Role).where(Role.voice_id == v.id)).all():
        r.voice_id = None
    db.delete(v)
    return {"ok": True, **res}


class DesignIn(BaseModel):
    instruct: str = Field(min_length=5, max_length=1000)
    text: str = Field(min_length=5, max_length=500)
    count: int = Field(default=3, ge=1, le=6)
    params: dict[str, float] = Field(default_factory=dict)


@router.post("/voices/{voice_id}/design")
def design(voice_id: str, body: DesignIn, _: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    if v.kind != "design":
        raise UserFacingError("Stimmdesign ist nur für Design-Stimmen möglich.")
    voice_basis.ensure_generation_allowed(db, v)
    engine = "test-tts" if test_mode() else "qwen3-tts"
    return job_to_dict(
        jobs.create_job(
            db,
            "voice_design",
            v.project_id,
            {"voice_id": v.id, **body.model_dump(), "engine": engine},
            dedupe=v.id,
            allow_existing=False,
        )
    )


@router.post("/voices/{voice_id}/candidates/{candidate_id}/select")
def select_candidate(voice_id: str, candidate_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    c = db.get(VoiceDesignCandidate, candidate_id)
    if c is None or c.voice_id != v.id:
        raise NotFound("Hörprobe")
    voice_basis.ensure_generation_allowed(db, v)
    for other in db.scalars(select(VoiceDesignCandidate).where(VoiceDesignCandidate.voice_id == v.id)).all():
        other.selected = other.id == c.id
    engine, model, rev = clone_engine()
    # Die gewählte Design-Hörprobe wird mit ihrem exakten Text zur wiederverwendbaren Referenz
    vv = vs.new_version(
        db,
        v,
        engine=engine,
        model_id=model,
        model_revision=rev,
        ref_audio_src=c.path,
        ref_text=c.text,
        params={"seed": 1234},
        origin={
            "type": "design",
            "candidate_id": c.id,
            "instruct": c.instruct,
            "design_model": c.model_id,
            "design_seed": c.seed,
        },
    )
    return {"voice": voice_to_dict(db, v), "version_id": vv.id}


class ConsentIn(BaseModel):
    statement: str
    scope: str = Field(min_length=3, max_length=500)
    speaker_id: str | None = None
    source_ids: list[str] = Field(default_factory=list)


@router.post("/voices/{voice_id}/consent")
def consent(voice_id: str, body: ConsentIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    c = vs.record_consent(
        db,
        v,
        username=auth.user.username,
        scope=body.scope,
        statement=body.statement,
        speaker_id=body.speaker_id,
        source_ids=body.source_ids,
    )
    # Nur unbestätigte Versionen binden, deren tatsächliche Herkunft (Clip, Sprecher, Quelle) vom Umfang
    # der neuen Berechtigung gedeckt ist – alle anderen bleiben bis zu einer passenden Freigabe gesperrt.
    for vv in db.scalars(
        select(VoiceVersion).where(VoiceVersion.voice_id == v.id, VoiceVersion.confirmed_at.is_(None))
    ).all():
        if (
            vs.origin_scope_problem(db, v, vv.origin, c) is None
            and voice_basis.origin_role_problem(db, v, vv.origin) is None
        ):
            vv.consent_id = c.id
    # Nach erneuter Bestätigung: aktuelle Version als neue, nachvollziehbare Version an die neue
    # Berechtigung binden (gleiche Referenz, gleiche Parameter) – nur wenn ihre Herkunft gedeckt ist.
    # Bestätigte Versionen bleiben unverändert.
    renewed = None
    cur = db.get(VoiceVersion, v.current_version_id) if v.current_version_id else None
    if (
        cur is not None
        and cur.consent_id != c.id
        and cur.ref_audio_path
        and vs.origin_scope_problem(db, v, cur.origin, c) is None
        and voice_basis.origin_role_problem(db, v, cur.origin) is None
    ):
        renewed = vs.new_version(
            db,
            v,
            engine=cur.engine,
            model_id=cur.model_id,
            model_revision=cur.model_revision,
            ref_audio_src=cur.ref_audio_path,
            ref_text=cur.ref_text,
            params=dict(cur.params or {}),
            origin={**(cur.origin or {}), "derived_from": cur.id, "reason": "Berechtigung erneuert"},
            consent_id=c.id,
        )
        vs.confirm_version(db, v, renewed)
    return {**consent_to_dict(c), "renewed_version_id": renewed.id if renewed else None}


@router.post("/voices/{voice_id}/consent/revoke")
def revoke(voice_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    n = vs.revoke_consent(db, v)
    return {"revoked": n, "voice": voice_to_dict(db, v)}


@router.post("/voices/{voice_id}/reference/delete")
def delete_reference(voice_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    return vs.delete_reference_data(db, v)


class VersionIn(BaseModel):
    clip_id: str | None = None
    standard_voice: str | None = None
    ref_text: str | None = Field(default=None, max_length=2000)
    params: dict[str, float] = Field(default_factory=dict)
    from_version_id: str | None = None


@router.post("/voices/{voice_id}/versions")
def create_version(voice_id: str, body: VersionIn, _: AuthDep, db: DB) -> dict[str, Any]:
    v = vs.get_voice(db, voice_id)
    voice_basis.ensure_generation_allowed(db, v)
    params = {"seed": 1234, **body.params}
    if body.from_version_id:
        base = db.get(VoiceVersion, body.from_version_id)
        if base is None or base.voice_id != v.id:
            raise NotFound("Stimmversion")
        consent_id = None
        if v.kind == "reference":
            active = vs.active_consent(db, v)
            if active is None:
                raise UserFacingError(
                    "Bestätige zuerst deine Berechtigung zur Nachbildung dieser Stimme.", None, 403
                )
            problem = vs.origin_scope_problem(db, v, base.origin, active)
            if problem:
                raise UserFacingError(problem, "Bestätige die Berechtigung für diese Herkunft neu.", 403)
            voice_basis.ensure_origin_fits(db, v, base.origin)
            consent_id = active.id
        vv = vs.new_version(
            db,
            v,
            engine=base.engine,
            model_id=base.model_id,
            model_revision=base.model_revision,
            ref_audio_src=base.ref_audio_path,
            ref_text=body.ref_text or base.ref_text,
            standard_voice=base.standard_voice,
            params={**(base.params or {}), **body.params},
            origin={**(base.origin or {}), "derived_from": base.id},
            consent_id=consent_id,
        )
    elif v.kind == "standard":
        if not body.standard_voice:
            raise UserFacingError("Bitte eine Standardstimme wählen.")
        engine = "test-tts" if test_mode() else "piper"
        vv = vs.new_version(
            db,
            v,
            engine=engine,
            model_id=f"{engine}/{body.standard_voice}",
            standard_voice=body.standard_voice,
            params=params,
            origin={"type": "standard", "voice": body.standard_voice},
        )
    elif v.kind == "reference":
        c = vs.active_consent(db, v)
        if c is None:
            raise UserFacingError(
                "Bestätige zuerst deine Berechtigung zur Nachbildung dieser Stimme.", None, 403
            )
        clip = db.get(SpeakerClip, body.clip_id) if body.clip_id else None
        if clip is None:
            raise UserFacingError("Wähle eine Hörprobe als Referenz.")
        src = db.get(Source, clip.source_id)
        if src is None or src.project_id != v.project_id:
            raise NotFound("Hörprobe")
        require_source(src, "voice")
        unusable = voice_basis.clip_problem(clip, src)
        if unusable:
            raise UserFacingError(
                f"Diese Hörprobe ist nicht als Referenz geeignet: {unusable}.",
                "Wähle eine andere Hörprobe oder korrigiere sie in Schritt 3.",
            )
        speaker = db.get(Speaker, vs.resolve_speaker(db, clip.speaker_id) or "")
        # Herkunft serverseitig aus dem Clip ermitteln (nie aus der Eingabe übernehmen)
        origin = {
            "type": "reference",
            "clip_id": clip.id,
            "speaker_id": vs.resolve_speaker(db, clip.speaker_id),
            "speaker_name": speaker.name if speaker else "",
            "source_id": clip.source_id,
            "source_name": src.display_name,
            "start": clip.start_s,
            "end": clip.end_s,
            "clip_sha256": storage.sha256_file(storage.resolve(clip.path)) if clip.path else None,
        }
        problem = vs.origin_scope_problem(db, v, origin, c)
        if problem:
            raise UserFacingError(
                problem, "Wähle eine Hörprobe der berechtigten Person oder erneuere die Berechtigung.", 403
            )
        voice_basis.ensure_origin_fits(db, v, origin)
        engine, model, rev = clone_engine()
        vv = vs.new_version(
            db,
            v,
            engine=engine,
            model_id=model,
            model_revision=rev,
            ref_audio_src=clip.path,
            ref_text=body.ref_text or clip.ref_text,
            params=params,
            consent_id=c.id,
            origin=origin,
        )
    else:
        raise UserFacingError("Für Design-Stimmen wähle eine Hörprobe aus dem Stimmdesign.")
    return {"voice": voice_to_dict(db, v), "version_id": vv.id}


class VersionPatch(BaseModel):
    params: dict[str, float] | None = None
    ref_text: str | None = Field(default=None, max_length=2000)


@router.patch("/voice-versions/{version_id}")
def patch_version(version_id: str, body: VersionPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    vv = db.get(VoiceVersion, version_id)
    if vv is None:
        raise NotFound("Stimmversion")
    if vv.confirmed_at:
        raise UserFacingError("Bestätigte Versionen sind unveränderlich.", "Lege eine neue Version an.")
    if body.params is not None:
        vv.params = {**(vv.params or {}), **body.params}
    if body.ref_text is not None:
        vv.ref_text = body.ref_text.strip()
    return vs.version_to_dict(vv)


@router.post("/voice-versions/{version_id}/confirm")
def confirm(version_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    vv = db.get(VoiceVersion, version_id)
    if vv is None:
        raise NotFound("Stimmversion")
    v = vs.get_voice(db, vv.voice_id)
    vs.confirm_version(db, v, vv)
    return voice_to_dict(db, v)


class TestIn(BaseModel):
    text: str = Field(min_length=2, max_length=500)


@router.post("/voice-versions/{version_id}/test")
def test_version(version_id: str, body: TestIn, _: AuthDep, db: DB) -> dict[str, Any]:
    vv = db.get(VoiceVersion, version_id)
    if vv is None:
        raise NotFound("Stimmversion")
    vs.ensure_synthesis_allowed(db, vv)  # sofortige, verständliche Ablehnung ohne Auftrag
    v = vs.get_voice(db, vv.voice_id)
    return job_to_dict(
        jobs.create_job(
            db,
            "voice_test",
            v.project_id,
            {"version_id": vv.id, "text": body.text},
            dedupe=f"{vv.id}:{vs.params_hash({'t': body.text})}",
        )
    )


@router.post("/projects/{project_id}/voices/adopt")
def adopt(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    p = get_project(db, project_id)
    roles = db.scalars(select(Role).where(Role.project_id == project_id)).all()
    if not roles:
        raise UserFacingError("Es gibt noch keine Rollen.")
    problems = []
    for r in roles:
        v = db.get(VoiceProfile, r.voice_id) if r.voice_id else None
        if v is None:
            problems.append(f"{r.name}: keine Stimme")
        elif v.locked:
            problems.append(f"{r.name}: Stimme gesperrt")
        elif not v.current_version_id:
            problems.append(f"{r.name}: Stimme nicht bestätigt")
        else:
            vv = db.get(VoiceVersion, v.current_version_id)
            assert vv is not None
            vs.ensure_synthesis_allowed(db, vv)
            mismatch = voice_basis.origin_role_problem(db, v, vv.origin)
            if mismatch:
                problems.append(f"{r.name}: {mismatch}")
    if problems:
        raise UserFacingError("Noch nicht alle Rollen sind besetzt: " + "; ".join(problems))
    p.voices_adopted_at = utcnow()
    p.last_step = max(p.last_step, 5)
    return {"ok": True}


@router.get("/voices/{voice_id}/storage")
def voice_storage(voice_id: str, _: AuthDep, db: DB) -> dict[str, int]:
    v = vs.get_voice(db, voice_id)
    return {"bytes": storage.dir_size(storage.project_dir(v.project_id) / "voices" / v.id)}
