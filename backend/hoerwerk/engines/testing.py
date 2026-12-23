"""Deterministische Adapter für reproduzierbare CI – NUR im Testmodus (HOERWERK_TEST_MODE=true).

Diese Adapter verarbeiten echtes Audio (Pegel, Tonhöhe, Zeitachse), ersetzen aber die teuren
KI-Modelle durch nachvollziehbare Regeln. Im Produktivbetrieb sind sie nicht erreichbar; die
Oberfläche zeigt im Testmodus dauerhaft einen deutlichen Hinweis, und alle Exporte werden in den
Metadaten als Testausgabe markiert.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from .base import (
    POST_PARAMS,
    ParamSpec,
    ProgressCb,
    SpeechTurn,
    SynthResult,
    TTSCapabilities,
    Turn,
    Word,
    apply_post,
)

TEST_TAG = "hoerwerk_test_transcript"
SR = 16000


# ---------------------------------------------------------------------------
# Hilfsfunktionen: Sprachaktivität und Tonhöhe
# ---------------------------------------------------------------------------
def frame_energy(samples: np.ndarray, sr: int = SR, frame_s: float = 0.03) -> np.ndarray:
    f = max(1, int(sr * frame_s))
    n = samples.size // f
    if n == 0:
        return np.zeros(0)
    frames = samples[: n * f].reshape(n, f)
    return 10 * np.log10(np.mean(frames**2, axis=1) + 1e-12)


def speech_regions(
    samples: np.ndarray, sr: int = SR, frame_s: float = 0.03, min_gap: float = 0.35, min_len: float = 0.25
) -> list[tuple[float, float]]:
    e = frame_energy(samples, sr, frame_s)
    if e.size == 0:
        return []
    floor = float(np.percentile(e, 10))
    thr = max(-50.0, floor + 12.0)
    active = e > thr
    regions: list[list[float]] = []
    for i, a in enumerate(active):
        if not a:
            continue
        t = i * frame_s
        if regions and t - regions[-1][1] <= min_gap:
            regions[-1][1] = t + frame_s
        else:
            regions.append([t, t + frame_s])
    return [(a, b) for a, b in regions if b - a >= min_len]


def estimate_pitch(samples: np.ndarray, sr: int = SR) -> float:
    """Median-Grundfrequenz per Autokorrelation (deterministisch, ausreichend für Testsprache)."""
    f = int(sr * 0.04)
    hop = int(sr * 0.02)
    lo, hi = int(sr / 400), int(sr / 60)
    pitches = []
    for start in range(0, max(0, samples.size - f), hop):
        fr = samples[start : start + f]
        if np.sqrt(np.mean(fr**2)) < 0.01:
            continue
        fr = fr - fr.mean()
        ac = np.correlate(fr, fr, mode="full")[f - 1 :]
        if ac[0] <= 0:
            continue
        seg = ac[lo:hi]
        if seg.size == 0:
            continue
        lag = int(np.argmax(seg)) + lo
        if ac[lag] / ac[0] > 0.3:
            pitches.append(sr / lag)
    return float(np.median(pitches)) if pitches else 0.0


def pitch_embedding(samples: np.ndarray, sr: int = SR) -> np.ndarray:
    f0 = estimate_pitch(samples, sr)
    centers = np.geomspace(70, 350, 24)
    v = np.ones(24) * 0.01 if f0 <= 0 else np.exp(-0.5 * ((np.log2(centers) - np.log2(f0)) / 0.08) ** 2)
    n = np.linalg.norm(v)
    return (v / n).astype(np.float32) if n else v.astype(np.float32)


# ---------------------------------------------------------------------------
# Transkription
# ---------------------------------------------------------------------------
@lru_cache(maxsize=16)
def _read_test_transcript(path: str) -> list[dict[str, Any]] | None:
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", path],
            capture_output=True,
            check=True,
            timeout=30,
        )
        tags = (json.loads(res.stdout).get("format") or {}).get("tags") or {}
    except (subprocess.SubprocessError, ValueError):
        return None
    for k, v in tags.items():
        if k.lower() == TEST_TAG:
            try:
                return list(json.loads(v)["utterances"])
            except (ValueError, KeyError, TypeError):
                return None
    return None


class TestASR:
    engine_id = "test-asr"
    model_id = "deterministisch"

    def transcribe(
        self,
        samples: np.ndarray,
        offset: float,
        *,
        source_path: Path | None,
        progress: ProgressCb | None = None,
    ) -> list[Word]:
        end = offset + samples.size / SR
        utts = _read_test_transcript(str(source_path)) if source_path else None
        words: list[Word] = []
        if utts:
            for u in utts:
                toks = u["text"].split()
                if not toks or u["end"] <= offset or u["start"] >= end:
                    continue
                d = (u["end"] - u["start"]) / len(toks)
                unsure = set(u.get("uncertain", []))
                for i, tok in enumerate(toks):
                    ws, we = u["start"] + i * d, u["start"] + (i + 1) * d - 0.02
                    # Wörter, die das Teilstück auch nur berühren, liefern (wie echte ASR) Duplikate
                    if we > offset and ws < end:
                        words.append(Word(tok, ws, we, 0.35 if i in unsure else 0.95))
        else:
            for a, b in speech_regions(samples):
                t = a
                while t < b:
                    words.append(Word("Testwort", offset + t, offset + min(b, t + 0.35), 0.5))
                    t += 0.4
        if progress:
            progress(1.0)
        return words


# ---------------------------------------------------------------------------
# Sprecheranalyse
# ---------------------------------------------------------------------------
class TestDiarizer:
    engine_id = "test-diarizer"
    embedding_key = "test"
    embedding_model = "test-tonhoehe-1"

    def turns(self, samples: np.ndarray, *, progress: ProgressCb | None = None) -> list[SpeechTurn]:
        out = [SpeechTurn(t.start, t.end, [(t.start, t.end)]) for t in self.diarize(samples)]
        if progress:
            progress(1.0)
        return out

    def diarize(self, samples: np.ndarray, *, progress: ProgressCb | None = None) -> list[Turn]:
        regions = speech_regions(samples)
        centers: list[float] = []
        turns: list[Turn] = []
        for i, (a, b) in enumerate(regions):
            f0 = estimate_pitch(samples[int(a * SR) : int(b * SR)])
            if f0 <= 0:
                continue
            idx = next((k for k, c in enumerate(centers) if abs(np.log2(f0 / c)) < 0.15), None)
            if idx is None:
                centers.append(f0)
                idx = len(centers) - 1
            turns.append(Turn(a, b, idx))
            if progress:
                progress((i + 1) / len(regions))
        return turns

    def embed(self, samples: np.ndarray) -> np.ndarray:
        return pitch_embedding(samples)


# ---------------------------------------------------------------------------
# Sprachsynthese
# ---------------------------------------------------------------------------
def _hash_unit(*parts: str) -> float:
    h = hashlib.sha256("|".join(parts).encode()).digest()
    return int.from_bytes(h[:4], "big") / 2**32


def synth_speechlike(text: str, f0: float, sr: int = 24000, seed: int = 0) -> np.ndarray:
    """Erzeugt deterministische, sprachähnliche Tonfolgen (Silben) mit natürlichem Satzende."""
    rng = np.random.default_rng(seed)
    vowels = sum(ch in "aeiouäöüyAEIOUÄÖÜ" for ch in text)
    syllables = max(1, vowels)
    out = [np.zeros(int(sr * 0.05), np.float32)]
    t_syl = 0.16
    for i in range(syllables):
        n = int(sr * t_syl)
        t = np.arange(n) / sr
        f = f0 * (1 + 0.04 * np.sin(i * 1.7)) * (1 - 0.15 * (i / syllables))  # fallende Satzmelodie
        sig = sum((0.6 / k) * np.sin(2 * np.pi * f * k * t) for k in range(1, 6))
        env = np.sin(np.pi * np.clip(t / (n / sr), 0, 1)) ** 1.5
        out.append((0.35 * sig * env + 0.003 * rng.standard_normal(n)).astype(np.float32))
        out.append(np.zeros(int(sr * 0.03), np.float32))
    for ch in text:
        if ch in ",;:":
            out.append(np.zeros(int(sr * 0.12), np.float32))
    out.append(np.zeros(int(sr * 0.08), np.float32))
    return np.concatenate(out)


TEST_PARAMS = [ParamSpec("pitch_shift", "Tonhöhe (Test)", -6, 6, 1, 0, "Nur Testmodus: Halbtöne")]


def _test_delay() -> None:
    """Optionale künstliche Rechenzeit je Satz (nur Testmodus), um Neustarts mitten im Auftrag zu testen."""
    import os
    import time

    d = float(os.environ.get("HOERWERK_TEST_TTS_DELAY", "0") or 0)
    if d > 0:
        time.sleep(min(d, 10.0))


class TestTTS:
    engine_id = "test-tts"

    def capabilities(self) -> TTSCapabilities:
        return TTSCapabilities(
            engine=self.engine_id,
            label="Test-Synthese (deterministisch)",
            clone=True,
            design=True,
            standard=True,
            languages=["Deutsch (Test)"],
            cpu_note="Nur Testmodus – keine echte Sprache.",
            params=[*TEST_PARAMS, *POST_PARAMS],
            test_only=True,
        )

    def _shift(self, f0: float, params: dict[str, Any]) -> float:
        return f0 * 2 ** (float(params.get("pitch_shift", 0) or 0) / 12)

    def clone(
        self, text: str, ref_audio: Path, ref_text: str, params: dict[str, Any], seed: int, cache_key: str
    ) -> SynthResult:
        from ..audio import read_wav, resample

        ref, sr = read_wav(ref_audio)
        f0 = estimate_pitch(resample(ref, sr, SR)) or 140.0
        _test_delay()
        s = apply_post(synth_speechlike(text, self._shift(f0, params), seed=seed), 24000, params)
        return SynthResult(s, 24000, "test-clone", "test", {"seed": seed, **params})

    def design(self, text: str, instruct: str, params: dict[str, Any], seed: int) -> SynthResult:
        _test_delay()
        f0 = 90 + 180 * _hash_unit(instruct, str(seed))
        s = apply_post(synth_speechlike(text, self._shift(f0, params), seed=seed), 24000, params)
        return SynthResult(s, 24000, "test-design", "test", {"seed": seed, **params})

    def standard(self, text: str, voice: str, params: dict[str, Any], seed: int) -> SynthResult:
        _test_delay()
        f0 = 90 + 180 * _hash_unit(voice)
        s = apply_post(synth_speechlike(text, self._shift(f0, params), seed=seed), 24000, params)
        return SynthResult(s, 24000, f"test-standard/{voice}", "test", {"seed": seed, **params})

    def standard_voices(self) -> list[dict[str, Any]]:
        return [
            {"id": "test-tief", "label": "Teststimme tief", "installed": True},
            {"id": "test-hoch", "label": "Teststimme hoch", "installed": True},
        ]

    def unload(self) -> None:
        return None
