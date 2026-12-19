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
from ..engines.catalog import EMBEDDING, SEGMENTATION, piper_voice_url, tts_specs, whisper_spec
from ..errors import Conflict, UserFacingError
from ..jobs import JobContext, handler
from ..models import (
    AsrChunk,
    Benchmark,
    ChapterNote,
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
    TranscriptOp,
    VoiceDesignCandidate,
    VoiceProfile,
    VoiceVersion,
    new_id,
    utcnow,
)
from ..services import casting, writing
from ..services import production as prod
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
        src.diarization_status = "none"
        events.project_event(src.project_id, "transcript")
    return {"segments": n, "chunks": total}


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
def _speaker_embedding(dia: Any, samples: np.ndarray, turns: list[tuple[float, float]]) -> list[float]:
    turns = sorted(turns, key=lambda t: -(t[1] - t[0]))[:8]
    pieces = [samples[int(a * 16000) : int(b * 16000)] for a, b in turns]
    pieces = [p for p in pieces if p.size > 16000 * 0.5]
    if not pieces:
        return []
    joined = np.concatenate(pieces)[: 16000 * 30]
    return [round(float(x), 6) for x in dia.embed(joined)]


@handler("diarize")
def diarize(ctx: JobContext) -> dict[str, Any]:
    s = get_settings()
    project_id = ctx.project_id
    assert project_id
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
        color_offset = len(db.scalars(select(Speaker.id).where(Speaker.project_id == project_id)).all())
        project = db.get(Project, project_id)
        # Der Wert beim Start gilt (auch bei späterer Änderung am Projekt während des Laufs)
        stored = project.max_speakers if project else None
        limit = spk.max_speakers(ctx.params.get("max_speakers") or stored)
    merged_total = 0
    if not sources:
        raise UserFacingError("Keine transkribierte Quelle gefunden.", "Starte zuerst die Transkription.")
    dia = get_diarizer()
    total = len(sources)
    for n, (sid, name, analysis_rel, duration, status) in enumerate(sources):
        ctx.check()
        if status == "done" and not ctx.params.get("force"):
            continue
        ctx.progress(step="Sprecher erkennen", chapter=name, done=n, total=total, force=True)
        if not analysis_rel:
            raise UserFacingError(f"Analysedatei fehlt: {name}", "Quelle in Schritt 1 erneut analysieren.")
        analysis = storage.resolve(analysis_rel)
        win = max(60, s.diarization_window_seconds)
        # Fensterweise analysieren (begrenzt RAM), danach fensterübergreifend clustern
        local: list[dict[str, Any]] = []
        t = 0.0
        while t < duration:
            ctx.check()
            end = min(duration, t + win)
            samples, _ = audio.read_wav(analysis, t, end)

            def cb(frac: float, t: float = t, n: int = n, end: float = end, dur: float = duration) -> None:
                ctx.progress(done=n + min(0.9, (t + frac * (end - t)) / max(dur, 1) * 0.9), total=total)

            turns = dia.diarize(samples, progress=cb)
            by_spk: dict[int, list[tuple[float, float]]] = defaultdict(list)
            for tt in turns:
                by_spk[tt.speaker].append((tt.start, tt.end))
            for k, tl in by_spk.items():
                emb = _speaker_embedding(dia, samples, tl)
                local.append(
                    {"key": f"{t}:{k}", "window": t, "emb": emb, "turns": [(a + t, b + t) for a, b in tl]}
                )
            t = end
        clusters = cluster_local_speakers(local, s.speaker_cluster_threshold)
        clusters, merged = spk.limit_clusters(clusters, limit)
        merged_total += merged
        if merged:
            ctx.progress(
                message=f"{name}: auf {limit} Sprecher begrenzt ({merged} kleine Gruppen zugeordnet)",
                force=True,
            )
        with session_scope() as db:
            src = _source(db, sid)
            spk.reset_source_diarization(db, src)
            all_turns: list[tuple[float, float, str]] = []
            for k, c in enumerate(clusters):
                sp = Speaker(
                    project_id=project_id,
                    source_id=sid,
                    label=f"S{k + 1}",
                    name=f"Sprecher {k + 1}",
                    color=spk.color_for(color_offset + k),
                    embedding=c["emb"],
                    speech_seconds=round(sum(b - a for a, b in c["turns"]), 2),
                )
                db.add(sp)
                db.flush()
                for a, b in c["turns"]:
                    db.add(DiarizationTurn(source_id=sid, speaker_id=sp.id, start_s=a, end_s=b))
                    all_turns.append((a, b, sp.id))
            color_offset += len(clusters)
            spk.apply_assignment(db, src, all_turns)
            db.flush()
            ctx.progress(step="Hörproben auswählen", chapter=name, done=n + 0.95, total=total, force=True)
            if source_allows(src, "voice"):  # Hörproben nur aus Stimmquellen
                for sp in db.scalars(select(Speaker).where(Speaker.source_id == sid)).all():
                    spk.select_clips(db, sp)
            src.diarization_status = "done"
    with session_scope() as db:
        matches = spk.update_matches(db, project_id)
        events.project_event(project_id, "speakers")
    return {
        "sources": total,
        "match_suggestions": matches,
        "max_speakers": limit,
        "merged_by_limit": merged_total,
    }


def cluster_local_speakers(local: list[dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    """Gruppiert fensterweise erkannte Sprecher über Fenster hinweg.

    Zwei lokale Sprecher aus demselben Fenster wurden dort bereits als verschiedene Personen getrennt –
    sie dürfen nie demselben Cluster beitreten (auch wenn sich die Stimmen ähneln).
    """
    clusters: list[dict[str, Any]] = []
    for item in local:
        best = None
        for c in clusters:
            if item.get("window") in c["windows"]:
                continue
            sim = spk.cosine(c["emb"], item["emb"]) if c["emb"] and item["emb"] else 0
            if sim >= threshold and (best is None or sim > best[0]):
                best = (sim, c)
        if best is None:
            clusters.append(
                {"emb": item["emb"], "turns": list(item["turns"]), "n": 1, "windows": {item.get("window")}}
            )
        else:
            c = best[1]
            c["turns"] += item["turns"]
            c["windows"].add(item.get("window"))
            if c["emb"] and item["emb"]:
                v = (np.asarray(c["emb"]) * c["n"] + np.asarray(item["emb"])) / (c["n"] + 1)
                c["emb"] = (v / (np.linalg.norm(v) or 1)).round(6).tolist()
            c["n"] += 1
    clusters.sort(key=lambda c: -sum(b - a for a, b in c["turns"]))
    return clusters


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
    created = 0
    with session_scope() as db:
        roles = {r.name.lower(): r for r in db.scalars(select(Role).where(Role.project_id == project_id))}
        count = len(roles)
        for sug in result.roles:
            if sug.speaker_label not in ri.label_map:
                continue
            sid = ri.label_map[sug.speaker_label]
            name = spk.clean_name(sug.name)
            role = roles.get(name.lower())
            ev = [
                {
                    "segment_id": ri.seg_map.get(e.segment_id, e.segment_id),
                    "quote": e.quote,
                    "via": used.get("locality", "local"),
                }
                for e in sug.evidence
            ]
            if role is None:
                role = Role(
                    project_id=project_id,
                    name=name,
                    kind=sug.kind,
                    color=spk.color_for(count),
                    speaker_ids=[sid],
                    suggested=True,
                    confirmed=False,
                    confidence=sug.confidence,
                    evidence=ev,
                    description=sug.reason,
                    origin="speaker",
                )
                db.add(role)
                roles[name.lower()] = role
                count += 1
                created += 1
            else:
                role.speaker_ids = sorted({*(role.speaker_ids or []), sid})
                if not role.confirmed:
                    role.evidence = [*(role.evidence or []), *ev][:8]
        events.project_event(project_id, "roles")
    return {"suggestions": len(result.roles), "created": created, "textai": [run.summary()]}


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


def _note_keys(run: TaskRun, project_id: str, text: str) -> list[str]:
    sel = run.sel
    keys = [
        ti_plan.chapter_cache_key(
            project_id,
            text,
            profile_id=sel["profile_id"],
            target_fp=sel.get("target_fp"),
            model=sel["model"],
            context_tokens=int(sel.get("context_tokens") or 8192),
        )
    ]
    fb = sel.get("fallback")
    if fb:
        keys.append(_fallback_key(project_id, text, fb))
    return keys


def _fallback_key(project_id: str, text: str, fb: dict[str, Any]) -> str:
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
    )


def _notes_unit(it: dict[str, Any], c: writing.TextClient) -> writing.ChapterNotes:
    return writing.chapter_notes(c, it["title"], it["text"], it["ref"])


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
        keys = _note_keys(run_notes, project_id, it["text"])
        with session_scope() as db:
            cached = ti_plan.cached_note(db, it, keys, legacy_model)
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
        n = run_notes.call(functools.partial(_notes_unit, it))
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
    b = run_merge.call(lambda c: writing.reduce_bible(c, notes))
    summaries = [run_notes.summary(), run_merge.summary()]
    localities = {(x["used"] or x["selected"]).get("locality") for x in summaries}
    provenance = {
        "locality": "external" if "external" in localities else "local",
        "legacy": False,
        "tasks": {x["task"]: x["used"] or x["selected"] for x in summaries},
    }
    with session_scope() as db:
        brow = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id).with_for_update())
        if brow is not None and (brow.version or 0) != start_version:
            # Inzwischen bearbeitet: aktuellen Stand behalten, Ergebnis separat zur Prüfung anbieten
            brow.candidate = {
                "content": b.model_dump(),
                "created_at": utcnow().isoformat(),
                "provenance": provenance,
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


def _role_names(db: Any, project_id: str) -> tuple[list[str], dict[str, str]]:
    roles = db.scalars(select(Role).where(Role.project_id == project_id)).all()
    names = [r.name for r in roles]
    return names, {r.name: r.id for r in roles}


def _late_write_guard(db: Any, vid: str, bible_version: int | None) -> ScriptVersion:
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
    return v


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
        script_svc.ensure_narrator(db, v.project_id)
        names, _ = _role_names(db, v.project_id)
        settings = dict(v.settings or {})
    ctx.progress(step=f"Handlungsplan erstellen ({_target_label(run)})", done=0, total=1, force=True)
    o = run.call(lambda c: writing.make_outline(c, bible_c, settings, names))
    ctx.check()
    with session_scope() as db:
        v = _late_write_guard(db, vid, bver)
        existing = script_svc.chapters(db, vid)
        used_scene_ids = set(
            db.scalars(select(ScriptBlock.scene_id).where(ScriptBlock.version_id == vid)).all()
        ) - {""}
        outline_d = o.model_dump()
        renamed = script_svc.dedupe_scene_ids(outline_d, used_scene_ids)
        chapter_ids: list[str] = []
        if not used_scene_ids and not db.scalar(select(ScriptBlock.id).where(ScriptBlock.version_id == vid)):
            for ch in existing:
                db.delete(ch)
            db.flush()
            offset = 0
        else:
            # Vorhandener Text bleibt in seinen Kapiteln; leere Kapitel werden ersetzt. Der neue Plan bekommt
            # eigene Kapitel, damit keine Szene in ein Kapitel mit anderem Inhalt geschrieben wird.
            keep = []
            for ch in existing:
                if db.scalar(select(ScriptBlock.id).where(ScriptBlock.chapter_id == ch.id).limit(1)):
                    keep.append(ch)
                else:
                    db.delete(ch)
            db.flush()
            for i, ch in enumerate(keep):
                ch.idx = i
            offset = len(keep)
        for i, co in enumerate(o.chapters):
            ch = ScriptChapter(version_id=vid, idx=offset + i, title=co.title, summary=co.summary)
            db.add(ch)
            db.flush()
            chapter_ids.append(ch.id)
        v.outline = {**outline_d, "chapter_ids": chapter_ids, "scene_summaries": {}, "running_summary": {}}
        v.bible_version = bver
        v.title = o.title[:200]
        v.updated_at = utcnow()
        # Rückkopplung zur Besetzung: neue Figuren werden Rollen (ohne Stimme → Besetzungsabgleich)
        new_roles = casting.ensure_outline_roles(db, v.project_id, outline_d.get("new_characters") or [])
        casting.apply_rule_briefs(
            db, v.project_id, [r.id for r in new_roles], overwrite=False, only_empty=True
        )
        events.project_event(v.project_id, "script")
        if new_roles:
            events.project_event(v.project_id, "roles")
    return {
        "chapters": len(o.chapters),
        "kept_chapters": offset,
        "renamed_scene_ids": renamed,
        # nur IDs, keine Namen im Auftragsergebnis
        "new_role_ids": [r.id for r in new_roles],
        "textai": [run.summary()],
    }


def _new_block(
    v: ScriptVersion, chapter: ScriptChapter, scene_id: str, b: writing.SceneBlock, role_ids: dict[str, str]
) -> ScriptBlock:
    return ScriptBlock(
        version_id=v.id,
        chapter_id=chapter.id,
        position=0,
        scene_id=scene_id,
        role_id=role_ids.get(b.role),
        text=script_svc.spoken_text(b.text),
        direction=b.direction,
        pause_ms=b.pause_ms,
        origin="llm",
        manual=False,
    )


def _outline_chapter(db: Any, v: ScriptVersion, ci: int) -> ScriptChapter:
    """Kapitel zum Planeintrag ``ci`` – fehlt es (gelöscht oder nachträglich geplant), wird es angelegt."""
    outline_c = dict(v.outline or {})
    ids = list(outline_c.get("chapter_ids") or [])
    chapter = db.get(ScriptChapter, ids[ci]) if ci < len(ids) and ids[ci] else None
    if chapter is None and not outline_c.get("chapter_ids"):
        # Altbestand ohne Zuordnung: nach Reihenfolge
        chs = script_svc.chapters(db, v.id)
        chapter = chs[ci] if ci < len(chs) else None
    if chapter is not None and chapter.version_id == v.id:
        return chapter
    co = outline_c["chapters"][ci]
    n = len(script_svc.chapters(db, v.id))
    chapter = ScriptChapter(
        version_id=v.id, idx=n, title=co.get("title", f"Kapitel {ci + 1}"), summary=co.get("summary", "")
    )
    db.add(chapter)
    db.flush()
    while len(ids) <= ci:
        ids.append("")
    ids[ci] = chapter.id
    v.outline = {**outline_c, "chapter_ids": ids}
    return chapter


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
        names, _ = _role_names(db, v.project_id)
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
        }
        scene = run.call(functools.partial(_scene_unit, unit))
        ctx.check()
        with session_scope() as db:
            v = _late_write_guard(db, vid, bver)
            if db.scalar(
                select(ScriptBlock.id).where(ScriptBlock.version_id == vid, ScriptBlock.scene_id == sc["id"])
            ):
                continue  # inzwischen von einem anderen Vorgang geschrieben
            chapter = _outline_chapter(db, v, ci)
            _, role_ids = _role_names(db, v.project_id)
            rows = script_svc.ordered_blocks(db, chapter.id)
            rows += [_new_block(v, chapter, sc["id"], b, role_ids) for b in scene.blocks]
            for r in rows:
                db.add(r)
            script_svc.set_order(rows)
            script_svc.store_scene_summary(v, sc["id"], scene.scene_summary)
            v.updated_at = utcnow()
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
        names, _ = _role_names(db, v.project_id)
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
        }
    ctx.progress(step=f"Szene neu schreiben ({_target_label(run)})", done=0, total=1, force=True)
    scene = run.call(
        lambda c: writing.write_scene(
            c, fixed_blocks=fixed, removed_texts=removed, instruction=instruction, **args
        )
    )
    ctx.check()
    with session_scope() as db:
        v = _late_write_guard(db, vid, bver)
        bl = [b for b in script_svc.blocks(db, vid) if b.scene_id == scene_id]
        if not bl or script_svc.scene_signature(bl) != signature:
            raise Conflict(
                "Die Szene wurde während der Neufassung bearbeitet – das Ergebnis wurde verworfen, "
                "deine Änderungen bleiben erhalten.",
                "Starte „Neu schreiben“ erneut, wenn die Szene trotzdem ersetzt werden soll.",
            )
        chapter = db.get(ScriptChapter, bl[0].chapter_id)
        assert chapter is not None
        _, role_ids = _role_names(db, v.project_id)
        new_rows = [_new_block(v, chapter, scene_id, b, role_ids) for b in scene.blocks]
        for r in new_rows:
            db.add(r)
        rows = script_svc.replace_scene(db, chapter.id, scene_id, new_rows)
        for b in bl:
            if not b.manual:
                db.delete(b)  # auch Blöcke dieser Szene, die in andere Kapitel verschoben wurden
        db.flush()
        script_svc.set_order(rows)
        script_svc.store_scene_summary(v, scene_id, scene.scene_summary)
        v.updated_at = utcnow()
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
            p.plan = prod.plan_to_json(plans)
        _check_voices(db, plans)  # Berechtigung trotzdem bei jedem (Wieder-)Start aktuell prüfen
        p.status = "rendering"
        project_id = p.project_id
        storage.require_free_space(prod.estimate(db, plans)["bytes_needed"] // 2)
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
    ctx.progress(step="Kapitel mischen", done=0, total=len(plans) + 1, force=True)
    remixed = 0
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
        with session_scope() as db:
            fp = prod.chapter_fingerprint(db, cp, mix_settings, chapter_sound)
            if mix_fps.get(str(cp.idx)) != fp or not wav.exists():
                prod.mix_chapter(
                    db,
                    project_id,
                    cp,
                    wav,
                    abort=abort,
                    sound_events=chapter_sound,
                    narrator_roles=narrator_roles,
                )
                remixed += 1
                mix_fps[str(cp.idx)] = fp
                prow = db.get(Production, pid)
                assert prow is not None
                prow.mix_fingerprints = dict(mix_fps)
        chapter_wavs.append((cp.idx, cp.title, wav))
    with session_scope() as db:
        p, v, project = _production_context(db, pid)
        export_fp = prod.export_fingerprint(
            project, mix_fps, [c.title for c in plans], sound_credits.collect(db, (p.plan or {}).get("sound"))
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
                credits=sound_credits.collect(db, (p.plan or {}).get("sound")),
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


def _choose_preview_blocks(db: Any, vid: str) -> list[str]:
    bl = [b for b in script_svc.blocks(db, vid) if script_svc.spoken_text(b.text)]
    chosen, roles, chars = [], set(), 0
    for b in bl:
        chosen.append(b.id)
        roles.add(b.role_id)
        chars += len(b.text)
        if (len(roles) >= 2 and chars > 350) or chars > 900:
            break
    return chosen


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
            plans = prod.build_plan(db, v, block_ids=_choose_preview_blocks(db, vid))
        _check_voices(db, plans)
        if p is None:  # Aufträge aus älteren Versionen ohne vorab angelegte Vorschau
            p = Production(project_id=project_id, script_version_id=vid, kind="preview")
            db.add(p)
        p.plan = prod.plan_to_json(plans)
        p.status = "rendering"
        p.job_id = ctx.job_id
        db.flush()
        pid = p.id
    units = prod.all_units(plans)
    for i, u in enumerate(units):
        ctx.check()
        ctx.progress(step="Vorschau vertonen", done=i, total=len(units) + 1)
        with session_scope() as db:
            prod.render_unit(db, project_id, u)
    ctx.progress(step="Vorschau mischen", done=len(units), total=len(units) + 1, force=True)
    out_dir = storage.project_dir(project_id) / "exports" / pid
    with session_scope() as db:
        merged = prod.ChapterPlan(0, "Vorschau", [b for c in plans for b in c.blocks])
        wav = out_dir / "vorschau.wav"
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
    specs = [whisper_spec(s.asr_model), *SEGMENTATION.values(), *EMBEDDING.values()]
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


from . import sound_tasks  # noqa: E402, F401 – registriert die Soundstudio-Handler
