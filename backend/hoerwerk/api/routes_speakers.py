"""Schritt 3: Sprecher, Hörproben, Stimmvergleich zwischen Büchern, Rollen."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import jobs
from ..config import get_settings
from ..engines import catalog
from ..errors import Conflict, NotFound, UserFacingError
from ..events import project_changed
from ..models import (
    Project,
    Role,
    Segment,
    Source,
    Speaker,
    SpeakerClip,
    SpeakerMatch,
    VoiceProfile,
    utcnow,
)
from ..serializers import job_to_dict
from ..services import assignments as asg
from ..services import casting, isolation, review, voice_basis
from ..services import identities as idn
from ..services import roles as role_svc
from ..services import speakers as spk
from ..services.purpose import require_source, source_allows
from .deps import DB, AuthDep, get_project
from .routes_sources import get_source
from .routes_speaker_editor import undo_info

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
        # Nur Stimmabdrücke mit bekanntem Modell sind vergleichbar (sonst: neu berechnen)
        "has_embedding": bool(s.embedding and s.embedding_model),
        "verified": s.verified_at is not None,
        "aliases": s.aliases or [],
        "sources": [{"id": k, **v} for k, v in sorted(stats.get("sources", {}).items())],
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
        "proposals": [p for p in r.proposals or [] if p.get("status") == "open"],
    }


def get_speaker(db: Any, speaker_id: str) -> Speaker:
    s = db.get(Speaker, speaker_id)
    if s is None:
        raise NotFound("Sprecher")
    return s


class DiarizeIn(BaseModel):
    # Erwartete Sprecher je Quelle: Richtwert für Hinweise, wird am Projekt gespeichert (0 = keine Angabe)
    expected_speakers: int | None = Field(default=None, ge=0, le=spk.MAX_SPEAKERS_LIMIT)
    preset: str | None = Field(default=None, pattern="^(fast|balanced|accurate)$")
    source_ids: list[str] | None = Field(default=None, max_length=500)
    # Experimentell: Dialogspur statt Originalton analysieren
    isolated: bool = False
    # Von Hand geleerte Passagen wieder automatisch zuordnen lassen (sonst bleiben sie leer)
    reopen_empty: bool = False
    # Veraltet (frühere Höchstzahl): wird angenommen und gespeichert, begrenzt aber nichts mehr
    max_speakers: int | None = Field(default=None, ge=1, le=spk.MAX_SPEAKERS_LIMIT)


def _diarizable(db: Any, project_id: str, source_ids: list[str] | None) -> list[Source]:
    q = select(Source).where(
        Source.project_id == project_id, Source.transcript_status.in_(("ready", "approved"))
    )
    rows = [s for s in db.scalars(q.order_by(Source.sort_order)).all() if source_allows(s, "process")]
    if source_ids is not None:
        known = {s.id for s in rows}
        if set(source_ids) - known:
            raise UserFacingError(
                "Mindestens eine Quelle ist nicht transkribiert oder nicht freigegeben.", "Ansicht neu laden."
            )
        rows = [s for s in rows if s.id in set(source_ids)]
    return rows


def _require_preset(preset: str | None, isolated: bool) -> None:
    """Fehlende Modelle vor dem Start melden – es wird nie stillschweigend ein anderes verwendet."""
    if get_settings().test_mode:
        return
    if preset:
        info = next(p for p in catalog.preset_status() if p["key"] == preset)
        if not info["installed"]:
            raise UserFacingError(
                f"Für „{info['label']}“ fehlt das Modell „{info['model']}“.",
                "Lade es unter Einrichtung → Modelle oder wähle eine installierte Voreinstellung.",
                409,
            )
    if isolated and not catalog.spec_installed(catalog.SEPARATION)[0]:
        raise UserFacingError(
            "Für die Dialogspur fehlt das Modell.",
            f"Lade „{catalog.SEPARATION.label}“ unter Einrichtung → Modelle.",
            409,
        )


@router.post("/projects/{project_id}/diarize")
def start_diarization(
    project_id: str, _: AuthDep, db: DB, force: bool = False, body: DiarizeIn | None = None
) -> dict[str, Any]:
    p = get_project(db, project_id)
    body = body or DiarizeIn()
    if not _diarizable(db, project_id, body.source_ids):
        raise UserFacingError("Es gibt noch kein Transkript.", "Starte zuerst die Transkription.")
    preset = body.preset or p.diarization_preset
    _require_preset(preset, body.isolated)
    p.last_step = max(p.last_step, 3)
    if body.max_speakers is not None:
        p.max_speakers = body.max_speakers
    if body.expected_speakers is not None:
        p.expected_speakers = body.expected_speakers or None
    p.diarization_preset = preset
    params = {
        "force": force,
        "preset": preset,
        "isolated": body.isolated,
        "source_ids": body.source_ids,
        "reopen_empty": body.reopen_empty,
    }
    return job_to_dict(jobs.create_job(db, "diarize", project_id, params))


@router.post("/projects/{project_id}/diarize/preview")
def preview_diarization(project_id: str, _: AuthDep, db: DB, body: DiarizeIn | None = None) -> dict[str, Any]:
    """Was eine erneute Analyse behält und was sie neu berechnet (ändert nichts)."""
    p = get_project(db, project_id)
    return review.diarize_preview(db, p, _diarizable(db, project_id, body.source_ids if body else None))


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
        select(SpeakerMatch).where(
            SpeakerMatch.project_id == project_id, SpeakerMatch.status.in_(idn.OPEN_MATCH)
        )
    ).all()
    roles = db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.created_at)).all()
    op = idn.last_operation(db, project_id)
    sources = review.source_overview(db, project)
    for src in sources:
        src["dialogue_track"] = isolation.available(project_id, src["id"])
    return {
        "speakers": [
            speaker_to_dict(s, stats.get(s.id, {}), by.get(s.id, []), names.get(s.source_id, ""))
            for s in speakers
        ],
        "matches": [
            {
                "id": m.id,
                "a": m.speaker_a_id,
                "b": m.speaker_b_id,
                "similarity": m.similarity,
                "tier": m.tier,
                "status": m.status,
            }
            for m in matches
            if m.speaker_a_id in ids and m.speaker_b_id in ids
        ],
        "roles": [role_to_dict(r) for r in roles],
        "sources": sources,
        "analysis": {
            "expected_speakers": project.expected_speakers,
            "preset": project.diarization_preset,
            "presets": catalog.preset_status(),
            "default": catalog.default_embedding(),
            "isolation_available": get_settings().test_mode or catalog.spec_installed(catalog.SEPARATION)[0],
        },
        "undo": undo_info(op),
        # Veraltet, nur für ältere Clients: die Höchstzahl begrenzt nichts mehr
        "limits": {
            "max_speakers": project.max_speakers or get_settings().diarization_max_speakers,
            "default": get_settings().diarization_max_speakers,
            "upper": spk.MAX_SPEAKERS_LIMIT,
        },
    }


@router.get("/projects/{project_id}/speakers/review")
def review_queue(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    return review.build(db, get_project(db, project_id))


class UndoIn(BaseModel):
    # Angezeigter Schritt: verhindert, dass ein zweiter Tab etwas anderes zurücknimmt
    operation_id: str | None = Field(default=None, max_length=32)


@router.post("/projects/{project_id}/speakers/undo")
def undo_speakers(project_id: str, _: AuthDep, db: DB, body: UndoIn | None = None) -> dict[str, Any]:
    get_project(db, project_id)
    last = idn.last_operation(db, project_id)
    if last is not None:
        if body and body.operation_id and body.operation_id != last.id:
            raise UserFacingError(
                "Inzwischen gibt es eine neuere Änderung.", "Prüfe, was „Rückgängig“ jetzt zurücknimmt.", 409
            )
        snap = last.snapshot
        asg.ensure_idle(db, project_id, snap["sources"] if last.kind == "editor" else snap.get("turns", {}))
    op = idn.undo(db, project_id)
    project_changed(db, project_id, "speakers")
    out: dict[str, Any] = {"undone": op.label, "kind": op.kind, "job": None}
    if op.kind == "diarize":  # Stimmabdrücke und Hörproben des früheren Stands neu bilden
        out["job"] = job_to_dict(jobs.create_job(db, "speaker_profiles", project_id, {}))
    return out


@router.post("/projects/{project_id}/speakers/refresh")
def refresh_speakers(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Fehlende Stimmabdrücke berechnen (z. B. nach dem Update), ohne Zuordnungen zu ändern."""
    p = get_project(db, project_id)
    _require_preset(p.diarization_preset, False)
    return job_to_dict(jobs.create_job(db, "speaker_profiles", project_id, {"preset": p.diarization_preset}))


@router.post("/projects/{project_id}/speaker-matches/accept-reliable")
def accept_reliable(project_id: str, _: AuthDep, db: DB) -> dict[str, int]:
    get_project(db, project_id)
    with asg.mode_guard(db, project_id):
        out = idn.accept_reliable(db, project_id)
    project_changed(db, project_id, "speakers")
    return out


@router.get("/sources/{source_id}/speaker-timeline")
def speaker_timeline(source_id: str, _: AuthDep, db: DB, detail: bool = False) -> dict[str, Any]:
    return review.timeline(db, get_source(db, source_id), detail=detail)


@router.post("/sources/{source_id}/dialogue")
def make_dialogue(source_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Experimentelle Dialogspur erzeugen; das Original bleibt unverändert."""
    src = require_source(get_source(db, source_id), "process")
    _require_preset(None, True)
    return job_to_dict(
        jobs.create_job(db, "isolate_dialogue", src.project_id, {"source_id": src.id}, dedupe=src.id)
    )


@router.delete("/sources/{source_id}/dialogue")
def delete_dialogue(source_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    src = get_source(db, source_id)
    isolation.track_path(src.project_id, src.id).unlink(missing_ok=True)
    project_changed(db, src.project_id, "speakers")
    return {"ok": True}


@router.get("/speakers/{speaker_id}/segments")
def speaker_segments(
    speaker_id: str, _: AuthDep, db: DB, limit: int = 200, source_id: str | None = None
) -> list[dict[str, Any]]:
    """Abschnitte eines Sprechers; ``source_id`` je Abschnitt nennt die Datei für die Wiedergabe."""
    from ..services.transcript import segment_to_dict

    get_speaker(db, speaker_id)

    q = select(Segment).where(Segment.speaker_id == speaker_id)
    if source_id:
        q = q.where(Segment.source_id == source_id)
    segs = db.scalars(
        q.order_by(Segment.source_id, Segment.chapter_idx, Segment.position).limit(min(limit, 2000))
    ).all()
    return [{**segment_to_dict(s), "source_id": s.source_id} for s in segs]


class SpeakerPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    # „Eine Person, geprüft“: bleibt bei jeder neuen Analyse erhalten
    verified: bool | None = None
    aliases: list[str] | None = Field(default=None, max_length=20)


@router.patch("/speakers/{speaker_id}")
def patch_speaker(speaker_id: str, body: SpeakerPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_speaker(db, speaker_id)
    if body.name is not None:
        s.name = spk.clean_name(body.name)
    if body.color is not None:
        s.color = body.color
    if body.verified is not None:
        idn.set_verified(s, body.verified)
    if body.aliases is not None:
        s.aliases = list(dict.fromkeys(spk.clean_name(a) for a in body.aliases if a.strip()))
    project_changed(db, s.project_id, "speakers")
    return {"ok": True}


class MergeIn(BaseModel):
    target_id: str
    other_ids: list[str] = Field(min_length=1, max_length=200)
    # Hebt eine frühere Entscheidung „verschiedene Stimmen“ ausdrücklich auf
    override: bool = False


def _merge_args(db: Any, body: MergeIn) -> tuple[Speaker, list[Speaker]]:
    target = get_speaker(db, body.target_id)
    others = [get_speaker(db, i) for i in dict.fromkeys(body.other_ids) if i != body.target_id]
    if any(o.project_id != target.project_id for o in others):
        raise UserFacingError("Sprecher verschiedener Projekte können nicht zusammengeführt werden.")
    return target, others


@router.post("/speakers/merge/preview")
def merge_preview(body: MergeIn, _: AuthDep, db: DB) -> dict[str, Any]:
    return idn.merge_preview(db, *_merge_args(db, body))


@router.post("/speakers/merge")
def merge(body: MergeIn, _: AuthDep, db: DB) -> dict[str, bool]:
    target, others = _merge_args(db, body)
    with asg.mode_guard(db, target.project_id):
        idn.merge(db, target, others, override=body.override)
    project_changed(db, target.project_id, "speakers")
    return {"ok": True}


class PairIn(BaseModel):
    a: str
    b: str


@router.post("/speakers/compare")
def compare(body: PairIn, _: AuthDep, db: DB) -> dict[str, Any]:
    """Hörbeispiele beider Sprecher und Folgen eines Zusammenführens."""
    a, b = get_speaker(db, body.a), get_speaker(db, body.b)
    if a.project_id != b.project_id or a.id == b.id:
        raise UserFacingError("Wähle zwei verschiedene Sprecher desselben Projekts.")
    return review.comparison(db, a, b)


@router.post("/speakers/different")
def different(body: PairIn, _: AuthDep, db: DB) -> dict[str, bool]:
    """Merkt sich „verschiedene Stimmen“ für ein beliebiges Paar."""
    a, b = get_speaker(db, body.a), get_speaker(db, body.b)
    if a.project_id != b.project_id or a.id == b.id:
        raise UserFacingError("Wähle zwei verschiedene Sprecher desselben Projekts.")
    idn.reject_pair(db, a, b)
    project_changed(db, a.project_id, "speakers")
    return {"ok": True}


class SplitIn(BaseModel):
    segment_ids: list[str] = Field(min_length=1)
    name: str | None = Field(default=None, max_length=120)


@router.post("/speakers/{speaker_id}/split")
def split(speaker_id: str, body: SplitIn, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_speaker(db, speaker_id)
    with asg.mode_guard(db, s.project_id):
        new = idn.split(db, s, body.segment_ids, body.name)
    project_changed(db, s.project_id, "speakers")
    return {"id": new.id, "name": new.name}


@router.post("/speakers/{speaker_id}/split/suggest")
def suggest_split(speaker_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Auftrag: Passagen in zwei Stimmen gruppieren. Angewendet wird erst nach Bestätigung (``split``)."""
    s = get_speaker(db, speaker_id)
    p = db.get(Project, s.project_id)
    preset = p.diarization_preset if p else None
    _require_preset(preset, False)
    return job_to_dict(
        jobs.create_job(
            db, "speaker_split", s.project_id, {"speaker_id": s.id, "preset": preset}, dedupe=s.id
        )
    )


@router.post("/speakers/{speaker_id}/clips/suggest")
def resuggest_clips(speaker_id: str, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    s = get_speaker(db, speaker_id)
    clips = spk.select_clips(db, s)
    project_changed(db, s.project_id, "speakers")
    return [clip_to_dict(c) for c in clips]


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
    project_changed(db, s.project_id, "speakers")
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
    project_changed(db, get_speaker(db, c.speaker_id).project_id, "speakers")
    return clip_to_dict(c)


@router.delete("/clips/{clip_id}")
def delete_clip(clip_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    from .. import storage

    c = db.get(SpeakerClip, clip_id)
    if c is None:
        raise NotFound("Hörprobe")
    project_id = get_speaker(db, c.speaker_id).project_id
    storage.resolve(c.path).unlink(missing_ok=True)
    db.delete(c)
    project_changed(db, project_id, "speakers")
    return {"ok": True}


@router.post("/speaker-matches/{match_id}/{decision}")
def decide_match(match_id: str, decision: str, _: AuthDep, db: DB) -> dict[str, Any]:
    m = db.get(SpeakerMatch, match_id)
    if m is None:
        raise NotFound("Vorschlag")
    if m.status not in idn.OPEN_MATCH:
        raise UserFacingError(
            "Über diesen Vorschlag wurde bereits entschieden.", "Lade die Ansicht neu.", 409
        )
    if decision == "accept":
        a, b = get_speaker(db, m.speaker_a_id), get_speaker(db, m.speaker_b_id)
        target, other = (a, b) if a.speech_seconds >= b.speech_seconds else (b, a)
        with asg.mode_guard(db, target.project_id):
            idn.merge(db, target, [other])
        project_changed(db, m.project_id, "speakers")
        return {"ok": True, "status": "accepted"}
    if decision == "reject":
        idn.reject(db, m)
    elif decision in ("later", "unsure", "pending"):
        m.status = decision
    else:
        raise UserFacingError("Entscheidung muss accept, reject, unsure, later oder pending sein.")
    project_changed(db, m.project_id, "speakers")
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
    with asg.mode_guard(db, project_id):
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
    project_changed(db, project_id, "roles")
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
    with asg.mode_guard(db, r.project_id):
        for k in ("kind", "description", "speaker_ids", "confirmed", "color"):
            if k in data and data[k] is not None:
                setattr(r, k, data[k])
        db.flush()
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
            if v.id != r.voice_id:
                voice_basis.ensure_role_voice(db, r, v)
        r.voice_id = data["voice_id"] or None
    project_changed(db, r.project_id, "roles")
    return role_to_dict(r)


@router.delete("/roles/{role_id}")
def delete_role(role_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    r = db.get(Role, role_id)
    if r is None:
        raise NotFound("Rolle")
    for s in db.scalars(select(Segment).where(Segment.role_id == role_id)).all():
        s.role_id, s.role_manual = None, False
    project_changed(db, r.project_id, "roles")
    db.delete(r)
    return {"ok": True}


@router.post("/roles/{role_id}/proposals/{speaker_id}/{decision}")
def decide_proposal(role_id: str, speaker_id: str, decision: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Vorschlag für eine bestätigte Rolle übernehmen oder dauerhaft ablehnen."""
    r = db.get(Role, role_id)
    if r is None:
        raise NotFound("Rolle")
    if decision not in ("accept", "reject"):
        raise UserFacingError("Entscheidung muss accept oder reject sein.")
    with asg.mode_guard(db, r.project_id):
        role_svc.decide(db, r, speaker_id, accept=decision == "accept")
        db.flush()
    project_changed(db, r.project_id, "roles")
    return role_to_dict(r)


@router.post("/projects/{project_id}/roles/suggest")
def suggest(project_id: str, _: AuthDep, db: DB, plan_id: str | None = None) -> dict[str, Any]:
    from ..textai.plan import start_text_job

    get_project(db, project_id)
    return job_to_dict(start_text_job(db, project_id, "suggest_roles", {}, plan_id=plan_id))


class ConfirmIn(BaseModel):
    # Verbleibende offene Passagen ausdrücklich so lassen (wird mit der Bestätigung festgehalten)
    acknowledge_open: bool = False


class OpenPassages(Conflict):
    kind = "open_passages"


@router.post("/projects/{project_id}/speakers/confirm")
def confirm_speakers(project_id: str, _: AuthDep, db: DB, body: ConfirmIn | None = None) -> dict[str, Any]:
    p = get_project(db, project_id)
    check = asg.confirmation_check(db, p)
    if check["blockers"]:
        raise UserFacingError(
            check["blockers"][0],
            "Ergänze die Zuordnung in Schritt 3; offene Vorschläge bestätigen oder löschen.",
        )
    n = check["open"]["segments"]
    if n and not (body and body.acknowledge_open):
        raise OpenPassages(
            f"{n} Abschnitt{' ist' if n == 1 else 'e sind'} noch nicht eindeutig zugeordnet.",
            "Ordne sie im Editor zu oder bestätige ausdrücklich, dass sie offen bleiben.",
        )
    p.speakers_confirmed_at = utcnow()
    p.speakers_confirmation = asg.confirmation_stamp(db, p, check)
    project_changed(db, project_id, "speakers")
    p.last_step = max(p.last_step, 4)
    return {"ok": True, "open": check["open"]}
