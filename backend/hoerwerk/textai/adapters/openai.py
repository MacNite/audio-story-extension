"""OpenAI (Responses API) und OpenAI-kompatible Server (Chat Completions).

Beide sind getrennte Adapter: Die native OpenAI-Anbindung nutzt ausschließlich die Responses API mit
serverseitigem Schlüssel, Structured Outputs (``strict``) und ``store: false``. Keine ChatGPT-Sitzungen.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from ..errors import ProviderError
from ..schema import for_compat, for_openai_strict
from ..types import CheckResult, GenRequest, GenResult, ModelInfo, ProviderCapabilities, Usage
from .base import Adapter, Inspect

_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]")


def schema_name(name: str) -> str:
    return (_NAME_RE.sub("_", name) or "Antwort")[:64]


class OpenAIAdapter(Adapter):
    kind = "openai"
    caps = ProviderCapabilities(
        model_list=True,
        structured_output=True,
        json_mode=True,
        temperature=True,  # nicht bei allen Modellen (Reasoning-Modelle lehnen ab) → Profiloption
        seed=False,
        context_window_param=False,
        model_download=False,
        usage_reported=True,
        notes=("Temperatur wird nur gesendet, wenn sie im Profil ausdrücklich aktiviert ist.",),
    )

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._require_key()}"}

    def list_models(self) -> list[ModelInfo]:
        with self.client(timeout=15) as c:
            body = self.json_body(
                self.send(c, c.build_request("GET", "/models", headers=self._auth_headers()))
            )
        return sorted(
            (ModelInfo(id=str(m["id"]), label=str(m["id"])) for m in body.get("data") or [] if m.get("id")),
            key=lambda m: m.id,
        )

    def generate(self, req: GenRequest, model: str, *, inspect: Inspect | None = None) -> GenResult:
        payload: dict[str, Any] = {
            "model": model,
            "instructions": req.system,
            "input": [{"role": m.role, "content": m.content} for m in req.messages],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name(req.schema_name),
                    "schema": for_openai_strict(req.schema),
                    "strict": True,
                }
            },
            "store": False,
            "max_output_tokens": req.max_output_tokens,
        }
        if req.temperature is not None and self.conn.options.get("send_temperature"):
            payload["temperature"] = req.temperature
        with self.client(timeout=self.conn.timeout) as c:
            request = c.build_request("POST", "/responses", json=payload, headers=self._auth_headers())
            body = self.json_body(self.send(c, request, inspect=inspect, generation=True))
        u = body.get("usage") or {}
        usage = Usage(
            input_tokens=u.get("input_tokens"),
            output_tokens=u.get("output_tokens"),
            cached_input_tokens=(u.get("input_tokens_details") or {}).get("cached_tokens"),
            reasoning_tokens=(u.get("output_tokens_details") or {}).get("reasoning_tokens"),
            reported=bool(u),
        )
        text, refusal = "", ""
        for item in body.get("output") or []:
            if item.get("type") != "message":
                continue
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    text += str(part.get("text") or "")
                elif part.get("type") == "refusal":
                    refusal += str(part.get("refusal") or "")
        status = body.get("status")
        reason = (body.get("incomplete_details") or {}).get("reason")
        if refusal:
            return GenResult("", usage, "refusal", model)
        if status == "incomplete":
            if reason == "content_filter":
                return GenResult(text, usage, "blocked", model)
            return GenResult(text, usage, "length" if reason == "max_output_tokens" else "other", model)
        if status == "failed":
            raise ProviderError(
                "server", "OpenAI: Die Anfrage ist fehlgeschlagen.", "Später erneut versuchen.", sent=True
            )
        return GenResult(text, usage, "stop", model)


class OpenAICompatAdapter(Adapter):
    """Eigene Server mit OpenAI-kompatibler Chat-Completions-API (z. B. llama.cpp, vLLM, LM Studio).

    Kompatibilität wird nicht unterstellt: Modellliste und strukturierte Ausgabe werden getrennt geprüft.
    Ohne natives JSON-Schema kann im Profil sichtbar der JSON-Modus gewählt werden – die Antwort wird dann
    lokal streng validiert.
    """

    kind = "openai_compat"
    caps = ProviderCapabilities(
        model_list=True,
        structured_output=True,
        json_mode=True,
        temperature=True,
        seed=True,
        context_window_param=False,
        model_download=False,
        usage_reported=True,
        notes=("Fähigkeiten hängen vom Server ab und werden nicht vorausgesetzt.",),
    )

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.conn.api_key}"} if self.conn.api_key else {}

    def list_models(self) -> list[ModelInfo]:
        with self.client(timeout=15) as c:
            body = self.json_body(
                self.send(c, c.build_request("GET", "/models", headers=self._auth_headers()))
            )
        out = []
        for m in body.get("data") or []:
            if not m.get("id"):
                continue
            ctx = m.get("context_length") or m.get("max_model_len")
            out.append(
                ModelInfo(
                    id=str(m["id"]),
                    label=str(m["id"]),
                    context_tokens=int(ctx) if isinstance(ctx, int) else None,
                )
            )
        return out

    def check(self) -> CheckResult:
        try:
            models = self.list_models()
        except ProviderError as exc:
            if exc.kind == "model_missing":
                return CheckResult(
                    True,
                    "Server erreichbar, bietet aber keine Modellliste an.",
                    "Modell-ID manuell eintragen.",
                    models_available=False,
                )
            return CheckResult(False, exc.message, exc.hint, error_kind=exc.kind)
        return CheckResult(True, "Verbindung erfolgreich.", None, models_available=bool(models))

    def generate(self, req: GenRequest, model: str, *, inspect: Inspect | None = None) -> GenResult:
        mode = self.conn.options.get("json_mode") or "schema"
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": req.system},
                *({"role": m.role, "content": m.content} for m in req.messages),
            ],
            "max_tokens": req.max_output_tokens,
            "stream": False,
        }
        if mode == "json_object":
            payload["response_format"] = {"type": "json_object"}
        else:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name(req.schema_name),
                    "schema": for_compat(req.schema),
                    "strict": True,
                },
            }
        if req.temperature is not None and self.conn.options.get("send_temperature", True):
            payload["temperature"] = req.temperature
        if req.seed is not None and self.conn.options.get("send_seed", False):
            payload["seed"] = req.seed
        with self.client(timeout=self.conn.timeout) as c:
            request = c.build_request("POST", "/chat/completions", json=payload, headers=self._auth_headers())
            body = self.json_body(self.send(c, request, inspect=inspect, generation=True))
        u = body.get("usage") or {}
        usage = Usage(
            input_tokens=u.get("prompt_tokens"), output_tokens=u.get("completion_tokens"), reported=bool(u)
        )
        choices = body.get("choices") or []
        if not choices:
            return GenResult("", usage, "other", model, "json_object" if mode == "json_object" else "schema")  # type: ignore[arg-type]
        msg = choices[0].get("message") or {}
        fr = choices[0].get("finish_reason")
        jm: Literal["json_object", "schema"] = "json_object" if mode == "json_object" else "schema"
        if msg.get("refusal"):
            return GenResult("", usage, "refusal", model, jm)
        finish = {"stop": "stop", "length": "length", "content_filter": "blocked"}.get(str(fr), "stop")
        return GenResult(str(msg.get("content") or ""), usage, finish, model, jm)  # type: ignore[arg-type]
