"""Sprechererkennung: Gruppierung, Verkettung der Fenster, Kennzahlen (ohne Modelle und Dienste)."""

from __future__ import annotations

from itertools import combinations
from pathlib import Path

import numpy as np
import pytest

from hoerwerk.evaluation import metrics
from hoerwerk.services import acoustics as ac

P = ac.Profile(cluster=0.5, absorb=0.35, reliable=0.85, review=0.6, mixed=0.55)
RNG = np.random.default_rng(3)
BASIS = np.linalg.qr(RNG.normal(size=(64, 64)))[0]


def voice(k: int, noise: float = 0.4) -> np.ndarray:
    """Stimme k mit zufälliger Abweichung (Ähnlichkeit zur selben Stimme ≈ 1/(1+noise²))."""
    n = RNG.normal(size=64)
    v = ac.normalize(BASIS[k] + noise * n / np.linalg.norm(n))
    assert v is not None
    return v


def turn(start: float, sec: float, vec: np.ndarray | None, *, clean: float | None = None, pin=None):
    return ac.VoiceTurn(start, start + sec, sec if clean is None else clean, vec, pin)


def scene(order: list[int], sec: float = 4.0, noise: float = 0.4) -> list[ac.VoiceTurn]:
    return [turn(i * 5.0, sec, voice(k, noise)) for i, k in enumerate(order)]


def labels(g: ac.Grouping) -> list[int | None]:
    return g.labels


def same(g: ac.Grouping, a: int, b: int) -> bool:
    return g.labels[a] is not None and g.labels[a] == g.labels[b]


def test_agglomerate_equals_naive_average_linkage() -> None:
    def naive(v: np.ndarray, w: np.ndarray, thr: float) -> list[list[int]]:
        groups = [[i] for i in range(len(w))]
        while len(groups) > 1:
            best = max(
                (
                    sum(w[i] * w[j] * (v[i] @ v[j]) for i in a for j in b) / (w[a].sum() * w[b].sum()),
                    x,
                    y,
                )
                for (x, a), (y, b) in combinations(enumerate(groups), 2)
            )
            if best[0] < thr:
                break
            groups[best[1]] += groups.pop(best[2])
        return sorted(sorted(g) for g in groups)

    for _ in range(20):
        v = RNG.normal(size=(10, 4))
        v /= np.linalg.norm(v, axis=1)[:, None]
        w = RNG.uniform(0.5, 2, 10)
        assert sorted(ac.agglomerate(v * w[:, None], w, 0.3)) == naive(v, w, 0.3)


def test_no_forced_maximum_many_speakers_survive() -> None:
    order = [k for _ in range(4) for k in range(25)]
    g = ac.group_turns(scene(order), P)
    assert len(g.groups) == 25
    for i, j in combinations(range(len(order)), 2):
        assert same(g, i, j) == (order[i] == order[j])


def test_same_window_duplicates_reconcile_and_windows_link() -> None:
    # Eine Person in drei Fenstern, dazu im selben Fenster in zwei Teilgruppen gleicher Stimme
    turns = [turn(t, 4, voice(0)) for t in (0, 20, 1810, 1830, 3700)]
    turns += [turn(t, 4, voice(1)) for t in (10, 1820, 3710)]
    g = ac.group_turns(turns, P, window=1800)
    assert len(g.groups) == 2
    assert len({g.labels[i] for i in range(5)}) == 1


def test_simultaneous_speech_is_never_one_person() -> None:
    v = voice(0, 0.0)
    g = ac.group_turns([turn(0, 12, v), turn(5, 12, v)], P)
    assert not same(g, 0, 1)
    # dasselbe über Fenstergrenzen hinweg
    g = ac.group_turns([turn(1795, 12, v), turn(1801, 12, v)], P, window=1800)
    assert not same(g, 0, 1)


def test_pins_force_and_forbid() -> None:
    turns = [
        turn(0, 5, voice(0), pin="a"),
        turn(10, 5, voice(3), pin="a"),  # klingt anders, ist aber bestätigt derselbe
        turn(20, 5, voice(0), pin="b"),  # klingt gleich, ist aber bestätigt ein anderer
        turn(30, 5, voice(0)),
    ]
    g = ac.group_turns(turns, P)
    assert same(g, 0, 1) and not same(g, 0, 2)
    assert {x.pin for x in g.groups} == {"a", "b"}
    assert g.uncertain[:3] == [False] * 3


def test_transitive_chain_does_not_merge_distinct_voices() -> None:
    # a~b und b~c je ähnlich, a und c verschieden: eine einfache Kette würde alle drei verschmelzen
    a, c = BASIS[0], BASIS[1]
    b = ac.normalize(a + c)
    assert b is not None and float(a @ b) > 0.6 and float(b @ c) > 0.6
    g = ac.group_turns([turn(0, 12, a), turn(20, 12, b), turn(40, 12, c)], P)
    assert not same(g, 0, 2)


def test_rare_distinct_speaker_stays_and_similar_scrap_is_absorbed() -> None:
    a = BASIS[0]
    near = ac.normalize(0.42 * a + 0.9 * BASIS[5])  # 0,42 ähnlich: über „Zuschlagen“, unter „Gruppieren“
    turns = [turn(0, 30, a), turn(40, 2, BASIS[7]), turn(50, 2, near)]
    g = ac.group_turns(turns, P)
    assert not same(g, 0, 1), "seltene, klar andere Stimme bleibt eigenständig"
    assert same(g, 0, 2) and g.uncertain[2], "ähnlicher Rest wird zugeordnet, aber als unsicher markiert"


def test_invalid_vectors_are_never_used() -> None:
    bad = [np.zeros(64), np.full(64, np.nan), np.array([]), np.r_[np.inf, np.zeros(63)]]
    assert all(ac.normalize(v) is None for v in bad)
    turns = [turn(0, 12, voice(0)), turn(20, 3, ac.normalize(bad[1])), turn(30, 12, voice(1))]
    g = ac.group_turns(turns, P)
    assert g.labels[1] is None and g.uncertain[1]
    assert all(x.vector is not None and np.isfinite(x.vector).all() for x in g.groups)
    empty = ac.group_turns([turn(0, 3, None)], P)
    assert empty.groups == [] and empty.labels == [None]


def test_short_turns_join_nearest_voice() -> None:
    turns = [turn(0, 12, voice(0, 0.1)), turn(20, 12, voice(1, 0.1)), turn(40, 0.5, voice(1, 0.1))]
    g = ac.group_turns(turns, P)
    assert same(g, 1, 2) and not g.uncertain[2]
    middle = ac.normalize(BASIS[0] + BASIS[1])
    g = ac.group_turns([*turns[:2], turn(40, 0.5, middle)], P)
    assert g.uncertain[2]


def test_samples_cover_whole_recording_and_two_way_finds_mixture() -> None:
    turns = [turn(i * 10.0, 3, voice(0)) for i in range(100)]
    picked = ac.pick_samples(turns)
    assert len(picked) == ac.SAMPLES_PER_SPEAKER
    assert picked[0].start < 100 and picked[-1].start > 900
    vecs = [voice(0, 0.2) for _ in range(6)] + [voice(1, 0.2) for _ in range(3)]
    r = ac.two_way(vecs, [1.0] * 9)
    assert r is not None and sorted(r[1]) == [6, 7, 8] and r[2] < P.mixed
    pure = ac.two_way([voice(0, 0.2) for _ in range(8)], [1.0] * 8)
    assert pure is not None and pure[2] > P.mixed


def test_quality_penalises_short_and_clipped() -> None:
    good = turn(0, 8, voice(0))
    clipped = turn(0, 8, voice(0))
    clipped.metrics = {"clipped_ratio": 0.01, "snr_db": 5}
    assert ac.quality(good) == 1.0 > ac.quality(clipped) > 0
    assert ac.quality(turn(0, 1.5, voice(0))) < 0.5


def test_every_installable_model_has_calibrated_profile() -> None:
    from hoerwerk.engines.catalog import EMBEDDING, PRESETS

    assert set(EMBEDDING) <= set(ac.PROFILES)
    assert {m for _, m, _ in PRESETS.values()} <= set(EMBEDDING)
    for p in ac.PROFILES.values():
        assert 0 < p.absorb <= p.cluster <= p.review < p.reliable <= 1


def test_threshold_override(monkeypatch: pytest.MonkeyPatch) -> None:
    from hoerwerk.config import get_settings

    monkeypatch.setenv("HOERWERK_SPEAKER_CLUSTER_THRESHOLD", "0.7")
    monkeypatch.setenv("HOERWERK_SPEAKER_MATCH_THRESHOLD", "0.9")
    get_settings.cache_clear()
    try:
        p = ac.profile_for("wespeaker-campplus")
        assert (p.cluster, p.review, p.reliable) == (0.7, 0.9, 0.9)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


# --- Verkettung der Segmentierungsfenster ------------------------------------------------------
def test_chain_windows_links_swapped_slots_without_drift() -> None:
    from hoerwerk.engines.diarize_sherpa import FRAME_S, chain_windows

    size, starts = 589, [round(i * 5 / FRAME_S) for i in range(200)]
    total = starts[-1] + size
    truth = np.zeros((2, total), dtype=bool)
    t = np.arange(total) * FRAME_S
    truth[0] = (t % 8) < 3.5
    truth[1] = ((t % 8) > 4) & ((t % 8) < 7.5)
    activity = []
    for i, o in enumerate(starts):
        act = np.zeros((size, 3), dtype=bool)
        order = (0, 1) if i % 2 else (2, 0)  # Fensterstimmen tauschen ständig den Platz
        for k in range(2):
            act[:, order[k]] = truth[k, o : o + size]
        activity.append(act)
    tracks, count = chain_windows(activity, starts)
    assert len(tracks) == 2 and count.max() == 1
    got = sorted(tracks, key=lambda x: int(np.flatnonzero(x)[0]))
    assert (got[0] == truth[0]).all() and (got[1] == truth[1]).all()


def test_chain_windows_does_not_link_disagreement() -> None:
    from hoerwerk.engines.diarize_sherpa import chain_windows

    a = np.zeros((589, 3), dtype=bool)
    b = np.zeros((589, 3), dtype=bool)
    a[300:589, 0] = True
    b[200:589, 1] = True  # im gemeinsamen Bereich nur teilweise gleichzeitig aktiv
    tracks, _ = chain_windows([a, b], [0, 296])
    assert len(tracks) == 2
    assert chain_windows([], [])[0] == []


# --- Kennzahlen --------------------------------------------------------------------------------
def test_metrics_perfect_and_label_independent(tmp_path: Path) -> None:
    ref = [(0.0, 5.0, "Anna"), (5.0, 9.0, "Ben"), (8.0, 10.0, "Anna")]
    f = tmp_path / "a.rttm"
    metrics.write_rttm(f, "a", ref)
    assert metrics.read_rttm(f) == ref
    r = metrics.evaluate(ref, [(a, b, {"Anna": "x", "Ben": "y"}[s]) for a, b, s in ref])
    assert r["der"] == pytest.approx(0) and r["edits"] == 0 and r["owners"] == {"x": "Anna", "y": "Ben"}


def test_metrics_count_fragments_and_wrong_merges() -> None:
    ref = [(0.0, 20.0, "A"), (20.0, 40.0, "B"), (40.0, 60.0, "C")]
    hyp = [(0.0, 10.0, "1"), (10.0, 20.0, "2"), (20.0, 60.0, "3")]
    r = metrics.evaluate(ref, hyp)
    assert (r["fragments"], r["lost_speakers"], r["edits"], r["count_error"]) == (1, 1, 2, 0)
    assert r["confusion"] == pytest.approx(30 / 60, abs=0.02)
    miss = metrics.evaluate(ref, [])
    assert miss["der"] == pytest.approx(1) and miss["lost_speakers"] == 3


def test_link_quality() -> None:
    owners = {"e1": {"a": "Anna", "b": "Ben"}, "e2": {"x": "Anna", "y": "Cem"}}
    links = [(("e1", "a"), ("e2", "x")), (("e1", "b"), ("e2", "y"))]
    q = metrics.link_quality(owners, links)
    assert (q["precision"], q["recall"]) == (0.5, 1.0)


def test_rttm_error_names_line_without_content(tmp_path: Path) -> None:
    f = tmp_path / "x.rttm"
    f.write_text("SPEAKER x 1 null 3 <NA> <NA> Geheim\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Zeile 1") as e:
        metrics.read_rttm(f)
    assert "Geheim" not in str(e.value)


# --- Rollenbelege ------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "text", "before", "after", "want"),
    [
        ("Lena", "Hallo? Ich bin Lena, die Enkelin.", "", "", "self"),
        ("Lena Brandt", "Guten Tag, mein Name ist Lena Brandt.", "", "", "self"),
        ("Lena", "Ich komme gleich.", "Lena, wo bleibst du?", "", "addressed"),
        ("Lena", "Ich komme gleich.", "", "Danke, Lena.", "addressed"),
        ("Lena", "Hast du Lena gesehen?", "", "", "mentioned"),  # wer nach Lena fragt, ist nicht Lena
        ("Lena", "Lena, komm her!", "", "", "mentioned"),  # wer Lena ruft, ist nicht Lena
        ("Lena", "Komm schon.", "Gestern traf ich Lena am Hafen", "", "mentioned"),
        ("Lena", "Sie rief: „Ich bin Lena!“ und lief davon.", "", "", "quoted"),
        ("Lena", "Es regnet.", "", "", "speech"),
        ("Ina", "Ich bin in Eile.", "", "", "speech"),
    ],
)
def test_role_evidence_kinds(name: str, text: str, before: str, after: str, want: str) -> None:
    from hoerwerk.services import role_evidence as rev

    assert rev.classify(name, "character", rev.Line("s", text, before, after)) == want


def test_role_evidence_prefers_telling_lines_over_long_ones() -> None:
    from hoerwerk.services import role_evidence as rev

    lines = [rev.Line(f"l{i}", f"Ein langer Satz ohne jeden Hinweis Nummer {i}. " * 8) for i in range(20)]
    lines += [rev.Line("intro", "Ich bin Lena."), rev.Line("call", "Ja?", before="Lena, hörst du?")]
    picked = [x.id for x in rev.select(lines)]
    assert len(picked) == 8 and picked[0] == "intro" and picked[1] == "call"
    assert rev.assess("Lena", "character", lines) == ("self", "intro")
    assert rev.assess("Erzähler", "narrator", [rev.Line("n", "„Komm“, sagte sie leise.")])[0] == "narration"
    assert rev.assess("Erzähler", "narrator", [rev.Line("n", "Komm her!")])[0] == "speech"
