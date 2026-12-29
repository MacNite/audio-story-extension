"""Produktion: Satzplanung, Cache-Schlüssel, Synthese mit Qualitätsprüfung, Mischung und Export.

Cache: Ein Satz wird nur neu synthetisiert, wenn sich Text, Stimmversion, Modellrevision oder
wirksame Parameter ändern. Eine geänderte Pause löst nur einen neuen Zusammenschnitt aus.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import subprocess
import tempfile
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audio, storage
from ..config import get_settings
from ..errors import UserFacingError
from ..models import (
    Asset,
    Benchmark,
    ExportFile,
    Project,
    RenderChoice,
    RenderClip,
    Role,
    ScriptVersion,
    VoiceProfile,
    VoiceVersion,
)
from . import script as script_svc
from . import voices as voice_svc

SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])[\"'»«“”)]*\s+")
MAX_SENTENCE_CHARS = 260
SENTENCE_GAP_MS = 220
SYNTH_MARK = "Enthält KI-generierte synthetische Sprache (Hörwerk Studio)"


# ---------------------------------------------------------------------------
# Planung
# ---------------------------------------------------------------------------
def split_sentences(text: str) -> list[str]:
    text = script_svc.spoken_text(text)
    if not text:
        return []
    parts = [p.strip() for p in SENTENCE_SPLIT.split(text) if p.strip()]
    out: list[str] = []
    for p in parts:
        while len(p) > MAX_SENTENCE_CHARS:
            cut = max(
                p.rfind(", ", 0, MAX_SENTENCE_CHARS),
                p.rfind("; ", 0, MAX_SENTENCE_CHARS),
                p.rfind(" ", 0, MAX_SENTENCE_CHARS),
            )
            cut = cut if cut > 40 else MAX_SENTENCE_CHARS
            out.append(p[: cut + 1].strip())
            p = p[cut + 1 :].strip()
        if p:
            out.append(p)
    return out


def cache_key(vv: VoiceVersion, text: str, occurrence: str = "") -> str:
    """Schlüssel einer Aufnahme.

    ``occurrence`` (Block-ID und Satznummer) bindet Aufnahme und Take-Auswahl an genau eine Stelle im
    Skript: zwei gleich lautende „Ja.“ in verschiedenen Szenen werden getrennt ausgewählt.
    """
    payload = {
        "occurrence": occurrence,
        "engine": vv.engine,
        "model": vv.model_id,
        "rev": vv.model_revision,
        "voice_version": vv.id,
        "ref": vv.ref_audio_sha256,
        "ref_text": vv.ref_text,
        "std": vv.standard_voice,
        "params": vv.params or {},
        "text": re.sub(r"\s+", " ", text.strip()),
        "test": get_settings().test_mode,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class SentenceUnit:
    key: str
    text: str
    voice_version_id: str
    block_stable_id: str
    index: int


@dataclass
class BlockPlan:
    block_id: str
    stable_id: str
    role_id: str | None
    sentences: list[SentenceUnit]
    pause_ms: int
    sfx: list[dict[str, Any]]
    music: dict[str, Any] | None
    scene_id: str = ""


@dataclass
class ChapterPlan:
    idx: int
    title: str
    blocks: list[BlockPlan] = field(default_factory=list)
    stable_id: str = ""


def build_plan(db: Session, v: ScriptVersion, block_ids: list[str] | None = None) -> list[ChapterPlan]:
    roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == v.project_id))}
    voices = {
        p.id: p for p in db.scalars(select(VoiceProfile).where(VoiceProfile.project_id == v.project_id))
    }
    chapters = {c.id: c for c in script_svc.chapters(db, v.id)}
    plans: dict[str, ChapterPlan] = {}
    missing: list[str] = []
    for b in script_svc.blocks(db, v.id):
        if block_ids is not None and b.id not in block_ids:
            continue
        ch = chapters[b.chapter_id]
        cp = plans.setdefault(ch.id, ChapterPlan(ch.idx, ch.title, stable_id=ch.stable_id))
        sentences = split_sentences(b.text)
        units: list[SentenceUnit] = []
        if sentences:
            vid = script_svc.voice_for_block(b, roles)
            voice = voices.get(vid or "")
            if voice is None or voice.current_version_id is None:
                missing.append(roles[b.role_id].name if b.role_id in roles else "Ohne Rolle")
                continue
            vv = db.get(VoiceVersion, voice.current_version_id)
            assert vv is not None
            for i, s in enumerate(sentences):
                units.append(SentenceUnit(cache_key(vv, s, f"{b.stable_id}:{i}"), s, vv.id, b.stable_id, i))
        cp.blocks.append(
            BlockPlan(
                b.id,
                b.stable_id,
                b.role_id,
                units,
                b.pause_ms or 0,
                list(b.sfx or []),
                b.music,
                b.scene_id or "",
            )
        )
    if missing:
        raise UserFacingError(
            "Fehlende Stimmen für: " + ", ".join(sorted(set(missing))),
            "Weise in Schritt 4 jeder Rolle eine bestätigte Stimme zu.",
        )
    return sorted(plans.values(), key=lambda c: c.idx)


def preview_blocks(db: Session, version_id: str) -> list[str]:
    """Ausschnitt der Kurzvorschau: zusammenhängend ab dem ersten gesprochenen Block."""
    bl = [b for b in script_svc.blocks(db, version_id) if script_svc.spoken_text(b.text)]
    chosen, roles, chars = [], set(), 0
    for b in bl:
        chosen.append(b.id)
        roles.add(b.role_id)
        chars += len(b.text)
        if (len(roles) >= 2 and chars > 350) or chars > 900:
            break
    return chosen


def plan_to_json(plans: list[ChapterPlan]) -> dict[str, Any]:
    return {
        "chapters": [
            {
                "idx": c.idx,
                "title": c.title,
                "stable_id": c.stable_id,
                "blocks": [
                    {
                        "block_id": b.block_id,
                        "stable_id": b.stable_id,
                        "role_id": b.role_id,
                        "pause_ms": b.pause_ms,
                        "sfx": b.sfx,
                        "music": b.music,
                        "scene_id": b.scene_id,
                        "sentences": [
                            {
                                "key": s.key,
                                "text": s.text,
                                "voice_version_id": s.voice_version_id,
                                "index": s.index,
                            }
                            for s in b.sentences
                        ],
                    }
                    for b in c.blocks
                ],
            }
            for c in plans
        ]
    }


def plan_from_json(data: dict[str, Any]) -> list[ChapterPlan]:
    """Gespeicherter Produktionsplan → Planobjekte (unveränderliche Besetzung einer Produktion)."""
    out = []
    for c in data.get("chapters", []):
        blocks = [
            BlockPlan(
                b["block_id"],
                b["stable_id"],
                b.get("role_id"),
                [
                    SentenceUnit(s["key"], s["text"], s["voice_version_id"], b["stable_id"], s["index"])
                    for s in b.get("sentences", [])
                ],
                int(b.get("pause_ms") or 0),
                list(b.get("sfx") or []),
                b.get("music"),
                str(b.get("scene_id") or ""),
            )
            for b in c.get("blocks", [])
        ]
        out.append(ChapterPlan(int(c["idx"]), c["title"], blocks, str(c.get("stable_id") or "")))
    return out


def plan_signature(plans: list[ChapterPlan]) -> list[tuple[str, int, str, str]]:
    """Besetzung und Inhalt je Satz – gleiche Signatur = gleicher Klang."""
    return [(s.block_stable_id, s.index, s.voice_version_id, s.key) for s in all_units(plans)]


def casting_changes(db: Session, old: list[ChapterPlan], new: list[ChapterPlan]) -> list[str]:
    """Rollen/Stimmen, deren Stimmversion sich gegenüber dem gespeicherten Plan geändert hat."""
    before = {(s.block_stable_id, s.index): s.voice_version_id for s in all_units(old)}
    names: set[str] = set()
    for s in all_units(new):
        prev = before.get((s.block_stable_id, s.index))
        if prev is not None and prev != s.voice_version_id:
            vv = db.get(VoiceVersion, s.voice_version_id)
            vp = db.get(VoiceProfile, vv.voice_id) if vv else None
            names.add(vp.name if vp else "Stimme")
    return sorted(names)


def all_units(plans: list[ChapterPlan]) -> list[SentenceUnit]:
    return [s for c in plans for b in c.blocks for s in b.sentences]


# ---------------------------------------------------------------------------
# Synthese mit Qualitätsprüfung
# ---------------------------------------------------------------------------
def selected_clip(db: Session, key: str) -> RenderClip | None:
    choice = db.get(RenderChoice, key)
    q = select(RenderClip).where(RenderClip.cache_key == key, RenderClip.status != "failed")
    if choice is not None:
        clip = db.scalar(q.where(RenderClip.variant == choice.variant))
        if clip:
            return clip
    return db.scalar(q.order_by(RenderClip.variant))


def qc_check(samples: np.ndarray, sr: int, text: str) -> dict[str, Any]:
    m = audio.quality_metrics(samples, sr)
    flags: list[str] = []
    expected = max(0.6, len(text) / 16.0)  # grobe Erwartung ~16 Zeichen/s
    if m["rms_db"] < -45 or m["silence_ratio"] > 0.9:
        flags.append("stumm")
    if m["duration"] < expected * 0.35:
        flags.append("abgeschnitten")
    if m["duration"] > expected * 3.5 + 2:
        flags.append("zu lang (mögliche Wiederholung)")
    if m["clipped_ratio"] > 0.002 or m["peak_db"] >= -0.05:
        flags.append("übersteuert")
    if m["tail_db"] > -18:
        flags.append("abruptes Ende")
    return {"metrics": m, "flags": flags, "expected_s": round(expected, 2)}


def trim_silence(samples: np.ndarray, sr: int, thr_db: float = -50, keep_ms: int = 80) -> np.ndarray:
    if samples.size == 0:
        return samples
    thr = 10 ** (thr_db / 20)
    idx = np.where(np.abs(samples) > thr)[0]
    if idx.size == 0:
        return samples
    keep = int(sr * keep_ms / 1000)
    out = samples[max(0, idx[0] - keep) : min(samples.size, idx[-1] + keep)].copy()
    fade = min(out.size, int(sr * 0.015))
    if fade > 1:
        out[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    return out


def render_unit(
    db: Session, project_id: str, unit: SentenceUnit, *, variant: int | None = None, max_attempts: int = 3
) -> RenderClip:
    """Synthetisiert einen Satz (oder liefert den Cache-Treffer).

    Die Berechtigung wird vor JEDER neuen Ausgabe geprüft – auch bei einem Cache-Treffer, damit eine
    widerrufene Stimme nicht über bereits erzeugtes Audio wieder auftaucht.
    """
    vv = db.get(VoiceVersion, unit.voice_version_id)
    if vv is None:
        raise UserFacingError("Stimmversion nicht gefunden.")
    voice_svc.ensure_synthesis_allowed(db, vv)
    repaired = False
    if variant is None:
        hit = selected_clip(db, unit.key)
        if hit is not None and storage.resolve(hit.path).exists():
            return hit
        if hit is not None:
            # Datei des gewählten Takes fehlt: nie wieder auswählen, neu erzeugen, Auswahl korrigieren
            hit.status = "failed"
            hit.qc = {**(hit.qc or {}), "flags": [*(hit.qc or {}).get("flags", []), "Datei fehlt"]}
            repaired = True
    existing = db.scalars(select(RenderClip.variant).where(RenderClip.cache_key == unit.key)).all()
    var = variant if variant is not None else (max(existing) + 1 if existing else 0)
    base_seed = voice_svc.version_seed(vv) + var * 7919
    best: tuple[tuple[int, int], np.ndarray, int, Any, dict[str, Any], float] | None = None
    for attempt in range(max_attempts):
        t0 = time.monotonic()
        res = voice_svc.synthesize(db, vv, unit.text, seed=base_seed + attempt)
        dt = time.monotonic() - t0
        samples = trim_silence(res.samples, res.sample_rate)
        qc = qc_check(samples, res.sample_rate, unit.text)
        critical = len(
            [f for f in qc["flags"] if f in ("stumm", "abgeschnitten", "zu lang (mögliche Wiederholung)")]
        )
        # zuerst Fehlerfreiheit, dann Schwere, dann Anzahl der Warnungen; bei Gleichstand der frühere
        score = (critical, len(qc["flags"]))
        if best is None or score < best[0]:
            best = (score, samples, res.sample_rate, res, qc, dt)
        if not qc["flags"]:
            break
        qc["retried"] = attempt + 1
    assert best is not None
    _score, samples, sr, res, qc, dt = best
    target = storage.project_dir(project_id) / "renders" / unit.key[:2] / f"{unit.key}-{var}.wav"
    with storage.atomic_path(target) as tmp:
        audio.write_wav(tmp, samples, sr)
    status = "failed" if "stumm" in qc["flags"] else ("warn" if qc["flags"] else "ok")
    clip = RenderClip(
        project_id=project_id,
        cache_key=unit.key,
        variant=var,
        engine=vv.engine,
        model_id=res.model_id,
        model_revision=res.model_revision or vv.model_revision,
        voice_version_id=vv.id,
        text=unit.text,
        params=res.effective_params,
        path=storage.rel(target),
        duration_s=samples.size / sr,
        sample_rate=sr,
        qc=qc,
        status=status,
        compute_seconds=round(dt, 3),
        test_mode=get_settings().test_mode,
    )
    db.add(clip)
    db.flush()
    choice = db.get(RenderChoice, unit.key)
    if status != "failed":
        if choice is None:
            db.add(RenderChoice(cache_key=unit.key, project_id=project_id, variant=var))
        elif repaired or not _choice_usable(db, choice):
            choice.variant = var  # Auswahl zeigte auf eine fehlende/fehlerhafte Datei
    return clip


def _choice_usable(db: Session, choice: RenderChoice) -> bool:
    clip = db.scalar(
        select(RenderClip).where(
            RenderClip.cache_key == choice.cache_key, RenderClip.variant == choice.variant
        )
    )
    return clip is not None and clip.status != "failed" and storage.resolve(clip.path).exists()


# ---------------------------------------------------------------------------
# Mischung
# ---------------------------------------------------------------------------
def _assets(db: Session, project_id: str) -> dict[str, Asset]:
    return {a.id: a for a in db.scalars(select(Asset).where(Asset.project_id == project_id))}


def chapter_fingerprint(
    db: Session,
    cp: ChapterPlan,
    mix_settings: dict[str, Any],
    sound_events: list[dict[str, Any]] | None = None,
) -> str:
    parts = []
    for b in cp.blocks:
        clips = []
        for s in b.sentences:
            c = selected_clip(db, s.key)
            clips.append(c.id if c else f"missing:{s.key}")
        parts.append({"clips": clips, "pause": b.pause_ms, "sfx": b.sfx, "music": b.music})
    payload: dict[str, Any] = {"blocks": parts, "mix": mix_settings, "title": cp.title}
    if sound_events:
        # Geräusche, Zuordnungen (inkl. Datei-Prüfsumme) und Mischparameter gehören zum Kapitelklang
        payload["sound"] = sound_events
        payload["sound_mix"] = SOUND_MIX_VERSION
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


Abort = Callable[[], None] | None


def asset_usage_problems(db: Session, project_id: str, cp: ChapterPlan) -> list[str]:
    """Fehlende Musik/Geräusche mit Blockangabe – die Mischung hält dann an, statt still auszulassen."""
    assets = _assets(db, project_id)
    out = []
    for b in cp.blocks:
        if b.music and not b.music.get("stop") and b.music.get("asset_id") not in assets:
            out.append(f"Musik in Block {b.stable_id[:8]} ({cp.title})")
        for ev in b.sfx:
            if ev.get("asset_id") not in assets:
                out.append(f"Geräusch in Block {b.stable_id[:8]} ({cp.title})")
    return out


def mix_chapter(
    db: Session,
    project_id: str,
    cp: ChapterPlan,
    out_wav: Path,
    *,
    loudnorm: bool = True,
    abort: Abort = None,
    sound_events: list[dict[str, Any]] | None = None,
    stems_dir: Path | None = None,
    narrator_roles: set[str] | None = None,
) -> dict[str, Any]:
    """Montiert Dialoge mit Pausen und legt Musik (mit Ducking) und Geräusche darunter.

    Der Dialog wird fortlaufend in eine Datei geschrieben (konstanter Speicherbedarf statt Kopien des
    ganzen Kapitels im RAM). Nachlaufende Geräusche verlängern das Kapitel, statt abgeschnitten zu werden.

    ``sound_events``: aufgelöste Ereignisse des freigegebenen Vertonungsplans (Soundstudio) für dieses
    Kapitel – Effekte/Foley (begrenzt), Atmosphäre und Musik (unter Sprache abgesenkt), Stille.
    ``stems_dir``: zusätzlich Einzelspuren (Erzähler, Figuren, Geräusche, Atmosphäre, Musik) schreiben.
    """
    from ..sound import mix as smix

    s = get_settings()
    sr = s.export_sample_rate
    missing = asset_usage_problems(db, project_id, cp)
    if missing:
        raise UserFacingError(
            "Tondatei fehlt: " + "; ".join(missing[:5]),
            "Ersetze oder entferne den Ton in Schritt 5 (neue Version) und starte die Produktion erneut.",
        )
    events = [e for e in (sound_events or []) if not e.get("muted")]
    for e in events:
        if e.get("event_type") == "silence":
            continue
        pth = storage.resolve(str(e.get("asset_path") or ""))
        if not pth.is_file():
            raise UserFacingError(
                f"Geräuschdatei fehlt („{str(e.get('description') or '')[:60]}“ in {cp.title}).",
                "Im Soundstudio das Geräusch ersetzen oder entfernen und den Plan erneut freigeben.",
            )
    gap_before, gap_after = smix.gap_needs(events)
    assets = _assets(db, project_id)
    tmpdir = storage.ensure_dir(out_wav.parent / ".tmp")
    dialog_path = tmpdir / f"{out_wav.stem}-dialog.wav"
    stem_paths: dict[str, Path] = {}
    sfx_events: list[tuple[float, dict[str, Any]]] = []
    music_events: list[tuple[float, dict[str, Any] | None]] = []
    block_times: list[dict[str, Any]] = []
    times: dict[str, dict[str, Any]] = {}
    frames = 0
    stem_writers: dict[str, wave.Wave_write] = {}
    with contextlib.ExitStack() as stack:
        if stems_dir is not None:
            storage.ensure_dir(stems_dir)
            for name in ("erzaehler", "figuren"):
                stem_paths[name] = stems_dir / f"{name}.wav"
                sw = stack.enter_context(wave.open(str(stem_paths[name]), "wb"))
                sw.setnchannels(1)
                sw.setsampwidth(2)
                sw.setframerate(sr)
                stem_writers[name] = sw
        w = stack.enter_context(wave.open(str(dialog_path), "wb"))
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        current_stem = "figuren"

        def put(x: np.ndarray, speech: bool = False) -> None:
            nonlocal frames
            data = audio.pcm16(x)
            w.writeframes(data)
            for name, sw in stem_writers.items():
                sw.writeframes(data if speech and name == current_stem else b"\x00\x00" * x.size)
            frames += x.size

        first_sid = cp.blocks[0].stable_id if cp.blocks else ""
        put(audio.silence(max(300, gap_before.get(first_sid, 0)), sr))
        for bi, b in enumerate(cp.blocks):
            if abort and bi % 20 == 0:
                abort()
            start_t = frames / sr
            current_stem = "erzaehler" if narrator_roles and b.role_id in narrator_roles else "figuren"
            # Musik: {"asset_id", "gain_db"} startet ein Bett, {"stop": true} beendet es
            if b.music is not None:
                music_events.append((start_t, None if b.music.get("stop") else b.music))
            for ev in b.sfx:
                sfx_events.append((start_t + float(ev.get("offset_ms", 0)) / 1000, ev))
            sentences: list[tuple[float, float]] = []
            for i, unit in enumerate(b.sentences):
                clip = selected_clip(db, unit.key)
                if clip is None or not storage.resolve(clip.path).exists():
                    raise UserFacingError(
                        f"Für einen Satz in „{cp.title}“ fehlt die Aufnahme.",
                        "Produktion fortsetzen – fehlende Sätze werden neu vertont.",
                    )
                s0 = frames / sr
                put(audio.decode(storage.resolve(clip.path), sr=sr), speech=True)
                sentences.append((round(s0, 3), round(frames / sr, 3)))
                if i < len(b.sentences) - 1:
                    put(audio.silence(SENTENCE_GAP_MS, sr))
            end_t = frames / sr
            block_times.append({"stable_id": b.stable_id, "start": round(start_t, 3), "end": round(end_t, 3)})
            times[b.stable_id] = {
                "start": start_t,
                "end": end_t,
                "sentences": sentences,
                "scene": b.scene_id,
            }
            nxt = cp.blocks[bi + 1].stable_id if bi + 1 < len(cp.blocks) else None
            pause = max(b.pause_ms or 0, gap_after.get(b.stable_id, 0), gap_before.get(nxt or "", 0))
            if pause:
                put(audio.silence(pause, sr))
        put(audio.silence(700, sr))
    total = frames / sr
    placed, place_problems = smix.place(events, times, total)
    if place_problems:
        raise UserFacingError(
            "Geräusche lassen sich nicht platzieren: " + "; ".join(place_problems[:3]),
            "Im Soundstudio die Verankerung prüfen (Skript geändert?) und den Plan erneut freigeben.",
        )
    out_total = total
    for p in placed:
        if p.bus == "fx":
            out_total = max(out_total, p.start + p.dur + 0.2)
    loop_cache = storage.project_dir(project_id) / "renders" / "sound-loops"
    buses: dict[str, list[smix.Placed]] = {"fx": [], "amb": [], "amb_free": [], "mus": [], "mus_free": []}
    silence_spans: list[smix.Placed] = []
    for p in placed:
        if p.bus == "silence":
            silence_spans.append(p)
        elif p.bus == "fx":
            buses["fx"].append(p)
        else:
            base = "mus" if p.spec.get("event_type") == "music" else "amb"
            buses[base if p.bus == "bed" else f"{base}_free"].append(p)
    bus_paths: dict[str, Path] = {}
    for name, items in buses.items():
        if items:
            bus_paths[name] = smix.render_bus(
                items,
                out_total,
                tmpdir / f"{out_wav.stem}-{name}.wav",
                loop_cache=loop_cache,
                abort=abort,
                limiter=name == "fx",
            )
    inputs = ["-i", str(dialog_path)]
    ducked_buses: list[str] = [n for n in ("amb", "mus") if n in bus_paths]
    n_keys = 1 + len(ducked_buses)
    key_labels = [f"[key{i}]" for i in range(n_keys)]
    filters: list[str] = [
        f"[0:a]aformat=channel_layouts=stereo,asplit={n_keys + 1}[dlg]{''.join(key_labels)}"
    ]
    mix_labels = ["[dlg]"]
    n_in = 1
    # Musik: Abschnitte von Start bis zum nächsten Musikwechsel, mit Blenden und Ducking
    music_parts: list[str] = []
    for i, (start, spec) in enumerate(music_events):
        if not spec:
            continue
        end = music_events[i + 1][0] if i + 1 < len(music_events) else total
        dur = max(0.5, end - start)
        a = assets[spec["asset_id"]]
        inputs += ["-stream_loop", "-1", "-i", str(storage.resolve(a.path))]
        gain = float(spec.get("gain_db", -14))
        lbl = f"m{n_in}"
        filters.append(
            f"[{n_in}:a]aformat=channel_layouts=stereo,aresample={sr},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            f"volume={gain}dB,afade=t=in:d=1.5,afade=t=out:st={max(0.0, dur - 2):.3f}:d=2,"
            f"adelay={int(start * 1000)}|{int(start * 1000)}[{lbl}]"
        )
        music_parts.append(f"[{lbl}]")
        n_in += 1
    if music_parts:
        if len(music_parts) > 1:
            filters.append(f"{''.join(music_parts)}amix=inputs={len(music_parts)}:normalize=0[mus]")
        else:
            filters.append(f"{music_parts[0]}anull[mus]")
        filters.append(
            f"[mus]{key_labels[0]}sidechaincompress=threshold=0.03:ratio=8:attack=30:release=450[ducked]"
        )
        mix_labels.append("[ducked]")
    else:
        filters.append(f"{key_labels[0]}anullsink")
    for start, ev in sfx_events:
        sfx_asset = assets[ev["asset_id"]]
        inputs += ["-i", str(storage.resolve(sfx_asset.path))]
        gain = float(ev.get("gain_db", -6))
        lbl = f"s{n_in}"
        filters.append(
            f"[{n_in}:a]aformat=channel_layouts=stereo,aresample={sr},volume={gain}dB,"
            f"adelay={int(start * 1000)}|{int(start * 1000)}[{lbl}]"
        )
        mix_labels.append(f"[{lbl}]")
        # Nachlauf eines spät einsetzenden Geräuschs gehört zum Kapitel
        out_total = max(out_total, start + float(sfx_asset.duration_s or 0) + 0.2)
        n_in += 1
    # Soundstudio-Busse: Stille-Bereiche dämpfen Atmosphäre/Musik, Ducking unter Sprache
    mask = smix.silence_expr(silence_spans)
    stem_maps: list[tuple[str, str]] = []
    for bi_, name in enumerate(("fx", "amb", "mus", "amb_free", "mus_free")):
        if name not in bus_paths:
            continue
        inputs += ["-i", str(bus_paths[name])]
        src = f"[{n_in}:a]"
        n_in += 1
        if name != "fx" and mask:
            filters.append(f"{src}{mask}[mask{bi_}]")
            src = f"[mask{bi_}]"
        if name in ("amb", "mus"):
            key = key_labels[1 + ducked_buses.index(name)]
            filters.append(
                f"{src}{key}sidechaincompress=threshold=0.03:ratio=6:attack=40:release=600[d{name}]"
            )
            src = f"[d{name}]"
        if stems_dir is not None:
            filters.append(f"{src}asplit=2[b{name}][st{name}]")
            stem_maps.append((name, f"[st{name}]"))
            src = f"[b{name}]"
        mix_labels.append(src)
    if len(mix_labels) > 1:
        filters.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:normalize=0[mix]"
        )
    else:
        filters.append("[dlg]anull[mix]")
    final = "[mix]"
    if loudnorm:
        filters.append(
            f"[mix]loudnorm=I={s.export_loudness_lufs}:TP={s.export_true_peak_db}:LRA=11,aresample={sr}[out]"
        )
        final = "[out]"
    extra_out: list[str] = []
    stem_tmp: list[tuple[Path, Path]] = []
    for name, label in stem_maps:
        assert stems_dir is not None
        target = stems_dir / f"{_STEM_NAMES[name]}.wav"
        tmp_stem = target.with_name(f".{target.name}.tmp")
        stem_tmp.append((tmp_stem, target))
        extra_out += [
            "-map",
            label,
            "-t",
            f"{out_total:.3f}",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(tmp_stem),
        ]
    with storage.atomic_path(out_wav) as tmp:
        cmd = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(filters),
            "-map",
            final,
            "-t",
            f"{out_total:.3f}",
            "-ar",
            str(sr),
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            "-rf64",
            "auto",
            "-f",
            "wav",
            str(tmp),
            *extra_out,
        ]
        try:
            _ffmpeg(cmd, abort=abort)
        finally:
            dialog_path.unlink(missing_ok=True)
            for pth in bus_paths.values():
                pth.unlink(missing_ok=True)
    for tmp_stem, target in stem_tmp:
        if tmp_stem.exists():
            tmp_stem.replace(target)
            stem_paths[target.stem] = target
    return {
        "duration": out_total,
        "blocks": block_times,
        "sound_layout": smix.describe_layout(placed),
        "stems": {k: storage.rel(v) for k, v in stem_paths.items()},
    }


_STEM_NAMES = {
    "fx": "geraeusche",
    "amb": "atmosphaere",
    "mus": "musik",
    "amb_free": "atmosphaere-frei",
    "mus_free": "musik-frei",
}


def _ffmpeg(cmd: list[str], abort: Abort = None, poll_seconds: float = 1.0) -> str:
    """Führt FFmpeg aus; ``abort`` wird regelmäßig aufgerufen und beendet den Prozess bei Abbruch.

    Liefert die Meldungen von FFmpeg (für Messwerte wie den Spitzenpegel)."""
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err)
        try:
            while True:
                try:
                    rc = proc.wait(timeout=poll_seconds)
                    break
                except subprocess.TimeoutExpired:
                    if abort:
                        abort()
        except BaseException:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raise
        if rc != 0:
            err.seek(0)
            tail = err.read().decode(errors="replace").strip().splitlines()[-3:]
            raise UserFacingError("FFmpeg-Verarbeitung fehlgeschlagen: " + " | ".join(tail)[:300])
        err.seek(max(0, err.seek(0, 2) - 65536))
        return err.read().decode(errors="replace")


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
def _meta_args(project: Project, title: str, extra_comment: str, track: str | None = None) -> list[str]:
    meta = project.meta or {}
    comment = SYNTH_MARK + (f" – {extra_comment}" if extra_comment else "")
    args = [
        "-metadata",
        f"title={title}",
        "-metadata",
        f"album={project.title}",
        "-metadata",
        f"artist={meta.get('author') or 'Hörwerk Studio'}",
        "-metadata",
        "genre=Hörbuch",
        "-metadata",
        f"comment={comment}",
        "-metadata",
        "synthetic_speech=ja",
    ]
    if meta.get("narrator"):
        args += ["-metadata", f"composer={meta['narrator']}"]
    if track:
        args += ["-metadata", f"track={track}"]
    return args


EXPORT_FORMAT_VERSION = 2  # erhöhen, wenn sich Exportparameter ändern
SOUND_MIX_VERSION = 1  # erhöhen, wenn sich die Mischung des Soundstudios hörbar ändert


def export_fingerprint(
    project: Project, mix_fps: dict[str, Any], titles: list[str], credits: list[dict[str, Any]] | None = None
) -> str:
    """Schlüssel für die Wiederverwendung eines Exports aus ALLEN wirksamen Eingaben.

    Eine reine Titel- oder Coveränderung erneuert nur den Export, nicht die Sprachsynthese.
    """
    s = get_settings()
    cover_sha = ""
    if project.cover_path:
        cover = storage.resolve(project.cover_path)
        if cover.exists():
            cover_sha = hashlib.sha256(cover.read_bytes()).hexdigest()
    meta = project.meta or {}
    payload = {
        "format": EXPORT_FORMAT_VERSION,
        "mix": mix_fps,
        "titles": titles,
        "project_title": project.title,
        "author": meta.get("author"),
        "narrator": meta.get("narrator"),
        "cover": cover_sha,
        "sample_rate": s.export_sample_rate,
        "lufs": s.export_loudness_lufs,
        "tp": s.export_true_peak_db,
        "test_mode": s.test_mode,
    }
    if credits:
        payload["credits"] = [
            {
                k: c.get(k)
                for k in ("asset_id", "title", "author", "license_code", "license_version", "sha256")
            }
            for c in credits
        ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _gap_wav(path: Path, ms: int, sr: int, abort: Abort = None) -> None:
    """Pause im selben Format wie die Kapitel (Stereo, gleiche Rate, 16 Bit) – Voraussetzung für concat."""
    _ffmpeg(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={sr}:cl=stereo",
            "-t",
            f"{ms / 1000:.3f}",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(path),
        ],
        abort=abort,
    )


def export_all(
    db: Session,
    project: Project,
    production_id: str,
    chapter_wavs: list[tuple[int, str, Path]],
    out_dir: Path,
    fingerprint: str,
    progress: Any = None,
    abort: Abort = None,
    credits: list[dict[str, Any]] | None = None,
) -> list[ExportFile]:
    """Erzeugt WAV-Master, MP3 je Kapitel und gesamt sowie M4B mit Kapitelmarken – und bei
    verwendeten Geräuschen Credits und Lizenznachweise (nur für tatsächlich verwendete Dateien).

    ``out_dir`` ist ein eigenes Verzeichnis je Lauf. Die bisherigen Katalogeinträge werden in derselben
    Transaktion ersetzt – scheitert ein Schritt, bleiben Einträge UND Dateien des letzten Exports gültig.
    """
    s = get_settings()
    test_note = "TESTMODUS – keine echte Sprachsynthese" if s.test_mode else ""
    storage.ensure_dir(out_dir)
    sr = s.export_sample_rate
    gap_ms = 1500
    exports: list[ExportFile] = []
    for old in db.scalars(select(ExportFile).where(ExportFile.production_id == production_id)).all():
        db.delete(old)
    db.flush()
    # 1) WAV-Master (verlustfrei) aus Kapiteldateien + Kapitelzeiten
    chapters_meta: list[tuple[float, float, str]] = []
    concat_list = out_dir / ".concat.txt"
    gap_path = out_dir / ".gap.wav"
    _gap_wav(gap_path, gap_ms, sr, abort)
    gap_s = audio.wav_duration(gap_path)
    lines = []
    t = 0.0
    for n, (_idx, title, wav) in enumerate(chapter_wavs):
        d = audio.wav_duration(wav)
        chapters_meta.append((t, t + d, title))
        lines.append(f"file '{wav.resolve()}'")
        t += d
        if n < len(chapter_wavs) - 1:
            lines.append(f"file '{gap_path.resolve()}'")
            t += gap_s
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")
    master = out_dir / "master.wav"
    with storage.atomic_path(master) as tmp:
        _ffmpeg(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-ac",
                "2",
                "-ar",
                str(sr),
                "-c:a",
                "pcm_s16le",
                # über 4 GiB automatisch RF64 statt ungültiger RIFF-Längen
                "-rf64",
                "auto",
                *_meta_args(project, project.title, test_note),
                "-f",
                "wav",
                str(tmp),
            ],
            abort=abort,
        )
    exports.append(_register(db, production_id, "wav_master", None, project.title, master, fingerprint))
    if progress:
        progress("WAV-Master")
    # 2) MP3 je Kapitel
    total_ch = len(chapter_wavs)
    for n, (idx, title, wav) in enumerate(chapter_wavs, 1):
        mp3 = out_dir / f"kapitel-{n:02d}.mp3"
        with storage.atomic_path(mp3) as tmp:
            _ffmpeg(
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
                    "-id3v2_version",
                    "3",
                    *_meta_args(project, title, test_note, f"{n}/{total_ch}"),
                    "-f",
                    "mp3",
                    str(tmp),
                ],
                abort=abort,
            )
        exports.append(_register(db, production_id, "mp3_chapter", idx, title, mp3, fingerprint))
    if progress:
        progress("MP3 je Kapitel")
    # 3) MP3 gesamt
    full = out_dir / "gesamt.mp3"
    with storage.atomic_path(full) as tmp:
        _ffmpeg(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(master),
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                "-id3v2_version",
                "3",
                *_meta_args(project, project.title, test_note),
                "-f",
                "mp3",
                str(tmp),
            ],
            abort=abort,
        )
    exports.append(_register(db, production_id, "mp3_full", None, project.title, full, fingerprint))
    # 4) M4B mit Kapitelmarken, Metadaten und Cover
    ffmeta = out_dir / ".chapters.txt"
    body = [";FFMETADATA1"]
    for start, end, title in chapters_meta:
        safe = re.sub(r"([=;#\\\n])", r"\\\1", title)
        body += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={int(start * 1000)}",
            f"END={int(end * 1000)}",
            f"title={safe}",
        ]
    ffmeta.write_text("\n".join(body) + "\n", encoding="utf-8")
    m4b = out_dir / "hoerbuch.m4b"
    cover = storage.resolve(project.cover_path) if project.cover_path else None
    with storage.atomic_path(m4b) as tmp:
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(master), "-i", str(ffmeta)]
        if cover and cover.exists():
            cmd += [
                "-i",
                str(cover),
                "-map",
                "0:a",
                "-map",
                "2:v",
                "-c:v",
                "mjpeg",
                "-disposition:v",
                "attached_pic",
            ]
        else:
            cmd += ["-map", "0:a"]
        cmd += [
            "-map_metadata",
            "1",
            "-map_chapters",
            "1",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            *_meta_args(project, project.title, test_note),
            "-metadata",
            "media_type=2",
            "-movflags",
            "+faststart+use_metadata_tags",
            "-f",
            "mp4",
            str(tmp),
        ]
        _ffmpeg(cmd, abort=abort)
    exports.append(_register(db, production_id, "m4b", None, project.title, m4b, fingerprint))
    for p in (concat_list, gap_path, ffmeta):
        p.unlink(missing_ok=True)
    verify_exports(exports, expected_chapters=len(chapter_wavs), expected_seconds=t)
    if credits:
        from ..sound import credits as sound_credits

        kinds = {
            "credits.txt": "credits_txt",
            "credits.json": "credits_json",
            "lizenzen.md": "licenses_md",
            "lizenzen.html": "licenses_html",
        }
        for path in sound_credits.write(project, credits, out_dir, test_mode=s.test_mode):
            exports.append(_register_document(db, production_id, kinds[path.name], path, fingerprint))
    return exports


def _register_document(
    db: Session, production_id: str, kind: str, path: Path, fingerprint: str
) -> ExportFile:
    """Begleitdokument (keine Audiodatei) im Exportkatalog."""
    e = ExportFile(
        production_id=production_id,
        kind=kind,
        chapter_idx=None,
        title=path.name,
        path=storage.rel(path),
        size_bytes=path.stat().st_size,
        duration_s=0.0,
        probe={"format": path.suffix.lstrip(".")},
        fingerprint=fingerprint,
    )
    db.add(e)
    db.flush()
    return e


def _register(
    db: Session,
    production_id: str,
    kind: str,
    chapter_idx: int | None,
    title: str,
    path: Path,
    fingerprint: str,
) -> ExportFile:
    info = audio.probe(path)
    e = ExportFile(
        production_id=production_id,
        kind=kind,
        chapter_idx=chapter_idx,
        title=title,
        path=storage.rel(path),
        size_bytes=path.stat().st_size,
        duration_s=info["duration"],
        probe={
            "codec": info["codec"],
            "sample_rate": info["sample_rate"],
            "channels": info["channels"],
            "chapters": len(info["chapters"]),
            "tags": info["tags"],
            "format": info["format_name"],
        },
        fingerprint=fingerprint,
    )
    db.add(e)
    db.flush()
    return e


def verify_exports(
    exports: list[ExportFile], expected_chapters: int, expected_seconds: float | None = None
) -> None:
    """Prüft alle Ausgaben mit ffprobe: Dauer, Codec, Kapitelmarken, Kennzeichnung synthetischer Sprache.

    Gesamtausgaben müssen die erwartete Länge (Kapitel + Pausen) haben – WAV exakt, komprimierte
    Formate mit Codec-Toleranz (Encoder-Vorlauf, Rahmengröße).
    """
    problems = []
    for e in exports:
        if e.duration_s <= 0.5:
            problems.append(f"{e.kind}: Dauer zu kurz")
        if expected_seconds and e.kind in ("wav_master", "mp3_full", "m4b"):
            tol = 0.05 if e.kind == "wav_master" else 0.25
            if abs(e.duration_s - expected_seconds) > tol:
                problems.append(f"{e.kind}: Dauer {e.duration_s:.2f} s statt {expected_seconds:.2f} s")
        tags = {k.lower(): v for k, v in (e.probe.get("tags") or {}).items()}
        if (
            "synthetische sprache" not in (tags.get("comment", "") + tags.get("synthetic_speech", "")).lower()
            and tags.get("synthetic_speech") != "ja"
        ):
            problems.append(f"{e.kind}: Kennzeichnung synthetischer Sprache fehlt")
        if e.kind == "m4b":
            if e.probe.get("codec") != "aac":
                problems.append("m4b: falscher Codec")
            if e.probe.get("chapters") != expected_chapters:
                problems.append(f"m4b: {e.probe.get('chapters')} statt {expected_chapters} Kapitelmarken")
        if e.kind.startswith("mp3") and e.probe.get("codec") != "mp3":
            problems.append(f"{e.kind}: falscher Codec")
    if problems:
        raise UserFacingError("Exportprüfung fehlgeschlagen: " + "; ".join(problems))


# ---------------------------------------------------------------------------
# Schätzung
# ---------------------------------------------------------------------------
def latest_benchmarks(db: Session) -> dict[str, Benchmark]:
    out: dict[str, Benchmark] = {}
    s = get_settings()
    for b in db.scalars(
        select(Benchmark).where(Benchmark.test_mode.is_(s.test_mode)).order_by(Benchmark.measured_at)
    ).all():
        out[b.engine] = b
    return out


def estimate(db: Session, plans: list[ChapterPlan]) -> dict[str, Any]:
    bench = latest_benchmarks(db)
    units = all_units(plans)
    versions = (
        {
            v.id: v
            for v in db.scalars(
                select(VoiceVersion).where(VoiceVersion.id.in_({u.voice_version_id for u in units}))
            ).all()
        }
        if units
        else {}
    )
    audio_s = 0.0
    compute_s = 0.0
    unknown_engines: set[str] = set()
    cached = 0
    for u in units:
        vv = versions.get(u.voice_version_id)
        eng = vv.engine if vv else "?"
        b = bench.get(eng)
        cps = b.chars_per_audio_second if b else 15.0
        dur = len(u.text) / cps
        audio_s += dur
        clip = selected_clip(db, u.key)
        if clip is not None:
            cached += 1
            continue
        if b:
            compute_s += dur * b.rtf
        else:
            unknown_engines.add(eng)
    pauses = sum(b.pause_ms for c in plans for b in c.blocks) / 1000
    audio_s += pauses + SENTENCE_GAP_MS / 1000 * max(0, len(units) - 1)
    mix_b = bench.get("mix")
    mix_s = audio_s * mix_b.rtf if mix_b else None
    bytes_needed = int(audio_s * (176_400 * 2 + 16_000 * 2 + 12_000) + (len(units) - cached) * 48_000 * 6)
    return {
        "sentences": len(units),
        "cached": cached,
        "audio_seconds": round(audio_s, 1),
        "compute_seconds": round(compute_s + (mix_s or 0), 1) if not unknown_engines else None,
        "mix_seconds": round(mix_s, 1) if mix_s is not None else None,
        "unknown_engines": sorted(unknown_engines),
        "bytes_needed": bytes_needed,
        "basis": {
            k: {"rtf": v.rtf, "measured_at": v.measured_at.isoformat(), "cpu_threads": v.cpu_threads}
            for k, v in bench.items()
        },
    }
