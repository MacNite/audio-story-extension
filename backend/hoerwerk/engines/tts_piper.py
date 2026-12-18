"""Piper (piper-tts) – leichtgewichtige deutsche Standardstimmen für schnelle Entwürfe auf CPU."""

from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np

from ..config import get_settings
from ..errors import EngineUnavailable, UserFacingError
from .base import POST_PARAMS, ParamSpec, SynthResult, TTSCapabilities, apply_post
from .catalog import PIPER_VOICES

PIPER_PARAMS = [
    ParamSpec("length_scale", "Sprechtempo (Dehnung)", 0.7, 1.4, 0.05, 1.0, "< 1 schneller, > 1 langsamer"),
    ParamSpec("noise_scale", "Klangvariation", 0.3, 1.0, 0.05, 0.667, "Lebendigkeit der Aussprache"),
    ParamSpec("noise_w_scale", "Rhythmusvariation", 0.3, 1.2, 0.05, 0.8, "Variation der Lautlängen"),
]

_lock = threading.Lock()
_voices: dict[str, Any] = {}
_last_used = 0.0


def unload_if_idle() -> None:
    s = get_settings()
    with _lock:
        if _voices and time.monotonic() - _last_used > s.model_idle_unload_seconds:
            _voices.clear()


def installed_voices() -> list[str]:
    d = get_settings().piper_dir
    if not d.exists():
        return []
    return sorted(p.stem for p in d.glob("*.onnx") if (p.parent / f"{p.name}.json").exists())


class PiperTTS:
    engine_id = "piper"

    def capabilities(self) -> TTSCapabilities:
        available, reason = True, None
        try:
            import piper_tts  # noqa: F401
        except ImportError:
            available, reason = False, "Paket nicht installiert (nur im Image worker-tts verfügbar)"
        if available and not installed_voices():
            available, reason = False, "Keine Piper-Stimme heruntergeladen (Einrichtung)"
        return TTSCapabilities(
            engine=self.engine_id,
            label="Piper",
            clone=False,
            design=False,
            standard=True,
            languages=["Deutsch"],
            cpu_note="Sehr schnell auf CPU, einfache Qualität – ideal für Entwürfe.",
            params=[*PIPER_PARAMS, *POST_PARAMS],
            available=available,
            unavailable_reason=reason,
        )

    def _voice(self, name: str) -> Any:
        global _last_used
        with _lock:
            _last_used = time.monotonic()
            if name in _voices:
                return _voices[name]
            try:
                from piper_tts import PiperVoice
            except ImportError as exc:
                raise EngineUnavailable(
                    "piper-tts fehlt in diesem Container.", "Nutze das Image „worker-tts“."
                ) from exc
            path = get_settings().piper_dir / f"{name}.onnx"
            if not path.exists():
                raise EngineUnavailable(
                    f"Die Piper-Stimme {name} ist nicht installiert.", "Lade sie in der Einrichtung herunter."
                )
            _voices[name] = PiperVoice.load(str(path))
            return _voices[name]

    def standard(self, text: str, voice: str, params: dict[str, Any], seed: int) -> SynthResult:
        from piper_tts import SynthesisConfig

        v = self._voice(voice)
        cfg_kwargs: dict[str, Any] = {}
        for spec in PIPER_PARAMS:
            if spec.key in params:
                cfg_kwargs[spec.key] = min(spec.max, max(spec.min, float(params[spec.key])))
        cfg = SynthesisConfig(**cfg_kwargs)
        chunks = [c.audio_float_array for c in v.synthesize(text, syn_config=cfg)]
        sr = int(v.config.sample_rate)
        samples = np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(1, np.float32)
        samples = apply_post(samples, sr, params)
        post: dict[str, Any] = {k: params[k] for k in ("gain_db", "tempo") if k in params}
        return SynthResult(samples, sr, f"piper/{voice}", "", {**cfg_kwargs, **post})

    def clone(self, *args: Any, **kwargs: Any) -> SynthResult:
        raise UserFacingError("Piper kann keine Referenzstimmen nachbilden.", "Nutze dafür Qwen3-TTS.")

    def design(self, *args: Any, **kwargs: Any) -> SynthResult:
        raise UserFacingError("Piper unterstützt kein Stimmdesign.", "Nutze dafür Qwen3-TTS VoiceDesign.")

    def standard_voices(self) -> list[dict[str, Any]]:
        inst = set(installed_voices())
        return [{**v, "installed": v["id"] in inst} for v in PIPER_VOICES]

    def unload(self) -> None:
        with _lock:
            _voices.clear()
