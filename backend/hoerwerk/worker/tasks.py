"""Auftrags-Handler. Jede Arbeitseinheit ist ein Checkpoint: nach einem Neustart wird fortgesetzt."""

from __future__ import annotations

import functools
import logging
import tarfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from sqlalchemy import delete, select

from .. import audio, events, storage
from ..config import get_settings
from ..db import session_scope
from ..engines import get_asr, get_diarizer, get_tts
from ..engines.catalog import (
    EMBEDDING,
    PRESETS,
    SEGMENTATION,
    SEPARATION,
    piper_voice_url,
    tts_specs,
    whisper_spec,
)
from ..errors import Conflict, UserFacingError
from ..inserts import assembly, placement
from ..jobs import JobContext, handler
from ..models import (
    AsrChunk,
    Benchmark,
    ChapterNote,
    DiarizationRun,
    DiarizationTurn,
    ExportFile,
    Production,
    Project,
    RenderClip,
    Role,
    ScriptBlock,
    ScriptChapter,
    ScriptVersion,
    Segment,
    SeriesBible,
    Source,
    SourceChapter,
    Speaker,
    SpeakerClip,
    SpeakerSample,
    TranscriptOp,
    VoiceDesignCandidate,
    VoiceProfile,
    VoiceVersion,
    new_id,
    utcnow,
)
from ..services import (
    acoustics,
    assignments,
    casting,
    editor_history,
    isolation,
    role_policy,
    source_context,
    voice_basis,
    writing,
)
from ..services import identities as idn
from ..services import production as prod
from ..services import roles as role_svc
from ..services import script as script_svc
from ..services import speakers as spk
from ..services import transcript as tr
from ..services import voices as voice_svc
from ..services.purpose import require_source, source_allows
from ..sound import credits as sound_credits
from ..sound import plans as sound_plans
from ..textai import inputs as ti_inputs
from ..textai import plan as ti_plan
from ..textai import store as ti_store
from ..textai.runtime import TaskRun

log = logging.getLogger(__name__)


def _source(db: Any, source_id: str) -> Source:
    src = db.get(Source, source_id)
    if src is None:
        raise UserFacingError("Quelle nicht gefunden (evtl. gelöscht).")
    return src


# ---------------------------------------------------------------------------
# Schritt 1: Analysefassung und Wellenform
# ---------------------------------------------------------------------------
@handler("analyze_source")
def analyze_source(ctx: JobContext) -> dict[str, Any]:
    sid = ctx.params["source_id"]
    with session_scope() as db:
        src = _source(db, sid)
        original = storage.resolve(src.stored_path)
        pdir = storage.project_dir(src.project_id) / "sources" / sid
        src.status = "analyzing"
    ctx.progress(step="Analysefassung (16 kHz, mono)", done=0, total=2, force=True)
    analysis = pdir / "analysis.wav"
    try:
        storage.require_free_space(int(original.stat().st_size * 2), storage.data_root())
        if not analysis.exists():
            with storage.atomic_path(analysis) as tmp:
                audio.make_analysis(original, tmp)
        ctx.progress(step="Wellenform berechnen", done=1, total=2, force=True)
        peaks = audio.compute_peaks_file(analysis)
        storage.atomic_write_json(pdir / "peaks.json", peaks)
    except Exception:
        with session_scope() as db:
            src = _source(db, sid)
            src.status = "error"
            src.error = "Analyse fehlgeschlagen – Datei prüfen oder erneut versuchen."
        raise
    with session_scope() as db:
        src = _source(db, sid)
        src.analysis_path = storage.rel(analysis)
        src.peaks_path = storage.rel(pdir / "peaks.json")
        src.status = "ready"
        src.error = None
        events.project_event(src.project_id, "sources")
    return {"source_id": sid, "duration": peaks["duration"]}


# ---------------------------------------------------------------------------
# Schritt 2: Transkription
# ---------------------------------------------------------------------------
@handler("transcribe")
def transcribe(ctx: JobContext) -> dict[str, Any]:
    s = get_settings()
    sid = ctx.params["source_id"]
    force = bool(ctx.params.get("force"))
    with session_scope() as db:
        src = _source(db, sid)
        require_source(src, "process")  # Rechte auch im Worker prüfen (Widerruf nach dem Start)
        if not src.analysis_path:
            raise UserFacingError("Die Analysefassung fehlt noch.", "Warte, bis die Quelle analysiert ist.")
        _guard_transcript(db, src, force)
        analysis = storage.resolve(src.analysis_path)
        original = storage.resolve(src.stored_path)
        chapters = [
            (c.idx, c.start_s, c.end_s, c.title)
            for c in db.scalars(
                select(SourceChapter).where(SourceChapter.source_id == sid).order_by(SourceChapter.idx)
            )
        ]
        if not chapters:
            chapters = [(0, 0.0, src.duration_s, "Gesamt")]
        elif src.duration_s:
            # Altbestand ohne Normalisierung: Grenzen lückenlos machen, Kapitelnummern bleiben erhalten
            fixed = audio.normalize_chapters(
                [{"idx": i, "start": a, "end": b, "title": t} for i, a, b, t in chapters],
                src.duration_s,
                insert_edges=False,
            )
            chapters = [(c["idx"], c["start"], c["end"], c["title"]) for c in fixed]
        src.transcript_status = "running"
        project_id = src.project_id
        done_keys = {
            (c.chapter_idx, c.chunk_idx)
            for c in db.scalars(select(AsrChunk).where(AsrChunk.source_id == sid))
        }
    events.project_event(project_id, "transcript")
    titles = {c[0]: c[3] for c in chapters}
    plan = tr.plan_chunks([(c[0], c[1], c[2]) for c in chapters], s.asr_chunk_seconds, s.asr_overlap_seconds)
    asr = get_asr()
    total = len(plan)
    for i, ch in enumerate(plan):
        ctx.check()
        if (ch.chapter_idx, ch.chunk_idx) in done_keys:
            continue
        ctx.progress(
            step="Transkription", chapter=titles.get(ch.chapter_idx, ""), done=i, total=total, force=True
        )
        samples, _sr = audio.read_wav(analysis, ch.start, ch.end)

        def cb(frac: float, i: int = i, ch: Any = ch) -> None:
            ctx.progress(done=i + frac, total=total, chapter=titles.get(ch.chapter_idx, ""))

        words = asr.transcribe(samples, ch.start, source_path=original, progress=cb)
        with session_scope() as db:
            db.add(
                AsrChunk(
                    source_id=sid,
                    chapter_idx=ch.chapter_idx,
                    chunk_idx=ch.chunk_idx,
                    start_s=ch.start,
                    end_s=ch.end,
                    words=[w.to_dict() for w in words],
                    engine=f"{asr.engine_id}:{asr.model_id}",
                )
            )
    ctx.progress(step="Abschnitte bilden", done=total, total=total, force=True)
    with session_scope() as db:
        assignments.lock_sources(db, [sid])  # gleichzeitige Zuordnungen zuerst abschließen lassen
        src = _source(db, sid)
        _guard_transcript(db, src, force)  # erneut: Korrekturen während der Transkription?
        chunks = db.scalars(
            select(AsrChunk)
            .where(AsrChunk.source_id == sid)
            .order_by(AsrChunk.chapter_idx, AsrChunk.chunk_idx)
        ).all()
        by_ch: dict[int, list[tuple[float, float, list[dict[str, Any]]]]] = defaultdict(list)
        for c in chunks:
            by_ch[c.chapter_idx].append((c.start_s, c.end_s, c.words))
        idn.carry_over(db, src)  # Handzuordnungen überleben den Austausch der Abschnitte
        decided = idn.manual_decisions(db, src)
        editor_history.forget_source(db, src.project_id, sid)
        db.execute(delete(Segment).where(Segment.source_id == sid))
        # „Rückgängig“ gilt nur innerhalb einer Transkriptrevision – alte Schnappschüsse verwerfen
        db.execute(delete(TranscriptOp).where(TranscriptOp.source_id == sid))
        n = 0
        for ch_idx, items in sorted(by_ch.items()):
            stitched = tr.stitch_chunks(items)
            for k, seg in enumerate(tr.words_to_segments(stitched)):
                db.add(
                    Segment(
                        source_id=sid,
                        chapter_idx=ch_idx,
                        position=k * 10,
                        start_s=seg["start"],
                        end_s=seg["end"],
                        text=seg["text"],
                        words=seg["words"],
                        uncertain=seg["uncertain"],
                    )
                )
                n += 1
        src.transcript_status = "ready"
        src.transcript_rev += 1
        src.transcript_approved_at = None
        src.transcript_engine = chunks[0].engine if chunks else ""
        restored = idn.restore_decisions(db, src, decided)
        if db.scalar(
            select(DiarizationTurn.id)
            .where(DiarizationTurn.source_id == sid, DiarizationTurn.manual.is_(False))
            .limit(1)
        ):
            # Das Audio ist unverändert: Sprecherzeitleiste auf den neuen Text anwenden
            spk.assign_from_turns(db, src)
        elif src.diarization_status != "done":
            src.diarization_status = "none"
        idn.after_change(db, src.project_id)
        if restored["open"]:
            ctx.progress(
                message=f"{restored['open']} Abschnitte mit Handzuordnung passen nicht eindeutig zum neuen "
                "Text und sind in Schritt 3 als unsicher markiert.",
                force=True,
            )
        events.project_event(src.project_id, "transcript")
    return {"segments": n, "chunks": total, "manual": restored}


def _guard_transcript(db: Any, src: Source, force: bool) -> None:
    """Ein vorhandenes, korrigiertes oder freigegebenes Transkript wird nur bewusst ersetzt."""
    if force:
        return
    edited = db.scalar(
        select(Segment.id).where(Segment.source_id == src.id, Segment.edited.is_(True)).limit(1)
    )
    if edited or src.transcript_approved_at is not None:
        raise Conflict(
            f"„{src.display_name}“ enthält Korrekturen oder ist freigegeben – "
            "das Transkript bleibt unverändert.",
            "Zum Neuberechnen in Schritt 2 „Neu transkribieren“ wählen und das Überschreiben bestätigen.",
        )


# ---------------------------------------------------------------------------
# Schritt 3: Sprecheranalyse
# ---------------------------------------------------------------------------
def _preset_embedding(preset: str | None) -> str:
    """Embedding-Modell der Voreinstellung; ohne Auswahl gilt die Konfiguration der Installation."""
    return PRESETS[preset][1] if preset in PRESETS else get_settings().diarization_embedding


def _voice_turns(
    ctx: JobContext, dia: Any, analysis: Path, duration: float, report: Any
) -> list[acoustics.VoiceTurn]:
    """Passagen samt Stimmabdruck einer ganzen Quelle, fensterweise (begrenzt den Arbeitsspeicher)."""
    win = max(60, get_settings().diarization_window_seconds)
    out: list[acoustics.VoiceTurn] = []
    t = 0.0
    while t < duration:
        ctx.check()
        end = min(duration, t + win)
        samples, _ = audio.read_wav(analysis, t, end)

        def cb(frac: float, t: float = t, end: float = end) -> None:
            ctx.check()
            report((t + frac * (end - t)) / max(duration, 1))

        out += acoustics.describe_window(dia, samples, t, cb)
        t = end
    return out


@handler("diarize")
def diarize(ctx: JobContext) -> dict[str, Any]:
    project_id = ctx.project_id
    assert project_id
    preset = ctx.params.get("preset")
    isolated = bool(ctx.params.get("isolated"))
    with session_scope() as db:
        q = select(Source).where(
            Source.project_id == project_id, Source.transcript_status.in_(("ready", "approved"))
        )
        if ctx.params.get("source_ids"):
            q = q.where(Source.id.in_(ctx.params["source_ids"]))
        sources = [
            (x.id, x.display_name, x.analysis_path, x.duration_s, x.diarization_status)
            for x in db.scalars(q.order_by(Source.sort_order)).all()
            if source_allows(x, "process")
        ]
        project = db.get(Project, project_id)
        expected = spk.expected_speakers(project)
        # Nach einem Neustart des Auftrags bereits fertige Quellen nicht noch einmal rechnen
        finished = set(
            db.scalars(
                select(DiarizationRun.source_id).where(
                    DiarizationRun.project_id == project_id,
                    DiarizationRun.params["job"].as_string() == ctx.job_id,
                )
            )
        )
    if not sources:
        raise UserFacingError("Keine transkribierte Quelle gefunden.", "Starte zuerst die Transkription.")
    dia = get_diarizer(_preset_embedding(preset))
    model, profile = dia.embedding_model, acoustics.profile_for(dia.embedding_key)
    total = len(sources)
    details: list[dict[str, Any]] = []
    for n, (sid, name, analysis_rel, duration, status) in enumerate(sources):
        ctx.check()
        if sid in finished or (status == "done" and not ctx.params.get("force")):
            continue
        ctx.progress(step="Sprecher erkennen", chapter=name, done=n, total=total, force=True)
        if not analysis_rel:
            raise UserFacingError(f"Analysedatei fehlt: {name}", "Quelle in Schritt 1 erneut analysieren.")
        analysis = storage.resolve(analysis_rel)
        if isolated:
            analysis = _dialogue_track(ctx, sid, lambda f, n=n: ctx.progress(done=n + 0.4 * f, total=total))
            ctx.progress(step="Sprecher erkennen", chapter=name, force=True)
        base, share = (0.4, 0.5) if isolated else (0.0, 0.9)

        def report(frac: float, n: int = n, base: float = base, share: float = share) -> None:
            ctx.progress(done=n + base + share * frac, total=total)

        turns = _voice_turns(ctx, dia, analysis, duration, report)
        with session_scope() as db:
            assignments.lock_sources(db, [sid])
            src = _source(db, sid)
            idn.carry_over(db, src)
            # Auch die erste Analyse ist umkehrbar, sobald es etwas zu bewahren gibt
            had_result = (
                db.scalar(select(DiarizationTurn.id).where(DiarizationTurn.source_id == sid).limit(1))
                or idn.last_operation(db, project_id)
                or idn.manual_decisions(db, src)
            )
            rec = (
                idn.Recorder(db, project_id, "diarize", f"Neue Analyse: {name}", {sid})
                if had_result
                else None
            )
            pinned = idn.apply_pins(db, src, turns)
            grouping = acoustics.group_turns(turns, profile, get_settings().diarization_window_seconds)
            res = idn.store_grouping(
                db, src, turns, grouping, model, reopen_empty=bool(ctx.params.get("reopen_empty"))
            )
            ctx.progress(step="Hörproben auswählen", chapter=name, done=n + 0.95, total=total, force=True)
            _missing_clips(db, src)
            src.diarization_status = "done"
            hint = spk.count_hint(res["speakers"], expected)
            db.add(
                DiarizationRun(
                    project_id=project_id,
                    source_id=sid,
                    engine=dia.engine_id,
                    model=model,
                    params={
                        "job": ctx.job_id,
                        "preset": preset,
                        "isolated": isolated,
                        "cluster": profile.cluster,
                        "absorb": profile.absorb,
                        "expected": expected,
                    },
                    result={**res, "turns": len(turns), "pinned_turns": pinned},
                )
            )
            if rec:
                rec.finish()
            details.append({"source_id": sid, **res, "hint": hint})
        if hint:
            ctx.progress(message=f"{name}: {hint}", force=True)
    with session_scope() as db:
        found = idn.after_change(db, project_id)
        events.project_event(project_id, "speakers")
    return {
        "sources": total,
        "match_suggestions": found["open"],
        "reliable_suggestions": found["reliable"],
        "expected_speakers": expected,
        "details": details,
    }


def _missing_clips(db: Any, src: Source) -> None:
    """Hörproben für Sprecher dieser Quelle, die noch keine haben (nur aus Stimmquellen)."""
    if not source_allows(src, "voice"):
        return
    ids = select(Segment.speaker_id).where(Segment.source_id == src.id).distinct()
    have = set(db.scalars(select(SpeakerClip.speaker_id).where(SpeakerClip.speaker_id.in_(ids))))
    for sp in db.scalars(select(Speaker).where(Speaker.id.in_(ids))).all():
        if sp.id not in have:
            spk.select_clips(db, sp)


def _dialogue_track(ctx: JobContext, source_id: str, report: Any) -> Path:
    """Abgeleitete Dialogspur (16 kHz); das Original bleibt unangetastet, fertige Spuren werden genutzt."""
    from ..engines.separate import separate_file

    with session_scope() as db:
        src = _source(db, source_id)
        require_source(src, "process")
        if not src.analysis_path:
            raise UserFacingError("Die Analysefassung fehlt noch.", "Warte, bis die Quelle analysiert ist.")
        original, project_id = storage.resolve(src.stored_path), src.project_id
    target = isolation.track_path(project_id, source_id)
    if target.exists():
        return target
    ctx.progress(step="Dialogspur erzeugen", force=True)

    def cb(frac: float) -> None:
        ctx.check()
        report(frac)

    target.parent.mkdir(parents=True, exist_ok=True)
    storage.require_free_space(200_000_000, storage.data_root())
    with storage.atomic_path(target) as tmp:
        separate_file(original, tmp, progress=cb)
    return target


@handler("isolate_dialogue")
def isolate_dialogue(ctx: JobContext) -> dict[str, Any]:
    """Dialogspur zum Vergleichen erzeugen (experimentell) – verändert keine Erkennung."""
    sid = ctx.params["source_id"]
    _dialogue_track(ctx, sid, lambda f: ctx.progress(done=f, total=1))
    assert ctx.project_id
    events.project_event(ctx.project_id, "speakers")
    return {"source_id": sid}


def _described(
    ctx: JobContext, dia: Any, rows: list[tuple[str, float, float]], paths: dict[str, Path], report: Any
) -> list[acoustics.VoiceTurn]:
    """Stimmabdrücke für bekannte Zeitbereiche (Quelle, Beginn, Ende)."""
    out = []
    for i, (source_id, a, b) in enumerate(rows):
        ctx.check()
        b = min(b, a + acoustics.MAX_EMBED_SECONDS)
        samples, _ = audio.read_wav(paths[source_id], a, b)
        m = audio.quality_metrics(samples, acoustics.SR)
        out.append(
            acoustics.VoiceTurn(
                a,
                b,
                b - a,
                acoustics.normalize(dia.embed(samples)) if samples.size > 1600 else None,
                metrics={k: m[k] for k in ("rms_db", "snr_db", "clipped_ratio")},
            )
        )
        report((i + 1) / len(rows))
    return out


@handler("speaker_profiles")
def speaker_profiles(ctx: JobContext) -> dict[str, Any]:
    """Berechnet fehlende Stimmabdrücke mit dem gewählten Modell, ohne die Zuordnung zu ändern."""
    project_id = ctx.project_id
    assert project_id
    dia = get_diarizer(_preset_embedding(ctx.params.get("preset")))
    model = dia.embedding_model
    with session_scope() as db:
        paths = {
            s.id: storage.resolve(s.analysis_path)
            for s in db.scalars(select(Source).where(Source.project_id == project_id))
            if s.analysis_path and source_allows(s, "process")
        }
        have = {
            (a, b)
            for a, b in db.execute(
                select(SpeakerSample.speaker_id, SpeakerSample.source_id).where(
                    SpeakerSample.project_id == project_id, SpeakerSample.model == model
                )
            )
        }
        todo: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
        for g in db.scalars(
            select(Segment).where(
                Segment.source_id.in_(list(paths) or [""]),
                Segment.speaker_id.is_not(None),
                Segment.speaker_overlap.is_(False),
            )
        ):
            if (g.speaker_id, g.source_id) not in have and g.end_s - g.start_s >= 1.0:
                todo[(str(g.speaker_id), g.source_id)].append((g.start_s, g.end_s))
    done = 0
    for i, ((speaker_id, source_id), ranges) in enumerate(sorted(todo.items())):
        plan = acoustics.pick_samples([acoustics.VoiceTurn(a, b, b - a, np.ones(1)) for a, b in ranges])

        def report(frac: float, i: int = i) -> None:
            ctx.progress(step="Stimmabdrücke berechnen", done=i + frac, total=len(todo))

        found = _described(ctx, dia, [(source_id, t.start, t.end) for t in plan], paths, report)
        with session_scope() as db:
            current = db.get(Speaker, speaker_id)
            if current is not None:
                owner = idn.roots(db, project_id)[speaker_id]
                done += idn.add_samples(db, project_id, source_id, owner, found, model)
    with session_scope() as db:
        for src in db.scalars(select(Source).where(Source.project_id == project_id)).all():
            _missing_clips(db, src)
        res = idn.after_change(db, project_id)
        events.project_event(project_id, "speakers")
    return {"samples": done, "match_suggestions": res["open"]}


@handler("speaker_split")
def speaker_split(ctx: JobContext) -> dict[str, Any]:
    """Schlägt vor, welche Passagen eines Sprechers zu einer zweiten Stimme gehören (ändert nichts)."""
    project_id = ctx.project_id
    assert project_id
    dia = get_diarizer(_preset_embedding(ctx.params.get("preset")))
    profile = acoustics.profile_for(dia.embedding_key)
    with session_scope() as db:
        speaker = db.get(Speaker, ctx.params["speaker_id"])
        if speaker is None or speaker.project_id != project_id or speaker.merged_into_id:
            raise UserFacingError("Sprecher nicht gefunden.", "Lade die Ansicht neu.")
        paths = {
            s.id: storage.resolve(s.analysis_path)
            for s in db.scalars(select(Source).where(Source.project_id == project_id))
            if s.analysis_path and source_allows(s, "process")
        }
        segs = [
            (g.id, g.source_id, g.start_s, g.end_s)
            for g in db.scalars(
                select(Segment)
                .where(Segment.speaker_id == speaker.id, Segment.source_id.in_(list(paths) or [""]))
                .order_by(Segment.source_id, Segment.start_s)
            )
        ]
    # Aufwand begrenzen: die längsten Passagen entscheiden, der Rest wird danach zugeordnet
    ctx.progress(step="Passagen vergleichen", done=0, total=1, force=True)
    segs = sorted(segs, key=lambda g: g[2] - g[3])[:600]
    turns = _described(ctx, dia, [g[1:] for g in segs], paths, lambda f: ctx.progress(done=f, total=1))
    seeds = [i for i, t in enumerate(turns) if t.vector is not None and t.clean >= 1.0]
    halves = acoustics.two_way([turns[i].vector for i in seeds], [turns[i].weight for i in seeds])  # type: ignore[misc]
    if halves is None:
        raise UserFacingError(
            "Für einen Aufteilungsvorschlag gibt es zu wenige Passagen über 1 Sekunde.",
            "Wähle die Passagen in der Liste von Hand aus.",
        )
    first, second, similarity = halves
    cents = [
        acoustics.centroid([turns[seeds[i]].vector for i in part], [turns[seeds[i]].weight for i in part])  # type: ignore[misc]
        for part in (first, second)
    ]
    out: list[str] = []
    unsure: list[str] = []
    for g, t in zip(segs, turns, strict=True):
        if t.vector is None:
            unsure.append(g[0])
            continue
        a, b = (acoustics._dot(c, t.vector) for c in cents)
        if b > a:
            out.append(g[0])
        if abs(a - b) < 0.05:
            unsure.append(g[0])
    level = (
        "clear"
        if similarity < profile.mixed
        else "unclear"
        if similarity < profile.mixed + 0.15
        else "unlikely"
    )
    return {
        "speaker_id": ctx.params["speaker_id"],
        "segment_ids": out,
        "uncertain_ids": unsure,
        "checked": len(segs),
        "level": level,
    }


def _target_label(run: TaskRun) -> str:
    sel = run.sel
    loc = "Extern" if sel.get("locality") == "external" else "Lokal"
    return f"{loc} · {sel.get('profile_name')} · {sel.get('model')}"


def _task_run(ctx: JobContext, task: str) -> TaskRun:
    assert ctx.project_id
    return TaskRun(
        task,
        project_id=ctx.project_id,
        job_id=ctx.job_id,
        params=ctx.params,
        check=ctx.check,
        on_switch=lambda msg: ctx.progress(message=msg, force=True),
    )


@handler("suggest_roles")
def suggest_roles(ctx: JobContext) -> dict[str, Any]:
    project_id = ctx.project_id
    assert project_id
    run = _task_run(ctx, "suggest_roles")
    ctx.progress(step="Kontext sammeln", done=0, total=2, force=True)
    with session_scope() as db:
        # Nur Inhalte aus Textquellen mit bestätigten Rechten; extern nur aus freigegebenen Transkripten
        ri = ti_inputs.roles_input(db, project_id, external=run.sel.get("locality") == "external")
        if run.sel.get("locality") != "external":
            names = {
                sp.id: sp.name for sp in db.scalars(select(Speaker).where(Speaker.project_id == project_id))
            }
            for item in ri.payload:
                item["name"] = names.get(ri.label_map[item["label"]], item["name"])
    ctx.progress(step=f"Rollennamen vorschlagen ({_target_label(run)})", done=1, total=2, force=True)
    result = run.call(lambda c: writing.suggest_roles(c, ri.payload))
    used = run.summary()["used"] or {}
    with session_scope() as db:
        counts = role_svc.apply_suggestions(db, project_id, result.roles, ri, used.get("locality", "local"))
        events.project_event(project_id, "roles")
    return {"suggestions": len(result.roles), **counts, "textai": [run.summary()]}


@handler("voice_briefs")
def voice_briefs(ctx: JobContext) -> dict[str, Any]:
    """Textvorgaben für das Stimmdesign (Beschreibung + Probesatz) je Rolle über die Text-KI."""
    project_id = ctx.project_id
    assert project_id
    run = _task_run(ctx, "voice_briefs")
    role_ids = [str(x) for x in ctx.params.get("role_ids") or []]
    overwrite = bool(ctx.params.get("overwrite"))
    with session_scope() as db:
        bi = casting.brief_input(db, project_id, role_ids, external=run.sel.get("locality") == "external")
    batches = bi.batches()
    results: dict[str, Any] = {}
    for i, batch in enumerate(batches):
        ctx.check()
        ctx.progress(
            step=f"Stimmen beschreiben ({_target_label(run)})", done=i, total=len(batches), force=True
        )
        res = run.call(functools.partial(_briefs_unit, batch, bi.tone, bi.setting))
        results.update({b.ref: b for b in res.briefs})
    ctx.check()
    with session_scope() as db:
        n = casting.store_ai_briefs(db, project_id, bi.items, results, overwrite=overwrite)
        events.project_event(project_id, "roles")
    return {"roles": len(bi.items), "updated": n, "textai": [run.summary()]}


def _briefs_unit(
    batch: list[dict[str, Any]], tone: str, setting: str, c: writing.TextClient
) -> writing.VoiceBriefs:
    return writing.voice_briefs(c, batch, tone=tone, setting=setting)


# ---------------------------------------------------------------------------
# Schritt 5: Serienbibel, Handlungsplan, Szenen
# ---------------------------------------------------------------------------
def bible_input(db: Any, project_id: str) -> tuple[list[dict[str, Any]], str]:
    bi = ti_inputs.bible_input(db, project_id)
    return bi.items, bi.fingerprint


def _note_keys(run: TaskRun, project_id: str, text: str, scope: list[str]) -> list[str]:
    sel = run.sel
    keys = [
        ti_plan.chapter_cache_key(
            project_id,
            text,
            profile_id=sel["profile_id"],
            target_fp=sel.get("target_fp"),
            model=sel["model"],
            context_tokens=int(sel.get("context_tokens") or 8192),
            scope=scope,
        )
    ]
    fb = sel.get("fallback")
    if fb:
        keys.append(_fallback_key(project_id, text, fb, scope))
    return keys


def _fallback_key(project_id: str, text: str, fb: dict[str, Any], scope: list[str]) -> str:
    with session_scope() as db:
        from ..models import TextAIProfile

        p = db.get(TextAIProfile, fb["profile_id"])
        ctx_tokens = int(p.context_tokens) if p else 8192
        tgt = ti_store.profile_target(p) if p else None
        target_fp = tgt[1] if tgt else None
    return ti_plan.chapter_cache_key(
        project_id,
        text,
        profile_id=fb["profile_id"],
        target_fp=target_fp,
        model=fb["model"],
        context_tokens=ctx_tokens,
        scope=scope,
    )


def _notes_unit(
    it: dict[str, Any], limits: writing.RoleLimits | None, c: writing.TextClient
) -> writing.ChapterNotes:
    return writing.chapter_notes(
        c, it["title"], it["text"], it["ref"], context=it.get("context", ""), limits=limits
    )


def _scene_unit(args: dict[str, Any], c: writing.TextClient) -> writing.Scene:
    return writing.write_scene(c, **args)


@handler("bible")
def bible(ctx: JobContext) -> dict[str, Any]:
    project_id = ctx.project_id
    assert project_id
    run_notes = _task_run(ctx, "chapter_notes")
    run_merge = _task_run(ctx, "series_bible")
    with session_scope() as db:
        bi = ti_inputs.bible_input(db, project_id)
        existing = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
        if existing and existing.edited and not ctx.params.get("force"):
            raise UserFacingError(
                "Die Serienbibel wurde manuell bearbeitet.",
                "Bestätige das Überschreiben ausdrücklich, um sie neu zu erzeugen.",
            )
        start_version = existing.version if existing else 0
        policy = role_policy.ensure_current(db, project_id, "bible", ctx.params)
        limits = policy.limit
        # Kontext (fortlaufendes Kapitel, Rollenbegrenzung) je Einheit; gleicher Stand wie die Eingabe
        scopes = [ti_plan.notes_scope(db, project_id, it) for it in bi.items]
        sources_stamp = source_context.context_stamp(db, project_id)
    if not bi.items:
        raise UserFacingError(
            "Keine freigegebenen Transkripte von Textquellen.",
            "Gib in Schritt 2 die Transkripte frei und markiere sie als Textquelle.",
        )
    notes: list[tuple[str, writing.ChapterNotes]] = []
    reused = 0
    total = len(bi.items) + 1
    legacy_model = run_notes.sel["model"] if run_notes.sel.get("legacy") else None
    for i, it in enumerate(bi.items):
        ctx.check()
        ctx.progress(
            step=f"Kapitel analysieren ({_target_label(run_notes)})",
            chapter=f"{it['source']} – {it['title']}",
            done=i,
            total=total,
            force=True,
        )
        keys = _note_keys(run_notes, project_id, it["text"], scopes[i])
        with session_scope() as db:
            role_policy.ensure_current(db, project_id, "bible", ctx.params)
            cached = ti_plan.cached_note(db, it, keys, legacy_model, scopes[i])
            if cached is not None:
                notes.append(
                    (
                        it["ref"],
                        writing.ChapterNotes.model_validate(
                            ti_inputs.neutral_notes(cached.content, it["ref"])
                        ),
                    )
                )
                reused += 1
                continue
        n = run_notes.call(functools.partial(_notes_unit, it, limits))
        used = run_notes.summary()["used"] or {}
        key = keys[1] if run_notes.active == "fallback" and len(keys) > 1 else keys[0]
        with session_scope() as db:
            row = db.scalar(
                select(ChapterNote).where(
                    ChapterNote.source_id == it["source_id"], ChapterNote.chapter_idx == it["chapter_idx"]
                )
            )
            if row is None:
                row = ChapterNote(
                    project_id=project_id,
                    source_id=it["source_id"],
                    chapter_idx=it["chapter_idx"],
                    fingerprint="",
                    content={},
                )
                db.add(row)
            row.fingerprint = writing.fingerprint([it["text"], used.get("model", "")])
            row.cache_key, row.content = key, n.model_dump()
            row.provenance = {"task": "chapter_notes", **used}
        notes.append(
            (
                it["ref"],
                writing.ChapterNotes.model_validate(ti_inputs.neutral_notes(n.model_dump(), it["ref"])),
            )
        )
    ctx.check()
    ctx.progress(
        step=f"Serienbibel zusammenführen ({_target_label(run_merge)})",
        done=len(bi.items),
        total=total,
        force=True,
    )
    with session_scope() as db:
        role_policy.ensure_current(db, project_id, "bible", ctx.params)
    labels = [it["label"] for it in bi.items]
    b = run_merge.call(lambda c: writing.reduce_bible(c, notes, labels=labels, works=bi.works, limits=limits))
    summaries = [run_notes.summary(), run_merge.summary()]
    localities = {(x["used"] or x["selected"]).get("locality") for x in summaries}
    provenance = {
        "locality": "external" if "external" in localities else "local",
        "legacy": False,
        "tasks": {x["task"]: x["used"] or x["selected"] for x in summaries},
        "sources": sources_stamp,
        **({role_policy.STAMP: policy.stamp()} if policy.strict else {}),
    }
    with session_scope() as db:
        role_policy.ensure_current(db, project_id, "bible", ctx.params)
        brow = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id).with_for_update())
        if brow is not None and (brow.version or 0) != start_version:
            # Inzwischen bearbeitet: aktuellen Stand behalten, Ergebnis separat zur Prüfung anbieten
            brow.candidate = {
                "content": b.model_dump(),
                "created_at": utcnow().isoformat(),
                "provenance": provenance,
                "input_fingerprint": bi.fingerprint,
            }
            events.project_event(project_id, "bible")
            return {"chapters": len(bi.items), "reused_notes": reused, "conflict": True, "textai": summaries}
        if brow is None:
            brow = SeriesBible(project_id=project_id)
            db.add(brow)
        brow.content = b.model_dump()
        brow.version = (brow.version or 0) + 1
        brow.edited = False
        brow.input_fingerprint = bi.fingerprint
        brow.provenance = provenance
        brow.candidate = None
        brow.updated_at = utcnow()
        events.project_event(project_id, "bible")
    return {"chapters": len(bi.items), "reused_notes": reused, "textai": summaries}


def _late_write_guard(
    db: Any, vid: str, bible_version: int | None, kind: str, params: dict[str, Any]
) -> ScriptVersion:
    """Sperrt die Fassung für den späten Schreibvorgang und prüft, ob sich die Grundlage geändert hat.

    Zwischen Start und Antwort des Textmodells kann jemand freigeben oder die Serienbibel bearbeiten –
    das späte Ergebnis darf diese Entscheidung nicht überschreiben.
    """
    v = script_svc.get_version(db, vid, lock=True)
    if v.status != "draft":
        raise Conflict(
            "Die Fassung wurde während der Erzeugung freigegeben – das späte Ergebnis wurde verworfen.",
            "Lege mit „Neue Version bearbeiten“ einen Entwurf an und starte den Schritt dort erneut.",
        )
    if bible_version is not None:
        current = db.scalar(select(SeriesBible.version).where(SeriesBible.project_id == v.project_id))
        if current is not None and current != bible_version:
            raise Conflict(
                "Die Serienbibel wurde während der Erzeugung geändert – das Ergebnis wurde verworfen.",
                "Starte den Schritt erneut, damit die aktuelle Serienbibel berücksichtigt wird.",
            )
    role_policy.ensure_current(db, v.project_id, kind, params)
    return v


def _writing_roles(
    db: Any, v: ScriptVersion, kind: str, params: dict[str, Any]
) -> tuple[list[str], writing.RoleLimits | None]:
    """Rollennamen für den Prompt; ohne Begrenzung alle Rollen (Erzähler wird wie bisher ergänzt)."""
    policy = role_policy.ensure_current(db, v.project_id, kind, params)
    if not policy.strict and kind == "outline":
        script_svc.ensure_narrator(db, v.project_id)
        policy = role_policy.resolve(db, v.project_id)
    return policy.names, policy.limit


@handler("outline")
def outline(ctx: JobContext) -> dict[str, Any]:
    vid = ctx.params["version_id"]
    run = _task_run(ctx, "outline")
    with session_scope() as db:
        v = script_svc.get_version(db, vid)
        script_svc.ensure_editable(v)
        bible_c, bver = ti_plan.writing_bible(
            db, v.project_id, external=run.sel.get("locality") == "external"
        )
        names, limits = _writing_roles(db, v, "outline", ctx.params)
        settings = dict(v.settings or {})
    ctx.progress(step=f"Handlungsplan erstellen ({_target_label(run)})", done=0, total=1, force=True)
    o = run.call(lambda c: writing.make_outline(c, bible_c, settings, names, limits))
    ctx.check()
    with session_scope() as db:
        v = _late_write_guard(db, vid, bver, "outline", ctx.params)
        res = script_svc.apply_outline(db, v, o.model_dump(), bver)
        events.project_event(v.project_id, "script")
        if res["new_role_ids"]:
            events.project_event(v.project_id, "roles")
    return {**res, "textai": [run.summary()]}


@handler("scenes")
def scenes(ctx: JobContext) -> dict[str, Any]:
    vid = ctx.params["version_id"]
    run = _task_run(ctx, "scenes")
    with session_scope() as db:
        v = script_svc.get_version(db, vid)
        script_svc.ensure_editable(v)
        if not v.outline or not v.outline.get("chapters"):
            raise UserFacingError("Es gibt noch keinen Handlungsplan.", "Erstelle zuerst den Handlungsplan.")
        outline_c = dict(v.outline)
        bible_c, bver = ti_plan.writing_bible(
            db, v.project_id, external=run.sel.get("locality") == "external"
        )
        settings = dict(v.settings or {})
        names, limits = _writing_roles(db, v, "scenes", ctx.params)
    all_scenes = [(ci, ch, sc) for ci, ch in enumerate(outline_c["chapters"]) for sc in ch["scenes"]]
    written = 0
    for i, (ci, ch, sc) in enumerate(all_scenes):
        ctx.check()
        ctx.progress(
            step=f"Szenen schreiben ({_target_label(run)})",
            chapter=ch["title"],
            done=i,
            total=len(all_scenes),
            force=True,
        )
        with session_scope() as db:
            v = script_svc.get_version(db, vid)
            role_policy.ensure_current(db, v.project_id, "scenes", ctx.params)
            exists = db.scalar(
                select(ScriptBlock.id).where(ScriptBlock.version_id == vid, ScriptBlock.scene_id == sc["id"])
            )
            # Vorgeschichte = Zusammenfassungen aller Szenen davor (stets aus dem aktuellen Stand)
            before = script_svc.summary_before(dict(v.outline or {}), sc["id"])
        if exists:
            continue
        unit: dict[str, Any] = {
            "bible": bible_c,
            "outline": outline_c,
            "chapter_title": ch["title"],
            "scene": sc,
            "running_summary": before,
            "role_names": names,
            "settings": settings,
            "limits": limits,
        }
        scene = run.call(functools.partial(_scene_unit, unit))
        ctx.check()
        with session_scope() as db:
            v = _late_write_guard(db, vid, bver, "scenes", ctx.params)
            if db.scalar(
                select(ScriptBlock.id).where(ScriptBlock.version_id == vid, ScriptBlock.scene_id == sc["id"])
            ):
                continue  # inzwischen von einem anderen Vorgang geschrieben
            script_svc.append_scene(db, v, ci, sc["id"], scene, origin="llm")
            events.project_event(v.project_id, "script")
        written += 1
    return {"scenes_written": written, "scenes_total": len(all_scenes), "textai": [run.summary()]}


@handler("rewrite_scene")
def rewrite_scene(ctx: JobContext) -> dict[str, Any]:
    vid, scene_id = ctx.params["version_id"], ctx.params["scene_id"]
    instruction = ctx.params.get("instruction", "")
    run = _task_run(ctx, "rewrite_scene")
    with session_scope() as db:
        v = script_svc.get_version(db, vid)
        script_svc.ensure_editable(v)
        bl = [b for b in script_svc.blocks(db, vid) if b.scene_id == scene_id]
        if not bl:
            raise UserFacingError("Szene nicht gefunden.")
        roles = {r.id: r.name for r in db.scalars(select(Role).where(Role.project_id == v.project_id))}
        fixed = [script_svc.fixed_block_for_prompt(b, roles) for b in bl if b.manual]
        removed = list((v.outline or {}).get("removed_blocks", {}).get(scene_id, []))[-10:]
        sc = next(
            (s for ch in (v.outline or {}).get("chapters", []) for s in ch["scenes"] if s["id"] == scene_id),
            {"id": scene_id, "summary": "Szene überarbeiten", "target_words": 250},
        )
        chapter = db.get(ScriptChapter, bl[0].chapter_id)
        names, limits = _writing_roles(db, v, "rewrite_scene", ctx.params)
        bible_c, bver = ti_plan.writing_bible(
            db, v.project_id, external=run.sel.get("locality") == "external"
        )
        signature = script_svc.scene_signature(bl)
        args: dict[str, Any] = {
            "bible": bible_c,
            "outline": dict(v.outline or {}),
            "chapter_title": chapter.title if chapter else "",
            "scene": sc,
            # Stand unmittelbar VOR der Szene – nicht der gespeicherte Stand nach ihr
            "running_summary": script_svc.summary_before(dict(v.outline or {}), scene_id),
            "role_names": names,
            "settings": dict(v.settings or {}),
            "limits": limits,
        }
    ctx.progress(step=f"Szene neu schreiben ({_target_label(run)})", done=0, total=1, force=True)
    scene = run.call(
        lambda c: writing.write_scene(
            c, fixed_blocks=fixed, removed_texts=removed, instruction=instruction, **args
        )
    )
    ctx.check()
    with session_scope() as db:
        v = _late_write_guard(db, vid, bver, "rewrite_scene", ctx.params)
        bl = [b for b in script_svc.blocks(db, vid) if b.scene_id == scene_id]
        if not bl or script_svc.scene_signature(bl) != signature:
            raise Conflict(
                "Die Szene wurde während der Neufassung bearbeitet – das Ergebnis wurde verworfen, "
                "deine Änderungen bleiben erhalten.",
                "Starte „Neu schreiben“ erneut, wenn die Szene trotzdem ersetzt werden soll.",
            )
        script_svc.replace_scene_text(db, v, scene_id, scene, origin="llm")
        events.project_event(v.project_id, "script")
    return {"blocks": len(scene.blocks), "kept_manual": len(fixed), "textai": [run.summary()]}


# ---------------------------------------------------------------------------
# Schritt 4: Stimmen
# ---------------------------------------------------------------------------
@handler("voice_design")
def voice_design(ctx: JobContext) -> dict[str, Any]:
    voice_id = ctx.params["voice_id"]
    instruct, text = ctx.params["instruct"], ctx.params["text"]
    count = int(ctx.params.get("count", 3))
    with session_scope() as db:
        voice = voice_svc.get_voice(db, voice_id)
        voice_basis.ensure_generation_allowed(db, voice)  # Zuordnung kann sich seit dem Start geändert haben
        project_id = voice.project_id
        engine_id = ctx.params.get("engine", "qwen3-tts")
    engine = get_tts(engine_id)
    made = []
    base_seed = int(ctx.params.get("seed", int(time.time()) % 100000))
    for i in range(count):
        ctx.check()
        ctx.progress(step="Stimmvarianten erzeugen", done=i, total=count, force=True)
        res = engine.design(text, instruct, ctx.params.get("params", {}), base_seed + i)
        with session_scope() as db:
            c = VoiceDesignCandidate(
                voice_id=voice_id,
                instruct=instruct,
                text=text,
                path="",
                seed=base_seed + i,
                engine=engine.engine_id,
                model_id=res.model_id,
            )
            db.add(c)
            db.flush()
            rel, dur = voice_svc.save_synth(
                res,
                storage.rel(
                    storage.ensure_dir(storage.project_dir(project_id) / "voices" / voice_id / "design")
                ),
                f"{c.id}.wav",
            )
            c.path, c.duration_s = rel, dur
            made.append(c.id)
    events.project_event(project_id, "voices")
    return {"candidates": made}


@handler("voice_test")
def voice_test(ctx: JobContext) -> dict[str, Any]:
    text = ctx.params["text"]
    with session_scope() as db:
        vv = db.get(VoiceVersion, ctx.params["version_id"])
        if vv is None:
            raise UserFacingError("Stimmversion nicht gefunden.")
        voice = db.get(VoiceProfile, vv.voice_id)
        assert voice is not None
        ctx.progress(step="Testsatz synthetisieren", done=0, total=1, force=True)
        t0 = time.monotonic()
        res = voice_svc.synthesize(db, vv, text)
        dt = time.monotonic() - t0
        key = {
            "t": text,
            "v": vv.id,
            "p": vv.params,
            "r": voice_svc.text_hash(vv.ref_text),
            "a": vv.ref_audio_sha256,
            "m": f"{res.model_id}@{res.model_revision}",
        }
        name = f"test-{voice_svc.params_hash(key)}.wav"
        rel, dur = voice_svc.save_synth(
            res,
            storage.rel(
                storage.ensure_dir(storage.project_dir(voice.project_id) / "voices" / voice.id / "tests")
            ),
            name,
        )
    return {
        "path": rel,
        "duration": dur,
        "compute_seconds": round(dt, 2),
        "version_id": ctx.params["version_id"],
    }


@handler("block_preview")
def block_preview(ctx: JobContext) -> dict[str, Any]:
    with session_scope() as db:
        b = db.get(ScriptBlock, ctx.params["block_id"])
        if b is None:
            raise UserFacingError("Textblock nicht gefunden.")
        v = script_svc.get_version(db, b.version_id)
        plans = prod.build_plan(db, v, block_ids=[b.id])
        units = prod.all_units(plans)
        project_id = v.project_id
    if not units:
        raise UserFacingError("Dieser Block enthält keinen gesprochenen Text.")
    pieces = []
    for i, u in enumerate(units):
        ctx.check()
        ctx.progress(step="Block vorhören", done=i, total=len(units), force=True)
        with session_scope() as db:
            clip = prod.render_unit(db, project_id, u)
            pieces.append(audio.decode(storage.resolve(clip.path), sr=24000))
            pieces.append(audio.silence(prod.SENTENCE_GAP_MS, 24000))
    target = storage.project_dir(project_id) / "previews" / f"block-{ctx.params['block_id']}.wav"
    with storage.atomic_path(target) as tmp:
        audio.write_wav(tmp, np.concatenate(pieces), 24000)
    return {"path": storage.rel(target)}


# ---------------------------------------------------------------------------
# Schritt 6: Probesynthese, Vorschau, Produktion
# ---------------------------------------------------------------------------
BENCH_TEXTS = [
    "Der Regen hatte am Abend nachgelassen, und über dem Hafen hing ein feiner Nebel.",
    "Glaubst du wirklich, dass wir den Schlüssel noch vor Mitternacht finden?",
    "Niemand im Dorf sprach über das alte Haus am Waldrand, doch jeder kannte seine Geschichte.",
]


@handler("benchmark")
def benchmark(ctx: JobContext) -> dict[str, Any]:
    s = get_settings()
    project_id = ctx.project_id
    with session_scope() as db:
        q = select(VoiceProfile).where(
            VoiceProfile.current_version_id.is_not(None), VoiceProfile.locked.is_(False)
        )
        if project_id:
            q = q.where(VoiceProfile.project_id == project_id)
        voices = db.scalars(q).all()
        by_engine: dict[str, str] = {}
        for vp in voices:
            vv = db.get(VoiceVersion, vp.current_version_id)
            if vv:
                by_engine.setdefault(vv.engine, vv.id)
    if not by_engine:
        raise UserFacingError(
            "Keine bestätigte Stimme vorhanden.", "Bestätige in Schritt 4 mindestens eine Stimme."
        )
    results = {}
    total = len(by_engine) * len(BENCH_TEXTS) + 1
    done = 0
    all_audio = []
    for engine, vid in by_engine.items():
        comp = 0.0
        dur = 0.0
        chars = 0
        for text in BENCH_TEXTS:
            ctx.check()
            ctx.progress(step=f"Probesynthese {engine}", done=done, total=total, force=True)
            with session_scope() as db:
                vv = db.get(VoiceVersion, vid)
                assert vv is not None
                t0 = time.monotonic()
                res = voice_svc.synthesize(db, vv, text)
                comp += time.monotonic() - t0
            d = res.samples.size / res.sample_rate
            dur += d
            chars += len(text)
            all_audio.append(audio.resample(res.samples, res.sample_rate, 24000))
            done += 1
        with session_scope() as db:
            db.add(
                Benchmark(
                    engine=engine,
                    model_id=res.model_id,
                    rtf=round(comp / max(dur, 1e-3), 4),
                    chars_per_audio_second=round(chars / max(dur, 1e-3), 3),
                    cpu_threads=s.cpu_threads,
                    test_mode=s.test_mode,
                    details={"audio_seconds": round(dur, 2), "compute_seconds": round(comp, 2)},
                )
            )
        results[engine] = {"rtf": round(comp / max(dur, 1e-3), 3), "audio_seconds": round(dur, 2)}
    # Mischung/Export messen
    ctx.progress(step="Mischung messen", done=done, total=total, force=True)
    tmp = storage.ensure_dir(storage.tmp_dir() / f"bench-{ctx.job_id}")
    src = tmp / "in.wav"
    audio.write_wav(src, np.concatenate(all_audio), 24000)
    t0 = time.monotonic()
    prod._ffmpeg(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-af",
            f"loudnorm=I={s.export_loudness_lufs}:TP={s.export_true_peak_db}",
            "-ar",
            "44100",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(tmp / "out.mp3"),
        ]
    )
    mix_t = time.monotonic() - t0
    mix_dur = audio.wav_duration(src)
    storage.remove_tree(tmp)
    with session_scope() as db:
        db.add(
            Benchmark(
                engine="mix",
                model_id="ffmpeg",
                rtf=round(mix_t / max(mix_dur, 1e-3), 4),
                chars_per_audio_second=0,
                cpu_threads=s.cpu_threads,
                test_mode=s.test_mode,
                details={},
            )
        )
    results["mix"] = {"rtf": round(mix_t / max(mix_dur, 1e-3), 4)}
    return {"results": results}


def _production_context(db: Any, production_id: str) -> tuple[Production, ScriptVersion, Project]:
    p = db.get(Production, production_id)
    if p is None:
        raise UserFacingError("Produktion nicht gefunden.")
    v = script_svc.get_version(db, p.script_version_id)
    project = db.get(Project, p.project_id)
    assert project is not None
    return p, v, project


def _check_voices(db: Any, plans: list[prod.ChapterPlan]) -> None:
    for vid in {u.voice_version_id for u in prod.all_units(plans)}:
        vv = db.get(VoiceVersion, vid)
        if vv is None:
            raise UserFacingError("Eine Stimmversion fehlt.")
        voice_svc.ensure_synthesis_allowed(db, vv)


def _throttled(fn: Any, every: float = 2.0) -> Any:
    """Abbruchprüfung höchstens alle ``every`` Sekunden (wird während FFmpeg-Läufen gepollt)."""
    last = [0.0]

    def call() -> None:
        now = time.monotonic()
        if now - last[0] >= every:
            last[0] = now
            fn()

    return call


@handler("production")
def production(ctx: JobContext) -> dict[str, Any]:
    pid = ctx.params["production_id"]
    abort = _throttled(ctx.check)
    with session_scope() as db:
        p, v, project = _production_context(db, pid)
        if v.status != "approved":
            raise UserFacingError(
                "Nur freigegebene Skriptversionen dürfen vollständig produziert werden.",
                "Gib das Skript in Schritt 5 frei.",
                403,
            )
        if (p.plan or {}).get("chapters"):
            # Unveränderliche Besetzung: Fortsetzen nutzt den beim Start festgelegten Plan, nicht die
            # inzwischen aktuelle Stimmversion einer Rolle (sonst klänge ein Teil des Buchs anders).
            plans = prod.plan_from_json(p.plan)
        else:
            plans = prod.build_plan(db, v)
            p.plan = {**(p.plan or {}), **prod.plan_to_json(plans)}
        # Eingefrorene Audioressourcen: Rechte und Originale bei jedem (Wieder-)Start prüfen, bevor
        # Rechenzeit in die Vertonung fließt
        inserts = list(((p.plan or {}).get("inserts") or {}).get("items", []))
        placement.check_rights(db, inserts)
        _check_voices(db, plans)  # Berechtigung trotzdem bei jedem (Wieder-)Start aktuell prüfen
        p.status = "rendering"
        project_id = p.project_id
        storage.require_free_space(
            prod.estimate(db, plans)["bytes_needed"] // 2 + placement.frozen_cost(inserts)["added_bytes"] // 2
        )
    placement.verify_all(inserts)
    units = prod.all_units(plans)
    unit_chapter = {u.key: c.title for c in plans for b in c.blocks for u in b.sentences}
    total = len(units)
    rendered = 0
    for i, u in enumerate(units):
        ctx.check()
        ctx.progress(
            step="Sätze vertonen",
            chapter=unit_chapter.get(u.key, ""),
            done=i,
            total=total,
            extra={"block": u.block_stable_id},
        )
        with session_scope() as db:
            cached = prod.selected_clip(db, u.key)
            clip = prod.render_unit(db, project_id, u)  # prüft die Berechtigung auch bei Cache-Treffern
            if cached is None or cached.id != clip.id:
                rendered += 1
    pcm = insert_tasks.working_copies(ctx, project_id, inserts, abort)
    ctx.progress(step="Kapitel mischen", done=0, total=len(plans) + 1, force=True)
    remixed = assembled = 0
    out_dir = storage.project_dir(project_id) / "exports" / pid
    chapter_wavs: list[tuple[int, str, Path]] = []
    with session_scope() as db:
        p, v, project = _production_context(db, pid)
        mix_fps = dict(p.mix_fingerprints or {})
        mix_settings = {"lufs": get_settings().export_loudness_lufs, "tp": get_settings().export_true_peak_db}
        sound = (p.plan or {}).get("sound")
        narrator_roles = {
            r.id
            for r in db.scalars(select(Role).where(Role.project_id == project_id, Role.kind == "narrator"))
        }
    for n, cp in enumerate(plans):
        ctx.check()
        ctx.progress(step="Kapitel mischen", chapter=cp.title, done=n, total=len(plans) + 1, force=True)
        wav = out_dir / "kapitel" / f"kapitel-{n + 1:02d}.wav"
        chapter_sound = sound_plans.chapter_events(sound, cp.stable_id)
        mine = [i for i in inserts if i["chapter_sid"] == cp.stable_id]
        inner = any(i["pos"] in ("before", "after") for i in mine)
        with session_scope() as db:
            fp = prod.chapter_fingerprint(db, cp, mix_settings, chapter_sound)
            if (
                mix_fps.get(str(cp.idx)) != fp
                or not wav.exists()
                or (inner and assembly.read_layout(wav) is None)
            ):
                assembly.layout_path(wav).unlink(missing_ok=True)
                mixed = prod.mix_chapter(
                    db,
                    project_id,
                    cp,
                    wav,
                    abort=abort,
                    sound_events=chapter_sound,
                    narrator_roles=narrator_roles,
                )
                assembly.write_layout(wav, mixed)
                remixed += 1
                mix_fps[str(cp.idx)] = fp
                prow = db.get(Production, pid)
                assert prow is not None
                prow.mix_fingerprints = dict(mix_fps)
        # Audioressourcen erst nach der Sprachmischung einfügen: unverändert, ohne Lautheitsanpassung.
        # Eine reine Platzierungsänderung erneuert so nur diese Montage und den Export.
        mkey, montage = f"inserts:{cp.idx}", out_dir / "kapitel" / f"montage-{n + 1:02d}.wav"
        if mine:
            mfp = assembly.fingerprint(fp, mine)
            if mix_fps.get(mkey) != mfp or not montage.exists():
                ctx.progress(message="Audioressourcen einfügen", force=True)
                assembly.assemble(wav, assembly.read_layout(wav) or {}, mine, pcm, montage, abort)
                assembled += 1
                mix_fps[mkey] = mfp
                insert_tasks.save_fingerprints(pid, mix_fps)
        elif mkey in mix_fps:
            mix_fps.pop(mkey)
            insert_tasks.save_fingerprints(pid, mix_fps)
            montage.unlink(missing_ok=True)
        chapter_wavs.append((cp.idx, cp.title, montage if mine else wav))
    with session_scope() as db:
        p, v, project = _production_context(db, pid)
        export_fp = prod.export_fingerprint(
            project, mix_fps, [c.title for c in plans], sound_credits.for_plan(db, p.plan)
        )
        have = db.scalars(select(ExportFile).where(ExportFile.production_id == pid)).all()
        if p.export_fingerprint == export_fp and have and all(storage.resolve(e.path).exists() for e in have):
            p.status = "done"
            return {
                "exports": len(have),
                "reused": True,
                "sentences": total,
                "rendered": rendered,
                "chapters_remixed": remixed,
                "chapters_assembled": assembled,
            }
        p.status = "exporting"
    ctx.progress(step="Exportieren (WAV, MP3, M4B)", done=len(plans), total=len(plans) + 1, force=True)
    # Jeder Export landet in einem eigenen Verzeichnis; erst nach Prüfung und Commit werden die alten
    # Dateien entfernt. Ein Fehler oder Abbruch lässt den letzten gültigen Export vollständig stehen.
    run_dir = out_dir / "runs" / new_id()
    old_paths: list[str] = []
    try:
        with session_scope() as db:
            p, v, project = _production_context(db, pid)
            old_paths = [
                e.path for e in db.scalars(select(ExportFile).where(ExportFile.production_id == pid))
            ]
            exports = prod.export_all(
                db,
                project,
                pid,
                chapter_wavs,
                run_dir,
                export_fp,
                progress=lambda label: ctx.progress(message=label, force=True),
                abort=abort,
                credits=sound_credits.for_plan(db, p.plan),
            )
            ctx.check()  # letzter Abbruchpunkt vor dem Veröffentlichen
            new_paths = {e.path for e in exports}
            p.export_fingerprint = export_fp
            p.status = "done"
            p.finished_at = utcnow()
            project.last_step = 7
            result = {
                "exports": len(exports),
                "chapters": len(plans),
                "sentences": total,
                "rendered": rendered,
                "chapters_remixed": remixed,
                "chapters_assembled": assembled,
                "inserts": len(inserts),
            }
    except BaseException:
        storage.remove_tree(run_dir)
        raise
    _remove_old_exports(out_dir, old_paths, new_paths)
    events.project_event(project_id, "production")
    return result


def _remove_old_exports(out_dir: Path, old_paths: list[str], keep: set[str]) -> None:
    for rel in old_paths:
        if rel not in keep:
            try:
                storage.resolve(rel).unlink(missing_ok=True)
            except Exception:  # Aufräumen darf den erfolgreichen Export nicht scheitern lassen
                log.warning("Alter Export konnte nicht entfernt werden (Produktion %s)", out_dir.name)
    runs = out_dir / "runs"
    if runs.exists():
        for d in runs.iterdir():
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()


@handler("preview")
def preview(ctx: JobContext) -> dict[str, Any]:
    vid = ctx.params["version_id"]
    abort = _throttled(ctx.check)
    with session_scope() as db:
        v = script_svc.get_version(db, vid)
        project_id = v.project_id
        p = db.get(Production, ctx.params["production_id"]) if ctx.params.get("production_id") else None
        if p is not None and (p.plan or {}).get("chapters"):
            plans = prod.plan_from_json(p.plan)  # Wiederholung nutzt dieselbe Vorschau
        else:
            chosen = ((p.plan or {}).get("preview") or {}).get("block_ids") if p is not None else None
            plans = prod.build_plan(db, v, block_ids=chosen or prod.preview_blocks(db, vid))
        _check_voices(db, plans)
        if p is None:  # Aufträge aus älteren Versionen ohne vorab angelegte Vorschau
            p = Production(project_id=project_id, script_version_id=vid, kind="preview")
            db.add(p)
        p.plan = {**(p.plan or {}), **prod.plan_to_json(plans)}
        inserts = list((p.plan.get("inserts") or {}).get("items", []))
        placement.check_rights(db, inserts)
        p.status = "rendering"
        p.job_id = ctx.job_id
        db.flush()
        pid = p.id
    placement.verify_all(inserts)
    units = prod.all_units(plans)
    for i, u in enumerate(units):
        ctx.check()
        ctx.progress(step="Vorschau vertonen", done=i, total=len(units) + 1)
        with session_scope() as db:
            prod.render_unit(db, project_id, u)
    pcm = insert_tasks.working_copies(ctx, project_id, inserts, abort)
    ctx.progress(step="Vorschau mischen", done=len(units), total=len(units) + 1, force=True)
    out_dir = storage.project_dir(project_id) / "exports" / pid
    with session_scope() as db:
        wav = out_dir / "vorschau.wav"
        if inserts:
            # Dieselbe Montage wie in der Produktion, beschränkt auf den Ausschnitt
            insert_tasks.preview_montage(db, project_id, plans, inserts, pcm, wav, abort)
        else:
            merged = prod.ChapterPlan(0, "Vorschau", [b for c in plans for b in c.blocks])
            prod.mix_chapter(db, project_id, merged, wav, loudnorm=True, abort=abort)
        mp3 = out_dir / "vorschau.mp3"
        project = db.get(Project, project_id)
        assert project is not None
        with storage.atomic_path(mp3) as tmp:
            prod._ffmpeg(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(wav),
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "128k",
                    *prod._meta_args(project, "Vorschau", "TESTMODUS" if get_settings().test_mode else ""),
                    "-f",
                    "mp3",
                    str(tmp),
                ],
                abort=abort,
            )
        ctx.check()
        for old in db.scalars(select(ExportFile).where(ExportFile.production_id == pid)).all():
            db.delete(old)
        db.flush()
        prod._register(db, pid, "preview", None, "Vorschau", mp3, "")
        wav.unlink(missing_ok=True)
        done_p = db.get(Production, pid)
        assert done_p is not None
        done_p.status = "done"
        done_p.finished_at = utcnow()
    return {"production_id": pid}


@handler("rerender")
def rerender(ctx: JobContext) -> dict[str, Any]:
    key = ctx.params["cache_key"]
    with session_scope() as db:
        base = db.scalar(select(RenderClip).where(RenderClip.cache_key == key).order_by(RenderClip.variant))
        if base is None:
            raise UserFacingError("Satz nicht gefunden.")
        unit = prod.SentenceUnit(key, base.text, base.voice_version_id, "", 0)
        ctx.progress(step="Satz neu vertonen", done=0, total=1, force=True)
        variants = db.scalars(select(RenderClip.variant).where(RenderClip.cache_key == key)).all()
        clip = prod.render_unit(db, base.project_id, unit, variant=max(variants) + 1)
        return {"clip_id": clip.id, "variant": clip.variant}


# ---------------------------------------------------------------------------
# Einrichtung: Modelle laden
# ---------------------------------------------------------------------------
def _download(url: str, target: Path, ctx: JobContext, label: str) -> None:
    storage.ensure_dir(target.parent)
    with (
        storage.atomic_path(target) as tmp,
        httpx.Client(follow_redirects=True, timeout=60) as c,
        c.stream("GET", url) as r,
    ):
        if r.status_code >= 400:
            raise UserFacingError(
                f"Download fehlgeschlagen (HTTP {r.status_code}): {label}",
                "Prüfe die Internetverbindung des Servers und versuche es erneut.",
            )
        total = int(r.headers.get("content-length") or 0)
        got = 0
        with open(tmp, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
                got += len(chunk)
                if total:
                    ctx.progress(message=f"{label}: {got / 1e6:.0f} / {total / 1e6:.0f} MB")
        if total and got != total:
            raise UserFacingError(f"Download unvollständig: {label}", "Erneut versuchen.")


def _safe_extract(archive: Path, dest: Path) -> None:
    with tarfile.open(archive, "r:bz2") as tf:
        for m in tf.getmembers():
            target = (dest / m.name).resolve()
            if dest.resolve() not in target.parents and target != dest.resolve():
                raise UserFacingError("Unsicheres Archiv abgelehnt.")
            if m.issym() or m.islnk():
                raise UserFacingError("Archiv mit Links abgelehnt.")
        tf.extractall(dest, filter="data")


@handler("model_download_asr")
def model_download_asr(ctx: JobContext) -> dict[str, Any]:
    s = get_settings()
    keys = set(ctx.params.get("keys") or [])
    done = []
    specs = [whisper_spec(s.asr_model), *SEGMENTATION.values(), *EMBEDDING.values(), SEPARATION]
    todo = [sp for sp in specs if sp.key in keys]
    for i, spec in enumerate(todo):
        ctx.check()
        ctx.progress(step="Modelle laden", chapter=spec.label, done=i, total=len(todo), force=True)
        if spec.hf_repo:
            from huggingface_hub import snapshot_download

            snapshot_download(spec.hf_repo, cache_dir=str(s.hf_cache_dir))
        elif spec.url:
            target = s.sherpa_dir / Path(spec.url).name
            _download(spec.url, target, ctx, spec.label)
            if target.suffixes[-2:] == [".tar", ".bz2"]:
                _safe_extract(target, s.sherpa_dir)
                target.unlink(missing_ok=True)
        done.append(spec.key)
    return {"installed": done}


@handler("model_download_tts")
def model_download_tts(ctx: JobContext) -> dict[str, Any]:
    s = get_settings()
    keys = set(ctx.params.get("keys") or [])
    todo = [sp for sp in tts_specs() if sp.key in keys]
    done = []
    for i, spec in enumerate(todo):
        ctx.check()
        ctx.progress(step="Modelle laden", chapter=spec.label, done=i, total=len(todo), force=True)
        if spec.key == "tts-piper":
            voice = ctx.params.get("piper_voice") or s.piper_default_voice
            for ext in (".onnx", ".onnx.json"):
                _download(
                    piper_voice_url(voice, ext), s.piper_dir / f"{voice}{ext}", ctx, f"Piper {voice}{ext}"
                )
        elif spec.hf_repo:
            from huggingface_hub import snapshot_download

            snapshot_download(spec.hf_repo, cache_dir=str(s.hf_cache_dir))
        done.append(spec.key)
    return {"installed": done}


@handler("ollama_pull")
def ollama_pull(ctx: JobContext) -> dict[str, Any]:
    """Ausdrücklicher Modell-Download über die Einrichtung (getrennt von der Laufzeit-KI)."""
    from ..models import TextAIProfile

    with session_scope() as db:
        pid = ctx.params.get("profile_id")
        p = (
            db.get(TextAIProfile, pid)
            if pid
            else ti_store.local_profiles(db)[0]
            if ti_store.local_profiles(db)
            else None
        )
        if p is None or p.kind != "ollama":
            raise UserFacingError("Keine Ollama-Verbindung gefunden.", "Einrichtung → KI-Anbieter prüfen.")
        if ti_store.profile_locality(p) != "local":
            raise UserFacingError("Modelle werden nur in lokale Ollama-Instanzen geladen.")
        adapter = ti_store.adapter_for(db, p)
        model = str(ctx.params.get("model") or p.default_model)
    ctx.progress(step=f"Ollama lädt {model}", done=0, total=1, force=True)

    def cb(frac: float, status: str) -> None:
        ctx.progress(done=round(frac, 3), total=1, message=status[:120])

    adapter.pull(model, cb)
    return {"model": model}


from . import insert_tasks, sound_tasks  # noqa: E402, F401 – registriert weitere Handler
