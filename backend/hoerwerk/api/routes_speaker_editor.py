"""Schritt 3: manueller Editor – Stand je Folge, Zuordnung in einem Schritt, Modus 1:1 oder getrennt."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from ..errors import UserFacingError
from ..events import project_changed
from ..models import Project, Segment, Source, SpeakerOperation, utcnow
from ..services import assignments as asg
from ..services import identities as idn
from ..services import speaker_editor as editor
from ..services.purpose import source_allows
from ..services.review import timeline_segment
from ..services.transcript import reliable_words
from .deps import DB, AuthDep, get_project
from .routes_sources import get_source

router = APIRouter(prefix="/api", tags=["Sprecher"])

WORD_WINDOW_S = 900.0


class SpeakerChange(BaseModel):
    """``keep`` lässt die Zuordnung unverändert, ``clear`` entfernt sie ausdrücklich."""

    action: Literal["keep", "assign", "create", "clear"] = "keep"
    id: str | None = Field(default=None, max_length=32)
    name: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _complete(self) -> SpeakerChange:
        if (self.action == "assign") != bool(self.id):
            raise ValueError("„id“ gehört genau zu „assign“")
        if (self.action == "create") != bool((self.name or "").strip()):
            raise ValueError("„name“ gehört genau zu „create“")
        return self


class RoleChange(SpeakerChange):
    kind: Literal["character", "narrator"] = "character"


class PartIn(BaseModel):
    """Teil eines Abschnitts: Zeichenpositionen im Text; Zeiten bestätigen die Schnittstellen."""

    segment_id: str = Field(max_length=32)
    from_char: int | None = Field(default=None, ge=0)
    to_char: int | None = Field(default=None, ge=0)
    from_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    to_time: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class AssignIn(BaseModel):
    source_id: str = Field(max_length=32)
    expected_revision: str = Field(min_length=1, max_length=64)
    segment_ids: list[str] = Field(default_factory=list, max_length=2000)
    parts: list[PartIn] = Field(default_factory=list, max_length=100)
    speaker: SpeakerChange = Field(default_factory=SpeakerChange)
    role: RoleChange = Field(default_factory=RoleChange)
    link_speaker_to_role: bool = False


def undo_info(op: SpeakerOperation | None) -> dict[str, Any] | None:
    if op is None:
        return None
    return {"id": op.id, "kind": op.kind, "label": op.label, "at": op.created_at.isoformat()}


@router.get("/projects/{project_id}/speaker-editor")
def overview(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Alle Quellen in Folgenreihenfolge mit Fortschritt, Sperrgrund und Abschlussprüfung."""
    p = get_project(db, project_id)
    rows = db.scalars(select(Source).where(Source.project_id == project_id).order_by(Source.sort_order)).all()
    busy = asg.busy_sources(db, project_id)
    counts = asg.progress(db, project_id, [s.id for s in rows])
    return {
        "mode": asg.mode_of(p),
        "mode_chosen": p.speaker_mode is not None,
        "conflicts": asg.one_to_one_conflicts(db, project_id),
        "sources": [
            {
                "id": s.id,
                "name": s.display_name,
                "duration": s.duration_s,
                "blocked": _blocked(s),
                "busy": busy.get(s.id),
                "analyzed": s.diarization_status == "done",
                "progress": counts[s.id],
            }
            for s in rows
        ],
        "confirmation": {
            **asg.confirmation_check(db, p),
            "confirmed_at": p.speakers_confirmed_at.isoformat() if p.speakers_confirmed_at else None,
            "stale": asg.confirmation_stale(db, p),
        },
        "undo": undo_info(idn.last_operation(db, project_id)),
    }


def _blocked(s: Source) -> str | None:
    """Warum eine Quelle nicht bearbeitet werden kann: rights | unused | transcript."""
    if s.rights_confirmed_at is None:
        return "rights"
    if not source_allows(s, "process"):
        return "unused"
    return None if s.transcript_status in asg.TRANSCRIBED else "transcript"


@router.post("/projects/{project_id}/speaker-editor/assign")
def assign(project_id: str, body: AssignIn, _: AuthDep, db: DB) -> dict[str, Any]:
    p = get_project(db, project_id)
    editor.require_in_project(get_source(db, body.source_id), project_id)
    res = editor.assign(
        db,
        p,
        body.segment_ids,
        [editor.Part(**x.model_dump()) for x in body.parts],
        editor.Change(**body.speaker.model_dump()),
        editor.Change(**body.role.model_dump()),
        link=body.link_speaker_to_role,
        source_id=body.source_id,
        expected_revision=body.expected_revision,
    )
    p.last_step = max(p.last_step, 3)
    p.updated_at = utcnow()
    project_changed(db, project_id, "speakers")
    return {
        "revision": asg.revision(db, body.source_id),
        "segment_ids": [s.id for s in res.segments],
        "segments": [editor_segment(s) for s in res.changed],
        "created_speaker_id": res.created_speaker.id if res.created_speaker else None,
        "created_role_id": res.created_role.id if res.created_role else None,
        "linked": [{"speaker_id": a, "role_id": b} for a, b in res.linked],
        "progress": asg.progress(db, project_id, [body.source_id])[body.source_id],
        "undo": undo_info(res.op),
    }


def editor_segment(s: Segment) -> dict[str, Any]:
    return timeline_segment(s, s.speaker_id, detail=True)


class ModeIn(BaseModel):
    mode: Literal["one_to_one", "separate"]


@router.put("/projects/{project_id}/speaker-editor/mode")
def set_mode(project_id: str, body: ModeIn, _: AuthDep, db: DB) -> dict[str, Any]:
    p = db.scalar(select(Project).where(Project.id == get_project(db, project_id).id).with_for_update())
    assert p is not None
    editor.set_mode(db, p, body.mode)
    project_changed(db, project_id, "speakers")
    return {"mode": asg.mode_of(p), "mode_chosen": True}


@router.get("/sources/{source_id}/speaker-timeline/words")
def words(source_id: str, start: float, end: float, _: AuthDep, db: DB) -> dict[str, Any]:
    """Wortzeiten eines Ausschnitts (höchstens 15 Minuten) – für Wortgrenzen und die Wortansicht."""
    src = get_source(db, source_id)
    if not 0 <= start < end or end - start > WORD_WINDOW_S:
        raise UserFacingError("Ungültiger Zeitbereich (höchstens 15 Minuten).")
    rows = db.scalars(
        select(Segment)
        .where(Segment.source_id == src.id, Segment.end_s > start, Segment.start_s < end)
        .order_by(Segment.start_s)
    )
    out = {}
    for s in rows:
        spans = reliable_words(s)
        if spans is not None:
            out[s.id] = [
                [w["w"].strip(), w["s"], w["e"], a, b] for w, (a, b) in zip(s.words, spans, strict=True)
            ]
    return {"source_id": src.id, "words": out}
