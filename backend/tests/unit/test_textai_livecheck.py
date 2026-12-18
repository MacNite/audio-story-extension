"""Manuelle Live-Prüfung: nur mit Bestätigung, Schlüssel nur aus dem Slot, nie in der Ausgabe.

Kontrollierter Transport – es wird kein echter Anbieter kontaktiert.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx
import pytest

from hoerwerk.textai import livecheck

LIVE_KEY = "test-live-schluessel-nur-fuer-tests-42"
PROBE = json.dumps({"ort": "Möwenhausen", "figuren": ["Frieda", "Jonte"], "stimmung": "ruhig"})


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from hoerwerk.config import get_settings

    monkeypatch.delenv("HOERWERK_TEXTAI_TEST_CLOUD_BASE", raising=False)
    monkeypatch.setenv("HOERWERK_TEXTAI_SECRETS_DIR", "/nicht/vorhanden")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _transport(seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(r: httpx.Request) -> httpx.Response:
        r.read()
        seen.append(r)
        if r.method == "GET" and r.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [{"id": "test-modell"}]})
        if r.method == "POST" and r.url.path == "/v1/responses":
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": PROBE}]}],
                    "usage": {"input_tokens": 90, "output_tokens": 25},
                },
            )
        return httpx.Response(404, json={"error": {"message": "nicht gefunden"}})

    return httpx.MockTransport(handler)


def test_refuses_without_confirmation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOERWERK_TEXTAI_KEY_LIVE", LIVE_KEY)
    seen: list[httpx.Request] = []
    assert livecheck.run("openai", "test-modell", None, confirmed=False, transport=_transport(seen)) == 2
    assert seen == []
    assert "Kosten" in capsys.readouterr().out


def test_refuses_without_slot_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOERWERK_TEXTAI_KEY_LIVE", raising=False)
    seen: list[httpx.Request] = []
    assert livecheck.run("openai", "test-modell", None, confirmed=True, transport=_transport(seen)) == 2
    assert seen == []


def test_runs_three_short_requests_without_leaking(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOERWERK_TEXTAI_KEY_LIVE", LIVE_KEY)
    seen: list[httpx.Request] = []
    assert livecheck.run("openai", "test-modell", None, confirmed=True, transport=_transport(seen)) == 0
    assert all(r.url.host == "api.openai.com" and r.url.scheme == "https" for r in seen)
    posts = [r for r in seen if r.method == "POST"]
    assert len(posts) == 1  # genau ein Schema-Test, keine Wiederholung
    body = json.loads(posts[0].content)
    assert body["store"] is False
    assert "Möwenhausen" in json.dumps(body, ensure_ascii=False)  # nur erfundene Beispieldaten
    out = capsys.readouterr().out
    assert LIVE_KEY not in out
    assert "Frieda" not in out  # keine Antworttexte in der Ausgabe
    report = json.loads(out)
    assert report["ok"] is True
    schema = next(s for s in report["steps"] if s["step"] == "schema_test")
    assert schema["input_tokens"] == 90 and schema["usage_reported"] is True
