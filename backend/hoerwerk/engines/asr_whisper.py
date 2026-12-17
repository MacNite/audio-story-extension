"""Transkription mit faster-whisper (CPU, INT8, Wortzeitstempel)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from ..config import get_settings
from ..errors import EngineUnavailable
from .base import ProgressCb, Word

_lock = threading.Lock()
_model: Any = None
_model_name: str | None = None
_last_used = 0.0


def _load() -> Any:
    global _model, _model_name, _last_used
    s = get_settings()
    with _lock:
        if _model is not None and _model_name == s.asr_model:
            _last_used = time.monotonic()
            return _model
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise EngineUnavailable(
                "faster-whisper ist in diesem Container nicht installiert.",
                "Die Transkription läuft im Container „worker-asr“. Prüfe, ob er gestartet ist.",
            ) from exc
        try:
            _model = WhisperModel(
                s.asr_model,
                device="cpu",
                compute_type=s.asr_compute_type,
                cpu_threads=s.cpu_threads,
                download_root=str(s.hf_cache_dir),
                local_files_only=True,
            )
        except Exception as exc:
            raise EngineUnavailable(
                f"Das Transkriptionsmodell „{s.asr_model}“ ist nicht installiert.",
                "Öffne die Einrichtung und lade die Transkriptionsmodelle herunter.",
            ) from exc
        _model_name = s.asr_model
        _last_used = time.monotonic()
        return _model


def unload_if_idle() -> None:
    global _model, _model_name
    s = get_settings()
    with _lock:
        if _model is not None and time.monotonic() - _last_used > s.model_idle_unload_seconds:
            _model = None
            _model_name = None


class WhisperASR:
    engine_id = "faster-whisper"

    def __init__(self) -> None:
        self.model_id = get_settings().asr_model

    def transcribe(
        self,
        samples: np.ndarray,
        offset: float,
        *,
        source_path: Path | None,
        progress: ProgressCb | None = None,
    ) -> list[Word]:
        s = get_settings()
        model = _load()
        duration = max(1e-6, samples.size / 16000)
        segments, _info = model.transcribe(
            samples,
            language=s.asr_language,
            beam_size=s.asr_beam_size,
            word_timestamps=True,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        words: list[Word] = []
        for seg in segments:
            for w in seg.words or []:
                words.append(
                    Word(w.word.strip(), offset + float(w.start), offset + float(w.end), float(w.probability))
                )
            if progress:
                progress(min(1.0, float(seg.end) / duration))
        global _last_used
        _last_used = time.monotonic()
        return [w for w in words if w.word]
