"""Sprecheranalyse mit sherpa-onnx (Pyannote-Segmentierung + Sprecher-Embeddings, CPU).

``turns`` wertet das Segmentierungsmodell direkt aus (onnxruntime, Teil von faster-whisper): Fenster von
10 s im Abstand von 5 s werden zu Passagen je Stimme verkettet, und jede Passage bekommt später genau einen
Stimmabdruck. ``diarize`` ist der vollständige sherpa-onnx-Ablauf (rechnet je Sekunde Versatz neu) und dient
als Vergleichsverfahren.

Modellkombination nach dem offiziellen Beispiel `python-api-examples/offline-speaker-diarization.py`:
Segmentierung `sherpa-onnx-pyannote-segmentation-3-0` (alternativ `sherpa-onnx-reverb-diarization-v1`)
und ein Embedding-Modell aus den `speaker-recongition-models` (Standard: NeMo TitaNet Small).
"""

from __future__ import annotations

import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from ..config import get_settings
from ..errors import EngineUnavailable
from .base import ProgressCb, SpeechTurn, Turn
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


def _paths(embedding: str) -> tuple[str, str]:
    s = get_settings()
    seg = SEGMENTATION[s.diarization_segmentation]
    emb = EMBEDDING[embedding]
    seg_path = s.sherpa_dir / seg.files[0]
    emb_path = s.sherpa_dir / emb.files[0]
    if not seg_path.exists() or not emb_path.exists():
        raise EngineUnavailable(
            "Die Modelle für die Sprecheranalyse sind nicht installiert.",
            f"Lade in der Einrichtung „{seg.label}“ und „{emb.label}“ oder wähle eine andere Voreinstellung.",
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


# Ausgabeklassen des Segmentierungsmodells (Powerset): welche der drei Fensterstimmen sprechen
_POWERSET = np.array(
    [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [1, 0, 1], [0, 1, 1]], dtype=bool
)
SR = 16000
CHUNK = 10 * SR
STEP = 5 * SR
FRAME_S = 270 / SR


@lru_cache(maxsize=16)
def _file_id(path: str, size: int, mtime: int) -> str:
    import hashlib

    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:12]


def model_id(embedding: str) -> str:
    """Katalogname + Prüfsumme der Modelldatei: Ein ausgetauschtes Modell gilt als anderes Modell."""
    path = Path(_paths(embedding)[1])
    st = path.stat()
    return f"{embedding}@{_file_id(str(path), st.st_size, int(st.st_mtime))}"


def _runs(active: np.ndarray, max_gap: int = 0) -> list[tuple[int, int]]:
    d = np.diff(np.concatenate([[0], active.astype(np.int8), [0]]))
    out: list[tuple[int, int]] = []
    for a, b in zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist(), strict=True):
        if out and a - out[-1][1] <= max_gap:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def chain_windows(activity: list[np.ndarray], offsets: list[int]) -> tuple[list[np.ndarray], np.ndarray]:
    """Verkettet Fenster (Rahmen × 3 Stimmen) über ihre Überlappung zu durchgehenden Spuren.

    ``offsets`` ist der erste Rahmen je Fenster (einzeln gerundet, damit sich kein Versatz aufsummiert).

    Eine Stimme gilt nur dann als dieselbe wie im vorigen Fenster, wenn beide im gemeinsamen Bereich
    weitgehend gleichzeitig sprechen. Im Zweifel beginnt eine neue Spur – zusammengeführt wird später
    anhand der Stimmabdrücke, eine falsche Verkettung ließe sich dort nicht mehr trennen.
    """
    from itertools import permutations

    if not activity:
        return [], np.zeros(0, dtype=int)
    size = activity[0].shape[0]
    total = offsets[-1] + size
    tracks: list[np.ndarray] = []
    ids: list[int] = []
    lo = 0
    for q, act in enumerate(activity):
        cur = [-1, -1, -1]
        if q:
            step = offsets[q] - offsets[q - 1]
            a, b = activity[q - 1][step:], act[: size - step]
            both = a.T.astype(np.int32) @ b.astype(np.int32)
            best = max(permutations(range(3)), key=lambda p: sum(both[p[j], j] for j in range(3)))
            for j in range(3):
                i = best[j]
                if both[i, j] * FRAME_S > 0.1 and both[i, j] > 0.7 * max(a[:, i].sum(), b[:, j].sum()):
                    cur[j] = ids[i]
        # je Fenster zählt nur der mittlere Bereich: am Rand fehlt dem Modell der Zusammenhang
        start = offsets[q]
        hi = total if q == len(activity) - 1 else start + (size + offsets[q + 1] - start) // 2
        for j in range(3):
            if cur[j] < 0:
                cur[j] = len(tracks)
                tracks.append(np.zeros(0, dtype=bool))
            part = act[lo - start : hi - start, j]
            if part.any():
                if not tracks[cur[j]].size:
                    tracks[cur[j]] = np.zeros(total, dtype=bool)
                tracks[cur[j]][lo:hi] |= part
        ids, lo = cur, hi
    used = [t for t in tracks if t.size]
    count = np.zeros(total, dtype=int)
    for t in used:
        count += t
    return used, count


class SherpaDiarizer:
    engine_id = "sherpa-onnx"

    def __init__(self, embedding: str | None = None) -> None:
        self.embedding_key = embedding or get_settings().diarization_embedding
        if self.embedding_key not in EMBEDDING:
            raise EngineUnavailable(
                f"Unbekanntes Embedding-Modell „{self.embedding_key}“.",
                "Prüfe HOERWERK_DIARIZATION_EMBEDDING.",
            )

    @property
    def embedding_model(self) -> str:
        return model_id(self.embedding_key)

    def _segmenter(self) -> Any:
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise EngineUnavailable(
                "onnxruntime ist in diesem Container nicht installiert.",
                "Die Sprecheranalyse läuft im Container „worker-asr“.",
            ) from exc
        seg, _emb = _paths(self.embedding_key)
        key = f"seg:{seg}"
        with _lock:
            if key not in _cache:
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = get_settings().cpu_threads
                opts.inter_op_num_threads = 1
                _cache[key] = ort.InferenceSession(seg, opts, providers=["CPUExecutionProvider"])
            _touch()
            return _cache[key]

    def turns(self, samples: np.ndarray, *, progress: ProgressCb | None = None) -> list[SpeechTurn]:
        if samples.size < SR // 10:
            return []
        session = self._segmenter()
        name = session.get_inputs()[0].name
        starts = list(range(0, max(1, samples.size - CHUNK + STEP), STEP))
        activity: list[np.ndarray] = []
        for i in range(0, len(starts), 16):
            part = starts[i : i + 16]
            batch = np.zeros((len(part), 1, CHUNK), dtype=np.float32)
            for k, a in enumerate(part):
                chunk = samples[a : a + CHUNK]
                batch[k, 0, : chunk.size] = chunk
            scores = session.run(None, {name: batch})[0]
            activity += list(_POWERSET[scores.argmax(axis=-1)])
            _touch()
            if progress:
                progress(min(1.0, (i + len(part)) / len(starts)))
        tracks, count = chain_windows(activity, [round(a / 270) for a in starts])
        limit = samples.size / SR
        out = []
        for track in tracks:
            for a, b in _runs(track, max_gap=round(0.1 / FRAME_S)):
                if (b - a) * FRAME_S < 0.2:
                    continue
                clean = [
                    (min(limit, (a + u) * FRAME_S), min(limit, (a + v) * FRAME_S))
                    for u, v in _runs(track[a:b] & (count[a:b] == 1))
                ]
                out.append(SpeechTurn(min(limit, a * FRAME_S), min(limit, b * FRAME_S), clean))
        return sorted((t for t in out if t.end > t.start), key=lambda t: t.start)

    def _diarizer(self) -> Any:
        so = _import()
        s = get_settings()
        seg, emb = _paths(self.embedding_key)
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
        _seg, emb = _paths(self.embedding_key)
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
