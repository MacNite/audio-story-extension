"""Regressionstests zu den Korrekturen aus der Codeprüfung (Befund-IDs in den Testnamen)."""

from __future__ import annotations

import itertools
import random
from types import SimpleNamespace
from typing import Any

import pytest

from hoerwerk.audio import normalize_chapters
from hoerwerk.engines.llm_ollama import OllamaClient, _messages_tokens
from hoerwerk.errors import UserFacingError
from hoerwerk.services import production as prod
from hoerwerk.services import script as ss
from hoerwerk.services.speakers import TurnIndex


# --- T06: Kapitelmarken ------------------------------------------------------------------------
def _cover(chs: list[dict[str, Any]], duration: float) -> None:
    """Lückenlos, überlappungsfrei, von 0 bis zur Laufzeit."""
    assert chs[0]["start"] == 0.0
    assert chs[-1]["end"] == pytest.approx(duration)
    for a, b in itertools.pairwise(chs):
        assert a["end"] == pytest.approx(b["start"])
        assert a["end"] > a["start"]


def test_t06_chapters_overlap_gap_and_missing_end() -> None:
    chs = normalize_chapters(
        [
            {"start": 10, "end": 70, "title": "A"},
            {"start": 60, "end": 120, "title": "B"},  # überlappt A
            {"start": 130, "title": "C"},  # Lücke davor, ohne Ende
        ],
        200,
    )
    _cover(chs, 200)
    titles = [c["title"] for c in chs]
    assert titles == ["Vorspann", "A", "B", "C"]
    b = chs[2]
    assert b["start"] == 70 and b["end"] == 130  # beginnt nach A, Lücke gehört zu B


def test_t06_chapters_short_edges_and_legacy_mode() -> None:
    chs = normalize_chapters([{"start": 1, "end": 50, "idx": 0}, {"start": 50, "end": 99, "idx": 1}], 100)
    _cover(chs, 100)
    assert [c.get("idx") for c in chs] == [0, 1]  # kurzer Vor-/Abspann wird zugeschlagen
    legacy = normalize_chapters(
        [{"start": 30, "end": 60, "idx": 0}, {"start": 60, "end": 80, "idx": 1}], 100, insert_edges=False
    )
    _cover(legacy, 100)
    assert [c["idx"] for c in legacy] == [0, 1]


def test_t06_chapter_inside_other_is_dropped_and_empty_input() -> None:
    chs = normalize_chapters([{"start": 0, "end": 100, "title": "A"}, {"start": 20, "end": 30}], 100)
    assert [c["title"] for c in chs] == ["A"]
    assert normalize_chapters([], 50) == [{"start": 0.0, "end": 50.0, "title": "Gesamt"}]


# --- T07: Wortzuordnung mit Suchindex -----------------------------------------------------------
def _brute_overlaps(ws: float, we: float, turns: list[tuple[float, float, str]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for ts, te, spk in turns:
        if te > ws and ts < we:
            out[spk] = out.get(spk, 0.0) + min(we, te) - max(ws, ts)
    return out


def _brute_nearest(ws: float, we: float, turns: list[tuple[float, float, str]]) -> float:
    return min(min(abs(ts - we), abs(te - ws)) for ts, te, _ in turns)


def test_t07_turn_index_matches_brute_force() -> None:
    rnd = random.Random(7)
    for _ in range(30):
        turns = []
        for _ in range(rnd.randint(1, 40)):
            s = rnd.uniform(0, 300)
            turns.append((s, s + rnd.uniform(0.2, 25), rnd.choice("ABC")))  # mit Überlappungen
        idx = TurnIndex(turns)
        for _ in range(50):
            ws = rnd.uniform(-5, 330)
            we = ws + rnd.uniform(0.05, 2)
            got, want = dict(idx.overlaps(ws, we)), _brute_overlaps(ws, we, turns)
            assert got.keys() == want.keys()
            for k in want:
                assert got[k] == pytest.approx(want[k])
            if not want:
                near = idx.nearest(ws, we)
                assert near is not None and near[0] == pytest.approx(_brute_nearest(ws, we, turns))


# --- T08: Sprecher aus demselben Fenster bleiben getrennt --------------------------------------
def test_t08_same_window_speakers_never_merge() -> None:
    from hoerwerk.worker.tasks import cluster_local_speakers

    a = [1.0, 0.0, 0.0]
    a2 = [0.99, 0.14, 0.0]  # sehr ähnlich zu a
    local = [
        {"window": 0, "emb": a, "turns": [(0, 10)]},
        {"window": 0, "emb": a2, "turns": [(10, 20)]},
        {"window": 1, "emb": a, "turns": [(30, 40)]},
    ]
    clusters = cluster_local_speakers(local, 0.8)
    assert len(clusters) == 2
    for c in clusters:
        assert len(c["windows"]) == c["n"]  # nie zwei lokale Sprecher eines Fensters in einem Cluster


# --- S02/S05: Szenenreihenfolge, Vorgeschichte, Kennungen ---------------------------------------
OUTLINE = {
    "chapters": [
        {"scenes": [{"id": "s1"}, {"id": "s2"}]},
        {"scenes": [{"id": "s3"}]},
    ]
}


def test_s05_summary_before_uses_only_previous_scenes() -> None:
    outline = {**OUTLINE, "scene_summaries": {"s1": "Eins.", "s2": "Zwei.", "s3": "Drei."}}
    assert ss.summary_before(outline, "s1") == ""
    assert ss.summary_before(outline, "s3") == "Eins. Zwei."
    # Neufassung von s2 wirkt sofort auf s3, s2 sieht ihre eigene Zusammenfassung nie
    outline["scene_summaries"]["s2"] = "Zwei neu."
    assert ss.summary_before(outline, "s3") == "Eins. Zwei neu."
    assert "Zwei" not in ss.summary_before(outline, "s2")
    assert ss.summary_before(outline, "unbekannt") == ""


def test_s05_summary_before_legacy_running_summary() -> None:
    legacy = {**OUTLINE, "running_summary": {"s1": "bis eins", "s2": "bis zwei"}}
    assert ss.summary_before(legacy, "s3") == "bis zwei"
    assert ss.summary_before(legacy, "s1") == ""


def test_s04_dedupe_scene_ids_renames_used_ids() -> None:
    outline = {"chapters": [{"scenes": [{"id": "s1"}, {"id": "s9"}, {"id": "s1"}]}]}
    assert ss.dedupe_scene_ids(outline, {"s1"}) == 2
    ids = ss.scene_order(outline)
    assert len(set(ids)) == 3 and "s1" not in ids and "s9" in ids


def test_s08_reorder_detection_keeps_longest_increasing_run() -> None:
    # Ein Block wird von hinten nach vorn verschoben: nur er gilt als umsortiert
    assert ss._lis_keep([4, 0, 1, 2, 3]) == {1, 2, 3, 4}
    assert ss._lis_keep([0, 1, 2]) == {0, 1, 2}
    assert ss._lis_keep([]) == set()


# --- S09: Kontextbudget der Text-KI -------------------------------------------------------------
def _client(num_ctx: int) -> OllamaClient:
    return OllamaClient(url="http://127.0.0.1:9", model="test", num_ctx=num_ctx)


def test_s09_fit_messages_trims_history_then_fails_clearly() -> None:
    base = [{"role": "system", "content": "S" * 320}, {"role": "user", "content": "U" * 3200}]
    history = [
        {"role": "assistant", "content": "A" * 6400},
        {"role": "user", "content": "Korrektur 1"},
        {"role": "assistant", "content": "B" * 6400},
        {"role": "user", "content": "Korrektur 2"},
    ]
    roomy = _client(20000)
    assert roomy._fit_messages(base + history, 500) == base + history
    tight = _client(_messages_tokens(base) + 600)
    trimmed = tight._fit_messages(base + history, 500)
    assert trimmed == [*base, history[-1]]
    with pytest.raises(UserFacingError) as err:
        _client(_messages_tokens(base) + 100)._fit_messages(base, 500)
    assert "Kontextfenster" in err.value.message


# --- A02/A03: Aufnahme- und Exportschlüssel -----------------------------------------------------
def test_a02_cache_key_is_bound_to_occurrence() -> None:
    vv: Any = SimpleNamespace(
        id="v1",
        engine="qwen3-tts",
        model_id="m",
        model_revision="r",
        ref_audio_sha256="a",
        ref_text="t",
        standard_voice=None,
        params={},
    )
    k1 = prod.cache_key(vv, "Ja.", "blockA:0")
    assert k1 == prod.cache_key(vv, "Ja.", "blockA:0")
    assert k1 != prod.cache_key(vv, "Ja.", "blockB:0")


def test_a03_export_fingerprint_covers_metadata() -> None:
    def project(**kw: Any) -> Any:
        base: dict[str, Any] = {"title": "Buch", "meta": {"author": "A", "narrator": "N"}, "cover_path": None}
        base.update(kw)
        return SimpleNamespace(**base)

    mix = {"c1": "fp1"}
    fp = prod.export_fingerprint(project(), mix, ["Kapitel 1"])
    assert fp == prod.export_fingerprint(project(), mix, ["Kapitel 1"])
    assert fp != prod.export_fingerprint(project(title="Anders"), mix, ["Kapitel 1"])
    assert fp != prod.export_fingerprint(project(meta={"author": "B", "narrator": "N"}), mix, ["Kapitel 1"])
    assert fp != prod.export_fingerprint(project(), mix, ["Kapitel Eins"])
    assert fp != prod.export_fingerprint(project(), {"c1": "fp2"}, ["Kapitel 1"])


# --- Höchstzahl erkannter Sprecher je Quelle -----------------------------------------------------
def test_limit_clusters_merges_smallest_into_most_similar() -> None:
    from hoerwerk.services.speakers import limit_clusters

    def cl(emb: list[float], seconds: float, window: int) -> dict[str, object]:
        return {
            "emb": emb,
            "turns": [(window * 100.0, window * 100.0 + seconds)],
            "n": 1,
            "windows": {window},
        }

    big_a = cl([1.0, 0.0, 0.0], 300, 0)
    big_b = cl([0.0, 1.0, 0.0], 200, 1)
    near_a = cl([0.9, 0.1, 0.0], 5, 2)  # Flüstern derselben Person wie A
    near_b = cl([0.1, 0.95, 0.0], 3, 3)
    no_emb = cl([], 1, 4)  # ohne Stimmabdruck → größte Gruppe
    out, merged = limit_clusters([near_b, big_b, no_emb, near_a, big_a], 2)
    assert merged == 3 and len(out) == 2
    a, b = out  # nach Sprechzeit sortiert
    assert sorted(a["turns"]) == [(0.0, 300.0), (200.0, 205.0), (400.0, 401.0)]
    assert sorted(b["turns"]) == [(100.0, 300.0), (300.0, 303.0)]
    # Keine Sprechzeit geht verloren; Stimmabdruck bleibt normiert
    total = sum(e - s for c in out for s, e in c["turns"])
    assert total == 300 + 200 + 5 + 3 + 1
    for c in out:
        assert abs(sum(x * x for x in c["emb"]) - 1.0) < 1e-3


def test_limit_clusters_keeps_small_sets_and_clamps() -> None:
    from hoerwerk.config import get_settings
    from hoerwerk.services.speakers import MAX_SPEAKERS_LIMIT, limit_clusters, max_speakers

    one = [{"emb": [1.0], "turns": [(0.0, 1.0)], "n": 1, "windows": {0}}]
    out, merged = limit_clusters(one, 10)
    assert merged == 0 and out == one
    assert max_speakers(None) == get_settings().diarization_max_speakers == 10
    assert max_speakers(3) == 3
    assert max_speakers(500) == MAX_SPEAKERS_LIMIT
