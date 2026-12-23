"""Austauschbare Schnittstellen für Transkription, Sprecheranalyse und Sprachsynthese."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np

ProgressCb = Callable[[float], None]  # Anteil 0..1


@dataclass
class Word:
    word: str
    start: float
    end: float
    prob: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {"w": self.word, "s": round(self.start, 3), "e": round(self.end, 3), "p": round(self.prob, 3)}


@dataclass
class Turn:
    start: float
    end: float
    speaker: int


@dataclass
class SpeechTurn:
    """Zusammenhängende Passage einer Stimme. ``clean`` sind die Teile ohne gleichzeitige andere Stimme."""

    start: float
    end: float
    clean: list[tuple[float, float]]

    @property
    def clean_seconds(self) -> float:
        return sum(b - a for a, b in self.clean)


class ASREngine(Protocol):
    engine_id: str
    model_id: str

    def transcribe(
        self,
        samples: np.ndarray,
        offset: float,
        *,
        source_path: Path | None,
        progress: ProgressCb | None = None,
    ) -> list[Word]: ...


class DiarizationEngine(Protocol):
    engine_id: str

    @property
    def embedding_key(self) -> str:
        """Schlüssel der kalibrierten Schwellen (Katalogname des Modells)."""
        ...

    @property
    def embedding_model(self) -> str:
        """Eindeutige Kennung samt Modellstand – nur gleiche Kennungen sind vergleichbar."""
        ...

    def turns(self, samples: np.ndarray, *, progress: ProgressCb | None = None) -> list[SpeechTurn]: ...

    def diarize(self, samples: np.ndarray, *, progress: ProgressCb | None = None) -> list[Turn]: ...

    def embed(self, samples: np.ndarray) -> np.ndarray: ...


@dataclass
class ParamSpec:
    key: str
    label: str
    min: float
    max: float
    step: float
    default: float
    help: str
    post: bool = False  # Nachbearbeitung (für alle Engines wirksam)


@dataclass
class TTSCapabilities:
    engine: str
    label: str
    clone: bool
    design: bool
    standard: bool
    languages: list[str]
    cpu_note: str
    params: list[ParamSpec] = field(default_factory=list)
    available: bool = True
    unavailable_reason: str | None = None
    test_only: bool = False


@dataclass
class SynthResult:
    samples: np.ndarray
    sample_rate: int
    model_id: str
    model_revision: str
    effective_params: dict[str, Any]


class TTSEngine(Protocol):
    engine_id: str

    def capabilities(self) -> TTSCapabilities: ...

    def clone(
        self, text: str, ref_audio: Path, ref_text: str, params: dict[str, Any], seed: int, cache_key: str
    ) -> SynthResult: ...

    def design(self, text: str, instruct: str, params: dict[str, Any], seed: int) -> SynthResult: ...

    def standard(self, text: str, voice: str, params: dict[str, Any], seed: int) -> SynthResult: ...

    def standard_voices(self) -> list[dict[str, Any]]: ...

    def unload(self) -> None: ...


POST_PARAMS = [
    ParamSpec("gain_db", "Lautstärke (dB)", -12, 6, 0.5, 0, "Nachbearbeitung, für jede Engine wirksam", True),
    ParamSpec(
        "tempo",
        "Tempo (Nachbearbeitung)",
        0.85,
        1.15,
        0.01,
        1.0,
        "Zeitdehnung ohne Tonhöhenänderung per FFmpeg",
        True,
    ),
]


def apply_post(samples: np.ndarray, sr: int, params: dict[str, Any]) -> np.ndarray:
    gain = float(params.get("gain_db", 0) or 0)
    out = samples.astype(np.float32)
    if gain:
        out = out * (10 ** (gain / 20))
    tempo = float(params.get("tempo", 1.0) or 1.0)
    if abs(tempo - 1.0) > 1e-3:
        out = _atempo(out, sr, tempo)
    return np.clip(out, -1.0, 1.0)


def _atempo(samples: np.ndarray, sr: int, tempo: float) -> np.ndarray:
    import subprocess

    res = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "f32le",
            "-ar",
            str(sr),
            "-ac",
            "1",
            "-i",
            "-",
            "-af",
            f"atempo={tempo:.3f}",
            "-f",
            "f32le",
            "-",
        ],
        input=samples.astype(np.float32).tobytes(),
        capture_output=True,
        check=True,
    )
    return np.frombuffer(res.stdout, dtype=np.float32).copy()
