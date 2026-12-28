"""Prüfliste der Sprechererkennung: wenige Entscheidungen mit der größten Wirkung zuerst.

Reihenfolge laut Wirkung: 1. ein Sprecher enthält vermutlich zwei Personen, 2. dieselbe Person mehrfach in
einer Quelle, 3. dieselbe Person in mehreren Quellen, 4. schwache Stimmprofile, 5. offene Passagen.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import DiarizationRun, Project, Segment, Source, Speaker, SpeakerMatch, SpeakerSample
from . import acoustics as ac
from . import identities as idn
from . import speakers as spk
from .assignments import revision
from .transcript import reliable_words

GOOD_SECONDS = 10.0


def _samples(db: Session, project_id: str) -> dict[str, dict[str, list[SpeakerSample]]]:
    root = idn.roots(db, project_id)
    out: dict[str, dict[str, list[SpeakerSample]]] = defaultdict(lambda: defaultdict(list))
    for s in db.scalars(select(SpeakerSample).where(SpeakerSample.project_id == project_id)).all():
        if s.speaker_id in root:
            out[root[s.speaker_id]][s.model].append(s)
    return out


def _mixed(items: list[SpeakerSample], profile: ac.Profile) -> tuple[list[SpeakerSample], float] | None:
    """Zerfallen die Stimmproben eines Sprechers in zwei klar verschiedene Stimmen?"""
    ok = [(s, v) for s in items if (v := ac.normalize(s.vector)) is not None]
    if len(ok) < 4:
        return None
    r = ac.two_way([v for _, v in ok], [idn.sample_weight(s) for s, _ in ok])
    if r is None or r[2] >= profile.mixed or min(len(r[0]), len(r[1])) < 2:
        return None
    return [ok[i][0] for i in r[1]], r[2]


def example(s: SpeakerSample) -> dict[str, Any]:
    return {
        "source_id": s.source_id,
        "start": s.start_s,
        "end": s.end_s,
        "quality": s.quality,
        "speaker_id": s.speaker_id,
    }


def examples(items: list[SpeakerSample], n: int = 4) -> list[dict[str, Any]]:
    """Gute Hörbeispiele, möglichst aus verschiedenen Quellen."""
    seen: dict[str, int] = defaultdict(int)
    ranked = []
    for s in sorted(items, key=lambda x: -x.quality):
        ranked.append((seen[s.source_id], -s.quality, s))
        seen[s.source_id] += 1
    ranked.sort(key=lambda x: x[:2])
    return [example(s) for _, _, s in ranked[:n]]


def build(db: Session, project: Project) -> dict[str, Any]:
    pid = project.id
    speakers = {
        s.id: s
        for s in db.scalars(
            select(Speaker).where(Speaker.project_id == pid, Speaker.merged_into_id.is_(None))
        )
    }
    stats = spk.speaker_stats(db, list(speakers))
    samples = _samples(db, pid)
    names = {
        i: n for i, n in db.execute(select(Source.id, Source.display_name).where(Source.project_id == pid))
    }
    items: list[dict[str, Any]] = []
    done = [  # rein von Hand bearbeitete Folgen brauchen weder Stimmabdruck noch Prüfliste
        s.id
        for s in db.scalars(
            select(Source).where(Source.project_id == pid, Source.diarization_status == "done")
        )
    ]

    for sid, s in speakers.items():
        st = stats[sid]
        if not st["segments"]:
            continue
        by_model = samples.get(sid, {})
        best = max(by_model.values(), key=len, default=[])
        if s.verified_at is None and best:
            m = _mixed(best, idn._profile_of(best[0].model))
            if m:
                items.append(
                    {
                        "id": f"mixed:{sid}",
                        "kind": "mixed",
                        "speaker_ids": [sid],
                        "seconds": st["seconds"],
                        "reason": f"{len(m[0])} von {len(best)} Hörbeispielen klingen deutlich anders als "
                        "der Rest – hier sprechen vermutlich zwei Personen.",
                        "examples": examples(m[0]),
                    }
                )
        clean = sum(float((x.metrics or {}).get("clean") or 0) for x in best)
        if not best and st["seconds"] >= 1.0 and set(st["sources"]) & set(done):
            items.append(
                {
                    "id": f"weak:{sid}",
                    "kind": "weak",
                    "speaker_ids": [sid],
                    "seconds": st["seconds"],
                    "action": "refresh",
                    "reason": "Noch kein vergleichbarer Stimmabdruck (ältere Analyse, zu kurze Passagen). "
                    "Dieser Sprecher fehlt im Vergleich zwischen den Folgen.",
                }
            )
        elif best and clean < GOOD_SECONDS and s.verified_at is None:
            items.append(
                {
                    "id": f"weak:{sid}",
                    "kind": "weak",
                    "speaker_ids": [sid],
                    "seconds": st["seconds"],
                    "action": "listen",
                    "reason": f"Nur {clean:.0f} s saubere Sprache – der Stimmvergleich ist unzuverlässig. "
                    "Kurz anhören und bestätigen oder einem anderen Sprecher zuordnen.",
                    "examples": examples(best),
                }
            )

    for match in db.scalars(
        select(SpeakerMatch).where(SpeakerMatch.project_id == pid, SpeakerMatch.status.in_(idn.OPEN_MATCH))
    ).all():
        a, b = speakers.get(match.speaker_a_id), speakers.get(match.speaker_b_id)
        if a is None or b is None:
            continue
        shared = set(stats[a.id]["sources"]) & set(stats[b.id]["sources"])
        ev = match.evidence or {}
        why = [
            "Die Stimmen klingen für das Modell sehr ähnlich."
            if match.tier == "reliable"
            else "Die Stimmen ähneln sich, aber nicht eindeutig – bitte anhören."
        ]
        if shared:
            why.append(f"Beide kommen in „{names.get(sorted(shared)[0], '')}“ vor.")
        if (ev.get("simultaneous") or 0) >= 1:
            why.append(f"Sie sprechen {ev['simultaneous']:.0f} s gleichzeitig – das spricht dagegen.")
        items.append(
            {
                "id": f"match:{match.id}",
                "kind": "duplicate" if shared else "cross",
                "match_id": match.id,
                "tier": match.tier,
                "status": match.status,
                "speaker_ids": [a.id, b.id],
                "seconds": min(stats[a.id]["seconds"], stats[b.id]["seconds"]),
                "reason": " ".join(why),
            }
        )

    for source_id, n, sec, first in db.execute(
        select(
            Segment.source_id,
            func.count(),
            func.sum(Segment.end_s - Segment.start_s),
            func.min(Segment.start_s),
        )
        .where(
            Segment.source_id.in_(done or [""]),
            Segment.speaker_manual.is_(False),
            or_(
                Segment.speaker_id.is_(None),
                Segment.speaker_ambiguous.is_(True),
                Segment.speaker_overlap.is_(True),
            ),
        )
        .group_by(Segment.source_id)
    ):
        items.append(
            {
                "id": f"open:{source_id}",
                "kind": "open",
                "source_id": source_id,
                "speaker_ids": [],
                "count": n,
                "start": float(first),
                "seconds": float(sec or 0),
                "reason": f"{n} Abschnitte in „{names.get(source_id, '')}“ sind nicht oder nur unsicher "
                "zugeordnet oder enthalten gleichzeitige Sprache.",
            }
        )
    order = {"mixed": 0, "duplicate": 1, "cross": 2, "weak": 3, "open": 4}
    items.sort(
        key=lambda x: (
            x.get("status") in ("later", "unsure"),
            order[x["kind"]],
            x.get("tier") != "reliable",
            -x["seconds"],
        )
    )
    for x in items:
        x["seconds"] = round(x["seconds"], 1)
    return {"items": items, "reliable": sum(x.get("tier") == "reliable" for x in items)}


def comparison(db: Session, a: Speaker, b: Speaker) -> dict[str, Any]:
    """Hörbeispiele und Kennzahlen für den direkten Vergleich zweier Sprecher."""
    samples = _samples(db, a.project_id)
    sides = []
    for s in (a, b):
        items = [x for part in samples.get(s.id, {}).values() for x in part]
        found = examples(items, 6)
        if not found:  # Altbestand ohne Stimmproben: längste Abschnitte
            found = [
                {
                    "source_id": g.source_id,
                    "start": g.start_s,
                    "end": min(g.end_s, g.start_s + 12),
                    "quality": 0.0,
                    "speaker_id": s.id,
                }
                for g in db.scalars(
                    select(Segment)
                    .where(Segment.speaker_id == s.id)
                    .order_by((Segment.end_s - Segment.start_s).desc())
                    .limit(4)
                )
            ]
        sides.append({"id": s.id, "examples": found})
    return {"sides": sides, "preview": idn.merge_preview(db, a, [b])}


def timeline_segment(s: Segment, speaker_id: str | None, *, detail: bool) -> dict[str, Any]:
    """Abschnitt für die Zeitleiste; ``detail`` ergänzt vollen Text, Kapitel und Textzustand."""
    out = {
        "id": s.id,
        "start": round(s.start_s, 3),
        "end": round(s.end_s, 3),
        "speaker_id": speaker_id,
        "role_id": s.role_id,
        "text": s.text if detail else s.text[:160],
        "manual": s.speaker_manual,
        "role_manual": s.role_manual,
        "uncertain": s.speaker_ambiguous,
        "overlap": s.speaker_overlap,
    }
    if detail:
        out |= {
            "chapter_idx": s.chapter_idx,
            "edited": s.edited,
            # Wortzeiten passen zum Text: Schnitte an Wortgrenzen brauchen keine Bestätigung der Zeit
            "word_times": reliable_words(s) is not None,
        }
    return out


def timeline(db: Session, src: Source, *, detail: bool = False) -> dict[str, Any]:
    from ..models import DiarizationTurn

    root = idn.roots(db, src.project_id)
    turns = [
        [round(t.start_s, 3), round(t.end_s, 3), root[t.speaker_id], int(t.manual), int(t.uncertain)]
        for t in db.scalars(
            select(DiarizationTurn)
            .where(DiarizationTurn.source_id == src.id)
            .order_by(DiarizationTurn.start_s)
        )
        if t.speaker_id in root
    ]
    segs = [
        timeline_segment(s, root.get(s.speaker_id or ""), detail=detail)
        for s in db.scalars(select(Segment).where(Segment.source_id == src.id).order_by(Segment.start_s))
    ]
    return {
        "source_id": src.id,
        "duration": src.duration_s,
        "revision": revision(db, src.id),
        "turns": turns,
        "segments": segs,
    }


def source_overview(db: Session, project: Project) -> list[dict[str, Any]]:
    """Je analysierter Quelle: erkannte Stimmen, Abweichung von der Erwartung, verwendetes Modell."""
    runs: dict[str, DiarizationRun] = {}
    for r in db.scalars(
        select(DiarizationRun)
        .where(DiarizationRun.project_id == project.id)
        .order_by(DiarizationRun.created_at)
    ):
        runs[r.source_id] = r
    root = idn.roots(db, project.id)
    found: dict[str, set[str]] = defaultdict(set)
    for source_id, sid in db.execute(
        select(Segment.source_id, Segment.speaker_id)
        .join(Source, Source.id == Segment.source_id)
        .where(Source.project_id == project.id, Segment.speaker_id.is_not(None))
        .distinct()
    ):
        if sid in root:
            found[source_id].add(root[sid])
    expected = spk.expected_speakers(project)
    out = []
    for s in db.scalars(select(Source).where(Source.project_id == project.id).order_by(Source.sort_order)):
        run = runs.get(s.id)
        n = len(found.get(s.id, ()))
        out.append(
            {
                "id": s.id,
                "name": s.display_name,
                "duration": s.duration_s,
                "analyzed": s.diarization_status == "done",
                "speakers": n,
                "hint": spk.count_hint(n, expected) if s.diarization_status == "done" else None,
                "model": run.model.split("@", 1)[0] if run else None,
                "preset": (run.params or {}).get("preset") if run else None,
                "isolated": bool((run.params or {}).get("isolated")) if run else False,
                "analyzed_at": run.created_at.isoformat() if run else None,
                "dialogue_track": False,
            }
        )
    return out


def diarize_preview(db: Session, project: Project, sources: list[Source]) -> dict[str, Any]:
    """Was eine erneute Analyse erhält und was sie neu berechnet – ohne etwas zu ändern."""
    ids = [s.id for s in sources]
    fixed = idn.protected(db, project.id)
    root = idn.roots(db, project.id)
    empty = db.scalar(
        select(func.count())
        .select_from(Segment)
        .where(
            Segment.source_id.in_(ids or [""]),
            Segment.speaker_id.is_(None),
            Segment.speaker_manual.is_(True),
        )
    )
    counts = {"fixed": 0, "manual": 0, "auto": 0}
    fixed_here: set[str] = set()
    auto_here: set[str] = set()
    for sid, manual, n in db.execute(
        select(Segment.speaker_id, Segment.speaker_manual, func.count())
        .where(Segment.source_id.in_(ids or [""]), Segment.speaker_id.is_not(None))
        .group_by(Segment.speaker_id, Segment.speaker_manual)
    ):
        r = root.get(sid or "")
        if r is None:
            continue
        if manual:
            counts["manual"] += n
        elif r in fixed:
            counts["fixed"] += n
        else:
            counts["auto"] += n
        (fixed_here if r in fixed else auto_here).add(r)
    reasons: dict[str, int] = defaultdict(int)
    for r in fixed_here:
        for x in fixed[r]:
            reasons[x] += 1
    return {
        "sources": [
            {"id": s.id, "name": s.display_name, "analyzed": s.diarization_status == "done"} for s in sources
        ],
        "hours": round(sum(s.duration_s or 0 for s in sources) / 3600, 2),
        "kept_segments": counts["fixed"] + counts["manual"],
        "manual_segments": counts["manual"],
        "recomputed_segments": counts["auto"],
        "empty_segments": empty or 0,
        "protected_speakers": len(fixed_here),
        "automatic_speakers": len(auto_here),
        "reasons": dict(reasons),
    }
