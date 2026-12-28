"""Transkript-Logik: Teilstücke planen, Nähte ohne doppelte/fehlende Wörter zusammenfügen,
Sätze bilden, Unsicherheiten markieren, Bearbeiten mit Rückgängig und Exporte."""

from __future__ import annotations

import itertools
import json
import math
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
        "role_manual": s.role_manual,
    }


def snapshot(s: Segment) -> dict[str, Any]:
    d = segment_to_dict(s)
    d["start_s"], d["end_s"] = d.pop("start"), d.pop("end")
    return d


def snapshot_fields(snap: dict[str, Any]) -> dict[str, Any]:
    fields = {k: v for k, v in snap.items() if k in Segment.__table__.columns}
    # Schnappschüsse vor Revision 0008 kennen die Kennung nicht: Rollen setzte damals nur der Nutzer
    fields.setdefault("role_manual", bool(fields.get("role_id")))
    return fields


def _restore(db: Session, snap: dict[str, Any]) -> None:
    db.add(Segment(**snapshot_fields(snap)))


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


def _record(
    db: Session, source_id: str, op: str, before: list[Segment], after_ids: list[str]
) -> TranscriptOp:
    row = TranscriptOp(source_id=source_id, op=op, before=[snapshot(s) for s in before], after_ids=after_ids)
    db.add(row)
    return row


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


def renumber(db: Session, source_id: str, chapter_idx: int) -> None:
    segs = db.scalars(
        select(Segment)
        .where(Segment.source_id == source_id, Segment.chapter_idx == chapter_idx)
        .order_by(Segment.position, Segment.start_s)
    ).all()
    for i, s in enumerate(segs):
        s.position = i * 10


def word_spans(text: str, words: list[Any]) -> list[tuple[int, int]] | None:
    """Zeichenbereiche der Wörter im Text; ``None``, wenn Text und Wortliste nicht zusammenpassen."""
    out, pos = [], 0
    for w in words:
        token = str(w.get("w", "")).strip()
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if not token or not text.startswith(token, pos):
            return None
        out.append((pos, pos + len(token)))
        pos += len(token)
    return None if not out or text[pos:].strip() else out


def reliable_words(seg: Segment) -> list[tuple[int, int]] | None:
    """Wortbereiche, wenn die Wortzeiten zum Text gehören – nach Textkorrekturen tun sie das nicht mehr."""
    words = seg.words or []
    if seg.edited or not words:
        return None
    times = [t for w in words for t in (float(w["s"]), float(w["e"]))]
    if any(b < a - 0.05 for a, b in itertools.pairwise(times)):
        return None
    if times[0] < seg.start_s - 0.05 or times[-1] > seg.end_s + 0.05:
        return None
    return word_spans(seg.text, words)


MIN_PIECE_S = 0.02


def cut_time(seg: Segment, char_offset: int, at: float | None) -> float:
    """Prüft eine Schnittstelle und liefert ihren Zeitpunkt.

    Mit zuverlässigen Wortzeiten liegt der Schnitt zwischen den beiden Nachbarwörtern. Sonst muss die Zeit
    ausdrücklich bestätigt sein – sie wird nie geschätzt.
    """
    text = seg.text
    if not 0 < char_offset < len(text) or not text[:char_offset].strip() or not text[char_offset:].strip():
        raise UserFacingError("Bitte innerhalb des Textes teilen – beide Teile müssen Text enthalten.")
    if text[char_offset - 1].isalnum() and text[char_offset].isalnum():
        raise UserFacingError("Die Schnittstelle liegt mitten in einem Wort.", "Wähle eine Wortgrenze.")
    if at is not None and not math.isfinite(at):
        raise UserFacingError("Ungültige Zeitangabe.")
    spans = reliable_words(seg)
    if spans is not None:
        words = seg.words
        k = sum(1 for _, end in spans if end <= char_offset)
        if not 0 < k < len(words):
            raise UserFacingError("Bitte an einer Wortgrenze teilen.")
        lo, hi = sorted((float(words[k - 1]["e"]), float(words[k]["s"])))
        if at is None:
            at = (lo + hi) / 2
        elif not lo - 0.02 <= at <= hi + 0.02:
            raise UserFacingError(
                "Die Schnittzeit passt nicht zur gewählten Wortgrenze.", "Wähle die Stelle noch einmal aus."
            )
    elif at is None:
        raise UserFacingError(
            "Für diesen Abschnitt gibt es keine zuverlässigen Wortzeiten.",
            "Bestätige Textstelle und Zeitpunkt der Teilung ausdrücklich.",
        )
    if not seg.start_s + MIN_PIECE_S <= at <= seg.end_s - MIN_PIECE_S:
        raise UserFacingError("Die Schnittzeit liegt außerhalb des Abschnitts.")
    return round(at, 3)


def cut(db: Session, seg: Segment, char_offset: int, at: float, *, renumber_after: bool = True) -> Segment:
    """Trennt den hinteren Teil ab. Text, Wörter und Zuordnung bleiben vollständig erhalten."""
    spans = None if seg.edited else word_spans(seg.text, seg.words or [])
    words = seg.words or []
    if spans is not None:
        k = sum(1 for _, end in spans if end <= char_offset)
    else:  # Wortzeiten gehören nicht (mehr) zum Text: nur nach ihrer eigenen Zeit aufteilen
        k = sum(1 for w in words if (float(w["s"]) + float(w["e"])) / 2 < at)
    left_words, right_words = words[:k], words[k:]
    text = seg.text
    right = Segment(
        source_id=seg.source_id,
        chapter_idx=seg.chapter_idx,
        position=seg.position + 5,
        start_s=at,
        end_s=seg.end_s,
        text=text[char_offset:].strip(),
        words=right_words,
        uncertain=not seg.edited and any(w.get("p", 1) < UNCERTAIN_PROB for w in right_words),
        edited=seg.edited,
        speaker_id=seg.speaker_id,
        role_id=seg.role_id,
        speaker_manual=seg.speaker_manual,
        role_manual=seg.role_manual,
        speaker_overlap=seg.speaker_overlap,
        speaker_ambiguous=seg.speaker_ambiguous,
    )
    seg.text, seg.end_s, seg.words = text[:char_offset].strip(), at, left_words
    seg.uncertain = not seg.edited and any(w.get("p", 1) < UNCERTAIN_PROB for w in left_words)
    db.add(right)
    db.flush()
    if renumber_after:
        renumber(db, seg.source_id, seg.chapter_idx)
        db.flush()
    return right


def split_segment(db: Session, seg: Segment, char_offset: int) -> tuple[Segment, Segment]:
    text = seg.text
    if not 0 < char_offset < len(text):
        raise UserFacingError("Bitte innerhalb des Textes teilen.")
    if not text[:char_offset].strip() or not text[char_offset:].strip():
        raise UserFacingError("Beide Teile müssen Text enthalten.")
    # Zeitpunkt der Teilung: über Wortpositionen (unbearbeitet) oder anteilig
    at = seg.start_s + (seg.end_s - seg.start_s) * (char_offset / max(1, len(text)))
    if not seg.edited and (spans := word_spans(text, seg.words or [])):
        k = sum(1 for _, end in spans if end <= char_offset)
        if 0 < k < len(spans):
            at = (seg.words[k - 1]["e"] + seg.words[k]["s"]) / 2
    op = _record(db, seg.source_id, "split", [seg], [])
    right = cut(db, seg, char_offset, at)
    op.after_ids = [seg.id, right.id]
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
    if seg.role_id != nxt.role_id:  # verschiedene Figuren: Rolle bleibt offen statt geraten
        seg.role_id, seg.role_manual = None, seg.role_manual or nxt.role_manual
    db.delete(nxt)
    db.flush()
    renumber(db, seg.source_id, seg.chapter_idx)
    _bump(db, seg.source_id)
    return seg


def record_speaker_change(db: Session, seg: Segment) -> None:
    _record(db, seg.source_id, "speaker", [seg], [seg.id])


def undo_last(db: Session, source_id: str) -> dict[str, Any]:
    from . import identities as idn

    op = db.scalars(
        select(TranscriptOp)
        .where(TranscriptOp.source_id == source_id)
        .order_by(TranscriptOp.created_at.desc())
    ).first()
    if op is None:
        raise UserFacingError("Es gibt nichts rückgängig zu machen.")
    if op.op == "editor":  # gemeinsame Operation mit Schritt 3: nur einmal und nur vollständig zurück
        from . import editor_history

        editor_history.undo_marker(db, op)
        return {"undone": "editor"}
    if op.op == "edit":  # nur der Text: spätere Zuordnungen des Abschnitts bleiben unberührt
        for snap in op.before:
            seg = db.get(Segment, snap["id"])
            if seg is not None:
                seg.text, seg.words = snap["text"], snap["words"]
                seg.edited, seg.uncertain = snap["edited"], snap["uncertain"]
        db.delete(op)
        _bump(db, source_id)
        return {"undone": "edit"}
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
        renumber(db, source_id, ch)
    if op.op == "speaker":  # Sprecherzeitleiste folgt der zurückgenommenen Zuordnung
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
