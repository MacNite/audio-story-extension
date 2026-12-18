"""Zentrale Registrierung der fünf Text-KI-Adapter."""

from __future__ import annotations

from .base import Adapter, Connection


def adapter_class(kind: str) -> type[Adapter]:
    if kind == "ollama":
        from ...engines.llm_ollama import OllamaAdapter

        return OllamaAdapter
    if kind == "openai":
        from .openai import OpenAIAdapter

        return OpenAIAdapter
    if kind == "openai_compat":
        from .openai import OpenAICompatAdapter

        return OpenAICompatAdapter
    if kind == "anthropic":
        from .anthropic import AnthropicAdapter

        return AnthropicAdapter
    if kind == "gemini":
        from .gemini import GeminiAdapter

        return GeminiAdapter
    raise ValueError(f"Unbekannter Anbietertyp: {kind}")


def make_adapter(conn: Connection) -> Adapter:
    return adapter_class(conn.kind)(conn)


__all__ = ["Adapter", "Connection", "adapter_class", "make_adapter"]
