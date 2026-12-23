"""Eingefrorenes Verfahren vor „Sprechererkennung 2.0“ – ausschließlich Vergleichsgrundlage für Messungen.

Entspricht dem früheren Ablauf: ein Stimmabdruck je Fenstergruppe aus aneinandergehängten Passagen,
gieriges Gruppieren über Fenster, danach erzwungene Höchstzahl. Nicht im Betrieb verwenden.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Any

import numpy as np

WINDOW_SECONDS = 1800
CLUSTER_THRESHOLD = 0.72
MATCH_THRESHOLD = 0.62
MAX_SPEAKERS = 10


def _cos(a: Any, b: Any) -> float:
    va, vb = np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)
    n = float(np.linalg.norm(va) * np.linalg.norm(vb))
    return float(va @ vb) / n if va.size and va.shape == vb.shape and n else 0.0


def _blend(a: Any, wa: float, b: Any, wb: float) -> np.ndarray:
    v = (np.asarray(a) * wa + np.asarray(b) * wb) / max(wa + wb, 1e-9)
    return np.asarray(v / (np.linalg.norm(v) or 1))


def _seconds(c: dict[str, Any]) -> float:
    return float(sum(b - a for a, b in c["turns"]))


def analyze(
    dia: Any, read: Callable[[float, float], np.ndarray], duration: float, window: float = WINDOW_SECONDS
) -> list[dict[str, Any]]:
    clusters: list[dict[str, Any]] = []
    t = 0.0
    while t < duration:
        end = min(duration, t + window)
        samples = read(t, end)
        by: dict[int, list[tuple[float, float]]] = defaultdict(list)
        for tt in dia.diarize(samples):
            by[tt.speaker].append((tt.start, tt.end))
        for turns in by.values():
            longest = sorted(turns, key=lambda x: x[0] - x[1])[:8]
            pieces = [samples[int(a * 16000) : int(b * 16000)] for a, b in longest]
            pieces = [p for p in pieces if p.size > 8000]
            emb = dia.embed(np.concatenate(pieces)[: 16000 * 30]) if pieces else np.zeros(0)
            item = {"emb": emb, "turns": [(a + t, b + t) for a, b in turns], "windows": {t}, "n": 1}
            best = max(
                (c for c in clusters if t not in c["windows"]),
                key=lambda c: _cos(c["emb"], emb),
                default=None,
            )
            if best is None or _cos(best["emb"], emb) < CLUSTER_THRESHOLD:
                clusters.append(item)
            else:
                best["turns"] += item["turns"]
                best["windows"].add(t)
                best["emb"] = _blend(best["emb"], best["n"], emb, 1)
                best["n"] += 1
        t = end
    clusters.sort(key=_seconds, reverse=True)
    while len(clusters) > MAX_SPEAKERS:
        small = clusters.pop()
        best = max(clusters, key=lambda c: _cos(c["emb"], small["emb"]))
        if best["emb"].size and small["emb"].size:
            best["emb"] = _blend(best["emb"], _seconds(best), small["emb"], _seconds(small))
        best["turns"] += small["turns"]
        clusters.sort(key=_seconds, reverse=True)
    return clusters


def similar(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return _cos(a["emb"], b["emb"]) >= MATCH_THRESHOLD
