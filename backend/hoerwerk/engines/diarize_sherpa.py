"""Sprecheranalyse mit sherpa-onnx (Pyannote-Segmentierung + Sprecher-Embeddings, CPU).

Modellkombination nach dem offiziellen Beispiel `python-api-examples/offline-speaker-diarization.py`:
Segmentierung `sherpa-onnx-pyannote-segmentation-3-0` (alternativ `sherpa-onnx-reverb-diarization-v1`)
und ein Embedding-Modell aus den `speaker-recongition-models` (Standard: NeMo TitaNet Small).
"""

from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np

from ..config import get_settings
from ..errors import EngineUnavailable
from .base import ProgressCb, Turn
from .catalog import EMBEDDING, SEGMENTATION

_lock = threading.Lock()
_cache: dict[str, Any] = {}
_last_used = 0.0


def _touch() -> None:
    global _last_used
    _last_used = time.monotonic()


def unload_if_idle() -> None:
    s = get_settings()
    with _lock:
        if _cache and time.monotonic() - _last_used > s.model_idle_unload_seconds:
            _cache.clear()


def _paths() -> tuple[str, str]:
    s = get_settings()
    seg = SEGMENTATION[s.diarization_segmentation]
    emb = EMBEDDING[s.diarization_embedding]
    seg_path = s.sherpa_dir / seg.files[0]
    emb_path = s.sherpa_dir / emb.files[0]
    if not seg_path.exists() or not emb_path.exists():
        raise EngineUnavailable(
            "Die Modelle für die Sprecheranalyse sind nicht installiert.",
            "Öffne die Einrichtung und lade „Sprecheranalyse“ herunter.",
        )
    return str(seg_path), str(emb_path)


def _import() -> Any:
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise EngineUnavailable(
            "sherpa-onnx ist in diesem Container nicht installiert.",
            "Die Sprecheranalyse läuft im Container „worker-asr“.",
        ) from exc
    return sherpa_onnx


class SherpaDiarizer:
    engine_id = "sherpa-onnx"

    def _diarizer(self) -> Any:
        so = _import()
        s = get_settings()
        seg, emb = _paths()
        key = f"diar:{seg}:{emb}:{s.diarization_threshold}"
        with _lock:
            if key not in _cache:
                config = so.OfflineSpeakerDiarizationConfig(
                    segmentation=so.OfflineSpeakerSegmentationModelConfig(
                        pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=seg),
                        num_threads=s.cpu_threads,
                    ),
                    embedding=so.SpeakerEmbeddingExtractorConfig(model=emb, num_threads=s.cpu_threads),
                    clustering=so.FastClusteringConfig(num_clusters=-1, threshold=s.diarization_threshold),
                    min_duration_on=0.3,
                    min_duration_off=0.5,
                )
                if not config.validate():
                    raise EngineUnavailable(
                        "Ungültige Konfiguration der Sprecheranalyse.",
                        "Modelle in der Einrichtung erneut herunterladen.",
                    )
                _cache[key] = so.OfflineSpeakerDiarization(config)
            _touch()
            return _cache[key]

    def _extractor(self) -> Any:
        so = _import()
        s = get_settings()
        _seg, emb = _paths()
        key = f"emb:{emb}"
        with _lock:
            if key not in _cache:
                cfg = so.SpeakerEmbeddingExtractorConfig(model=emb, num_threads=s.cpu_threads)
                if not cfg.validate():
                    raise EngineUnavailable("Embedding-Modell ungültig.", "Modell erneut herunterladen.")
                _cache[key] = so.SpeakerEmbeddingExtractor(cfg)
            _touch()
            return _cache[key]

    def diarize(self, samples: np.ndarray, *, progress: ProgressCb | None = None) -> list[Turn]:
        sd = self._diarizer()
        if sd.sample_rate != 16000:
            raise EngineUnavailable("Unerwartete Abtastrate des Diarisierungsmodells.")

        def cb(done: int, total: int) -> int:
            if progress and total:
                progress(done / total)
            return 0

        result = sd.process(samples.astype(np.float32), callback=cb).sort_by_start_time()
        return [Turn(float(r.start), float(r.end), int(r.speaker)) for r in result]

    def embed(self, samples: np.ndarray) -> np.ndarray:
        ex = self._extractor()
        stream = ex.create_stream()
        stream.accept_waveform(sample_rate=16000, waveform=samples.astype(np.float32))
        stream.input_finished()
        if not ex.is_ready(stream):
            return np.zeros(ex.dim, dtype=np.float32)
        v = np.array(ex.compute(stream), dtype=np.float32)
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else v

    @staticmethod
    def unload() -> None:
        with _lock:
            _cache.clear()
