"""Echter Ollama-Client gegen den deterministischen Test-Server: Schema, Validierung, Wiederholung."""

from __future__ import annotations

import pytest

from hoerwerk.engines.llm_ollama import OllamaClient
from hoerwerk.errors import EngineUnavailable
from hoerwerk.services import writing


def test_chat_json_retries_after_invalid_answer(fake_ollama: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    mod = sys.modules["fake_ollama"]
    # Erste Antwort je Schema absichtlich kaputt → Client muss erneut fragen und validieren
    monkeypatch.setattr(mod, "INVALID_FIRST", True)
    mod._seen_invalid.clear()
    before = mod.CALLS.get("Handlungsplan", 0)
    client = OllamaClient(url=fake_ollama, model="qwen3:4b", num_ctx=8192)
    outline = writing.make_outline(
        client, {"characters": []}, {"chapters": 3, "target_minutes": 3}, ["Erzähler", "Lena"]
    )
    assert len(outline.chapters) == 3
    assert mod.CALLS["Handlungsplan"] - before == 2


def test_role_suggestions_are_validated(fake_ollama: str) -> None:
    client = OllamaClient(url=fake_ollama, model="qwen3:4b", num_ctx=8192)
    res = writing.suggest_roles(
        client,
        [
            {
                "label": "A",
                "name": "Sprecher A",
                "samples": [
                    {
                        "segment_id": "aa11",
                        "text": "Als Lena ankam, lag der Leuchtturm im Nebel und es war still.",
                        "context": "",
                    }
                ],
            },
            {
                "label": "B",
                "name": "Sprecher B",
                "samples": [
                    {"segment_id": "bb22", "text": "Hallo? Ich bin Lena, die Enkelin.", "context": ""}
                ],
            },
        ],
    )
    names = {r.speaker_label: r.name for r in res.roles}
    assert names == {"A": "Erzähler", "B": "Lena"}
    assert all(r.evidence for r in res.roles)


def test_unreachable_ollama_raises_clear_error() -> None:
    client = OllamaClient(url="http://127.0.0.1:9", model="qwen3:4b", num_ctx=8192)
    with pytest.raises(EngineUnavailable) as e:
        client.chat_json("s", "u", writing.Scene, max_retries=0)
    assert "Ollama" in e.value.message
    assert e.value.hint
