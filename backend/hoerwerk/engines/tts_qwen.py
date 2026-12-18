"""Qwen3-TTS (Paket `qwen-tts`) auf CPU.

* Base-Modell (Standard `Qwen/Qwen3-TTS-12Hz-0.6B-Base`): Stimme aus Referenzaudio + exaktem
  Referenztext (ICL-Modus von `create_voice_clone_prompt`).
* VoiceDesign-Modell (`Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign`): neue Stimme aus Beschreibung.
  Eine gewählte Design-Hörprobe wird mit ihrem exakten Text als Referenz für das Base-Modell
  gespeichert, damit dieselbe Stimme in der Produktion konsistent bleibt.

Auf CPU wird ohne FlashAttention mit `sdpa` und float32 gerechnet.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np

from ..config import get_settings
from ..errors import EngineUnavailable, UserFacingError
from .base import POST_PARAMS, ParamSpec, SynthResult, TTSCapabilities, apply_post
from .catalog import hf_revision, hf_snapshot_path

QWEN_PARAMS = [
    ParamSpec("temperature", "Temperatur", 0.3, 1.2, 0.05, 0.9, "Höher = lebendiger, aber weniger stabil"),
    ParamSpec("top_p", "Top-p", 0.5, 1.0, 0.05, 1.0, "Begrenzt die Auswahl wahrscheinlicher Klangtoken"),
    ParamSpec("top_k", "Top-k", 5, 100, 1, 50, "Anzahl berücksichtigter Klangtoken"),
    ParamSpec(
        "repetition_penalty",
        "Wiederholungsstrafe",
        1.0,
        1.3,
        0.01,
        1.05,
        "Verhindert Hänger und Wiederholungen",
    ),
]

_lock = threading.RLock()
_models: OrderedDict[str, tuple[Any, str]] = OrderedDict()  # repo -> (Modell, Revision)
_prompts: OrderedDict[str, Any] = OrderedDict()
_last_used = 0.0


def _torch() -> Any:
    try:
        import torch
    except ImportError as exc:
        raise EngineUnavailable(
            "PyTorch ist in diesem Container nicht installiert.",
            "Die Sprachsynthese läuft im Container „worker-tts“.",
        ) from exc
    return torch


def _load(repo: str) -> tuple[Any, str]:
    global _last_used
    s = get_settings()
    with _lock:
        if repo in _models:
            _models.move_to_end(repo)
            _last_used = time.monotonic()
            return _models[repo]
        try:
            from qwen_tts import Qwen3TTSModel
        except ImportError as exc:
            raise EngineUnavailable(
                "Das Paket qwen-tts fehlt in diesem Container.", "Nutze das Image „worker-tts“."
            ) from exc
        path = hf_snapshot_path(repo)
        if path is None:
            raise EngineUnavailable(
                f"Das Modell {repo} ist nicht installiert.",
                "Öffne die Einrichtung und lade die Sprachsynthese-Modelle herunter.",
            )
        torch = _torch()
        torch.set_num_threads(max(1, s.cpu_threads))
        # Speicher schonen: nur so viele Modelle wie konfiguriert gleichzeitig laden. Alte Modelle
        # vollständig freigeben, bevor das nächste geladen wird (sonst zwei Modelle im RAM).
        _evict_models(max(1, s.tts_max_loaded_models) - 1)
        dtype = torch.float32 if s.tts_dtype == "float32" else torch.bfloat16
        model = Qwen3TTSModel.from_pretrained(
            str(path), device_map="cpu", dtype=dtype, attn_implementation="sdpa"
        )
        _models[repo] = (model, hf_revision(path))
        _last_used = time.monotonic()
        return _models[repo]


def _evict_models(keep: int) -> None:
    """Entfernt die ältesten Modelle samt Prompts, bis höchstens ``keep`` geladen sind.

    Eigene Funktion, damit keine lokale Variable das entfernte Modell bis nach dem nächsten
    ``from_pretrained`` festhält.
    """
    evicted = False
    while len(_models) > keep:
        repo = next(iter(_models))
        del _models[repo]
        for k in [k for k in _prompts if k.startswith(repo + "|")]:
            del _prompts[k]
        evicted = True
    if evicted:
        import gc

        gc.collect()


def unload_if_idle() -> None:
    s = get_settings()
    with _lock:
        if _models and time.monotonic() - _last_used > s.model_idle_unload_seconds:
            _models.clear()
            _prompts.clear()
            import gc

            gc.collect()


def _gen_kwargs(params: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"do_sample": True}
    for spec in QWEN_PARAMS:
        if spec.key in params and params[spec.key] is not None:
            v = float(params[spec.key])
            v = min(spec.max, max(spec.min, v))
            out[spec.key] = int(v) if spec.key == "top_k" else v
    return out


class QwenTTS:
    engine_id = "qwen3-tts"

    def capabilities(self) -> TTSCapabilities:
        s = get_settings()
        available, reason = True, None
        try:
            import qwen_tts  # noqa: F401
        except ImportError:
            available, reason = False, "Paket nicht installiert (nur im Image worker-tts verfügbar)"
        clone_ok = hf_snapshot_path(s.tts_clone_model) is not None
        design_ok = hf_snapshot_path(s.tts_design_model) is not None
        if available and not clone_ok:
            available, reason = False, "Base-Modell nicht heruntergeladen (Einrichtung)"
        return TTSCapabilities(
            engine=self.engine_id,
            label="Qwen3-TTS",
            clone=clone_ok,
            design=design_ok,
            standard=False,
            languages=["Deutsch", "Englisch", "u. a."],
            cpu_note="Hohe Qualität; auf CPU deutlich langsamer als Echtzeit.",
            params=[*QWEN_PARAMS, *POST_PARAMS],
            available=available,
            unavailable_reason=reason,
        )

    def clone(
        self, text: str, ref_audio: Path, ref_text: str, params: dict[str, Any], seed: int, cache_key: str
    ) -> SynthResult:
        s = get_settings()
        if not ref_text.strip():
            raise UserFacingError("Für die Stimmnachbildung fehlt der exakte Referenztext.")
        model, rev = _load(s.tts_clone_model)
        torch = _torch()
        # Modellrevision gehört zum Prompt-Schlüssel (der cache_key enthält Version, Audio- und Text-Hash)
        pkey = f"{s.tts_clone_model}|{rev}|{cache_key}"
        with _lock:
            prompt = _prompts.get(pkey)
            if prompt is None:
                prompt = model.create_voice_clone_prompt(
                    ref_audio=str(ref_audio), ref_text=ref_text, x_vector_only_mode=False
                )
                _prompts[pkey] = prompt
                while len(_prompts) > 32:
                    _prompts.popitem(last=False)
            torch.manual_seed(seed)
            kwargs = _gen_kwargs(params)
            wavs, sr = model.generate_voice_clone(
                text=text, language=s.tts_language, voice_clone_prompt=prompt, **kwargs
            )
        samples = apply_post(np.asarray(wavs[0], dtype=np.float32), sr, params)
        return SynthResult(
            samples, int(sr), s.tts_clone_model, rev, {**kwargs, "seed": seed, **_post(params)}
        )

    def design(self, text: str, instruct: str, params: dict[str, Any], seed: int) -> SynthResult:
        s = get_settings()
        model, rev = _load(s.tts_design_model)
        torch = _torch()
        with _lock:
            torch.manual_seed(seed)
            kwargs = _gen_kwargs(params)
            wavs, sr = model.generate_voice_design(
                text=text, instruct=instruct, language=s.tts_language, **kwargs
            )
        samples = apply_post(np.asarray(wavs[0], dtype=np.float32), sr, params)
        return SynthResult(
            samples, int(sr), s.tts_design_model, rev, {**kwargs, "seed": seed, **_post(params)}
        )

    def standard(self, text: str, voice: str, params: dict[str, Any], seed: int) -> SynthResult:
        raise UserFacingError(
            "Qwen3-TTS bietet hier keine Standardstimmen an.", "Wähle Piper für Standardstimmen."
        )

    def standard_voices(self) -> list[dict[str, Any]]:
        return []

    def unload(self) -> None:
        with _lock:
            _models.clear()
            _prompts.clear()


def _post(params: dict[str, Any]) -> dict[str, Any]:
    return {k: params[k] for k in ("gain_db", "tempo") if k in params}
