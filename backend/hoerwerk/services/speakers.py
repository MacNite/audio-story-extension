"""Sprecherzuordnung und Hörproben-Auswahl.

Stimmvergleich, Zusammenführen, Aufteilen und Rückgängig stehen in ``identities.py``.
"""

from __future__ import annotations

import bisect
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audio, storage
from ..errors import UserFacingError
from ..models import DiarizationTurn, Project, Segment, Source, Speaker, SpeakerClip
from .purpose import source_allows
from .transcript import SENTENCE_END

VOICE_COLORS = [
    "#E0A458",
    "#E07A5F",
    "#9D8DF1",
    "#5FA8D3",
    "#A3C45A",
    "#D96C9F",
    "#C9B38F",
    "#6CC5A1",
    "#F2994A",
    "#B39DDB",
    "#7FB7BE",
    "#E5C07B",
]


# Obergrenze für die Angabe „erwartete Sprecher je Quelle“
MAX_SPEAKERS_LIMIT = 50


def expected_speakers(project: Project | None) -> int | None:
    """Erwartete Sprecherzahl je Quelle – reiner Richtwert für Hinweise, nie eine Obergrenze."""
    return project.expected_speakers if project else None


def count_hint(detected: int, expected: int | None) -> str | None:
    if not expected or detected == expected:
        return None
    if detected > expected:
        return (
            f"{detected} Stimmen erkannt, {expected} erwartet. Es wurde nichts zwangsweise zusammengelegt – "
            "prüfe die Vorschläge für gleiche Stimmen."
        )
    return (
        f"Nur {detected} Stimmen erkannt, {expected} erwartet. Möglicherweise stecken mehrere Personen in "
        "einem Sprecher – prüfe die Hinweise auf gemischte Stimmen."
    )


def color_for(index: int) -> str:
    return VOICE_COLORS[index % len(VOICE_COLORS)]


# ---------------------------------------------------------------------------
# Wörter → Sprecher (zeitliche Überlappung)
# ---------------------------------------------------------------------------
class TurnIndex:
    """Sortierte Sprecherabschnitte mit Suchindex.

    Statt für jedes Wort alle Abschnitte vom Anfang an zu durchsuchen (Wortzahl × Abschnittszahl), wird
    per Binärsuche nur der relevante Bereich betrachtet.
    """

    def __init__(self, turns: list[tuple[float, float, str]]) -> None:
        self.turns = sorted(turns)
        self.starts = [t[0] for t in self.turns]
        # laufendes Maximum der Endzeiten (nicht fallend) – erlaubt Binärsuche trotz Überlappungen
        self.max_end: list[float] = []
        m = float("-inf")
        for _, te, _ in self.turns:
            m = max(m, te)
            self.max_end.append(m)

    def overlaps(self, ws: float, we: float) -> dict[str, float]:
        out: dict[str, float] = defaultdict(float)
        lo = bisect.bisect_right(self.max_end, ws)
        hi = bisect.bisect_left(self.starts, we)
        for ts, te, spk in self.turns[lo:hi]:
            if te > ws and ts < we:
                out[spk] += min(we, te) - max(ws, ts)
        return out

    def nearest(self, ws: float, we: float) -> tuple[float, str] | None:
        """Nächster Abschnitt zu einem Wort ohne Überlappung (Abstand, Sprecher)."""
        if not self.turns:
            return None
        best: tuple[float, str] | None = None
        hi = bisect.bisect_left(self.starts, we)
        # folgender Abschnitt (beginnt nach dem Wort)
        if hi < len(self.turns):
            ts, _te, spk = self.turns[hi]
            best = (abs(ts - we), spk)
        # vorherige Abschnitte: der mit dem spätesten Ende vor dem Wort
        lo = bisect.bisect_right(self.max_end, ws)
        k = lo - 1
        if k >= 0:
            # das laufende Maximum stammt von einem Abschnitt bis Index k
            target = self.max_end[k]
            for j in range(k, -1, -1):
                ts, te, spk = self.turns[j]
                if te == target:
                    d = abs(te - ws)
                    if best is None or d < best[0]:
                        best = (d, spk)
                    break
        return best


def _overlaps(ws: float, we: float, turns: list[tuple[float, float, str]]) -> dict[str, float]:
    return TurnIndex(turns).overlaps(ws, we)


def assign_words(segments: list[Segment], turns: list[tuple[float, float, str]]) -> list[dict[str, Any]]:
    """Ordnet jedes Wort dem Sprecher mit der größten zeitlichen Überlappung zu.

    Ergebnis je Segment: Liste von Läufen (gleicher Sprecher) mit Kennzeichen für Überlappung
    und Uneindeutigkeit. Manuell zugewiesene Segmente bleiben unverändert.
    """
    index = TurnIndex(turns)
    results = []
    for seg in segments:
        words = seg.words or [{"w": seg.text, "s": seg.start_s, "e": seg.end_s}]
        labels: list[tuple[str | None, bool, bool]] = []
        for w in words:
            ws, we = float(w["s"]), max(float(w["e"]), float(w["s"]) + 0.01)
            ov = index.overlaps(ws, we)
            dur = we - ws
            if not ov:
                # nächster Sprecherabschnitt innerhalb 1 s → zugeordnet, aber uneindeutig
                near = index.nearest(ws, we)
                labels.append((near[1] if near and near[0] < 1.0 else None, False, True))
                continue
            ranked = sorted(ov.items(), key=lambda kv: -kv[1])
            overlap = len(ranked) > 1 and ranked[1][1] > 0.3 * dur
            labels.append((ranked[0][0], overlap, ranked[0][1] < 0.5 * dur))
        runs: list[dict[str, Any]] = []
        for w, (spk, is_ov, amb) in zip(words, labels, strict=True):
            if runs and runs[-1]["speaker"] == spk:
                runs[-1]["words"].append(w)
                runs[-1]["overlap"] |= is_ov
                runs[-1]["amb"] += int(amb)
            else:
                runs.append({"speaker": spk, "words": [w], "overlap": is_ov, "amb": int(amb)})
        # Kurze Einwürfe (1 Wort, < 0,6 s) nicht abspalten – stattdessen als uneindeutig markieren
        merged: list[dict[str, Any]] = []
        for r in runs:
            short = len(r["words"]) < 2 and (r["words"][-1]["e"] - r["words"][0]["s"]) < 0.6
            if merged and short:
                merged[-1]["words"] += r["words"]
                merged[-1]["amb"] += len(r["words"])
                merged[-1]["overlap"] |= r["overlap"]
            else:
                merged.append(r)
        results.append({"segment": seg, "runs": merged})
    return results


def assign_from_turns(db: Session, src: Source) -> None:
    """Ordnet die Abschnitte einer Quelle anhand der gespeicherten Sprecherzeitleiste neu zu."""
    db.flush()
    rows = db.scalars(select(DiarizationTurn).where(DiarizationTurn.source_id == src.id)).all()
    apply_assignment(db, src, [(t.start_s, t.end_s, t.speaker_id) for t in rows])
    manual = TurnIndex([(t.start_s, t.end_s, t.speaker_id) for t in rows if t.manual])
    unsure = TurnIndex([(t.start_s, t.end_s, t.speaker_id) for t in rows if t.uncertain])
    for seg in db.scalars(select(Segment).where(Segment.source_id == src.id)).all():
        if seg.speaker_manual or not seg.speaker_id:
            continue
        half = 0.5 * max(0.01, seg.end_s - seg.start_s)
        if manual.overlaps(seg.start_s, seg.end_s).get(seg.speaker_id, 0.0) >= half:
            seg.speaker_manual, seg.speaker_ambiguous = True, False
        elif unsure.overlaps(seg.start_s, seg.end_s).get(seg.speaker_id, 0.0) >= half:
            seg.speaker_ambiguous = True


def apply_assignment(db: Session, source: Source, turns: list[tuple[float, float, str]]) -> None:
    from .transcript import join_words

    segs = db.scalars(
        select(Segment).where(Segment.source_id == source.id).order_by(Segment.chapter_idx, Segment.position)
    ).all()
    auto = [s for s in segs if not s.speaker_manual]
    for item in assign_words(auto, turns):
        seg: Segment = item["segment"]
        runs = item["runs"]
        first = runs[0]
        total_words = sum(len(r["words"]) for r in runs)
        seg.speaker_id = first["speaker"]
        seg.speaker_overlap = first["overlap"]
        seg.speaker_ambiguous = first["amb"] > 0.3 * len(first["words"]) or first["speaker"] is None
        # Texte korrigierter Abschnitte und Passagen mit Rolle von Hand werden nie automatisch geteilt
        if len(runs) == 1 or not seg.words or seg.edited or seg.role_manual:
            if len(runs) > 1:
                major = max(runs, key=lambda r: len(r["words"]))
                seg.speaker_id = major["speaker"]
                seg.speaker_ambiguous = len(major["words"]) < 0.75 * total_words
            continue
        # Abschnitt an Sprecherwechseln teilen (Zeitbezug bleibt erhalten)
        seg.words = first["words"]
        seg.text = join_words([w["w"] for w in first["words"]])
        seg.end_s = first["words"][-1]["e"]
        for k, r in enumerate(runs[1:], 1):
            db.add(
                Segment(
                    source_id=seg.source_id,
                    chapter_idx=seg.chapter_idx,
                    position=seg.position + k,
                    start_s=r["words"][0]["s"],
                    end_s=r["words"][-1]["e"],
                    words=r["words"],
                    text=join_words([w["w"] for w in r["words"]]),
                    uncertain=any(w.get("p", 1) < 0.5 for w in r["words"]),
                    role_id=seg.role_id,
                    speaker_id=r["speaker"],
                    speaker_overlap=r["overlap"],
                    speaker_ambiguous=r["amb"] > 0.3 * len(r["words"]),
                )
            )
    db.flush()
    # Positionen neu durchnummerieren
    for ch in {s.chapter_idx for s in segs}:
        rows = db.scalars(
            select(Segment)
            .where(Segment.source_id == source.id, Segment.chapter_idx == ch)
            .order_by(Segment.position, Segment.start_s)
        ).all()
        for i, s in enumerate(rows):
            s.position = i * 10


# ---------------------------------------------------------------------------
# Hörproben
# ---------------------------------------------------------------------------
def _candidate_windows(segs: list[Segment], min_s: float = 5.0, max_s: float = 15.0) -> list[dict[str, Any]]:
    """Fasst aufeinanderfolgende Segmente eines Sprechers zu vollständigen Sätzen von 5–15 s zusammen."""
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(segs):
        group = [segs[i]]
        j = i + 1
        while (
            (group[-1].end_s - group[0].start_s) < min_s
            and j < len(segs)
            and segs[j].start_s - group[-1].end_s < 0.8
        ):
            group.append(segs[j])
            j += 1
        dur = group[-1].end_s - group[0].start_s
        if 3.0 <= dur <= max_s:
            out.append({"segments": group, "start": group[0].start_s, "end": group[-1].end_s})
        i += 1
    return out


def score_window(win: dict[str, Any], metrics: dict[str, float]) -> tuple[float, list[str]]:
    warnings: list[str] = []
    segs: list[Segment] = win["segments"]
    dur = win["end"] - win["start"]
    score = 1.0
    if dur < 5:
        warnings.append("Kurz (unter 5 s) – für Stimmnachbildung knapp")
        score -= 0.25
    if any(s.speaker_overlap for s in segs):
        warnings.append("Überlappende Sprache in diesem Ausschnitt")
        score -= 0.5
    if any(s.speaker_ambiguous for s in segs):
        warnings.append("Sprecherzuordnung uneindeutig")
        score -= 0.3
    if any(s.uncertain for s in segs):
        warnings.append("Transkription an dieser Stelle unsicher – Referenztext prüfen")
        score -= 0.2
    if not SENTENCE_END.search(segs[-1].text.strip()):
        warnings.append("Endet nicht mit einem vollständigen Satz")
        score -= 0.15
    if metrics["clipped_ratio"] > 0.001 or metrics["peak_db"] > -0.1:
        warnings.append("Übersteuert (Clipping erkannt)")
        score -= 0.5
    if metrics["rms_db"] < -35:
        warnings.append("Sehr leise Aufnahme")
        score -= 0.2
    if metrics["snr_db"] < 15:
        warnings.append("Hintergrundgeräusche oder Musik vermutet (geringer Störabstand)")
        score -= 0.35
    if metrics["silence_ratio"] > 0.35:
        warnings.append("Viele Pausen im Ausschnitt")
        score -= 0.1
    return score, warnings


def select_clips(
    db: Session, speaker: Speaker, max_clips: int = 5, replace_auto: bool = True
) -> list[SpeakerClip]:
    """Wählt bis zu fünf saubere Hörproben aus der hochwertigen Originalquelle."""
    segs = db.scalars(
        select(Segment)
        .where(Segment.speaker_id == speaker.id)
        .order_by(Segment.source_id, Segment.chapter_idx, Segment.position)
    ).all()
    by_source: dict[str, list[Segment]] = defaultdict(list)
    for s in segs:
        by_source[s.source_id].append(s)
    candidates: list[tuple[float, dict[str, Any], dict[str, float], list[str], Source]] = []
    for source_id, items in by_source.items():
        src = db.get(Source, source_id)
        if src is None or not src.analysis_path or not source_allows(src, "voice"):
            continue  # Hörproben nur aus Stimmquellen mit bestätigten Rechten
        analysis = storage.resolve(src.analysis_path)
        for win in _candidate_windows(items):
            samples, sr = audio.read_wav(analysis, win["start"], win["end"])
            m = audio.quality_metrics(samples, sr)
            score, warns = score_window(win, m)
            candidates.append((score, win, m, warns, src))
    candidates.sort(key=lambda c: -c[0])
    chosen: list[tuple[float, dict[str, Any], dict[str, float], list[str], Source]] = []
    for c in candidates:
        if len(chosen) >= max_clips:
            break
        # Überlappung nur innerhalb derselben Datei: Sekunde 30 in Buch A und B ist kein Konflikt
        if any(
            c[4].id == o[4].id and not (c[1]["end"] <= o[1]["start"] or c[1]["start"] >= o[1]["end"])
            for o in chosen
        ):
            continue
        if c[0] < 0.2 and len(chosen) >= 1:  # lieber weniger, dafür brauchbare Vorschläge
            continue
        chosen.append(c)
    if replace_auto:
        for old in db.scalars(
            select(SpeakerClip).where(
                SpeakerClip.speaker_id == speaker.id,
                SpeakerClip.manual.is_(False),
                SpeakerClip.favorite.is_(False),
            )
        ).all():
            storage.resolve(old.path).unlink(missing_ok=True)
            db.delete(old)
    clips = []
    for score, win, m, warns, src in chosen:
        clips.append(
            create_clip(
                db,
                speaker,
                src,
                win["start"],
                win["end"],
                " ".join(s.text for s in win["segments"]),
                metrics=m,
                warnings=warns,
                score=score,
            )
        )
    return clips


def create_clip(
    db: Session,
    speaker: Speaker,
    src: Source,
    start: float,
    end: float,
    ref_text: str,
    *,
    metrics: dict[str, float] | None = None,
    warnings: list[str] | None = None,
    score: float = 0.0,
    manual: bool = False,
) -> SpeakerClip:
    if end - start < 1.0 or end - start > 30.0:
        raise UserFacingError("Hörproben müssen zwischen 1 und 30 Sekunden lang sein.")
    clip = SpeakerClip(
        speaker_id=speaker.id,
        source_id=src.id,
        start_s=start,
        end_s=end,
        path="",
        ref_text=ref_text.strip(),
        score=score,
        metrics=metrics or {},
        warnings=warnings or [],
        manual=manual,
    )
    db.add(clip)
    db.flush()
    target = storage.project_dir(speaker.project_id) / "clips" / f"{clip.id}.wav"
    cut_to(src, target, start, end)
    clip.path = storage.rel(target)
    if metrics is None:
        samples, sr = audio.read_wav(target)
        clip.metrics = audio.quality_metrics(samples, sr)
    return clip


def cut_to(src: Source, target: Path, start: float, end: float) -> None:
    pad = 0.08
    with storage.atomic_path(target) as tmp:
        audio.cut_clip(
            storage.resolve(src.stored_path),
            tmp,
            max(0.0, start - pad),
            min(src.duration_s or end + pad, end + pad),
        )


def retrim_clip(
    db: Session, clip: SpeakerClip, start: float, end: float, ref_text: str | None
) -> SpeakerClip:
    src = db.get(Source, clip.source_id)
    if src is None:
        raise UserFacingError("Quelle der Hörprobe fehlt.")
    if end - start < 1.0 or end - start > 30.0:
        raise UserFacingError("Hörproben müssen zwischen 1 und 30 Sekunden lang sein.")
    target = (
        storage.resolve(clip.path)
        if clip.path
        else storage.project_dir(src.project_id) / "clips" / f"{clip.id}.wav"
    )
    cut_to(src, target, start, end)
    clip.start_s, clip.end_s = start, end
    samples, sr = audio.read_wav(target)
    clip.metrics = audio.quality_metrics(samples, sr)
    if ref_text is not None:
        clip.ref_text = ref_text.strip()
        clip.ref_text_edited = True
    else:
        segs = db.scalars(
            select(Segment)
            .where(Segment.source_id == src.id, Segment.end_s > start, Segment.start_s < end)
            .order_by(Segment.start_s)
        ).all()
        words = [
            w["w"]
            for s in segs
            for w in (s.words or [])
            if start - 0.05 <= (w["s"] + w["e"]) / 2 <= end + 0.05
        ]
        if words:
            from .transcript import join_words

            clip.ref_text = join_words(words)
            clip.ref_text_edited = False
    clip.warnings = [w for w in (clip.warnings or []) if "Referenztext" in w]
    if clip.metrics.get("clipped_ratio", 0) > 0.001:
        clip.warnings.append("Übersteuert (Clipping erkannt)")
    return clip


def speaker_stats(db: Session, speaker_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Umfang je Sprecher, zusätzlich aufgeschlüsselt nach Quelle (``sources``)."""
    out: dict[str, dict[str, Any]] = {
        sid: {"segments": 0, "seconds": 0.0, "ambiguous": 0, "overlap": 0, "sources": {}}
        for sid in speaker_ids
    }
    if not speaker_ids:
        return out
    seconds = func.sum(Segment.end_s - Segment.start_s)
    for sid, source_id, n, sec, amb, ov in db.execute(
        select(
            Segment.speaker_id,
            Segment.source_id,
            func.count(),
            seconds,
            func.count().filter(Segment.speaker_ambiguous.is_(True)),
            func.count().filter(Segment.speaker_overlap.is_(True)),
        )
        .where(Segment.speaker_id.in_(speaker_ids))
        .group_by(Segment.speaker_id, Segment.source_id)
    ):
        st = out[str(sid)]
        st["segments"] += n
        st["seconds"] += float(sec or 0)
        st["ambiguous"] += amb
        st["overlap"] += ov
        st["sources"][source_id] = {"segments": n, "seconds": round(float(sec or 0), 1)}
    return out


NAME_RE = re.compile(r"[^\wäöüÄÖÜß .\-']")


def clean_name(name: str) -> str:
    return NAME_RE.sub("", name).strip()[:80] or "Unbenannt"
