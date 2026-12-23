"""Akustische Sprechergruppierung – rein rechnerisch, ohne Datenbank.

Ablauf je Quelle: Passagen je Stimme (``engine.turns``) → ein Stimmabdruck je Passage aus überlappungsfreier
Sprache → Gruppieren nach mittlerer Ähnlichkeit (Average Linkage). Es gibt keine erzwungene Sprecherzahl:
Zusammengelegt wird nur, was über der kalibrierten Schwelle des Modells liegt.

Kosinus-Ähnlichkeiten sind keine Wahrscheinlichkeiten und je Modell anders verteilt. Alle Schwellen stehen
deshalb je Modell in ``PROFILES`` und wurden mit ``python -m hoerwerk speaker-eval`` bestimmt
(synthetische Stimmen, siehe docs/speaker-recognition-v2.md).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

SR = 16000
MIN_SEED_SECONDS = 1.0  # kürzere Passagen bilden keine Gruppen, sie werden nur zugeordnet
MIN_CLEAN_SECONDS = 0.8  # darunter: Stimmabdruck aus der ganzen Passage
MAX_EMBED_SECONDS = 12.0
WEIGHT_CAP_SECONDS = 6.0
SMALL_GROUP_SECONDS = 10.0
SIMULTANEOUS_SECONDS = 0.3  # so lange gleichzeitig = sicher zwei Stimmen
SAMPLES_PER_SPEAKER = 16


@dataclass(frozen=True)
class Profile:
    cluster: float  # Passagen/Gruppen gelten als eine Stimme
    absorb: float  # kleine Gruppe (< 10 s) der ähnlichsten großen zuschlagen, sonst eigenständig lassen
    reliable: float  # Vorschlag „gleiche Stimme“: zuverlässig
    review: float  # darunter: verschiedene Stimmen, kein Vorschlag
    mixed: float  # zwei Hälften eines Sprechers unterhalb dieser Ähnlichkeit: evtl. zwei Personen


PROFILES: dict[str, Profile] = {
    "nemo-titanet-small": Profile(0.45, 0.25, 0.95, 0.55, 0.55),
    "nemo-titanet-large": Profile(0.40, 0.20, 0.93, 0.55, 0.50),
    "wespeaker-campplus": Profile(0.50, 0.35, 0.85, 0.60, 0.58),
    "3dspeaker-eres2net-en": Profile(0.50, 0.25, 0.80, 0.60, 0.58),
    "3dspeaker-eres2net-base": Profile(0.50, 0.30, 0.90, 0.60, 0.30),
    "test": Profile(0.60, 0.60, 0.90, 0.60, 0.40),
}


def profile_for(embedding_key: str) -> Profile:
    """Kalibrierte Schwellen, mit den optionalen Überschreibungen aus der Konfiguration."""
    from dataclasses import replace

    from ..config import get_settings

    s = get_settings()
    p = PROFILES[embedding_key]
    if s.speaker_cluster_threshold is not None:
        p = replace(p, cluster=s.speaker_cluster_threshold)
    if s.speaker_match_threshold is not None:
        p = replace(p, review=s.speaker_match_threshold, reliable=max(p.reliable, s.speaker_match_threshold))
    return p


def normalize(vector: Any) -> np.ndarray | None:
    """Einheitsvektor – oder ``None`` für leere, null- und nicht endliche Vektoren (nie weiterrechnen)."""
    v = np.asarray(vector, dtype=np.float64).reshape(-1)
    if v.size == 0 or not np.isfinite(v).all():
        return None
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-6 else None


def centroid(vectors: list[np.ndarray], weights: list[float]) -> np.ndarray | None:
    if not vectors:
        return None
    return normalize(np.asarray(weights, dtype=np.float64) @ np.asarray(vectors, dtype=np.float64))


@dataclass
class VoiceTurn:
    start: float
    end: float
    clean: float
    vector: np.ndarray | None = None
    pin: str | None = None  # bestätigter Sprecher dieser Passage
    # Einzeln von Hand zugeordnet: darf andere Passagen nicht mitziehen, wenn es akustisch nicht passt
    passive: bool = False
    metrics: dict[str, float] = field(default_factory=dict)

    @property
    def weight(self) -> float:
        return float(np.sqrt(min(max(self.clean, 0.05), WEIGHT_CAP_SECONDS)))


def cut_pieces(samples: np.ndarray, ranges: list[tuple[float, float]], limit_s: float) -> np.ndarray:
    pieces = [samples[int(a * SR) : int(b * SR)] for a, b in ranges]
    joined = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
    return joined[: int(limit_s * SR)]


def describe_window(
    engine: Any,
    samples: np.ndarray,
    offset: float,
    progress: Callable[[float], None] | None = None,
) -> list[VoiceTurn]:
    """Passagen eines Fensters samt Stimmabdruck; Zeiten bezogen auf die ganze Quelle."""
    from .. import audio

    def report(x: float) -> None:
        if progress:
            progress(x)

    found = engine.turns(samples, progress=lambda f: report(0.3 * f))
    out = []
    for i, t in enumerate(found):
        clean = t.clean_seconds
        part = cut_pieces(
            samples, t.clean if clean >= MIN_CLEAN_SECONDS else [(t.start, t.end)], MAX_EMBED_SECONDS
        )
        m = audio.quality_metrics(part, SR)
        out.append(
            VoiceTurn(
                t.start + offset,
                t.end + offset,
                clean,
                normalize(engine.embed(part)),
                metrics={k: m[k] for k in ("rms_db", "snr_db", "clipped_ratio")},
            )
        )
        report(0.3 + 0.7 * (i + 1) / len(found))
    return out


def agglomerate(
    sums: np.ndarray,
    weights: np.ndarray,
    threshold: float,
    cannot: np.ndarray | None = None,
    pins: list[str | None] | None = None,
    stop_at: int = 1,
) -> list[list[int]]:
    """Average Linkage auf gewichteten Summen (``sums[i] = weights[i] · Vektor``).

    Die Ähnlichkeit zweier Gruppen ist der gewichtete Mittelwert über alle Paare, unabhängig von der
    Reihenfolge – dadurch entsteht keine Kette aus paarweise ähnlichen, insgesamt aber verschiedenen
    Stimmen. Gleiche ``pins`` werden immer, verschiedene nie zusammengelegt; ``cannot`` verbietet Paare.
    """
    n = len(weights)
    if n == 0:
        return []
    s, w = np.array(sums, dtype=np.float64), np.array(weights, dtype=np.float64)
    no = np.zeros((n, n), dtype=bool) if cannot is None else np.array(cannot, dtype=bool)
    pin: list[str | None] = list(pins) if pins else [None] * n
    members: list[list[int]] = [[i] for i in range(n)]
    alive = np.ones(n, dtype=bool)

    def join(i: int, j: int) -> None:
        s[i] += s[j]
        w[i] += w[j]
        members[i] += members[j]
        pin[i] = pin[i] or pin[j]
        no[i] |= no[j]
        no[:, i] |= no[:, j]
        alive[j] = False

    first: dict[str, int] = {}
    for i, p in enumerate(pin):
        if p is None:
            continue
        if p in first:
            join(first[p], i)
        else:
            first[p] = i
    ids = np.array([p or "" for p in pin])
    pinned = ids != ""

    sim = (s @ s.T) / np.outer(w, w)

    def mask(i: int) -> np.ndarray:
        bad = no[i] | ~alive
        if pinned[i]:
            bad = bad | pinned
        bad[i] = True
        return bad

    for i in range(n):
        sim[i, mask(i) if alive[i] else slice(None)] = -np.inf
    while alive.sum() > stop_at:
        i, j = (int(x) for x in np.unravel_index(int(sim.argmax()), sim.shape))
        if not np.isfinite(sim[i, j]) or sim[i, j] < threshold:
            break
        i, j = min(i, j), max(i, j)
        join(i, j)
        pinned[i] |= pinned[j]
        row = (s @ s[i]) / (w * w[i])
        row[mask(i)] = -np.inf
        sim[i], sim[:, i] = row, row
        sim[j], sim[:, j] = -np.inf, -np.inf
    return [sorted(members[i]) for i in range(n) if alive[i]]


@dataclass
class Group:
    turns: list[int]
    pin: str | None
    vector: np.ndarray | None
    seconds: float


@dataclass
class Grouping:
    groups: list[Group]
    labels: list[int | None]  # Gruppe je Passage; None = ohne brauchbaren Stimmabdruck
    uncertain: list[bool]


def _simultaneous(a0: np.ndarray, a1: np.ndarray) -> np.ndarray:
    both = np.minimum(a1[:, None], a1[None]) - np.maximum(a0[:, None], a0[None])
    np.fill_diagonal(both, 0)
    return np.asarray(both > SIMULTANEOUS_SECONDS)


def group_turns(turns: list[VoiceTurn], profile: Profile, window: float = 1800.0) -> Grouping:
    """Fasst Passagen zu Stimmen zusammen (lange Quellen erst je Zeitfenster, dann exakt weiter)."""
    usable = [i for i, t in enumerate(turns) if t.vector is not None]
    active = [i for i in usable if not turns[i].passive] or usable
    seeds = [i for i in active if turns[i].clean >= MIN_SEED_SECONDS or turns[i].pin] or active
    if not seeds:
        return Grouping([], [None] * len(turns), [True] * len(turns))
    vec = np.array([turns[i].vector for i in seeds])
    w = np.array([turns[i].weight for i in seeds])
    sums = vec * w[:, None]
    start = np.array([turns[i].start for i in seeds])
    end = np.array([turns[i].end for i in seeds])
    pins = [turns[i].pin for i in seeds]

    # 1. je Fenster: begrenzt den Aufwand (quadratisch) bei stundenlangen Aufnahmen
    parts: list[list[int]] = []
    slot = (start // window).astype(int)
    for k in np.unique(slot):
        ix = np.flatnonzero(slot == k)
        for m in agglomerate(
            sums[ix],
            w[ix],
            profile.cluster,
            _simultaneous(start[ix], end[ix]),
            [pins[i] for i in ix],
        ):
            parts.append([int(ix[i]) for i in m])
    # 2. über alle Fenster: Summen genügen, das Ergebnis ist derselbe Mittelwert über alle Paare. Gruppen
    #    desselben Fensters dürfen hier zusammenfinden, außer sie sprechen nachweislich gleichzeitig.
    if len(np.unique(slot)) > 1:
        owner = np.zeros(len(seeds), dtype=int)
        for k, part in enumerate(parts):
            owner[part] = k
        cannot = np.zeros((len(parts), len(parts)), dtype=bool)
        order = np.argsort(start)
        for a_pos, a in enumerate(order):
            for b in order[a_pos + 1 :]:
                if start[b] >= end[a] - SIMULTANEOUS_SECONDS:
                    break
                if min(end[a], end[b]) - start[b] > SIMULTANEOUS_SECONDS and owner[a] != owner[b]:
                    cannot[owner[a], owner[b]] = cannot[owner[b], owner[a]] = True
        merged = agglomerate(
            np.array([sums[p].sum(axis=0) for p in parts]),
            np.array([w[p].sum() for p in parts]),
            profile.cluster,
            cannot,
            [next((pins[i] for i in p if pins[i]), None) for p in parts],
        )
        parts = [[i for g in m for i in parts[g]] for m in merged]

    def build(part: list[int]) -> Group:
        return Group(
            [seeds[i] for i in part],
            next((pins[i] for i in part if pins[i]), None),
            normalize(sums[part].sum(axis=0)),
            float(sum(turns[seeds[i]].clean for i in part)),
        )

    groups = [build(p) for p in parts]
    uncertain = [False] * len(turns)
    # 3. kleine Restgruppen: nur bei ausreichender Ähnlichkeit zuschlagen, sonst eigenständig lassen
    big = [g for g in groups if g.pin or g.seconds >= SMALL_GROUP_SECONDS]
    kept = list(big) if big else list(groups)
    extra: list[tuple[Group, Group]] = []
    if big:
        for g in groups:
            if g.pin or g.seconds >= SMALL_GROUP_SECONDS:
                continue
            best = max(big, key=lambda b: _dot(b.vector, g.vector))
            if _dot(best.vector, g.vector) >= profile.absorb and not _overlap(turns, best.turns, g.turns):
                extra.append((best, g))
            else:
                kept.append(g)
    for host, g in extra:
        host.turns = host.turns + g.turns
        host.seconds += g.seconds
        for i in g.turns:
            uncertain[i] = True
    kept.sort(key=lambda g: -g.seconds)

    labels: list[int | None] = [None] * len(turns)
    for k, g in enumerate(kept):
        for i in g.turns:
            labels[i] = k
    # 4. kurze Passagen: ähnlichste Gruppe; knappe Entscheidungen als unsicher kennzeichnen
    cent = [g.vector for g in kept]
    for i in usable:
        if labels[i] is not None:
            continue
        sims = sorted(((_dot(c, turns[i].vector), k) for k, c in enumerate(cent)), reverse=True)
        labels[i] = sims[0][1]
        kept[sims[0][1]].turns.append(i)
        close = len(sims) > 1 and sims[0][0] - sims[1][0] < 0.05
        uncertain[i] = sims[0][0] < profile.absorb or close
    for i, t in enumerate(turns):
        if labels[i] is None:
            uncertain[i] = True
        elif t.pin:
            uncertain[i] = False
    return Grouping(kept, labels, uncertain)


def _dot(a: np.ndarray | None, b: np.ndarray | None) -> float:
    return float(a @ b) if a is not None and b is not None and a.shape == b.shape else -1.0


def _overlap(turns: list[VoiceTurn], a: list[int], b: list[int]) -> bool:
    return any(
        min(turns[i].end, turns[j].end) - max(turns[i].start, turns[j].start) > SIMULTANEOUS_SECONDS
        for i in a
        for j in b
    )


def quality(turn: VoiceTurn) -> float:
    """0…1: Länge der überlappungsfreien Sprache, abgewertet bei Übersteuerung und starkem Hintergrund."""
    q = min(1.0, turn.clean / WEIGHT_CAP_SECONDS)
    if turn.metrics.get("clipped_ratio", 0) > 0.001:
        q *= 0.5
    if turn.metrics.get("snr_db", 30) < 10:
        q *= 0.7
    return round(q, 3)


def pick_samples(turns: list[VoiceTurn], limit: int = SAMPLES_PER_SPEAKER) -> list[VoiceTurn]:
    """Beste Passagen, über die ganze Aufnahme verteilt – damit alle Sprechweisen im Profil vorkommen."""
    ok = sorted(
        (t for t in turns if t.vector is not None and t.clean >= MIN_SEED_SECONDS and not t.passive),
        key=lambda t: t.start,
    )
    if len(ok) <= limit:
        return ok
    return [max(part, key=quality) for part in (list(p) for p in np.array_split(np.array(ok), limit)) if part]


def two_way(vectors: list[np.ndarray], weights: list[float]) -> tuple[list[int], list[int], float] | None:
    """Beste Aufteilung in zwei Stimmen und die Ähnlichkeit der beiden Hälften."""
    if len(vectors) < 2:
        return None
    v, w = np.asarray(vectors), np.asarray(weights, dtype=np.float64)
    parts = agglomerate(v * w[:, None], w, -2.0, stop_at=2)
    if len(parts) != 2:
        return None
    a, b = sorted(parts, key=lambda p: -float(w[p].sum()))
    ca, cb = (
        centroid([vectors[i] for i in a], w[a].tolist()),
        centroid([vectors[i] for i in b], w[b].tolist()),
    )
    return a, b, _dot(ca, cb)
