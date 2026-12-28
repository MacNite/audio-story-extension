"""Schritt 2: Transkript lesen, suchen, korrigieren, teilen, zusammenfügen, rückgängig, exportieren."""

from __future__ import annotations

import itertools
from typing import Any

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..errors import UserFacingError
from ..models import Segment, Source, Speaker, SpeakerClip, utcnow
from ..services import assignments as asg
from ..services import identities as idn
from ..services import speaker_editor as editor
from ..services import transcript as tr
from .deps import DB, AuthDep, get_project
from .routes_sources import get_source

router = APIRouter(prefix="/api", tags=["Transkript"])


@router.get("/sources/{source_id}/transcript")
def get_transcript(source_id: str, _: AuthDep, db: DB, chapter: int | None = None) -> dict[str, Any]:
    src = get_source(db, source_id)
    q = select(Segment).where(Segment.source_id == source_id)
    if chapter is not None:
        q = q.where(Segment.chapter_idx == chapter)
    segs = db.scalars(q.order_by(Segment.chapter_idx, Segment.position)).all()
    return {
        "source_id": src.id,
        "status": src.transcript_status,
        "rev": src.transcript_rev,
        "approved_at": src.transcript_approved_at.isoformat() if src.transcript_approved_at else None,
        "undo_available": tr.ops_count(db, source_id),
        "segments": [tr.segment_to_dict(s) for s in segs],
        "uncertain_count": sum(1 for s in segs if s.uncertain),
    }


@router.get("/projects/{project_id}/search")
def search(project_id: str, q: str, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    get_project(db, project_id)
    q = q.strip()
    if len(q) < 2:
        return []
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = db.execute(
        select(Segment, Source.display_name)
        .join(Source, Source.id == Segment.source_id)
        .where(Source.project_id == project_id, Segment.text.ilike(like, escape="\\"))
        .order_by(Source.sort_order, Segment.chapter_idx, Segment.position)
        .limit(200)
    ).all()
    return [{**tr.segment_to_dict(s), "source_name": name} for s, name in rows]


class SegmentPatch(BaseModel):
    text: str | None = Field(default=None, max_length=10000)
    speaker_id: str | None = None
    role_id: str | None = None
    clear_role: bool = False


def _flag_clips(db: Any, seg: Segment) -> None:
    """Nur betroffene Hörproben markieren: Referenztext im geänderten Zeitbereich prüfen."""
    for clip in db.scalars(
        select(SpeakerClip).where(
            SpeakerClip.source_id == seg.source_id,
            SpeakerClip.end_s > seg.start_s,
            SpeakerClip.start_s < seg.end_s,
        )
    ).all():
        note = "Transkript geändert – Referenztext prüfen"
        if not clip.ref_text_edited and note not in (clip.warnings or []):
            clip.warnings = [*(clip.warnings or []), note]


def _editable(db: Any, segment_id: str) -> Segment:
    """Abschnitt, dessen Quelle gerade kein Auftrag neu berechnet."""
    seg = tr.get_segment(db, segment_id)
    asg.ensure_idle(db, _project_of(db, seg), [seg.source_id])
    db.refresh(seg)
    return seg


def _project_of(db: Any, seg: Segment) -> str:
    src = db.get(Source, seg.source_id)
    assert src is not None
    return src.project_id


def _check_refs(db: Any, project_id: str, speaker_id: str | None, role_id: str | None) -> Speaker | None:
    """Sprecher und Rollen müssen zum Projekt des Abschnitts gehören."""
    from ..models import Role

    spk = None
    if speaker_id:
        spk = db.get(Speaker, speaker_id)
        if spk is None or spk.project_id != project_id:
            raise UserFacingError("Sprecher nicht gefunden.")
    if role_id:
        role = db.get(Role, role_id)
        if role is None or role.project_id != project_id:
            raise UserFacingError("Rolle nicht gefunden.")
    return spk


@router.patch("/segments/{segment_id}")
def patch_segment(segment_id: str, body: SegmentPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    seg = _editable(db, segment_id)
    _check_refs(db, _project_of(db, seg), body.speaker_id, None if body.clear_role else body.role_id)
    if body.text is not None:
        tr.edit_text(db, seg, body.text)
        _flag_clips(db, seg)
    set_role = body.role_id is not None or body.clear_role
    if body.speaker_id is not None or set_role:
        project_id = _project_of(db, seg)
        tr.record_speaker_change(db, seg)
        with asg.mode_guard(db, project_id):
            if set_role:
                seg.role_id, seg.role_manual = None if body.clear_role else body.role_id or None, True
            if body.speaker_id is not None:
                target = db.get(Speaker, idn.roots(db, project_id)[body.speaker_id])
                assert target is not None
                idn.after_change(db, project_id, idn.move_segments(db, [seg], target))
            db.flush()
    return tr.segment_to_dict(seg)


class SplitIn(BaseModel):
    char_offset: int = Field(gt=0)


@router.post("/segments/{segment_id}/split")
def split(segment_id: str, body: SplitIn, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    a, b = tr.split_segment(db, _editable(db, segment_id), body.char_offset)
    return [tr.segment_to_dict(a), tr.segment_to_dict(b)]


@router.post("/segments/{segment_id}/merge-next")
def merge(segment_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    return tr.segment_to_dict(tr.merge_with_next(db, _editable(db, segment_id)))


@router.post("/sources/{source_id}/transcript/undo")
def undo(source_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    asg.ensure_idle(db, get_source(db, source_id).project_id, [source_id])
    return tr.undo_last(db, source_id)


class BulkRoleIn(BaseModel):
    segment_ids: list[str] = Field(min_length=1, max_length=2000)
    role_id: str | None = None
    speaker_id: str | None = None


@router.post("/segments/bulk-assign")
def bulk_assign(body: BulkRoleIn, _: AuthDep, db: DB) -> dict[str, int]:
    segs = db.scalars(select(Segment).where(Segment.id.in_(body.segment_ids))).all()
    if len(segs) != len(set(body.segment_ids)):
        raise UserFacingError("Mindestens ein Abschnitt wurde nicht gefunden.", "Ansicht neu laden.")
    # Gesamte Auswahl vor dem Schreiben prüfen: ein Projekt, passende Sprecher/Rollen – sonst keine Änderung
    projects = {
        p
        for p in db.scalars(select(Source.project_id).where(Source.id.in_({s.source_id for s in segs}))).all()
    }
    if len(projects) != 1:
        raise UserFacingError("Die Auswahl umfasst Abschnitte aus mehreren Projekten.")
    project_id = next(iter(projects))
    _check_refs(db, project_id, body.speaker_id, body.role_id or None)
    if body.speaker_id is None and body.role_id is None:
        return {"updated": len(segs)}
    speaker, role = editor.Change(), editor.Change()
    if body.speaker_id:
        speaker = editor.Change("assign", body.speaker_id)
    if body.role_id is not None:
        role = editor.Change("assign", body.role_id) if body.role_id else editor.Change("clear")
    if speaker.action == role.action == "keep":
        return {"updated": len(segs)}
    # Wie im Editor: eine Aktion, ein Rückgängig-Schritt; die Rolle wird hier nur am Abschnitt vermerkt
    editor.assign(
        db, get_project(db, project_id), [s.id for s in segs], [], speaker, role, strict_links=False
    )
    return {"updated": len(segs)}


@router.post("/sources/{source_id}/transcript/approve")
def approve(source_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    src = get_source(db, source_id)
    n = db.scalar(select(func.count()).select_from(Segment).where(Segment.source_id == source_id))
    if not n:
        raise UserFacingError("Es gibt noch kein Transkript.")
    src.transcript_status = "approved"
    src.transcript_approved_at = utcnow()
    return {"ok": True, "status": src.transcript_status}


@router.post("/sources/{source_id}/transcript/reopen")
def reopen(source_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    src = get_source(db, source_id)
    if src.transcript_status == "approved":
        src.transcript_status = "ready"
        src.transcript_approved_at = None
    return {"ok": True, "status": src.transcript_status}


@router.get("/sources/{source_id}/transcript/export")
def export(source_id: str, format: str, _: AuthDep, db: DB) -> Response:
    src = get_source(db, source_id)
    names = {s.id: s.name for s in db.scalars(select(Speaker).where(Speaker.project_id == src.project_id))}
    body, media = tr.export(db, src, format, names)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in src.display_name)[:60] or "transkript"
    return Response(
        body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{safe}.{format}"'}
    )


@router.get("/sources/{source_id}/transcript/boundary-check")
def boundary_check(source_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Prüft Abschnitts- und Teilstückgrenzen auf doppelte oder fehlende Wörter."""
    segs = db.scalars(
        select(Segment).where(Segment.source_id == source_id).order_by(Segment.chapter_idx, Segment.position)
    ).all()
    issues = []
    for a, b in itertools.pairwise(segs):
        if a.chapter_idx != b.chapter_idx:
            continue
        if b.start_s < a.end_s - 0.25:
            issues.append({"segment_id": b.id, "kind": "überlappung", "at": b.start_s})
        wa = [w["w"].lower().strip(".,!?") for w in (a.words or [])][-3:]
        wb = [w["w"].lower().strip(".,!?") for w in (b.words or [])][:3]
        for n in (3, 2):
            if len(wa) >= n and wa[-n:] == wb[:n]:
                issues.append(
                    {
                        "segment_id": b.id,
                        "kind": "doppelte Wörter",
                        "at": b.start_s,
                        "words": " ".join(wb[:n]),
                    }
                )
                break
        if b.start_s - a.end_s > 8:
            issues.append(
                {
                    "segment_id": b.id,
                    "kind": "lange Lücke (fehlende Wörter?)",
                    "at": a.end_s,
                    "gap": round(b.start_s - a.end_s, 1),
                }
            )
    return {"issues": issues, "checked": len(segs)}
