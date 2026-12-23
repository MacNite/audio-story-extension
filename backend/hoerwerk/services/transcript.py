"""Transkript-Logik: Teilstücke planen, Nähte ohne doppelte/fehlende Wörter zusammenfügen,
Sätze bilden, Unsicherheiten markieren, Bearbeiten mit Rückgängig und Exporte."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..errors import NotFound, UserFacingError
from ..models import Segment, Source, SourceChapter, TranscriptOp

UNCERTAIN_PROB = 0.5
SENTENCE_END = re.compile(r"[.!?…]+[\"'»«“”)]*$")


# ---------------------------------------------------------------------------
# Teilstücke
# ---------------------------------------------------------------------------
@dataclass
class ChunkPlan:
    chapter_idx: int
    chunk_idx: int
    start: float
    end: float


def plan_chunks(
    chapters: list[tuple[int, float, float]], chunk_s: float, overlap_s: float
) -> list[ChunkPlan]:
    """Teilt jedes Kapitel in überlappende Teilstücke. Kapitelgrenzen werden nie überschritten."""
    plans: list[ChunkPlan] = []
    for idx, start, end in chapters:
        t = start
        k = 0
        while True:
            c_end = min(end, t + chunk_s)
            plans.append(ChunkPlan(idx, k, t, c_end))
            if c_end >= end - 1e-6:
                break
            t = c_end - overlap_s
            k += 1
    return plans


def _norm(w: str) -> str:
    w = unicodedata.normalize("NFKC", w).lower()
    return re.sub(r"[^\w]", "", w)


def stitch_chunks(chunks: list[tuple[float, float, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    """Fügt überlappende Teilstücke zusammen.

    Für jede Naht wird im Überlappungsbereich ein Ankerwort gesucht (gleicher Text, ähnliche Zeit),
    das in beiden Teilstücken vorkommt. Bis einschließlich Anker gilt das vordere Teilstück, danach
    das hintere. Ohne Anker wird an der Überlappungsmitte geschnitten und an der Naht doppelter Text
    entfernt. So entstehen weder doppelte noch fehlende Wörter.
    """
    if not chunks:
        return []
    chunks = sorted(chunks, key=lambda c: c[0])
    result: list[dict[str, Any]] = list(chunks[0][2])
    for i in range(1, len(chunks)):
        _prev_start, prev_end, _ = chunks[i - 1]
        start, _end, words = chunks[i]
        ov_a, ov_b = start, prev_end
        if ov_b <= ov_a:  # keine Überlappung (z. B. neues Kapitel)
            result.extend(words)
            continue
        mid = (ov_a + ov_b) / 2
        a_win = [(j, w) for j, w in enumerate(result) if w["e"] > ov_a]
        b_win = [(j, w) for j, w in enumerate(words) if w["s"] < ov_b]
        best: tuple[float, int, int] | None = None
        for ja, wa in a_win:
            na = _norm(wa["w"])
            if not na:
                continue
            for jb, wb in b_win:
                if _norm(wb["w"]) == na and abs(wa["s"] - wb["s"]) < 0.6:
                    # Bevorzugt Anker nahe der Mitte, mit bestätigendem Folgewort
                    score = abs((wa["s"] + wb["s"]) / 2 - mid)
                    nxt_a = result[ja + 1]["w"] if ja + 1 < len(result) else None
                    nxt_b = words[jb + 1]["w"] if jb + 1 < len(words) else None
                    if nxt_a is not None and nxt_b is not None and _norm(nxt_a) != _norm(nxt_b):
                        score += 5
                    if best is None or score < best[0]:
                        best = (score, ja, jb)
        if best is not None and best[0] < 5:
            _, ja, jb = best
            result = result[: ja + 1] + words[jb + 1 :]
            continue
        head = [w for w in result if (w["s"] + w["e"]) / 2 < mid]
        tail = [w for w in words if (w["s"] + w["e"]) / 2 >= mid]
        # Naht-Dubletten entfernen (bis zu 3 Wörter)
        for n in (3, 2, 1):
            if (
                len(head) >= n
                and len(tail) >= n
                and [_norm(w["w"]) for w in head[-n:]] == [_norm(w["w"]) for w in tail[:n]]
                and abs(head[-n]["s"] - tail[0]["s"]) < 1.0
            ):
                tail = tail[n:]
                break
        result = head + tail
    return result


# ---------------------------------------------------------------------------
# Satzbildung
# ---------------------------------------------------------------------------
def words_to_segments(
    words: list[dict[str, Any]], max_words: int = 60, max_pause: float = 1.2, max_len_s: float = 30.0
) -> list[dict[str, Any]]:
    segs: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []

    def flush() -> None:
        if not cur:
            return
        text = join_words([w["w"] for w in cur])
        uncertain = any(w.get("p", 1) < UNCERTAIN_PROB for w in cur)
        segs.append(
            {
                "start": cur[0]["s"],
                "end": cur[-1]["e"],
                "text": text,
                "words": list(cur),
                "uncertain": uncertain,
            }
        )
        cur.clear()

    for w in words:
        if cur and (
            w["s"] - cur[-1]["e"] > max_pause or len(cur) >= max_words or w["e"] - cur[0]["s"] > max_len_s
        ):
            flush()
        cur.append(w)
        if SENTENCE_END.search(w["w"]):
            flush()
    flush()
    return segs


def join_words(tokens: list[str]) -> str:
    text = " ".join(t.strip() for t in tokens if t.strip())
    return re.sub(r"\s+([,.;:!?…])", r"\1", text)


# ---------------------------------------------------------------------------
# Lesen/Schreiben
# ---------------------------------------------------------------------------
def segment_to_dict(s: Segment) -> dict[str, Any]:
    return {
        "id": s.id,
        "source_id": s.source_id,
        "chapter_idx": s.chapter_idx,
        "position": s.position,
        "start": s.start_s,
        "end": s.end_s,
        "text": s.text,
        "words": s.words or [],
        "uncertain": s.uncertain,
        "edited": s.edited,
        "speaker_id": s.speaker_id,
        "role_id": s.role_id,
        "speaker_overlap": s.speaker_overlap,
        "speaker_ambiguous": s.speaker_ambiguous,
        "speaker_manual": s.speaker_manual,
    }


def _snapshot(s: Segment) -> dict[str, Any]:
    d = segment_to_dict(s)
    d["start_s"], d["end_s"] = d.pop("start"), d.pop("end")
    return d


def _restore(db: Session, snap: dict[str, Any]) -> None:
    fields = {k: v for k, v in snap.items() if k in Segment.__table__.columns}
    db.add(Segment(**fields))


def _bump(db: Session, source_id: str) -> None:
    src = db.get(Source, source_id)
    if src:
        src.transcript_rev += 1
        if src.transcript_status == "approved":
            src.transcript_status = "ready"
            src.transcript_approved_at = None


def get_segment(db: Session, segment_id: str) -> Segment:
    seg = db.get(Segment, segment_id)
    if seg is None:
        raise NotFound("Abschnitt")
    return seg


def _record(db: Session, source_id: str, op: str, before: list[Segment], after_ids: list[str]) -> None:
    db.add(
        TranscriptOp(source_id=source_id, op=op, before=[_snapshot(s) for s in before], after_ids=after_ids)
    )


def edit_text(db: Session, seg: Segment, text: str) -> Segment:
    text = text.strip()
    if not text:
        raise UserFacingError(
            "Der Text darf nicht leer sein. Nutze „Zusammenfügen“, um Abschnitte zu entfernen."
        )
    if text == seg.text:
        return seg
    _record(db, seg.source_id, "edit", [seg], [seg.id])
    seg.text = text
    seg.edited = True
    seg.uncertain = False
    _bump(db, seg.source_id)
    return seg


def _renumber(db: Session, source_id: str, chapter_idx: int) -> None:
    segs = db.scalars(
        select(Segment)
        .where(Segment.source_id == source_id, Segment.chapter_idx == chapter_idx)
        .order_by(Segment.position, Segment.start_s)
    ).all()
    for i, s in enumerate(segs):
        s.position = i * 10


def split_segment(db: Session, seg: Segment, char_offset: int) -> tuple[Segment, Segment]:
    text = seg.text
    if not 0 < char_offset < len(text):
        raise UserFacingError("Bitte innerhalb des Textes teilen.")
    left_text, right_text = text[:char_offset].strip(), text[char_offset:].strip()
    if not left_text or not right_text:
        raise UserFacingError("Beide Teile müssen Text enthalten.")
    words = seg.words or []
    # Zeitpunkt der Teilung: über Wortpositionen (unbearbeitet) oder anteilig
    split_t = seg.start_s + (seg.end_s - seg.start_s) * (char_offset / max(1, len(text)))
    left_words: list[Any] = []
    right_words: list[Any] = []
    if words and not seg.edited:
        pos = 0
        for w in words:
            pos += len(w["w"]) + 1
            (left_words if pos <= char_offset + 1 else right_words).append(w)
        if left_words and right_words:
            split_t = (left_words[-1]["e"] + right_words[0]["s"]) / 2
    _record(db, seg.source_id, "split", [seg], [])
    right = Segment(
        source_id=seg.source_id,
        chapter_idx=seg.chapter_idx,
        position=seg.position + 5,
        start_s=split_t,
        end_s=seg.end_s,
        text=right_text,
        words=right_words,
        uncertain=any(w.get("p", 1) < UNCERTAIN_PROB for w in right_words),
        edited=seg.edited,
        speaker_id=seg.speaker_id,
        role_id=seg.role_id,
        speaker_manual=seg.speaker_manual,
    )
    seg.text, seg.end_s, seg.words = left_text, split_t, left_words
    seg.uncertain = any(w.get("p", 1) < UNCERTAIN_PROB for w in left_words)
    db.add(right)
    db.flush()
    op = db.scalars(
        select(TranscriptOp)
        .where(TranscriptOp.source_id == seg.source_id)
        .order_by(TranscriptOp.created_at.desc())
    ).first()
    if op:
        op.after_ids = [seg.id, right.id]
    _renumber(db, seg.source_id, seg.chapter_idx)
    _bump(db, seg.source_id)
    return seg, right


def merge_with_next(db: Session, seg: Segment) -> Segment:
    nxt = db.scalars(
        select(Segment)
        .where(
            Segment.source_id == seg.source_id,
            Segment.chapter_idx == seg.chapter_idx,
            Segment.position > seg.position,
        )
        .order_by(Segment.position)
    ).first()
    if nxt is None:
        raise UserFacingError("Es gibt keinen folgenden Abschnitt in diesem Kapitel.")
    _record(db, seg.source_id, "merge", [seg, nxt], [seg.id])
    seg.text = join_words([seg.text, nxt.text])
    seg.end_s = nxt.end_s
    seg.words = [*(seg.words or []), *(nxt.words or [])]
    seg.edited = seg.edited or nxt.edited
    seg.uncertain = seg.uncertain or nxt.uncertain
    if seg.speaker_id != nxt.speaker_id:
        seg.speaker_ambiguous = True
    db.delete(nxt)
    db.flush()
    _renumber(db, seg.source_id, seg.chapter_idx)
    _bump(db, seg.source_id)
    return seg


def record_speaker_change(db: Session, seg: Segment) -> None:
    _record(db, seg.source_id, "speaker", [seg], [seg.id])


def undo_last(db: Session, source_id: str) -> dict[str, Any]:
    op = db.scalars(
        select(TranscriptOp)
        .where(TranscriptOp.source_id == source_id)
        .order_by(TranscriptOp.created_at.desc())
    ).first()
    if op is None:
        raise UserFacingError("Es gibt nichts rückgängig zu machen.")
    ids = set(op.after_ids or []) | {b["id"] for b in op.before}
    db.execute(delete(Segment).where(Segment.id.in_(ids)))
    db.flush()
    chapters = set()
    for snap in op.before:
        _restore(db, snap)
        chapters.add(snap["chapter_idx"])
    db.delete(op)
    db.flush()
    for ch in chapters:
        _renumber(db, source_id, ch)
    if op.op == "speaker":  # Sprecherzeitleiste folgt der zurückgenommenen Zuordnung
        from . import identities as idn

        idn.sync_segments(db, source_id, [b["id"] for b in op.before])
    _bump(db, source_id)
    return {"undone": op.op}


def ops_count(db: Session, source_id: str) -> int:
    return int(
        db.scalar(select(func.count()).select_from(TranscriptOp).where(TranscriptOp.source_id == source_id))
        or 0
    )


# ---------------------------------------------------------------------------
# Exporte
# ---------------------------------------------------------------------------
def _fmt_srt(t: float) -> str:
    ms = round(t * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def _fmt_clock(t: float) -> str:
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02}"


def export(db: Session, source: Source, fmt: str, speaker_names: dict[str, str]) -> tuple[str, str]:
    segs = db.scalars(
        select(Segment).where(Segment.source_id == source.id).order_by(Segment.chapter_idx, Segment.position)
    ).all()
    chapters = {
        c.idx: c.title for c in db.scalars(select(SourceChapter).where(SourceChapter.source_id == source.id))
    }
    if fmt == "txt":
        lines: list[str] = [source.display_name, ""]
        cur = None
        for s in segs:
            if s.chapter_idx != cur:
                cur = s.chapter_idx
                lines += ["", f"## {chapters.get(cur, f'Kapitel {cur + 1}')}", ""]
            who = speaker_names.get(s.speaker_id or "", "")
            lines.append(f"[{_fmt_clock(s.start_s)}] {who + ': ' if who else ''}{s.text}")
        return "\n".join(lines) + "\n", "text/plain; charset=utf-8"
    if fmt == "srt":
        out = []
        for i, s in enumerate(segs, 1):
            who = speaker_names.get(s.speaker_id or "", "")
            out.append(
                f"{i}\n{_fmt_srt(s.start_s)} --> {_fmt_srt(s.end_s)}\n{(who + ': ') if who else ''}{s.text}\n"
            )
        return "\n".join(out), "application/x-subrip; charset=utf-8"
    if fmt == "json":
        data = {
            "source": {
                "id": source.id,
                "name": source.display_name,
                "sha256": source.sha256,
                "duration": source.duration_s,
            },
            "chapters": [{"idx": k, "title": v} for k, v in sorted(chapters.items())],
            "segments": [
                {**segment_to_dict(s), "speaker": speaker_names.get(s.speaker_id or "")} for s in segs
            ],
        }
        return json.dumps(data, ensure_ascii=False, indent=1), "application/json; charset=utf-8"
    raise UserFacingError("Unbekanntes Exportformat (txt, srt oder json).")
