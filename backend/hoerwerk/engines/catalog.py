"""Modellkatalog für den Einrichtungsdialog: Quellen, Lizenzen, Speicherbedarf, Installationsstatus.

Größenangaben sind ungefähre Downloadgrößen laut Anbieter und dienen nur der Planung.
Nach dem Download wird die tatsächlich belegte Größe gemessen.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import get_settings
from ..storage import dir_size

SHERPA_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class ModelSpec:
    key: str
    group: str  # asr|diarization|tts|llm
    worker: str  # asr|tts|llm
    label: str
    purpose: str
    source: str
    license: str
    approx_bytes: int
    required: bool
    hf_repo: str | None = None
    url: str | None = None
    files: tuple[str, ...] = ()
    note: str = ""


SEGMENTATION = {
    "pyannote-segmentation-3-0": ModelSpec(
        key="seg-pyannote-3-0",
        group="diarization",
        worker="asr",
        label="Pyannote Segmentation 3.0 (sherpa-onnx)",
        purpose="Erkennt Sprecherwechsel und überlappende Sprache",
        source=f"{SHERPA_BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        license="MIT (pyannote/segmentation-3.0)",
        approx_bytes=7_000_000,
        required=True,
        url=f"{SHERPA_BASE}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        files=("sherpa-onnx-pyannote-segmentation-3-0/model.onnx",),
    ),
    "reverb-diarization-v1": ModelSpec(
        key="seg-reverb-v1",
        group="diarization",
        worker="asr",
        label="Rev Reverb Diarization v1 (sherpa-onnx)",
        purpose="Alternative Segmentierung (Pyannote-kompatibel)",
        source=f"{SHERPA_BASE}/speaker-segmentation-models/sherpa-onnx-reverb-diarization-v1.tar.bz2",
        license="Rev-Modelllizenz (nicht-kommerziell) – vor Nutzung prüfen",
        approx_bytes=11_000_000,
        required=False,
        url=f"{SHERPA_BASE}/speaker-segmentation-models/sherpa-onnx-reverb-diarization-v1.tar.bz2",
        files=("sherpa-onnx-reverb-diarization-v1/model.onnx",),
        note="Nur für private, nicht-kommerzielle Nutzung; daher nicht Standard.",
    ),
}

EMBEDDING = {
    "wespeaker-campplus": ModelSpec(
        key="emb-wespeaker-campplus",
        group="diarization",
        worker="asr",
        label="WeSpeaker CAM++ LM (sherpa-onnx)",
        purpose="Empfohlene Sprecher-Embeddings: schnell und deutlich trennschärfer",
        source=f"{SHERPA_BASE}/speaker-recongition-models/wespeaker_en_voxceleb_CAM++_LM.onnx",
        license="CC-BY-4.0 (WeSpeaker, VoxCeleb)",
        approx_bytes=29_300_000,
        required=False,
        url=f"{SHERPA_BASE}/speaker-recongition-models/wespeaker_en_voxceleb_CAM++_LM.onnx",
        files=("wespeaker_en_voxceleb_CAM++_LM.onnx",),
        note="Voreinstellung „Ausgewogen“. Messwerte: docs/speaker-recognition-v2.md.",
    ),
    "3dspeaker-eres2net-en": ModelSpec(
        key="emb-eres2net-en",
        group="diarization",
        worker="asr",
        label="3D-Speaker ERes2Net VoxCeleb (sherpa-onnx)",
        purpose="Genaueste gemessene Sprecher-Embeddings, insgesamt etwa doppelte Rechenzeit",
        source=f"{SHERPA_BASE}/speaker-recongition-models/3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",
        license="Apache-2.0 (3D-Speaker)",
        approx_bytes=26_500_000,
        required=False,
        url=f"{SHERPA_BASE}/speaker-recongition-models/3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",
        files=("3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",),
        note="Voreinstellung „Maximale Genauigkeit“.",
    ),
    "nemo-titanet-small": ModelSpec(
        key="emb-titanet-small",
        group="diarization",
        worker="asr",
        label="NVIDIA TitaNet Small (sherpa-onnx)",
        purpose="Sprecher-Embeddings für Clusterbildung und Stimmvergleich zwischen Büchern",
        source=f"{SHERPA_BASE}/speaker-recongition-models/nemo_en_titanet_small.onnx",
        license="CC-BY-4.0 (NVIDIA NeMo)",
        approx_bytes=40_300_000,
        required=True,
        url=f"{SHERPA_BASE}/speaker-recongition-models/nemo_en_titanet_small.onnx",
        files=("nemo_en_titanet_small.onnx",),
        note="Auf englischer Sprache trainiert; Stimmmerkmale sind weitgehend sprachunabhängig.",
    ),
    "nemo-titanet-large": ModelSpec(
        key="emb-titanet-large",
        group="diarization",
        worker="asr",
        label="NVIDIA TitaNet Large (sherpa-onnx)",
        purpose="Genauere, aber langsamere Sprecher-Embeddings",
        source=f"{SHERPA_BASE}/speaker-recongition-models/nemo_en_titanet_large.onnx",
        license="CC-BY-4.0 (NVIDIA NeMo)",
        approx_bytes=101_400_000,
        required=False,
        url=f"{SHERPA_BASE}/speaker-recongition-models/nemo_en_titanet_large.onnx",
        files=("nemo_en_titanet_large.onnx",),
    ),
    "3dspeaker-eres2net-base": ModelSpec(
        key="emb-eres2net-base",
        group="diarization",
        worker="asr",
        label="3D-Speaker ERes2Net Base (sherpa-onnx)",
        purpose="Alternative Sprecher-Embeddings (Beispiel der offiziellen Doku)",
        source=f"{SHERPA_BASE}/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
        license="Apache-2.0 (3D-Speaker)",
        approx_bytes=39_600_000,
        required=False,
        url=f"{SHERPA_BASE}/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
        files=("3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",),
    ),
}


# Voreinstellungen der Sprecheranalyse. „fast“ nutzt das bisher installierte Standardmodell.
PRESETS: dict[str, tuple[str, str, str]] = {
    "fast": ("Schnell", "nemo-titanet-small", "Kleinster Aufwand, verwechselt ähnliche Stimmen am ehesten."),
    "balanced": ("Ausgewogen", "wespeaker-campplus", "Empfohlen: gleiche Geschwindigkeit, deutlich genauer."),
    "accurate": (
        "Maximale Genauigkeit",
        "3dspeaker-eres2net-en",
        "Verwechselt am wenigsten, braucht etwa doppelt so lange.",
    ),
}

# Optionale Dialogspur (experimentell): Stimmen von Musik und Geräuschen trennen
SEPARATION = ModelSpec(
    key="sep-spleeter-2stems",
    group="separation",
    worker="asr",
    label="Spleeter 2 Stems (sherpa-onnx, INT8)",
    purpose="Experimentelle Dialogspur ohne Musik und Geräusche für die Sprecheranalyse",
    source=f"{SHERPA_BASE}/source-separation-models/sherpa-onnx-spleeter-2stems-int8.tar.bz2",
    license="MIT (Deezer Spleeter)",
    approx_bytes=48_600_000,
    required=False,
    url=f"{SHERPA_BASE}/source-separation-models/sherpa-onnx-spleeter-2stems-int8.tar.bz2",
    files=(
        "sherpa-onnx-spleeter-2stems-int8/vocals.int8.onnx",
        "sherpa-onnx-spleeter-2stems-int8/accompaniment.int8.onnx",
    ),
    note="Kann die Erkennung verbessern oder verschlechtern – mit eigenen Aufnahmen vergleichen.",
)


def whisper_spec(model: str) -> ModelSpec:
    repo = model if "/" in model else f"Systran/faster-whisper-{model}"
    sizes = {"tiny": 75_000_000, "base": 145_000_000, "small": 484_000_000, "medium": 1_530_000_000}
    return ModelSpec(
        key="asr-whisper",
        group="asr",
        worker="asr",
        label=f"faster-whisper {model} (mehrsprachig, CPU INT8)",
        purpose="Transkription mit Wortzeitstempeln",
        source=f"https://huggingface.co/{repo}",
        license="MIT (OpenAI Whisper, Systran-Konvertierung)",
        approx_bytes=sizes.get(model, 500_000_000),
        required=True,
        hf_repo=repo,
    )


def tts_specs() -> list[ModelSpec]:
    s = get_settings()
    return [
        ModelSpec(
            key="tts-qwen-base",
            group="tts",
            worker="tts",
            label="Qwen3-TTS 12Hz 0.6B Base",
            purpose="Stimmen aus Referenz-Hörprobe (Audio + exakter Text) nachbilden",
            source=f"https://huggingface.co/{s.tts_clone_model}",
            license="Apache-2.0 (Qwen)",
            approx_bytes=2_500_000_000,
            required=True,
            hf_repo=s.tts_clone_model,
            note="Auf CPU deutlich langsamer als Echtzeit; Laufzeit wird per Probesynthese gemessen.",
        ),
        ModelSpec(
            key="tts-qwen-design",
            group="tts",
            worker="tts",
            label="Qwen3-TTS 12Hz 1.7B VoiceDesign",
            purpose="Neue Stimmen aus einer Beschreibung entwerfen",
            source=f"https://huggingface.co/{s.tts_design_model}",
            license="Apache-2.0 (Qwen)",
            approx_bytes=4_500_000_000,
            required=False,
            hf_repo=s.tts_design_model,
            note="Benötigt viel RAM (float32 auf CPU); nur für das Stimmdesign nötig.",
        ),
        ModelSpec(
            key="tts-piper",
            group="tts",
            worker="tts",
            label=f"Piper {s.piper_default_voice}",
            purpose="Leichtgewichtige deutsche Standardstimme für schnelle Entwürfe",
            source="https://huggingface.co/rhasspy/piper-voices",
            license="Engine GPL-3.0 (piper-tts); Stimme laut MODEL_CARD (thorsten: CC0)",
            approx_bytes=65_000_000,
            required=False,
            url=piper_voice_url(s.piper_default_voice, ".onnx"),
            files=(f"{s.piper_default_voice}.onnx", f"{s.piper_default_voice}.onnx.json"),
        ),
    ]


PIPER_VOICES = [
    {"id": "de_DE-thorsten-medium", "label": "Thorsten (männlich, mittel)"},
    {"id": "de_DE-thorsten-high", "label": "Thorsten (männlich, hoch)"},
    {"id": "de_DE-kerstin-low", "label": "Kerstin (weiblich, einfach)"},
    {"id": "de_DE-ramona-low", "label": "Ramona (weiblich, einfach)"},
    {"id": "de_DE-eva_k-x_low", "label": "Eva K. (weiblich, sehr einfach)"},
]


def piper_voice_url(voice: str, ext: str) -> str:
    lang, name, quality = voice.split("-", 2)
    family = lang.split("_")[0]
    return (
        f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{family}/{lang}/{name}/{quality}/"
        f"{voice}{ext}"
    )


LLM_OPTIONS = [
    {"model": "qwen3:4b", "label": "Qwen3 4B (Standard, klein)", "approx_bytes": 2_600_000_000},
    {"model": "qwen3:8b", "label": "Qwen3 8B (besser, mehr RAM)", "approx_bytes": 5_200_000_000},
    {
        "model": "qwen3:14b",
        "label": "Qwen3 14B (beste Qualität, sehr langsam auf CPU)",
        "approx_bytes": 9_300_000_000,
    },
]


# ---------------------------------------------------------------------------
# Installationsstatus
# ---------------------------------------------------------------------------
def hf_snapshot_path(repo: str, local_only: bool = True) -> Path | None:
    from huggingface_hub import snapshot_download

    try:
        return Path(
            snapshot_download(repo, cache_dir=str(get_settings().hf_cache_dir), local_files_only=local_only)
        )
    except Exception:
        return None


def hf_revision(path: Path | None) -> str:
    return path.name if path else ""


def spec_installed(spec: ModelSpec) -> tuple[bool, int]:
    s = get_settings()
    if spec.hf_repo:
        p = hf_snapshot_path(spec.hf_repo)
        if p is None:
            return False, 0
        size = 0
        with contextlib.suppress(OSError):
            size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        return True, size
    base = s.piper_dir if spec.key == "tts-piper" else s.sherpa_dir
    paths = [base / f for f in spec.files]
    ok = all(p.exists() and p.stat().st_size > 0 for p in paths)
    size = sum(p.stat().st_size for p in paths if p.exists())
    return ok, size


def all_specs() -> list[ModelSpec]:
    s = get_settings()
    specs = [whisper_spec(s.asr_model)]
    specs += list(SEGMENTATION.values())
    specs += list(EMBEDDING.values())
    specs.append(SEPARATION)
    specs += tts_specs()
    return specs


def selected_diarization_specs() -> list[ModelSpec]:
    s = get_settings()
    return [SEGMENTATION[s.diarization_segmentation], EMBEDDING[s.diarization_embedding]]


def preset_status() -> list[dict[str, Any]]:
    """Voreinstellungen mit Installationsstand – fehlt ein Modell, wird nichts stillschweigend ersetzt."""
    seg = spec_installed(SEGMENTATION[get_settings().diarization_segmentation])[0]
    test = get_settings().test_mode
    return [
        {
            "key": key,
            "label": label,
            "help": text,
            "model": EMBEDDING[emb].label,
            "model_key": EMBEDDING[emb].key,
            "installed": test or (seg and spec_installed(EMBEDDING[emb])[0]),
        }
        for key, (label, emb, text) in PRESETS.items()
    ]


def default_embedding() -> dict[str, Any]:
    """Modell, das ohne gewählte Voreinstellung gilt; ``preset`` ist leer, wenn keine Stufe es verwendet."""
    s = get_settings()
    emb = s.diarization_embedding
    return {
        "preset": next((k for k, (_, e, _help) in PRESETS.items() if e == emb), None),
        "model": EMBEDDING[emb].label,
        "installed": s.test_mode or all(spec_installed(x)[0] for x in selected_diarization_specs()),
    }


def catalog_status() -> list[dict[str, Any]]:
    selected = {sp.key for sp in selected_diarization_specs()}
    out = []
    for spec in all_specs():
        installed, size = spec_installed(spec)
        required = spec.required if spec.group != "diarization" else spec.key in selected
        out.append(
            {
                "key": spec.key,
                "group": spec.group,
                "worker": spec.worker,
                "label": spec.label,
                "purpose": spec.purpose,
                "source": spec.source,
                "license": spec.license,
                "approx_bytes": spec.approx_bytes,
                "required": required,
                "installed": installed,
                "installed_bytes": size,
                "note": spec.note,
                "selected": spec.group not in ("diarization", "separation") or spec.key in selected,
            }
        )
    return out


def models_dir_bytes() -> int:
    return dir_size(get_settings().models_dir)
