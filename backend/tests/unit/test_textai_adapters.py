"""Alle fünf Text-KI-Adapter gegen einen kontrollierten Transport (kein Netzwerk, nur Testschlüssel).

Geprüft wird die tatsächlich serialisierte HTTP-Anfrage (Methode, URL, Authentifizierung, Systemnachricht,
Schema, Parameter) sowie die Auswertung von Antworten, Fehlern, Modelllisten und Verbrauch.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field

from hoerwerk.textai.adapters import Connection, make_adapter
from hoerwerk.textai.errors import ProviderError
from hoerwerk.textai.netguard import Policy, normalize_url, resolve_policy
from hoerwerk.textai.structured import Hooks, TextClient
from hoerwerk.textai.types import GenRequest, Message

TEST_KEY = "test-schluessel-0123456789"


@pytest.fixture(autouse=True)
def _no_test_cloud_redirect(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Unit-Tests prüfen die echten Cloud-Ziele (ohne Umleitung auf den Test-Server)."""
    from hoerwerk.config import get_settings

    monkeypatch.delenv("HOERWERK_TEXTAI_TEST_CLOUD_BASE", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class Notiz(BaseModel):
    model_config = {"title": "KapitelNotizen"}
    zusammenfassung: str = Field(max_length=200)
    figuren: list[str] = Field(default_factory=list, max_length=5)


VALID = json.dumps({"zusammenfassung": "Frieda flickt Netze im Hafen.", "figuren": ["Frieda"]})


class Recorder:
    """Kontrollierter Transport: zeichnet Anfragen auf und liefert vorbereitete Antworten."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self.handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        return self.handler(request)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def body(self, i: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[i].content)


def _policy(kind: str) -> Policy:
    if kind in ("openai", "anthropic", "gemini"):
        return resolve_policy(kind, None)
    t = normalize_url("http://ki.intern.test:8080/v1" if kind == "openai_compat" else "http://ollama:11434")
    return Policy(t, "local", cloud=False)


def _adapter(kind: str, rec: Recorder, key: str | None = TEST_KEY, **options: Any) -> Any:
    return make_adapter(
        Connection(
            kind=kind,
            policy=_policy(kind),
            api_key=key,
            options=options,
            transport=rec.transport(),
            timeout=30,
            label=kind,
        )
    )


def _req() -> GenRequest:
    return GenRequest(
        system="Du bist Lektor. Fasse zusammen.",
        messages=[Message("user", "Frieda flickt im Hafen von Möwenhausen die Netze.")],
        schema_name="KapitelNotizen",
        schema=Notiz.model_json_schema(),
        max_output_tokens=500,
        temperature=0.2,
        seed=7,
        num_ctx=8192,
    )


# ---------------------------------------------------------------------------
# OpenAI Responses API
# ---------------------------------------------------------------------------
def test_openai_request_shape_and_parsing() -> None:
    rec = Recorder(
        lambda r: httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {"type": "reasoning", "summary": []},
                    {"type": "message", "content": [{"type": "output_text", "text": VALID}]},
                ],
                "usage": {
                    "input_tokens": 120,
                    "output_tokens": 30,
                    "input_tokens_details": {"cached_tokens": 20},
                    "output_tokens_details": {"reasoning_tokens": 5},
                },
            },
        )
    )
    res = _adapter("openai", rec).generate(_req(), "test-modell")
    r = rec.requests[0]
    assert r.method == "POST"
    assert str(r.url) == "https://api.openai.com/v1/responses"
    assert r.headers["authorization"] == f"Bearer {TEST_KEY}"
    body = rec.body()
    assert body["model"] == "test-modell"
    assert body["instructions"] == "Du bist Lektor. Fasse zusammen."
    assert body["input"] == [{"role": "user", "content": _req().messages[0].content}]
    assert body["store"] is False
    fmt = body["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["name"] == "KapitelNotizen"
    # strict: alle Felder Pflicht, Objekte geschlossen, maxLength entfernt (lokale Prüfung bleibt)
    assert fmt["schema"]["additionalProperties"] is False
    assert set(fmt["schema"]["required"]) == {"zusammenfassung", "figuren"}
    assert "maxLength" not in json.dumps(fmt["schema"])
    assert "temperature" not in body  # nur bei ausdrücklicher Profiloption
    assert "seed" not in body
    assert res.text == VALID and res.finish == "stop"
    assert res.usage.input_tokens == 120 and res.usage.output_tokens == 30
    assert res.usage.cached_input_tokens == 20 and res.usage.reasoning_tokens == 5


def test_openai_temperature_only_with_option() -> None:
    rec = Recorder(lambda r: httpx.Response(200, json={"status": "completed", "output": []}))
    _adapter("openai", rec, send_temperature=True).generate(_req(), "m")
    assert rec.body()["temperature"] == 0.2


@pytest.mark.parametrize(
    ("body", "finish"),
    [
        (
            {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []},
            "length",
        ),
        (
            {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}, "output": []},
            "blocked",
        ),
        (
            {
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "Nein."}]}],
            },
            "refusal",
        ),
    ],
)
def test_openai_incomplete_and_refusal(body: dict[str, Any], finish: str) -> None:
    rec = Recorder(lambda r: httpx.Response(200, json=body))
    assert _adapter("openai", rec).generate(_req(), "m").finish == finish


def test_openai_model_list_and_missing_key() -> None:
    rec = Recorder(lambda r: httpx.Response(200, json={"data": [{"id": "b-modell"}, {"id": "a-modell"}]}))
    models = _adapter("openai", rec).list_models()
    assert [m.id for m in models] == ["a-modell", "b-modell"]
    assert rec.requests[0].method == "GET" and str(rec.requests[0].url) == "https://api.openai.com/v1/models"
    rec2 = Recorder(lambda r: httpx.Response(200, json={}))
    with pytest.raises(ProviderError) as e:
        _adapter("openai", rec2, key=None).generate(_req(), "m")
    assert e.value.kind == "key_missing"
    assert rec2.requests == []  # ohne Schlüssel wird nichts gesendet


# ---------------------------------------------------------------------------
# Anthropic Messages API
# ---------------------------------------------------------------------------
def test_anthropic_request_shape_and_parsing() -> None:
    rec = Recorder(
        lambda r: httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": VALID}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 100, "cache_read_input_tokens": 50, "output_tokens": 40},
            },
        )
    )
    res = _adapter("anthropic", rec).generate(_req(), "test-modell")
    r = rec.requests[0]
    assert str(r.url) == "https://api.anthropic.com/v1/messages"
    assert r.headers["x-api-key"] == TEST_KEY
    assert r.headers["anthropic-version"] == "2026-10-21"
    assert "authorization" not in r.headers
    body = rec.body()
    assert body["system"] == "Du bist Lektor. Fasse zusammen."
    assert body["messages"][0]["role"] == "user"
    assert body["max_tokens"] == 500
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["format"]["schema"]["additionalProperties"] is False
    for forbidden in ("temperature", "top_p", "top_k", "seed"):
        assert forbidden not in body
    assert res.text == VALID and res.finish == "stop"
    assert res.usage.input_tokens == 150 and res.usage.cached_input_tokens == 50


@pytest.mark.parametrize(
    ("stop", "finish"),
    [("refusal", "refusal"), ("max_tokens", "length"), ("model_context_window_exceeded", "length")],
)
def test_anthropic_stop_reasons(stop: str, finish: str) -> None:
    rec = Recorder(lambda r: httpx.Response(200, json={"content": [], "stop_reason": stop}))
    assert _adapter("anthropic", rec).generate(_req(), "m").finish == finish


def test_anthropic_model_list_pagination() -> None:
    pages = {
        None: {"data": [{"id": "m1", "display_name": "Modell 1"}], "has_more": True, "last_id": "m1"},
        "m1": {"data": [{"id": "m2"}], "has_more": False, "last_id": "m2"},
    }
    rec = Recorder(lambda r: httpx.Response(200, json=pages[r.url.params.get("after_id")]))
    models = _adapter("anthropic", rec).list_models()
    assert [m.id for m in models] == ["m1", "m2"]
    assert models[0].label == "Modell 1"
    assert len(rec.requests) == 2


# ---------------------------------------------------------------------------
# Gemini Developer API
# ---------------------------------------------------------------------------
def test_gemini_request_shape_and_parsing() -> None:
    rec = Recorder(
        lambda r: httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": "intern", "thought": True}, {"text": VALID}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 80,
                    "candidatesTokenCount": 20,
                    "thoughtsTokenCount": 10,
                },
            },
        )
    )
    res = _adapter("gemini", rec, send_seed=True).generate(_req(), "test-modell")
    r = rec.requests[0]
    assert str(r.url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/test-modell:generateContent"
    )
    assert r.headers["x-goog-api-key"] == TEST_KEY
    assert "key=" not in str(r.url)  # Schlüssel nie in der URL
    body = rec.body()
    assert body["systemInstruction"]["parts"][0]["text"] == "Du bist Lektor. Fasse zusammen."
    assert body["contents"][0]["role"] == "user"
    gen = body["generationConfig"]
    assert gen["responseMimeType"] == "application/json"
    assert gen["responseJsonSchema"]["title"] == "KapitelNotizen"
    assert gen["seed"] == 7 and "temperature" not in gen
    assert res.text == VALID  # Gedanken-Teile werden nicht als Antwort gewertet
    assert res.usage.output_tokens == 30 and res.usage.reasoning_tokens == 10


def test_gemini_blocked_and_invalid_model_id() -> None:
    rec = Recorder(lambda r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}))
    assert _adapter("gemini", rec).generate(_req(), "m").finish == "blocked"
    rec2 = Recorder(lambda r: httpx.Response(200, json={}))
    with pytest.raises(ProviderError) as e:
        _adapter("gemini", rec2).generate(_req(), "../../evil?x=1")
    assert e.value.kind == "model_missing" and rec2.requests == []


def test_gemini_model_list_filters_and_pages() -> None:
    pages = {
        None: {
            "models": [
                {
                    "name": "models/text-a",
                    "supportedGenerationMethods": ["generateContent"],
                    "inputTokenLimit": 1000,
                },
                {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]},
            ],
            "nextPageToken": "p2",
        },
        "p2": {"models": [{"name": "models/text-b", "supportedGenerationMethods": ["generateContent"]}]},
    }
    rec = Recorder(lambda r: httpx.Response(200, json=pages[r.url.params.get("pageToken")]))
    models = _adapter("gemini", rec).list_models()
    assert [m.id for m in models] == ["text-a", "text-b"]
    assert models[0].context_tokens == 1000


# ---------------------------------------------------------------------------
# OpenAI-kompatibel (Chat Completions)
# ---------------------------------------------------------------------------
def test_compat_request_shape_schema_and_json_mode() -> None:
    ok = {
        "choices": [{"message": {"content": VALID}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 9},
    }
    rec = Recorder(lambda r: httpx.Response(200, json=ok))
    res = _adapter("openai_compat", rec, key=None).generate(_req(), "lokal-modell")
    r = rec.requests[0]
    assert str(r.url) == "http://ki.intern.test:8080/v1/chat/completions"
    assert "authorization" not in r.headers  # Schlüssel optional
    body = rec.body()
    assert body["messages"][0] == {"role": "system", "content": "Du bist Lektor. Fasse zusammen."}
    assert body["response_format"]["type"] == "json_schema"
    assert (
        body["response_format"]["json_schema"]["schema"]["properties"]["zusammenfassung"]["maxLength"] == 200
    )
    assert body["temperature"] == 0.2 and "seed" not in body
    assert res.text == VALID and res.json_mode == "schema" and res.usage.input_tokens == 9

    rec2 = Recorder(lambda r: httpx.Response(200, json=ok))
    res2 = _adapter("openai_compat", rec2, key=TEST_KEY, json_mode="json_object", send_seed=True).generate(
        _req(), "m"
    )
    body2 = rec2.body()
    assert body2["response_format"] == {"type": "json_object"}
    assert body2["seed"] == 7
    assert rec2.requests[0].headers["authorization"] == f"Bearer {TEST_KEY}"
    assert res2.json_mode == "json_object"


def test_compat_check_without_model_list_is_reachable() -> None:
    rec = Recorder(lambda r: httpx.Response(404, json={"error": "not found"}))
    res = _adapter("openai_compat", rec, key=None).check()
    assert res.ok and res.models_available is False


# ---------------------------------------------------------------------------
# Ollama (nativ)
# ---------------------------------------------------------------------------
def test_ollama_request_shape_and_cloud_models_blocked() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        if r.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen3:4b"},
                        {"name": "gpt-oss:120b-cloud", "remote_host": "https://ollama.com"},
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"message": {"content": VALID}, "done": True, "prompt_eval_count": 50, "eval_count": 12},
        )

    rec = Recorder(handler)
    ad = _adapter("ollama", rec, key=None)
    res = ad.generate(_req(), "qwen3:4b")
    body = rec.body()
    assert str(rec.requests[0].url) == "http://ollama:11434/api/chat"
    assert body["messages"][0]["role"] == "system"
    assert body["format"]["title"] == "KapitelNotizen"
    assert body["options"] == {"temperature": 0.2, "num_ctx": 8192, "seed": 7}
    assert body["think"] is False and body["stream"] is False
    assert res.usage.input_tokens == 50 and res.usage.output_tokens == 12
    models = {m.id: m for m in ad.list_models()}
    assert models["gpt-oss:120b-cloud"].remote is True and models["qwen3:4b"].remote is False
    n = len(rec.requests)
    with pytest.raises(ProviderError) as e:
        ad.generate(_req(), "gpt-oss:120b-cloud")
    assert e.value.kind == "not_allowed" and len(rec.requests) == n


# ---------------------------------------------------------------------------
# Fehlerabbildung (gemeinsam), keine fremden Fehlertexte, Weiterleitungen
# ---------------------------------------------------------------------------
_ERR_CASES = [
    (401, {"error": {"message": f"Incorrect API key {TEST_KEY}"}}, {}, "auth"),
    (403, {"error": {"type": "permission_error"}}, {}, "permission"),
    (404, {"error": {"message": "model not found"}}, {}, "model_missing"),
    (429, {"error": {"type": "rate_limit_error"}}, {"retry-after": "3"}, "rate_limited"),
    (429, {"error": {"code": "insufficient_quota"}}, {}, "quota_exhausted"),
    (402, {"error": {"type": "billing_error"}}, {}, "quota_exhausted"),
    (400, {"error": {"message": "prompt is too long: 300000 tokens"}}, {}, "context_too_large"),
    (400, {"error": {"message": "Request blocked by safety system"}}, {}, "blocked"),
    (400, {"error": {"message": "unsupported parameter"}}, {}, "capability"),
    (529, {"error": {"type": "overloaded_error"}}, {}, "server"),
    (503, "kaputt", {}, "server"),
]


@pytest.mark.parametrize(("status", "payload", "headers", "expected"), _ERR_CASES)
@pytest.mark.parametrize("kind", ["openai", "anthropic", "gemini", "openai_compat", "ollama"])
def test_error_mapping(kind: str, status: int, payload: Any, headers: dict[str, str], expected: str) -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        if isinstance(payload, str):
            return httpx.Response(status, text=payload, headers=headers)
        return httpx.Response(status, json=payload, headers=headers)

    rec = Recorder(handler)
    with pytest.raises(ProviderError) as e:
        _adapter(kind, rec).generate(_req(), "m")
    err = e.value
    assert err.kind == expected
    # Nie fremde Fehlertexte oder Schlüssel in Meldungen
    text = f"{err.message} {err.hint}"
    assert TEST_KEY not in text and "Incorrect" not in text and "prompt is too long" not in text
    if expected == "rate_limited":
        assert err.retry_after == 3.0 and err.retryable


def test_redirect_is_never_followed() -> None:
    rec = Recorder(lambda r: httpx.Response(307, headers={"location": "http://169.254.169.254/latest"}))
    with pytest.raises(ProviderError) as e:
        _adapter("openai", rec).generate(_req(), "m")
    assert e.value.kind == "target_forbidden"
    assert len(rec.requests) == 1


def test_timeout_after_send_is_unclear_not_retried() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("zu langsam", request=r)

    rec = Recorder(handler)
    with pytest.raises(ProviderError) as e:
        _adapter("anthropic", rec).generate(_req(), "m")
    assert e.value.kind == "timeout_unclear" and e.value.sent and not e.value.retryable


def test_connect_error_is_connection() -> None:
    def handler(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("weg", request=r)

    with pytest.raises(ProviderError) as e:
        _adapter("gemini", Recorder(handler)).generate(_req(), "m")
    assert e.value.kind == "connection" and e.value.retryable


# ---------------------------------------------------------------------------
# Strukturlauf über echte Adapter: Validierung, Korrektur, Wiederholung, Ablehnung
# ---------------------------------------------------------------------------
class _NoSleep(Hooks):
    def __init__(self) -> None:
        self.slept: list[float] = []
        self.keys: list[str] = []

    def before_send(self, info: Any) -> str | None:
        self.keys.append(info.key)
        return None

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


def _openai_text(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    )


def test_invalid_answer_is_corrected_never_returned() -> None:
    answers = iter(['{"zusammenfassung": 5', json.dumps({"zusammenfassung": "x" * 300}), VALID])
    rec = Recorder(lambda r: _openai_text(next(answers)))
    hooks = _NoSleep()
    tc = TextClient(_adapter("openai", rec), "m", num_ctx=32000, hooks=hooks)
    out = tc.chat_json("System", "Text", Notiz, max_retries=2)
    assert out.zusammenfassung.startswith("Frieda")
    assert len(rec.requests) == 3
    # Korrekturrunde enthält die Fehlerbeschreibung, jede Runde hat eine eigene Versuchs-ID
    assert "ungültig" in rec.body(1)["input"][-1]["content"]
    assert len(set(hooks.keys)) == 3


def test_invalid_answer_after_all_rounds_raises() -> None:
    rec = Recorder(lambda r: _openai_text("{}"))
    tc = TextClient(_adapter("openai", rec), "m", num_ctx=32000, hooks=_NoSleep())
    with pytest.raises(ProviderError) as e:
        tc.chat_json("System", "Text", Notiz, max_retries=1)
    assert e.value.kind == "invalid_output"


def test_rate_limit_retried_with_retry_after_then_success() -> None:
    answers = iter(
        [httpx.Response(429, json={"error": {}}, headers={"retry-after": "2"}), _openai_text(VALID)]
    )
    rec = Recorder(lambda r: next(answers))
    hooks = _NoSleep()
    tc = TextClient(_adapter("openai", rec), "m", num_ctx=32000, hooks=hooks, transient_retries=2)
    tc.chat_json("System", "Text", Notiz)
    assert hooks.slept == [2.0]
    assert hooks.keys[0].endswith(":0") and hooks.keys[1].endswith(":1")


def test_refusal_is_not_retried() -> None:
    rec = Recorder(lambda r: httpx.Response(200, json={"content": [], "stop_reason": "refusal"}))
    tc = TextClient(_adapter("anthropic", rec), "m", num_ctx=32000, hooks=_NoSleep())
    with pytest.raises(ProviderError) as e:
        tc.chat_json("System", "Text", Notiz, max_retries=3)
    assert e.value.kind == "blocked" and len(rec.requests) == 1


def test_context_too_large_sends_nothing() -> None:
    rec = Recorder(lambda r: _openai_text(VALID))
    tc = TextClient(_adapter("openai", rec), "m", num_ctx=1000, hooks=_NoSleep())
    with pytest.raises(ProviderError) as e:
        tc.chat_json("System", "Wort " * 5000, Notiz)
    assert e.value.kind == "context_too_large" and rec.requests == []


def test_compat_json_mode_answer_is_validated_locally() -> None:
    rec = Recorder(
        lambda r: httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "```json\n" + VALID + "\n```"}, "finish_reason": "stop"}]
            },
        )
    )
    tc = TextClient(_adapter("openai_compat", rec, json_mode="json_object"), "m", num_ctx=32000)
    assert tc.chat_json("System", "Text", Notiz).figuren == ["Frieda"]
