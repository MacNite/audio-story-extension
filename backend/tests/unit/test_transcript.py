"""Teilstück-Planung und Nahtstellen der Transkription (Grenzfälle)."""

from __future__ import annotations

import itertools
import wave
from pathlib import Path

import numpy as np
import pytest

from hoerwerk import audio
from hoerwerk.errors import UserFacingError
from hoerwerk.models import Segment
from hoerwerk.services import transcript as tr


def w(text: str, s: float, e: float, p: float = 0.9) -> dict:
    return {"w": text, "s": s, "e": e, "p": p}


def words_between(text: str, start: float, step: float = 0.5) -> list[dict]:
    return [w(t, start + i * step, start + i * step + 0.4) for i, t in enumerate(text.split())]


def test_plan_chunks_respects_chapter_borders_and_overlap() -> None:
    plans = tr.plan_chunks([(0, 0.0, 25.0), (1, 25.0, 31.0)], chunk_s=10, overlap_s=2)
    assert all(p.end <= 25.0 for p in plans if p.chapter_idx == 0)
    assert all(p.start >= 25.0 for p in plans if p.chapter_idx == 1)
    ch0 = [p for p in plans if p.chapter_idx == 0]
    assert ch0[0].start == 0.0 and ch0[-1].end == 25.0
    for a, b in itertools.pairwise(ch0):
        assert b.start < a.end  # Überlappung


def test_stitch_removes_duplicates_at_anchor() -> None:
    full = "eins zwei drei vier fünf sechs sieben acht neun zehn"
    words = words_between(full, 0.0)
    a = [x for x in words if x["s"] < 3.2]
    b = [x for x in words if x["e"] > 2.2]  # Überlappung 2,2–3,2 s
    out = tr.stitch_chunks([(0.0, 3.2, a), (2.2, 6.0, b)])
    assert " ".join(x["w"] for x in out) == full


def test_stitch_without_anchor_cuts_in_middle_without_loss() -> None:
    a = [w("Hallo", 0.0, 0.4), w("Welt", 0.5, 0.9), w("dies", 1.0, 1.4), w("isst", 1.5, 1.9)]
    b = [w("ist", 1.5, 1.9), w("ein", 2.0, 2.4), w("Test", 2.5, 2.9)]
    out = tr.stitch_chunks([(0.0, 2.0, a), (1.4, 3.0, b)])
    text = " ".join(x["w"] for x in out)
    assert text.startswith("Hallo Welt dies")
    assert text.endswith("ein Test")
    assert text.count("ist") + text.count("isst") == 1


def test_stitch_without_overlap_keeps_all_words() -> None:
    a = words_between("a b c", 0.0)
    b = words_between("d e f", 5.0)
    out = tr.stitch_chunks([(0.0, 5.0, a), (5.0, 8.0, b)])
    assert [x["w"] for x in out] == list("abcdef")


def test_stitch_handles_empty_chunks() -> None:
    a = words_between("a b", 0.0)
    out = tr.stitch_chunks([(0.0, 2.0, a), (1.5, 4.0, []), (3.5, 6.0, words_between("c d", 4.0))])
    assert [x["w"] for x in out] == ["a", "b", "c", "d"]


def test_words_to_segments_splits_on_pause_and_sentence() -> None:
    words = [*words_between("Das ist gut.", 0.0), *words_between("Neuer Satz hier", 5.0)]
    segs = tr.words_to_segments(words)
    assert len(segs) == 2
    assert segs[0]["text"] == "Das ist gut."
    assert segs[1]["start"] == 5.0


def test_join_words_attaches_punctuation() -> None:
    assert tr.join_words(["Hallo", ",", "Welt", "!"]) == "Hallo, Welt!"


# --- Schneiden für den Sprecher-Editor -------------------------------------------------------------
def _segment(text: str, words: list[tuple[str, float, float]], **extra: object) -> Segment:
    ws = [{"w": w, "s": s, "e": e, "p": 0.9} for w, s, e in words]
    return Segment(text=text, words=ws, start_s=0.0, end_s=4.0, **{"edited": False, **extra})


def test_cut_time_uses_word_gap_and_never_guesses() -> None:
    g = _segment("Guten Tag Lena", [("Guten", 0.0, 1.0), ("Tag", 1.2, 2.0), ("Lena", 2.5, 3.0)])
    assert tr.cut_time(g, 5, None) == pytest.approx(1.1)
    assert tr.cut_time(g, 9, 2.3) == 2.3
    for offset, at in [(0, None), (14, None), (3, None), (9, 1.0), (9, float("nan"))]:
        with pytest.raises(UserFacingError):
            tr.cut_time(g, offset, at)
    # Bearbeiteter Text: Wortzeiten gelten nicht mehr, die Zeit muss bestätigt sein und im Abschnitt liegen
    e = _segment("Guten Abend Lena", [("Guten", 0.0, 1.0), ("Tag", 1.2, 2.0)], edited=True)
    with pytest.raises(UserFacingError, match="Wortzeiten"):
        tr.cut_time(e, 11, None)
    assert tr.cut_time(e, 11, 1.7) == 1.7
    with pytest.raises(UserFacingError):
        tr.cut_time(e, 11, 9.0)


def test_word_spans_require_matching_text() -> None:
    assert tr.word_spans("a  bc", [{"w": " a"}, {"w": "bc"}]) == [(0, 1), (3, 5)]
    assert tr.word_spans("a b", [{"w": "a"}]) is None
    assert tr.word_spans("a b", [{"w": "a"}, {"w": "c"}]) is None


def test_peaks_stay_aligned_with_time_axis(tmp_path: Path) -> None:
    """Ein Knacks kurz vor Schluss liegt auch in der Wellenform kurz vor Schluss."""
    rate, seconds = 16000, 45.7
    data = np.zeros(int(rate * seconds), dtype="<i2")
    data[int(45.0 * rate) : int(45.01 * rate)] = 20000
    f = tmp_path / "a.wav"
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.tobytes())
    out = audio.compute_peaks_file(f, max_points=1000)
    peaks = out["peaks"]
    assert int(np.argmax(peaks)) / len(peaks) * seconds == pytest.approx(45.0, abs=0.06)
