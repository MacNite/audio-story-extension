"""FFmpeg/ffprobe-Hilfen, Dekodierung, Wellenformdaten und Qualitätsmetriken.

Originale werden nie verändert. Alle Zeitangaben beziehen sich auf die Originaldatei.
"""

from __future__ import annotations

import itertools
import json
import math
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

from .errors import UserFacingError

ALLOWED_EXTENSIONS = {"mp3", "m4a", "m4b", "wav", "flac", "ogg", "oga"}
PROTECTED_CODEC_TAGS = {"drms", "aavd", "enca", "drmi"}


class AudioError(UserFacingError):
    pass


def _run(cmd: list[str], *, input_bytes: bytes | None = None, timeout: float | None = None) -> bytes:
    try:
        res = subprocess.run(cmd, input=input_bytes, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise AudioError(
            "FFmpeg ist nicht installiert.", "Nutze die mitgelieferten Container-Images."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise AudioError(
            "FFmpeg hat zu lange gebraucht.", "Prüfe die Datei oder die CPU-Auslastung."
        ) from exc
    if res.returncode != 0:
        tail = res.stderr.decode(errors="replace").strip().splitlines()[-3:]
        raise AudioError("Audioverarbeitung fehlgeschlagen: " + " | ".join(tail)[:400])
    return res.stdout


# ---------------------------------------------------------------------------
# Inhaltsprüfung
# ---------------------------------------------------------------------------
def sniff_container(path: Path) -> str | None:
    """Erkennt das Containerformat an den ersten Bytes (nicht an der Dateiendung)."""
    with open(path, "rb") as f:
        head = f.read(64)
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "mp3"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"fLaC":
        return "flac"
    if head[:4] == b"OggS":
        return "ogg"
    return None


EXT_TO_CONTAINER = {
    "mp3": "mp3",
    "m4a": "mp4",
    "m4b": "mp4",
    "wav": "wav",
    "flac": "flac",
    "ogg": "ogg",
    "oga": "ogg",
}


def probe(path: Path) -> dict[str, Any]:
    out = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            str(path),
        ],
        timeout=120,
    )
    data = json.loads(out or b"{}")
    fmt = data.get("format", {})
    audio = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    chapters = [
        {
            "start": float(c.get("start_time", 0)),
            "end": float(c.get("end_time", 0)),
            "title": (c.get("tags") or {}).get("title") or f"Kapitel {i + 1}",
        }
        for i, c in enumerate(data.get("chapters", []))
    ]
    first = audio[0] if audio else {}
    return {
        "format_name": fmt.get("format_name", ""),
        "duration": float(fmt.get("duration") or first.get("duration") or 0),
        "bit_rate": int(fmt.get("bit_rate") or 0),
        "tags": {k.lower(): str(v)[:300] for k, v in (fmt.get("tags") or {}).items()},
        "codec": first.get("codec_name", ""),
        "codec_tag": first.get("codec_tag_string", ""),
        "sample_rate": int(first.get("sample_rate") or 0),
        "channels": int(first.get("channels") or 0),
        "audio_streams": len(audio),
        "chapters": chapters,
    }


def validate_audio_file(path: Path, ext: str) -> dict[str, Any]:
    ext = ext.lower().lstrip(".")
    if ext not in ALLOWED_EXTENSIONS:
        raise AudioError(
            f"Dateityp .{ext} wird nicht unterstützt.",
            "Erlaubt sind ungeschützte MP3, M4A, M4B, WAV, FLAC und OGG.",
        )
    container = sniff_container(path)
    if container is None or container != EXT_TO_CONTAINER[ext]:
        raise AudioError(
            "Der Dateiinhalt passt nicht zur Endung oder ist keine Audiodatei.",
            "Prüfe die Datei; umbenannte oder beschädigte Dateien werden abgelehnt.",
        )
    info = probe(path)
    if info["audio_streams"] < 1:
        raise AudioError("Die Datei enthält keine Audiospur.")
    if info["codec_tag"].lower() in PROTECTED_CODEC_TAGS or "aax" in info["format_name"]:
        raise AudioError(
            "Die Datei ist kopiergeschützt (DRM) und kann nicht verarbeitet werden.",
            "Verwende nur ungeschützte Dateien, für die du die Nutzungsrechte hast.",
        )
    if info["duration"] <= 0.2:
        raise AudioError("Die Audiodatei ist leer oder zu kurz.")
    return info


# ---------------------------------------------------------------------------
# Dekodierung
# ---------------------------------------------------------------------------
def decode(path: Path, sr: int = 16000, start: float | None = None, end: float | None = None) -> np.ndarray:
    """Dekodiert (einen Ausschnitt) als Mono-float32."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error"]
    if start is not None and start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path)]
    if end is not None:
        dur = end - (start or 0)
        cmd += ["-t", f"{max(0.0, dur):.3f}"]
    cmd += ["-map", "0:a:0", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    raw = _run(cmd, timeout=None)
    return np.frombuffer(raw, dtype=np.float32).copy()


def read_wav(path: Path, start: float | None = None, end: float | None = None) -> tuple[np.ndarray, int]:
    """Liest PCM-WAV (Mono oder Stereo → Mono) effizient mit Sprung an die Startposition."""
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        width = w.getsampwidth()
        n = w.getnframes()
        a = int((start or 0) * sr)
        b = n if end is None else min(n, int(end * sr))
        a = max(0, min(a, n))
        w.setpos(a)
        raw = w.readframes(max(0, b - a))
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    else:
        raise AudioError("Nicht unterstütztes WAV-Format.")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, sr


def pcm16(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def write_wav(path: Path, samples: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16(samples))


def wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, EOFError):
        # RF64 (große Dateien) kann das wave-Modul nicht lesen
        return float(probe(path)["duration"])


def make_analysis(src: Path, dst: Path) -> None:
    """16-kHz-Mono-Analysefassung; Zeitachse bleibt identisch zur Originaldatei."""
    _run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(dst),
        ]
    )


def cut_clip(src: Path, dst: Path, start: float, end: float, max_sr: int = 48000) -> None:
    """Schneidet einen Ausschnitt aus der hochwertigen Originalquelle (Mono-WAV, kurze Blenden)."""
    dur = max(0.05, end - start)
    fade = min(0.015, dur / 4)
    info = probe(src)
    sr = min(max_sr, info["sample_rate"] or 44100)
    _run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-ss",
            f"{max(0.0, start):.3f}",
            "-i",
            str(src),
            "-t",
            f"{dur:.3f}",
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-af",
            f"afade=t=in:d={fade:.3f},afade=t=out:st={max(0.0, dur - fade):.3f}:d={fade:.3f}",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(dst),
        ]
    )


# ---------------------------------------------------------------------------
# Wellenformen
# ---------------------------------------------------------------------------
def peaks_from_samples(samples: np.ndarray, sr: int, points: int) -> list[float]:
    if samples.size == 0 or points <= 0:
        return []
    points = min(points, samples.size)
    edges = np.linspace(0, samples.size, points + 1, dtype=np.int64)
    absd = np.abs(samples)
    out = np.maximum.reduceat(absd, edges[:-1]) if samples.size else np.zeros(points)
    return [round(float(v), 3) for v in out]


def compute_peaks_file(path: Path, max_points: int = 16000, per_second: int = 40) -> dict[str, Any]:
    """Vorberechnete Übersichts-Wellenform (speichersparend für lange Dateien im Browser)."""
    dur = wav_duration(path) if path.suffix.lower() == ".wav" else probe(path)["duration"]
    points = int(min(max_points, max(200, dur * per_second)))
    # Blockweise lesen, damit auch 20-Stunden-Dateien wenig RAM brauchen
    if path.suffix.lower() == ".wav":
        peaks: list[float] = []
        with wave.open(str(path), "rb") as w:
            n = w.getnframes()
            points = min(points, max(1, n))
            # Exakte Grenzen: sonst verschiebt sich die Wellenform zum Dateiende hin gegen die Zeitachse
            edges = [n * i // points for i in range(points + 1)]
            for a, b in itertools.pairwise(edges):
                raw = w.readframes(b - a)
                if not raw:
                    break
                d = np.frombuffer(raw, dtype="<i2").astype(np.int32)
                peaks.append(round(float(np.abs(d).max()) / 32768.0, 3) if d.size else 0.0)
    else:
        samples = decode(path, sr=4000)
        peaks = peaks_from_samples(samples, 4000, points)
    return {"duration": dur, "points": len(peaks), "peaks": peaks}


def region_peaks(analysis_wav: Path, start: float, end: float, points: int = 800) -> dict[str, Any]:
    samples, sr = read_wav(analysis_wav, start, end)
    return {"start": start, "end": end, "peaks": peaks_from_samples(samples, sr, points)}


# ---------------------------------------------------------------------------
# Qualitätsmetriken
# ---------------------------------------------------------------------------
def db(x: float) -> float:
    return 20 * math.log10(max(x, 1e-9))


def quality_metrics(samples: np.ndarray, sr: int) -> dict[str, float]:
    if samples.size == 0:
        return {
            "rms_db": -120.0,
            "peak_db": -120.0,
            "clipped_ratio": 0.0,
            "silence_ratio": 1.0,
            "snr_db": 0.0,
            "tail_db": -120.0,
            "head_db": -120.0,
            "duration": 0.0,
        }
    frame = max(1, int(sr * 0.02))
    n = samples.size // frame
    frames = samples[: n * frame].reshape(n, frame) if n else samples.reshape(1, -1)
    rms = np.sqrt(np.mean(frames**2, axis=1) + 1e-12)
    rms_sorted = np.sort(rms)
    noise = float(np.mean(rms_sorted[: max(1, len(rms_sorted) // 10)]))
    speech = float(np.mean(rms_sorted[-max(1, len(rms_sorted) // 3) :]))
    edge = max(1, int(sr * 0.05))
    return {
        "rms_db": round(db(float(np.sqrt(np.mean(samples**2)))), 2),
        "peak_db": round(db(float(np.max(np.abs(samples)))), 2),
        "clipped_ratio": round(float(np.mean(np.abs(samples) >= 0.999)), 5),
        "silence_ratio": round(float(np.mean(rms < 10 ** (-45 / 20))), 3),
        "snr_db": round(db(speech) - db(noise), 2),
        "head_db": round(db(float(np.sqrt(np.mean(samples[:edge] ** 2)))), 2),
        "tail_db": round(db(float(np.sqrt(np.mean(samples[-edge:] ** 2)))), 2),
        "duration": round(samples.size / sr, 3),
    }


def silence(ms: int, sr: int) -> np.ndarray:
    return np.zeros(int(sr * ms / 1000), dtype=np.float32)


def resample(samples: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """Einfaches, deterministisches Resampling (für interne Zwecke; Export nutzt FFmpeg)."""
    if sr_in == sr_out or samples.size == 0:
        return samples.astype(np.float32)
    n_out = round(samples.size * sr_out / sr_in)
    x_old = np.linspace(0, 1, samples.size, endpoint=False)
    x_new = np.linspace(0, 1, n_out, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


EDGE_MIN_SECONDS = 2.0


def normalize_chapters(
    chapters: list[dict[str, Any]], duration: float, insert_edges: bool = True
) -> list[dict[str, Any]]:
    """Macht Kapitelmarken lückenlos und überlappungsfrei über die gemessene Laufzeit.

    * begrenzt auf ``[0, duration]``, sortiert nach Beginn, fehlende Enden = nächster Beginn
    * Überlappungen: das spätere Kapitel beginnt erst am Ende des vorherigen (keine Doppelverarbeitung)
    * Lücken zwischen Kapiteln gehören zum vorherigen Kapitel (nichts fällt heraus)
    * Vorspann/Abspann außerhalb der Marken werden eigene Kapitel (``insert_edges``) oder dem ersten bzw.
      letzten Kapitel zugeschlagen. Weitere Schlüssel (z. B. ``idx``) bleiben erhalten.
    """
    duration = max(0.0, float(duration or 0))
    if duration <= 0:
        return [dict(c) for c in chapters]
    items = []
    for c in chapters:
        start = min(max(0.0, float(c.get("start") or 0)), duration)
        end_raw = c.get("end")
        end = min(float(end_raw), duration) if end_raw else None
        items.append({**c, "start": start, "end": end})
    items.sort(key=lambda c: (c["start"], c["end"] if c["end"] is not None else duration))
    for i, c in enumerate(items):
        if c["end"] is None or c["end"] <= c["start"]:
            nxt = next((x["start"] for x in items[i + 1 :] if x["start"] > c["start"]), duration)
            c["end"] = nxt
    out: list[dict[str, Any]] = []
    for c in items:
        if out:
            c["start"] = max(c["start"], out[-1]["end"])
        if c["end"] - c["start"] < 0.05:
            continue  # vollständig in einem vorherigen Kapitel enthalten
        if out and c["start"] > out[-1]["end"]:
            out[-1]["end"] = c["start"]  # Lücke schließen
        out.append(c)
    if not out:
        return [{"start": 0.0, "end": duration, "title": "Gesamt"}]
    if out[0]["start"] > 0:
        if insert_edges and out[0]["start"] >= EDGE_MIN_SECONDS:
            out.insert(0, {"start": 0.0, "end": out[0]["start"], "title": "Vorspann"})
        else:
            out[0]["start"] = 0.0
    if out[-1]["end"] < duration:
        if insert_edges and duration - out[-1]["end"] >= EDGE_MIN_SECONDS:
            out.append({"start": out[-1]["end"], "end": duration, "title": "Abspann"})
        else:
            out[-1]["end"] = duration
    for c in out:
        c["start"], c["end"] = round(c["start"], 3), round(c["end"], 3)
    return out
