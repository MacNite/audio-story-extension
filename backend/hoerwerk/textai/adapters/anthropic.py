"""Anthropic Claude über die Messages API (API-Version 2026-10-21, strukturierte Ausgabe per output_config).

Auf dieser API-Version werden ``temperature``/``top_p``/``top_k`` abgelehnt – sie werden nie gesendet.
"""

from __future__ import annotations

from typing import Any

from ..schema import for_anthropic
from ..types import GenRequest, GenResult, ModelInfo, ProviderCapabilities, Usage
from .base import Adapter, Inspect

ANTHROPIC_VERSION = "2026-10-21"


class AnthropicAdapter(Adapter):
    kind = "anthropic"
    caps = ProviderCapabilities(
        model_list=True,
        structured_output=True,
        json_mode=False,
        temperature=False,
        seed=False,
        context_window_param=False,
        model_download=False,
        usage_reported=True,
        notes=("Temperatur und Seed werden von dieser API-Version nicht angenommen.",),
    )

    def _auth_headers(self) -> dict[str, str]:
        return {"x-api-key": self._require_key(), "anthropic-version": ANTHROPIC_VERSION}

    def list_models(self) -> list[ModelInfo]:
        out: list[ModelInfo] = []
        after: str | None = None
        with self.client(timeout=15) as c:
            for _ in range(10):
                params: dict[str, Any] = {"limit": 100}
                if after:
                    params["after_id"] = after
                body = self.json_body(
                    self.send(
                        c, c.build_request("GET", "/models", params=params, headers=self._auth_headers())
                    )
                )
                for m in body.get("data") or []:
                    if not m.get("id"):
                        continue
                    out.append(
                        ModelInfo(
                            id=str(m["id"]),
                            label=str(m.get("display_name") or m["id"]),
                            context_tokens=m.get("max_input_tokens"),
                            max_output_tokens=m.get("max_tokens"),
                        )
                    )
                if not body.get("has_more") or not body.get("last_id"):
                    break
                after = str(body["last_id"])
        return out

    def generate(self, req: GenRequest, model: str, *, inspect: Inspect | None = None) -> GenResult:
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": req.max_output_tokens,
            "system": req.system,
            "messages": [{"role": m.role, "content": m.content} for m in req.messages],
            "output_config": {"format": {"type": "json_schema", "schema": for_anthropic(req.schema)}},
        }
        with self.client(timeout=self.conn.timeout) as c:
            request = c.build_request("POST", "/messages", json=payload, headers=self._auth_headers())
            body = self.json_body(self.send(c, request, inspect=inspect, generation=True))
        u = body.get("usage") or {}
        usage = Usage(
            input_tokens=(u.get("input_tokens") or 0)
            + (u.get("cache_read_input_tokens") or 0)
            + (u.get("cache_creation_input_tokens") or 0)
            if u
            else None,
            output_tokens=u.get("output_tokens"),
            cached_input_tokens=u.get("cache_read_input_tokens"),
            reported=bool(u),
        )
        text = "".join(str(b.get("text") or "") for b in body.get("content") or [] if b.get("type") == "text")
        stop = body.get("stop_reason")
        if stop == "refusal":
            return GenResult("", usage, "refusal", model)
        if stop == "max_tokens":
            return GenResult(text, usage, "length", model)
        if stop == "model_context_window_exceeded":
            return GenResult(text, usage, "length", model)
        return GenResult(text, usage, "stop", model)
