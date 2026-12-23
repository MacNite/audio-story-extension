"""Zentrale Konfiguration über Umgebungsvariablen (Präfix HOERWERK_).

Alle Werte haben sichere Voreinstellungen, außer Geheimnissen: Diese müssen gesetzt
werden. Platzhalter aus `.env.example` bzw. der TrueNAS-YAML werden abgelehnt, damit
niemals geteilte Standardpasswörter in Betrieb gehen.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PLACEHOLDER_MARKERS = ("BITTE_AENDERN", "CHANGE_ME", "changeme", "ERSETZEN")


class ConfigError(RuntimeError):
    """Fehlende oder unsichere Konfiguration – mit konkreter Abhilfe."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HOERWERK_", env_file=None, extra="ignore")

    # --- Betrieb ---
    role: Literal["api", "worker", "worker-asr", "worker-tts", "tool"] = "api"
    test_mode: bool = False
    log_level: str = "INFO"
    data_dir: Path = Path("/data")
    models_dir: Path = Path("/models")

    # --- Geheimnisse (Pflicht) ---
    secret_key: str = ""
    admin_user: str = "admin"
    admin_password: str = ""

    # --- Datenbank / Queue ---
    database_url: str = "postgresql+psycopg://hoerwerk:hoerwerk@postgres:5432/hoerwerk"
    # Optional getrennt (z. B. TrueNAS-YAML): wird in database_url eingesetzt
    database_password: str = ""
    redis_url: str = "redis://redis:6379/0"

    # --- Web / Sicherheit ---
    cookie_secure: bool = False
    session_hours: int = 72
    max_upload_bytes: int = 20 * 1024**3  # 20 GiB je Datei
    max_chunk_bytes: int = 64 * 1024**2  # 64 MiB je Upload-Teil
    min_free_bytes: int = 2 * 1024**3  # Reserve, die nie belegt wird
    # Zusätzlich erlaubte Herkunft schreibender Anfragen (kommagetrennt), z. B. hinter einem
    # Reverse-Proxy, der den Host-Header umschreibt: https://hoerwerk.example.org
    trusted_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Rechenressourcen ---
    cpu_threads: int = 4
    max_heavy_jobs: int = 1
    heavy_lock_ttl_seconds: int = 90
    model_idle_unload_seconds: int = 600
    job_max_attempts: int = 3
    job_stale_seconds: int = 180

    # --- Transkription ---
    asr_model: str = "small"
    asr_language: str = "de"
    asr_compute_type: str = "int8"
    asr_beam_size: int = 5
    asr_chunk_seconds: int = 600
    asr_overlap_seconds: int = 8

    # --- Sprecheranalyse ---
    diarization_segmentation: str = "pyannote-segmentation-3-0"
    diarization_embedding: str = "nemo-titanet-small"
    diarization_threshold: float = 0.5
    diarization_window_seconds: int = 1800
    # Schwellen sind je Modell kalibriert (services/acoustics.py); nur zum Experimentieren überschreiben:
    # Vorschlag „gleiche Stimme?“ bzw. Gruppieren von Passagen einer Quelle
    speaker_match_threshold: float | None = None
    speaker_cluster_threshold: float | None = None
    # Früher erzwungene Höchstzahl, heute nur ein Richtwert (es wird nie zwangsweise zusammengelegt)
    diarization_max_speakers: int = 10

    # --- Text-KI (Ollama) ---
    ollama_url: str = "http://ollama:11434"
    llm_model: str = "qwen3:4b"
    llm_num_ctx: int = 8192
    llm_temperature: float = 0.7
    llm_keep_alive: str = "10m"
    llm_timeout_seconds: int = 900
    llm_max_retries: int = 2

    # --- Text-KI-Anbieter (lokal, hybrid, Cloud) ---
    # Administrativ freigegebene eigene Server: "host:port=lokal|extern", kommagetrennt.
    # Der interne Ollama-Dienst aus HOERWERK_OLLAMA_URL ist automatisch als lokal freigegeben.
    textai_allowed_targets: str = ""
    # Serverseitige API-Schlüssel: Dateien <dir>/hoerwerk_textai_key_<name> bzw. HOERWERK_TEXTAI_KEY_<NAME>
    textai_secrets_dir: Path = Path("/run/secrets")
    # Master-Schlüssel für die verschlüsselte Ablage von Weboberflächen-Eingaben (Datei bevorzugt)
    textai_master_key_file: Path = Path("/run/secrets/hoerwerk_textai_master_key")
    textai_master_key: str = Field(default="", repr=False)
    # Vorheriger Master-Schlüssel während einer Rotation (nur zum Entschlüsseln)
    textai_master_key_previous_file: Path = Path("/run/secrets/hoerwerk_textai_master_key_previous")
    textai_master_key_previous: str = Field(default="", repr=False)
    textai_timeout_seconds: int = 600
    textai_max_retries: int = 2
    textai_retry_max_wait_seconds: int = 60
    # Nur Testmodus: Cloud-Adapter sprechen den lokalen Test-Server an (sichtbar markiert)
    textai_test_cloud_base: str = ""

    # --- Soundstudio: Geräuschanbieter (Freesound, Openverse) ---
    # Globale Offline-Konfiguration: sperrt jeden Online-Geräuschzugriff serverseitig (compose.offline)
    sound_offline: bool = False
    # Zusätzlich erlaubte Download-Hosts, kommagetrennt (".beispiel.org" = inklusive Subdomains)
    sound_download_hosts: str = ""
    sound_max_download_bytes: int = 200 * 1024**2
    sound_max_preview_bytes: int = 25 * 1024**2
    sound_max_duration_seconds: int = 1800
    sound_timeout_seconds: int = 20
    sound_download_timeout_seconds: int = 300
    sound_cache_hours: int = 168
    # Eigene, vorsichtige Grenzen unterhalb der dokumentierten Anbieterlimits
    sound_freesound_per_minute: int = 50
    sound_openverse_per_minute: int = 20
    # Bibliotheksgrenze (Geräusche, projektübergreifend)
    sound_library_max_bytes: int = 20 * 1024**3
    # Nur Testmodus: alle Anbieter gegen den lokalen Mock-Server (sichtbar markiert)
    sound_test_base: str = ""

    # --- Sprachsynthese ---
    tts_clone_model: str = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
    tts_design_model: str = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
    tts_dtype: Literal["float32", "bfloat16"] = "float32"
    tts_language: str = "German"
    tts_max_loaded_models: int = 1
    piper_default_voice: str = "de_DE-thorsten-medium"

    # --- Export ---
    export_loudness_lufs: float = -19.0
    export_true_peak_db: float = -3.0
    export_sample_rate: int = 44100

    @model_validator(mode="after")
    def _inject_db_password(self) -> Settings:
        if self.database_password:
            from sqlalchemy.engine import make_url

            url = make_url(self.database_url).set(password=self.database_password)
            self.database_url = url.render_as_string(hide_password=False)
        return self

    @field_validator("trusted_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip().rstrip("/") for o in v.split(",") if o.strip()]
        return v

    # ------------------------------------------------------------------
    @property
    def hf_cache_dir(self) -> Path:
        return self.models_dir / "huggingface"

    @property
    def sherpa_dir(self) -> Path:
        return self.models_dir / "sherpa-onnx"

    @property
    def piper_dir(self) -> Path:
        return self.models_dir / "piper"

    def validate_secrets(self) -> None:
        """Bricht mit verständlicher Meldung ab, wenn Geheimnisse fehlen oder Platzhalter sind."""
        problems: list[str] = []
        if len(self.secret_key) < 32 or _is_placeholder(self.secret_key):
            problems.append(
                "HOERWERK_SECRET_KEY fehlt oder ist ein Platzhalter. Erzeuge einen Wert mit "
                "`openssl rand -hex 32` und trage ihn in .env bzw. die TrueNAS-YAML ein."
            )
        if self.role == "api" and (len(self.admin_password) < 10 or _is_placeholder(self.admin_password)):
            problems.append(
                "HOERWERK_ADMIN_PASSWORD fehlt, ist kürzer als 10 Zeichen oder ein Platzhalter. "
                "Lege ein eigenes Passwort fest (z. B. `openssl rand -base64 18`)."
            )
        if _is_placeholder(self.database_url) or _is_placeholder(self.database_password):
            problems.append(
                "Das Datenbankpasswort in HOERWERK_DATABASE_URL/POSTGRES_PASSWORD ist noch ein Platzhalter."
            )
        if problems:
            raise ConfigError("Konfiguration unvollständig:\n- " + "\n- ".join(problems))


def _is_placeholder(value: str) -> bool:
    return any(marker.lower() in value.lower() for marker in PLACEHOLDER_MARKERS)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def apply_thread_limits(settings: Settings) -> None:
    """Begrenzt Rechenthreads aller numerischen Bibliotheken, bevor sie geladen werden."""
    n = str(max(1, settings.cpu_threads))
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ.setdefault(var, n)
    os.environ.setdefault("HF_HOME", str(settings.hf_cache_dir))
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("DO_NOT_TRACK", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
