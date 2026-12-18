"""Mehrspurmischung des Soundstudios (FFmpeg, nur CPU, konstanter Speicherbedarf).

Spuren (Busse)
--------------
* ``fx``      – Einzeleffekte, Foley, Übergänge: Pegel, Panorama, Blenden, optional Hall; ein Begrenzer
  verhindert zu laute Spitzen.
* ``bed``     – Atmosphäre und Musik: werden unter Sprache abgesenkt (Ducking über Sidechain);
  Ereignisse ohne Ducking laufen über ``bed_free``.
* ``silence`` – bewusste Stille: dämpft ``bed`` im Zeitraum vollständig.

Platzierung: relativ zu stabilen Blöcken bzw. Sätzen (tatsächliche Dauern nach der Synthese) oder
absolut (manuell). Effekte vor/nach einem Block erhalten Platz: die Pause wird bei Bedarf bis höchstens
``MAX_GAP_MS`` verlängert – Sprache wird nie überdeckt. Lange Atmosphären werden über eine nahtlose
Schleifeneinheit (Überblendung Ende→Anfang, zwischengespeichert) wiederholt.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import storage
from ..config import get_settings

FX_TYPES = ("effect", "foley", "transition")
BED_TYPES = ("ambience", "music")
SPAN_TYPES = ("ambience", "music", "silence")
GAP_ANCHORS = ("before_block", "after_block")
MAX_GAP_MS = 4000
GAP_MARGIN_MS = 150
SPAN_TAIL_S = 0.4
BATCH = 32
REVERB = {
    "room": "aecho=0.8:0.6:35|60:0.22|0.15",
    "hall": "aecho=0.8:0.7:90|160|240:0.28|0.2|0.12",
    "outdoor": "aecho=0.8:0.5:280:0.1",
}
DEFAULT_GAIN = {
    "effect": -8.0,
    "foley": -12.0,
    "transition": -10.0,
    "ambience": -20.0,
    "music": -18.0,
    "silence": 0.0,
}


@dataclass
class Placed:
    spec: dict[str, Any]
    start: float  # Sekunden ab Kapitelbeginn
    dur: float  # wirksame Länge in Sekunden
    bus: str  # fx|bed|bed_free|silence
    estimated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "stable_id": self.spec.get("stable_id"),
            "start": round(self.start, 3),
            "end": round(self.start + self.dur, 3),
            "bus": self.bus,
            "estimated": self.estimated,
        }


def natural_ms(ev: dict[str, Any]) -> int:
    """Länge eines Einzelereignisses: gewünschte Dauer, sonst Dateilänge abzüglich Schnitt."""
    asset_ms = int(float(ev.get("asset_duration_s") or 0) * 1000)
    trim_start = int(ev.get("trim_start_ms") or 0)
    trim_end = ev.get("trim_end_ms")
    avail = (int(trim_end) if trim_end else asset_ms) - trim_start
    want = ev.get("duration_ms")
    if want:
        return max(50, int(want)) if ev.get("loop") else max(50, min(int(want), max(avail, 50)))
    return max(50, avail)


def gap_needs(events: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    """Benötigte Pausen vor bzw. nach Blöcken (stabile ID → ms) für Effekte in Sprechpausen."""
    before: dict[str, int] = {}
    after: dict[str, int] = {}
    for ev in events:
        if ev.get("muted") or ev.get("event_type") not in FX_TYPES or ev.get("anchor") not in GAP_ANCHORS:
            continue
        sid = ev.get("block_sid")
        if not sid:
            continue
        need = min(MAX_GAP_MS, natural_ms(ev) + GAP_MARGIN_MS + max(0, int(ev.get("offset_ms") or 0)))
        target = before if ev["anchor"] == "before_block" else after
        target[sid] = max(target.get(sid, 0), need)
    return before, after


def place(
    events: list[dict[str, Any]],
    times: dict[str, dict[str, Any]],
    total: float,
    *,
    estimated: bool = False,
) -> tuple[list[Placed], list[str]]:
    """Berechnet Start und Länge je Ereignis. ``times``: Block-ID → {start, end, sentences, scene}."""
    out: list[Placed] = []
    problems: list[str] = []
    scene_first: dict[str, str] = {}
    scene_last: dict[str, str] = {}
    for sid, t in sorted(times.items(), key=lambda kv: kv[1]["start"]):
        sc = str(t.get("scene") or "")
        scene_first.setdefault(sc, sid)
        scene_last[sc] = sid
    for ev in events:
        if ev.get("muted"):
            continue
        etype = ev.get("event_type") or "effect"
        anchor = ev.get("anchor") or "block_start"
        off = float(ev.get("offset_ms") or 0) / 1000.0
        sid = str(ev.get("block_sid") or "")
        scene = str(ev.get("scene_id") or (times.get(sid, {}).get("scene") or ""))
        b = times.get(sid or "")
        if anchor == "absolute":
            if ev.get("absolute_ms") is None:
                problems.append(f"Ereignis {str(ev.get('stable_id'))[:8]}: absolute Zeit fehlt")
                continue
            ref_start = float(ev["absolute_ms"]) / 1000.0
            b = {"start": ref_start, "end": ref_start, "sentences": []}  # unabhängig vom Block
        elif anchor in ("scene_start", "scene_end"):
            first, last = scene_first.get(scene), scene_last.get(scene)
            if first is None or last is None:
                problems.append(f"Ereignis {str(ev.get('stable_id'))[:8]}: Szene nicht im Kapitel")
                continue
            b = {"start": times[first]["start"], "end": times[last]["end"], "sentences": []}
        elif b is None:
            problems.append(f"Ereignis {str(ev.get('stable_id'))[:8]}: Block nicht gefunden")
            continue
        if etype in SPAN_TYPES:
            start = _anchor_start(anchor, b, ev, 0.0) + off
            end_sid = ev.get("end_block_sid")
            if end_sid and end_sid in times:
                end = times[end_sid]["end"] + SPAN_TAIL_S
            elif scene in scene_last:
                end = times[scene_last[scene]]["end"] + SPAN_TAIL_S
            else:
                end = b["end"] + SPAN_TAIL_S
            if ev.get("duration_ms") and not ev.get("end_block_sid"):
                end = start + float(ev["duration_ms"]) / 1000.0
            start = max(0.0, start)
            end = min(max(end, start + 0.5), total + 2.0)
            bus = "silence" if etype == "silence" else ("bed" if ev.get("duck", True) else "bed_free")
            out.append(Placed(ev, start, end - start, bus, estimated))
            continue
        dur = natural_ms(ev) / 1000.0
        start = max(0.0, _anchor_start(anchor, b, ev, dur) + off)
        out.append(Placed(ev, start, dur, "fx", estimated))
    return out, problems


def _anchor_start(anchor: str, b: dict[str, Any], ev: dict[str, Any], dur: float) -> float:
    s, e = float(b["start"]), float(b["end"])
    sentences = b.get("sentences") or []
    idx = ev.get("sentence_index")
    if anchor == "before_block":
        return s - dur - GAP_MARGIN_MS / 2000.0
    if anchor == "after_block":
        return e + GAP_MARGIN_MS / 2000.0
    if anchor == "during_block":
        return s + max(0.0, (e - s - dur) / 2.0)
    if anchor in ("sentence_start", "sentence_end") and sentences:
        i = min(max(int(idx or 0), 0), len(sentences) - 1)
        st, en = sentences[i]
        return float(st) if anchor == "sentence_start" else float(en)
    if anchor == "scene_end":
        return e - dur
    return s  # block_start, scene_start, absolute, Satzanker ohne Satzzeiten


# ---------------------------------------------------------------------------
# FFmpeg-Graph
# ---------------------------------------------------------------------------
def _pan_filter(pan: float) -> str:
    p = max(-1.0, min(1.0, float(pan or 0)))
    gl, gr = min(1.0, 1.0 - p), min(1.0, 1.0 + p)
    return f"pan=stereo|c0={gl:.3f}*c0|c1={gr:.3f}*c1"


def loop_unit(src: Path, trim_start_ms: int, trim_end_ms: int | None, cache_dir: Path, abort: Any) -> Path:
    """Nahtlose Schleifeneinheit: Das Dateiende wird in den Anfang überblendet (zwischengespeichert)."""
    from ..services.production import _ffmpeg

    sha = hashlib.sha256(f"{src}:{src.stat().st_size}:{trim_start_ms}:{trim_end_ms}".encode()).hexdigest()[
        :24
    ]
    out = cache_dir / f"loop-{sha}.wav"
    if out.is_file():
        return out
    from .. import audio

    dur = float(audio.probe(src)["duration"])
    ts = trim_start_ms / 1000.0
    te = min(dur, trim_end_ms / 1000.0) if trim_end_ms else dur
    seg = max(0.2, min(te - ts, 180.0))  # höchstens 3 Minuten als Einheit
    cf = max(0.05, min(1.5, seg * 0.15))
    sr = get_settings().export_sample_rate
    graph = (
        f"[0:a]aformat=channel_layouts=stereo,aresample={sr},atrim=start={ts:.3f}:duration={seg:.3f},"
        "asetpts=PTS-STARTPTS,asplit=3[a][b][c];"
        f"[a]atrim=start={seg - cf:.3f},asetpts=PTS-STARTPTS[tail];"
        f"[b]atrim=0:{cf:.3f},asetpts=PTS-STARTPTS[head];"
        f"[c]atrim=start={cf:.3f}:end={seg - cf:.3f},asetpts=PTS-STARTPTS[mid];"
        f"[tail][head]acrossfade=d={cf * 0.98:.3f}:c1=qsin:c2=qsin[x];"
        "[x][mid]concat=n=2:v=0:a=1[out]"
    )
    storage.ensure_dir(cache_dir)
    with storage.atomic_path(out) as tmp:
        _ffmpeg(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(src),
                "-filter_complex",
                graph,
                "-map",
                "[out]",
                "-c:a",
                "pcm_s16le",
                "-f",
                "wav",
                str(tmp),
            ],
            abort=abort,
        )
    return out


def _layer(p: Placed, idx: int, sr: int, loop_cache: Path, abort: Any) -> tuple[list[str], str]:
    """Eingabe-Argumente und Filterkette (ohne Ausgabelabel) für ein Ereignis."""
    ev = p.spec
    src = storage.resolve(str(ev["asset_path"]))
    trim_start = int(ev.get("trim_start_ms") or 0)
    trim_end = ev.get("trim_end_ms")
    asset_s = float(ev.get("asset_duration_s") or 0)
    avail = ((int(trim_end) if trim_end else int(asset_s * 1000)) - trim_start) / 1000.0
    needs_loop = p.dur > avail + 0.05 and (ev.get("loop") or ev.get("event_type") in BED_TYPES)
    chain: list[str] = [f"aformat=channel_layouts=stereo,aresample={sr}"]
    if needs_loop:
        unit = loop_unit(src, trim_start, int(trim_end) if trim_end else None, loop_cache, abort)
        args = ["-stream_loop", "-1", "-i", str(unit)]
        chain.append(f"atrim=0:{p.dur:.3f},asetpts=PTS-STARTPTS")
    else:
        args = ["-i", str(src)]
        end = min(trim_start / 1000.0 + p.dur, (int(trim_end) / 1000.0) if trim_end else 1e9)
        chain.append(f"atrim=start={trim_start / 1000.0:.3f}:end={end:.3f},asetpts=PTS-STARTPTS")
    raw_gain = ev.get("gain_db")
    gain = float(raw_gain) if raw_gain is not None else DEFAULT_GAIN.get(str(ev.get("event_type")), -8.0)
    chain.append(f"volume={gain:.2f}dB")
    if ev.get("pan"):
        chain.append(_pan_filter(float(ev["pan"])))
    fi = int(ev.get("fade_in_ms") or 0) / 1000.0
    fo = int(ev.get("fade_out_ms") or 0) / 1000.0
    if p.bus in ("bed", "bed_free"):
        fi = fi or 1.5
        fo = fo or 2.0
    if fi > 0:
        chain.append(f"afade=t=in:d={min(fi, p.dur / 2):.3f}")
    if fo > 0:
        chain.append(f"afade=t=out:st={max(0.0, p.dur - min(fo, p.dur / 2)):.3f}:d={min(fo, p.dur / 2):.3f}")
    rv = REVERB.get(str(ev.get("reverb") or "none"))
    if rv:
        chain.append(f"apad=pad_dur=1.2,{rv}")
    ms = round(p.start * 1000)
    chain.append(f"adelay={ms}|{ms}")
    return args, ",".join(chain)


def render_bus(
    placed: list[Placed], total: float, out: Path, *, loop_cache: Path, abort: Any, limiter: bool = False
) -> Path:
    """Mischt alle Ereignisse eines Busses in eine Stereo-WAV der Kapitellänge (in Teilgruppen)."""
    from ..services.production import _ffmpeg

    sr = get_settings().export_sample_rate
    storage.ensure_dir(out.parent)
    groups = [placed[i : i + BATCH] for i in range(0, len(placed), BATCH)] or [[]]
    parts: list[Path] = []
    for gi, group in enumerate(groups):
        part = out.with_name(f"{out.stem}-teil{gi}.wav") if len(groups) > 1 else out
        inputs: list[str] = ["-f", "lavfi", "-t", f"{total:.3f}", "-i", f"anullsrc=r={sr}:cl=stereo"]
        filters: list[str] = []
        labels = ["[0:a]"]
        for i, p in enumerate(group, start=1):
            args, chain = _layer(p, i, sr, loop_cache, abort)
            inputs += args
            filters.append(f"[{i}:a]{chain}[l{i}]")
            labels.append(f"[l{i}]")
        filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0[o]")
        final = "[o]"
        if limiter and len(groups) == 1:
            filters.append("[o]alimiter=limit=0.7:attack=5:release=60:level=disabled[ol]")
            final = "[ol]"
        with storage.atomic_path(part) as tmp:
            _ffmpeg(
                [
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
                    f"{total:.3f}",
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
                ],
                abort=abort,
            )
        parts.append(part)
    if len(parts) > 1:
        ins: list[str] = []
        for pth in parts:
            ins += ["-i", str(pth)]
        lab = "".join(f"[{i}:a]" for i in range(len(parts)))
        graph = f"{lab}amix=inputs={len(parts)}:duration=first:normalize=0[o]"
        if limiter:
            graph += ";[o]alimiter=limit=0.7:attack=5:release=60:level=disabled[ol]"
        with storage.atomic_path(out) as tmp:
            _ffmpeg(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    *ins,
                    "-filter_complex",
                    graph,
                    "-map",
                    "[ol]" if limiter else "[o]",
                    "-t",
                    f"{total:.3f}",
                    "-c:a",
                    "pcm_s16le",
                    "-rf64",
                    "auto",
                    "-f",
                    "wav",
                    str(tmp),
                ],
                abort=abort,
            )
        for pth in parts:
            pth.unlink(missing_ok=True)
    return out


def silence_expr(spans: list[Placed]) -> str | None:
    """Lautstärke-Ausdruck, der ``bed`` in Stille-Zeiträumen auf 0 setzt (mit kurzer Rampe)."""
    if not spans:
        return None
    terms = []
    for p in spans:
        s, e = p.start, p.start + p.dur
        # Rampe 0,4 s an beiden Enden
        terms.append(f"clip(min((t-{s:.3f})/0.4,({e:.3f}-t)/0.4),0,1)")
    inner = terms[0]
    for t in terms[1:]:
        inner = f"max({inner},{t})"
    return f"volume='1-{inner}':eval=frame"


def describe_layout(placed: list[Placed]) -> list[dict[str, Any]]:
    return [p.to_dict() for p in sorted(placed, key=lambda x: x.start)]


def finite(x: float) -> float:
    return x if math.isfinite(x) else 0.0
