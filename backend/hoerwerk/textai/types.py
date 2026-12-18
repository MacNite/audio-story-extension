"""Gemeinsame Typen der Anbieter-Schnittstelle.

Interne Daten (Datenbankobjekte, Pfade, Schlüssel) kommen hier nicht vor: Ein ``GenRequest`` enthält nur
das, was tatsächlich an den Anbieter übertragen werden darf.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

ProviderKind = Literal["ollama", "openai", "anthropic", "gemini", "openai_compat"]
Locality = Literal["local", "external"]

KIND_LABEL: dict[str, str] = {
    "ollama": "Ollama",
    "openai": "OpenAI",
    "anthropic": "Anthropic Claude",
    "gemini": "Google Gemini",
    "openai_compat": "OpenAI-kompatibel",
}

# Fest vorgegebene, offizielle Ziele der Cloud-Dienste (nicht änderbar)
CLOUD_BASE_URL: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}
CLOUD_KINDS = frozenset(CLOUD_BASE_URL)
SELF_HOSTED_KINDS = frozenset({"ollama", "openai_compat"})


@dataclass(frozen=True)
class ProviderCapabilities:
    """Allgemeine Fähigkeiten des Anbieters (unabhängig vom Modell)."""

    model_list: bool
    structured_output: bool  # natives JSON-Schema
    json_mode: bool  # nur „gültiges JSON“ ohne Schema
    temperature: bool
    seed: bool
    context_window_param: bool  # Kontextfenster je Anfrage einstellbar (num_ctx)
    model_download: bool
    usage_reported: bool
    notes: tuple[str, ...] = ()


@dataclass
class ModelInfo:
    """Fähigkeiten eines konkreten Modells. ``None`` = unbekannt (nicht geraten)."""

    id: str
    label: str = ""
    context_tokens: int | None = None
    max_output_tokens: int | None = None
    structured_output: bool | None = None
    remote: bool = False  # z. B. Ollama-Cloud-Modell
    installed: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    reported: bool = False  # vom Anbieter gemeldet (sonst geschätzt/unbekannt)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Message:
    role: Literal["user", "assistant"]
    content: str


@dataclass
class GenRequest:
    system: str
    messages: list[Message]
    schema_name: str
    schema: dict[str, Any]  # ursprüngliches JSON-Schema (Pydantic); Adapter passen es an
    max_output_tokens: int
    temperature: float | None = None
    seed: int | None = None
    num_ctx: int | None = None


@dataclass
class GenResult:
    text: str
    usage: Usage = field(default_factory=Usage)
    finish: Literal["stop", "length", "refusal", "blocked", "other"] = "stop"
    model: str = ""
    json_mode: Literal["schema", "json_object", "none"] = "schema"


@dataclass
class CheckResult:
    ok: bool
    message: str
    hint: str | None = None
    version: str | None = None
    models_available: bool | None = None
    error_kind: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
