"""Rückgängig für den manuellen Editor: eine Aktion = eine Operation.

Anders als der projektweite Schnappschuss in ``identities.Recorder`` hält ein Eintrag nur fest, was die
Aktion berührt: Abschnitte samt Text, Zeitleiste im betroffenen Bereich, Stimmproben, Hörproben, neu
angelegte Sprecher und Rollen, Verknüpfungen. So bleibt schnelles Arbeiten auch bei langen Folgen leicht,
und spätere, unabhängige Entscheidungen bleiben unangetastet.

Im Transkriptprotokoll (``TranscriptOp``) steht je Quelle nur ein Verweis (``op="editor"``). Beide
„Rückgängig“-Knöpfe nehmen damit dieselbe Operation zurück – nie eine Hälfte.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from .. import storage
from ..errors import Conflict
from ..models import (
    DiarizationTurn,
    Role,
    ScriptBlock,
    Segment,
    Speaker,
    SpeakerClip,
    SpeakerMatch,
    SpeakerOperation,
    SpeakerSample,
    TranscriptOp,
    VoiceConsent,
    VoiceProfile,
)
from . import identities as idn
from . import transcript as tr
from .assignments import ensure_idle

KEEP = 200
_TURN = ["id", "speaker_id", "start_s", "end_s", "manual", "uncertain"]
_SAMPLE = ["id", "source_id", "speaker_id", "start_s", "end_s", "vector", "model", "quality", "metrics"]
_SPEAKER_STATE = ["speaker_id", "speaker_manual"]
_ROLE_STATE = ["role_id", "role_manual"]
_CONTENT = ["text", "start_s", "end_s"]


def _row(x: Any, fields: list[str]) -> dict[str, Any]:
    return {f: getattr(x, f) for f in fields}


def _hit(model: Any, source_id: str, ranges: list[idn.Range]) -> Any:
    """Zeilen, die einen der Bereiche überdecken."""
    lo, hi = min(a for a, _ in ranges), max(b for _, b in ranges)
    return select(model).where(model.source_id == source_id, model.end_s > lo, model.start_s < hi)


class EditorRecord:
    """Stand vor einer Aktion; ``finish`` ergänzt das Ergebnis und schreibt die Operation."""

    def __init__(self, db: Session, project_id: str, segs: list[Segment], label: str) -> None:
        db.flush()
        self.db, self.project_id, self.label = db, project_id, label
        self.ranges: dict[str, list[idn.Range]] = defaultdict(list)
        for s in segs:
            self.ranges[s.source_id].append((s.start_s, s.end_s))
        self.before = [tr.snapshot(s) for s in segs]
        self.turns: dict[str, list[dict[str, Any]]] = {}
        self.hull: dict[str, list[idn.Range]] = {}
        self.around: dict[str, set[str]] = {}
        for sid, ranges in self.ranges.items():
            rows = [_row(t, _TURN) for t in db.scalars(_hit(DiarizationTurn, sid, ranges))]
            self.turns[sid] = rows
            self.hull[sid] = [*ranges, *((t["start_s"], t["end_s"]) for t in rows)]
            # Nachbareinträge, die die Aktion nicht verändert
            near = {t.id for t in db.scalars(_hit(DiarizationTurn, sid, self.hull[sid]))}
            self.around[sid] = near - {t["id"] for t in rows}
        self.samples = [
            _row(x, _SAMPLE)
            for sid, r in self.ranges.items()
            for x in db.scalars(_hit(SpeakerSample, sid, r))
        ]
        self.clips = {
            c.id: [c.speaker_id, list(c.warnings or [])]
            for sid, r in self.ranges.items()
            for c in db.scalars(_hit(SpeakerClip, sid, r))
        }
        self.links = self._links()

    def _links(self) -> dict[str, list[str]]:
        q = select(Role.id, Role.speaker_ids).where(Role.project_id == self.project_id)
        return {i: list(s or []) for i, s in self.db.execute(q)}

    def finish(
        self,
        pieces: dict[str, list[str]],
        speaker: Speaker | None = None,
        role: Role | None = None,
    ) -> SpeakerOperation:
        """``pieces``: je geteiltem Abschnitt alle Teilstücke; ``speaker``/``role``: neu angelegt."""
        db = self.db
        db.flush()
        ids = {s["id"] for s in self.before} | {x for p in pieces.values() for x in p}
        after = {
            s.id: _row(s, _SPEAKER_STATE + _ROLE_STATE + _CONTENT)
            for s in db.scalars(select(Segment).where(Segment.id.in_(ids)))
        }
        turns = {}
        for sid, rows in self.turns.items():
            now = db.scalars(_hit(DiarizationTurn, sid, self.hull[sid]))
            turns[sid] = [rows, [_row(t, _TURN) for t in now if t.id not in self.around[sid]]]
        links = self._links()
        kept = {x.id: x.speaker_id for x in self._present(SpeakerSample, [s["id"] for s in self.samples])}
        samples = [
            [s if s["id"] not in kept else {"id": s["id"], "speaker_id": s["speaker_id"]}, kept.get(s["id"])]
            for s in self.samples
            if kept.get(s["id"]) != s["speaker_id"]
        ]
        clips = {
            c.id: [self.clips[c.id], [c.speaker_id, list(c.warnings or [])]]
            for c in self._present(SpeakerClip, list(self.clips))
            if self.clips[c.id] != [c.speaker_id, list(c.warnings or [])]
        }
        op = SpeakerOperation(
            project_id=self.project_id,
            kind="editor",
            label=self.label[:300],
            snapshot={
                "sources": sorted(self.ranges),
                "ranges": {k: [list(x) for x in v] for k, v in self.ranges.items()},
                "segments": self.before,
                "pieces": pieces,
                "after": after,
                "turns": turns,
                "samples": samples,
                "clips": clips,
                "links": {
                    k: [self.links.get(k, []), v] for k, v in links.items() if v != self.links.get(k, [])
                },
                "speaker": speaker.id if speaker else None,
                "role": role.id if role else None,
            },
        )
        db.add(op)
        db.flush()
        for sid in sorted(self.ranges):
            db.add(TranscriptOp(source_id=sid, op="editor", before=[], after_ids=[op.id]))
        db.flush()
        _trim(db, self.project_id)
        return op

    def _present(self, model: Any, ids: list[str]) -> list[Any]:
        return list(self.db.scalars(select(model).where(model.id.in_(ids or [""]))).all())


def _trim(db: Session, project_id: str) -> None:
    """Begrenzt den Verlauf. Ältere Textschritte derselben Quelle würden die Zuordnung überschreiben."""
    old = db.scalars(
        select(SpeakerOperation)
        .where(SpeakerOperation.project_id == project_id, SpeakerOperation.kind == "editor")
        .order_by(SpeakerOperation.created_at.desc())
        .offset(KEEP)
    ).all()
    for op in old:
        for m in _markers(db, op):
            db.execute(
                delete(TranscriptOp).where(
                    TranscriptOp.source_id == m.source_id, TranscriptOp.created_at <= m.created_at
                )
            )
        db.delete(op)
    db.flush()


def _markers(db: Session, op: SpeakerOperation) -> list[TranscriptOp]:
    rows = db.scalars(
        select(TranscriptOp).where(
            TranscriptOp.source_id.in_(op.snapshot["sources"]), TranscriptOp.op == "editor"
        )
    )
    return [m for m in rows if m.after_ids == [op.id]]


def forget_source(db: Session, project_id: str, source_id: str) -> None:
    """Abschnitte werden ersetzt oder gelöscht: Schritte dieser Quelle sind nicht mehr umkehrbar."""
    for op in db.scalars(
        select(SpeakerOperation).where(
            SpeakerOperation.project_id == project_id, SpeakerOperation.kind == "editor"
        )
    ).all():
        if source_id in op.snapshot["sources"]:
            for m in _markers(db, op):
                db.delete(m)
            db.delete(op)
    db.flush()


# ---------------------------------------------------------------------------
# Zurücknehmen
# ---------------------------------------------------------------------------
def _blocked(why: str, hint: str) -> Conflict:
    return Conflict(f"Rückgängig ist nicht möglich: {why}", hint)


def undo_marker(db: Session, marker: TranscriptOp) -> None:
    """„Rückgängig“ aus Schritt 2: dieselbe Operation, sofern in Schritt 3 nichts Neueres darauf aufbaut."""
    op = db.get(SpeakerOperation, (marker.after_ids or [""])[0])
    if op is None:  # Verweis ohne Operation (aus einer Sicherung): nichts mehr zurückzunehmen
        db.delete(marker)
        db.flush()
        return
    for later in db.scalars(
        select(SpeakerOperation).where(
            SpeakerOperation.project_id == op.project_id, SpeakerOperation.created_at > op.created_at
        )
    ):
        snap = later.snapshot
        touched = snap["sources"] if later.kind == "editor" else snap.get("turns", {})
        if set(touched) & set(op.snapshot["sources"]):
            raise _blocked(
                f"Danach wurde in Schritt 3 noch „{later.label}“ ausgeführt.",
                "Nimm die Schritte in Schritt 3 „Sprecher“ der Reihe nach zurück.",
            )
    undo(db, op)


def undo(db: Session, op: SpeakerOperation) -> SpeakerOperation:
    """Setzt eine Editor-Aktion vollständig zurück oder meldet, warum das nicht sicher möglich ist."""
    snap, pid = op.snapshot, op.project_id
    ensure_idle(db, pid, snap["sources"])
    root = idn.roots(db, pid)
    roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == pid))}
    gone = {snap["speaker"]} - {None}

    def alive(speaker_id: str | None) -> str | None:
        sid = root.get(speaker_id or "")
        return None if sid in gone else sid

    after: dict[str, dict[str, Any]] = snap["after"]
    now = {s.id: s for s in db.scalars(select(Segment).where(Segment.id.in_(list(after)))).all()}
    if len(now) < len(after):
        raise _blocked(
            "Die Abschnitte wurden seither im Transkript zusammengefügt oder geteilt.",
            "Nimm zuerst diese Änderung in Schritt 2 „Transkript“ zurück.",
        )

    # 1. Abschnitte: Teilungen zusammenfügen, Zuordnungen nur zurücksetzen, wo seither nichts geschah
    restored: list[Segment] = []
    chapters = set()
    for was in snap["segments"]:
        seg, pieces = now[was["id"]], snap["pieces"].get(was["id"])
        fields = tr.snapshot_fields(was)
        if pieces:
            if any(_row(now[i], list(after[i])) != after[i] for i in pieces):
                raise _blocked(
                    "Ein geteilter Abschnitt wurde danach geändert.",
                    "Nimm zuerst die spätere Änderung zurück (Text in Schritt 2) oder korrigiere von Hand.",
                )
            for i in pieces:
                if i != seg.id:
                    db.delete(now[i])
            for k, v in fields.items():
                setattr(seg, k, v)
            chapters.add((seg.source_id, seg.chapter_idx))
        else:
            state = after[seg.id]
            if _row(seg, _SPEAKER_STATE) == {k: state[k] for k in _SPEAKER_STATE}:
                for k in (*_SPEAKER_STATE, "speaker_ambiguous", "speaker_overlap"):
                    setattr(seg, k, fields[k])
            elif seg.speaker_id in gone:
                raise _still_used("Sprecher")
            if _row(seg, _ROLE_STATE) == {k: state[k] for k in _ROLE_STATE}:
                seg.role_id, seg.role_manual = fields["role_id"], fields["role_manual"]
        # Verweise können seither zusammengeführt oder gelöscht worden sein
        if seg.speaker_id:
            seg.speaker_id = alive(seg.speaker_id)
            seg.speaker_manual = seg.speaker_manual and seg.speaker_id is not None
        if seg.role_id not in roles:
            seg.role_id, seg.role_manual = None, seg.role_manual and seg.role_id is None
        restored.append(seg)
    db.flush()
    for source_id, chapter in chapters:
        tr.renumber(db, source_id, chapter)

    # 2. Zeitleiste
    for source_id, (before, result) in snap["turns"].items():
        _restore_turns(db, source_id, snap["ranges"][source_id], before, result, alive)

    # 3. Verknüpfungen, Stimmproben, Hörproben
    for rid, (old, new) in snap["links"].items():
        r = roles.get(rid)
        if r is not None and rid != snap["role"] and list(r.speaker_ids or []) == new:
            r.speaker_ids = [x for x in old if alive(x)]
    for old, owner in snap["samples"]:
        smp = db.get(SpeakerSample, old["id"])
        sid = alive(old["speaker_id"])
        if smp is None and owner is None and sid and "vector" in old:
            db.add(SpeakerSample(**{**old, "speaker_id": sid}, project_id=pid))
        elif smp is not None and smp.speaker_id == owner and sid:
            smp.speaker_id = sid
    for cid, (old, new) in snap["clips"].items():
        clip = db.get(SpeakerClip, cid)
        if clip is not None and [clip.speaker_id, list(clip.warnings or [])] == new and alive(old[0]):
            clip.speaker_id, clip.warnings = str(alive(old[0])), old[1]
    db.flush()

    # 4. Neu Angelegtes entfernen, sofern nichts anderes darauf verweist
    if snap["role"] in roles:
        _drop_role(db, roles[snap["role"]])
    if snap["speaker"] and (s := db.get(Speaker, snap["speaker"])) is not None:
        _drop_speaker(db, s)

    markers = _markers(db, op)
    _patch_later(db, markers, after, {s.id: s for s in restored})
    for m in markers:
        db.delete(m)
    db.delete(op)
    db.flush()
    db.expire_all()
    idn.after_change(db, pid)
    return op


def _still_used(what: str) -> Conflict:
    return _blocked(
        f"Der dabei angelegte {what} wird inzwischen an anderer Stelle verwendet."
        if what == "Sprecher"
        else "Die dabei angelegte Rolle wird inzwischen an anderer Stelle verwendet.",
        "Es wurde nichts geändert. Korrigiere die Zuordnung im Editor von Hand.",
    )


def _drop_role(db: Session, r: Role) -> None:
    used = r.voice_id or any(
        db.scalar(select(m.id).where(m.role_id == r.id).limit(1))
        for m in (Segment, ScriptBlock, VoiceProfile)
    )
    if used:
        raise _still_used("Rolle")
    db.delete(r)
    db.flush()


def _drop_speaker(db: Session, s: Speaker) -> None:
    used = (
        db.scalar(select(Segment.id).where(Segment.speaker_id == s.id).limit(1))
        or db.scalar(select(VoiceConsent.id).where(VoiceConsent.speaker_id == s.id).limit(1))
        or db.scalar(select(Speaker.id).where(Speaker.merged_into_id == s.id).limit(1))
        or any(
            s.id in (ids or [])
            for ids in db.scalars(select(Role.speaker_ids).where(Role.project_id == s.project_id))
        )
    )
    clips = db.scalars(select(SpeakerClip).where(SpeakerClip.speaker_id == s.id)).all()
    if used or any(c.manual or c.favorite for c in clips):
        raise _still_used("Sprecher")
    for c in clips:
        storage.resolve(c.path).unlink(missing_ok=True) if c.path else None
        db.delete(c)
    db.execute(delete(DiarizationTurn).where(DiarizationTurn.speaker_id == s.id))
    db.execute(delete(SpeakerSample).where(SpeakerSample.speaker_id == s.id))
    db.execute(
        delete(SpeakerMatch).where(or_(SpeakerMatch.speaker_a_id == s.id, SpeakerMatch.speaker_b_id == s.id))
    )
    db.delete(s)
    db.flush()


def _restore_turns(
    db: Session,
    source_id: str,
    ranges: list[list[float]],
    before: list[dict[str, Any]],
    result: list[dict[str, Any]],
    alive: Any,
) -> None:
    rows = {
        t.id: t
        for t in db.scalars(
            select(DiarizationTurn).where(DiarizationTurn.id.in_([t["id"] for t in result] or [""]))
        )
    }
    if len(rows) == len(result) and all(_row(rows[t["id"]], _TURN) == t for t in result):
        for row in rows.values():
            db.delete(row)
        db.flush()
        for t in before:
            if sid := alive(t["speaker_id"]):
                db.add(DiarizationTurn(source_id=source_id, **{**t, "speaker_id": sid}))
    else:  # seither geändert: nur die Bereiche dieser Aktion zurücksetzen
        spans = [(a, b) for a, b in ranges]
        idn.claim_ranges(db, source_id, None, spans)
        for t in before:
            sid = alive(t["speaker_id"])
            for a, b in spans:
                x, y = max(a, t["start_s"]), min(b, t["end_s"])
                if sid and y > x:
                    db.add(
                        DiarizationTurn(
                            source_id=source_id,
                            speaker_id=sid,
                            start_s=x,
                            end_s=y,
                            manual=t["manual"],
                            uncertain=t["uncertain"],
                        )
                    )
    db.flush()


def _patch_later(
    db: Session, markers: list[TranscriptOp], after: dict[str, Any], segs: dict[str, Segment]
) -> None:
    """Spätere Textschritte sollen die zurückgenommene Zuordnung nicht wieder hervorholen."""
    for m in markers:
        for t in db.scalars(
            select(TranscriptOp).where(
                TranscriptOp.source_id == m.source_id,
                TranscriptOp.created_at > m.created_at,
                TranscriptOp.op != "editor",
            )
        ).all():
            out = []
            for old in t.before:
                snap, seg, state = dict(old), segs.get(old["id"]), after.get(old["id"])
                if seg is not None and state is not None:
                    for keys in (_SPEAKER_STATE, _ROLE_STATE):
                        if all(snap.get(k) == state[k] for k in keys):
                            snap.update(_row(seg, keys))
                out.append(snap)
            t.before = out
