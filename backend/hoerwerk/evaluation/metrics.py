"""Kennzahlen der Sprechererkennung gegen handannotierte Wahrheit (RTTM).

Alle Funktionen sind rein rechnerisch (ohne Modelle und Datenbank) und damit einzeln testbar.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

Turns = list[tuple[float, float, str]]
FRAME = 0.01


def read_rttm(path: Path) -> Turns:
    """Liest `SPEAKER <datei> <kanal> <beginn> <dauer> <NA> <NA> <sprecher> …` (NIST RTTM)."""
    out: Turns = []
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        parts = line.split()
        if not parts or parts[0] != "SPEAKER":
            continue
        try:
            start, dur, name = float(parts[3]), float(parts[4]), parts[7]
        except (IndexError, ValueError) as exc:
            raise ValueError(f"{path.name}, Zeile {n}: keine gültige RTTM-Zeile") from exc
        if dur > 0:
            out.append((start, start + dur, name))
    return sorted(out)


def write_rttm(path: Path, name: str, turns: Turns) -> None:
    path.write_text(
        "".join(f"SPEAKER {name} 1 {a:.3f} {b - a:.3f} <NA> <NA> {s} <NA> <NA>\n" for a, b, s in turns),
        encoding="utf-8",
    )


def best_assignment(weights: np.ndarray) -> list[tuple[int, int]]:
    """Zuordnung Zeile↔Spalte mit größtem Gesamtgewicht (Ungarische Methode, O(n³))."""
    if weights.size == 0:
        return []
    flip = weights.shape[0] > weights.shape[1]
    w = weights.T if flip else weights
    n, m = w.shape
    cost = float(w.max()) - w
    u, v = np.zeros(n + 1), np.zeros(m + 1)
    match = np.zeros(m + 1, dtype=int)
    way = np.zeros(m + 1, dtype=int)
    for i in range(1, n + 1):
        match[0] = i
        j0 = 0
        low = np.full(m + 1, np.inf)
        used = np.zeros(m + 1, dtype=bool)
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], np.inf, 0
            for j in range(1, m + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1, j - 1] - u[i0] - v[j]
                if cur < low[j]:
                    low[j], way[j] = cur, j0
                if low[j] < delta:
                    delta, j1 = low[j], j
            for j in range(m + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    low[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            match[j0] = match[j1]
            j0 = j1
    pairs = [(int(match[j]) - 1, j - 1) for j in range(1, m + 1) if match[j]]
    return sorted((b, a) if flip else (a, b) for a, b in pairs)


def _raster(turns: Turns, names: list[str], frames: int) -> np.ndarray:
    out = np.zeros((len(names), frames), dtype=bool)
    pos = {n: i for i, n in enumerate(names)}
    for a, b, s in turns:
        out[pos[s], max(0, round(a / FRAME)) : max(0, round(b / FRAME))] = True
    return out


def evaluate(ref: Turns, hyp: Turns, *, collar: float = 0.25, min_seconds: float = 1.0) -> dict[str, Any]:
    """Vergleicht eine Erkennung mit der Wahrheit einer Aufnahme.

    * ``der``/``miss``/``false_alarm``/``confusion``: Anteile der gesprochenen Referenzzeit, mit Toleranz
      (``collar``) um jede Referenzgrenze; überlappende Sprache zählt mit.
    * ``fragments``: überzählige Gruppen – jede Gruppe gehört zu der Person, die in ihr überwiegt.
    * ``lost_speakers``: Personen ohne eigene Gruppe, d. h. fälschlich mit jemandem zusammengelegt.
    * ``edits``: geschätzte Handgriffe = überzählige Gruppen zusammenführen + verlorene Personen abtrennen.
    * ``owners``: Gruppe → überwiegende Person (für den Vergleich zwischen Folgen).
    """
    rn, hn = sorted({t[2] for t in ref}), sorted({t[2] for t in hyp})
    frames = round(max([t[1] for t in ref + hyp], default=0) / FRAME) + 1
    r, h = _raster(ref, rn, frames), _raster(hyp, hn, frames)
    keep = np.ones(frames, dtype=bool)
    for a, b, _ in ref:
        for edge in (a, b):
            keep[max(0, round((edge - collar) / FRAME)) : round((edge + collar) / FRAME)] = False
    rk, hk = r[:, keep], h[:, keep]
    joint = rk.astype(np.float32) @ hk.astype(np.float32).T
    nr, nh = rk.sum(axis=0), hk.sum(axis=0)
    total = max(1.0, float(nr.sum()))
    correct = sum(float(joint[i, j]) for i, j in best_assignment(joint)) if rn and hn else 0.0
    miss = float(np.maximum(nr - nh, 0).sum())
    false_alarm = float(np.maximum(nh - nr, 0).sum())
    confusion = float(np.minimum(nr, nh).sum()) - correct

    full = r.astype(np.float32) @ h.astype(np.float32).T * FRAME  # gemeinsame Sekunden
    owners: dict[str, str] = {}
    for j, name in enumerate(hn):
        if h[j].sum() * FRAME >= min_seconds and rn and full[:, j].max() > 0:
            owners[name] = rn[int(full[:, j].argmax())]
    present = [n for i, n in enumerate(rn) if r[i].sum() * FRAME >= min_seconds]
    owned: dict[str, int] = defaultdict(int)
    for o in owners.values():
        owned[o] += 1
    lost = [n for n in present if not owned.get(n)]
    fragments = sum(k - 1 for k in owned.values())
    return {
        "der": (miss + false_alarm + confusion) / total,
        "miss": miss / total,
        "false_alarm": false_alarm / total,
        "confusion": confusion / total,
        "ref_speakers": len(present),
        "hyp_speakers": len(owners),
        "count_error": len(owners) - len(present),
        "fragments": fragments,
        "lost_speakers": len(lost),
        "lost": lost,
        "edits": fragments + len(lost),
        "owners": owners,
    }


def link_quality(
    owners: dict[str, dict[str, str]], links: list[tuple[tuple[str, str], tuple[str, str]]]
) -> dict[str, Any]:
    """Treffer zwischen Folgen: ``links`` verbindet (Folge, Gruppe)-Paare, Wahrheit laut ``owners``."""
    truth = 0
    eps = sorted(owners)
    for i, a in enumerate(eps):
        for b in eps[i + 1 :]:
            truth += sum(x == y for x in owners[a].values() for y in owners[b].values())
    judged = [
        (owners[a[0]][a[1]], owners[b[0]][b[1]])
        for a, b in links
        if a[0] != b[0] and a[1] in owners.get(a[0], {}) and b[1] in owners.get(b[0], {})
    ]
    right = sum(x == y for x, y in judged)
    return {
        "links": len(judged),
        "correct": right,
        "possible": truth,
        "precision": right / len(judged) if judged else None,
        "recall": right / truth if truth else None,
    }
