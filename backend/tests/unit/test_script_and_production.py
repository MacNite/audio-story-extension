"""Skriptregeln (Regie nie sprechen), Satzteilung, Cache-Schlüssel, Qualitätsprüfung."""

from __future__ import annotations

import numpy as np

from hoerwerk.services import production as prod
from hoerwerk.services import script as ss


def test_spoken_text_removes_direction_brackets() -> None:
    assert ss.spoken_text("Hallo [flüstert] Welt") == "Hallo Welt"
    assert ss.spoken_text("[nur Regie]") == ""


def test_split_sentences_limits_length() -> None:
    text = "Kurz. " + ("Ein sehr langer Satz, der immer weitergeht und weitergeht " * 10) + "Ende!"
    parts = prod.split_sentences(text)
    assert parts[0] == "Kurz."
    assert all(len(p) <= prod.MAX_SENTENCE_CHARS + 1 for p in parts)
    assert "".join(parts).replace(" ", "") == ss.spoken_text(text).replace(" ", "")


def test_split_sentences_never_speaks_direction() -> None:
    assert prod.split_sentences("Sie geht. [Tür knarrt] Er bleibt.") == ["Sie geht.", "Er bleibt."]


class _VV:
    def __init__(self, **kw: object) -> None:
        self.id = "v1"
        self.engine = "qwen3-tts"
        self.model_id = "m"
        self.model_revision = "r1"
        self.ref_audio_sha256 = "abc"
        self.ref_text = "Referenz"
        self.standard_voice = None
        self.params = {"seed": 1}
        self.__dict__.update(kw)


def test_cache_key_stable_and_sensitive() -> None:
    base = prod.cache_key(_VV(), "Hallo  Welt.")  # type: ignore[arg-type]
    assert base == prod.cache_key(_VV(), "Hallo Welt.")  # type: ignore[arg-type]
    for change in (
        {"model_revision": "r2"},
        {"params": {"seed": 2}},
        {"ref_text": "anders"},
        {"id": "v2"},
        {"ref_audio_sha256": "def"},
    ):
        assert prod.cache_key(_VV(**change), "Hallo Welt.") != base  # type: ignore[arg-type]
    assert prod.cache_key(_VV(), "Hallo Welt!") != base  # type: ignore[arg-type]


def test_qc_flags_silence_and_clipping() -> None:
    sr = 24000
    silent = np.zeros(sr * 2, dtype=np.float32)
    assert "stumm" in prod.qc_check(silent, sr, "Ein ganz normaler Satz mit einigen Wörtern.")["flags"]
    t = np.arange(sr * 2) / sr
    loud = np.clip(3 * np.sin(2 * np.pi * 220 * t), -1, 1).astype(np.float32)
    assert any("übersteuert" in f for f in prod.qc_check(loud, sr, "Kurzer Satz hier.")["flags"])


def test_qc_flags_truncated_audio() -> None:
    sr = 24000
    t = np.arange(int(sr * 0.3)) / sr
    short = (0.3 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    flags = prod.qc_check(short, sr, "Dies ist ein ziemlich langer Satz, der viel mehr Zeit brauchen würde.")[
        "flags"
    ]
    assert "abgeschnitten" in flags
