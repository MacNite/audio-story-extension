"""Auswahl der Engines. Testadapter sind ausschließlich im Testmodus erreichbar."""

from __future__ import annotations

import logging
from typing import Any

from ..config import get_settings
from ..errors import UserFacingError
from .base import ASREngine, DiarizationEngine, TTSEngine

log = logging.getLogger(__name__)


def test_mode() -> bool:
    return get_settings().test_mode


def get_asr() -> ASREngine:
    if test_mode():
        from .testing import TestASR

        return TestASR()
    from .asr_whisper import WhisperASR

    return WhisperASR()


def get_diarizer(embedding: str | None = None) -> DiarizationEngine:
    """Sprecheranalyse mit genau dem gewählten Embedding-Modell (Standard: Konfiguration)."""
    if test_mode():
        from .testing import TestDiarizer

        return TestDiarizer()
    from .diarize_sherpa import SherpaDiarizer

    return SherpaDiarizer(embedding)


def tts_engine_ids() -> list[str]:
    return ["test-tts"] if test_mode() else ["qwen3-tts", "piper"]


def get_tts(engine_id: str) -> TTSEngine:
    """Liefert genau die gewählte Engine – niemals stillschweigend eine andere."""
    if test_mode():
        if engine_id not in ("test-tts", "qwen3-tts", "piper"):
            raise UserFacingError(f"Unbekannte Engine {engine_id}.")
        from .testing import TestTTS

        return TestTTS()
    if engine_id == "qwen3-tts":
        from .tts_qwen import QwenTTS

        return QwenTTS()
    if engine_id == "piper":
        from .tts_piper import PiperTTS

        return PiperTTS()
    raise UserFacingError(
        f"Die Engine „{engine_id}“ ist im Produktivbetrieb nicht verfügbar.",
        "Wähle für diese Stimme eine installierte Engine und bestätige sie erneut.",
    )


def capabilities() -> list[dict[str, Any]]:
    from dataclasses import asdict

    out = []
    for eid in tts_engine_ids():
        try:
            out.append(asdict(get_tts(eid).capabilities()))
        except Exception as exc:
            log.warning("Fähigkeiten von %s nicht ermittelbar: %s", eid, type(exc).__name__)
    return out


def unload_idle_models() -> None:
    """Entlädt ungenutzte Modelle – nicht nach jedem Satz, sondern nach Leerlaufzeit."""
    if test_mode():
        return
    for mod in ("asr_whisper", "diarize_sherpa", "tts_qwen", "tts_piper"):
        try:
            m = __import__(f"hoerwerk.engines.{mod}", fromlist=["unload_if_idle"])
            m.unload_if_idle()
        except ImportError:
            continue
