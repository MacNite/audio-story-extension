"""Google Gemini über die Developer API (generateContent, serverseitiger Schlüssel, responseJsonSchema).

Blockierte Anfragen (``promptFeedback.blockReason``) und Abbrüche (``finishReason``) werden ausgewertet.
"""

from __future__ import annotations

import re
from typing import Any

from ..errors import ProviderError
from ..schema import for_gemini
from ..types import GenRequest, GenResult, ModelInfo, ProviderCapabilities, Usage
from .base import Adapter, Inspect

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_BLOCKED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY", "LANGUAGE"}


def model_path(model: str) -> str:
    m = model.removeprefix("models/")
    if not _MODEL_RE.match(m):
        raise ProviderError(
            "model_missing", "Ungültige Modell-ID.", "Modell aus der Liste wählen.", status_code=400
        )
    return m


class GeminiAdapter(Adapter):
    kind = "gemini"
    caps = ProviderCapabilities(
        model_list=True,
        structured_output=True,
        json_mode=True,
        temperature=True,
        seed=True,
        context_window_param=False,
        model_download=False,
        usage_reported=True,
        notes=("Nicht alle JSON-Schema-Schlüssel werden unterstützt; Prüfung erfolgt lokal.",),
    )

    def _auth_headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._require_key()}

    def list_models(self) -> list[ModelInfo]:
        out: list[ModelInfo] = []
        token: str | None = None
        with self.client(timeout=15) as c:
            for _ in range(10):
                params: dict[str, Any] = {"pageSize": 100}
                if token:
                    params["pageToken"] = token
                body = self.json_body(
                    self.send(
                        c, c.build_request("GET", "/models", params=params, headers=self._auth_headers())
                    )
                )
                for m in body.get("models") or []:
                    if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                        continue
                    mid = str(m.get("name") or "").removeprefix("models/")
                    if not mid:
                        continue
                    out.append(
                        ModelInfo(
                            id=mid,
                            label=str(m.get("displayName") or mid),
                            context_tokens=m.get("inputTokenLimit"),
                            max_output_tokens=m.get("outputTokenLimit"),
                        )
                    )
                token = body.get("nextPageToken")
                if not token:
                    break
        return out

    def generate(self, req: GenRequest, model: str, *, inspect: Inspect | None = None) -> GenResult:
        gen: dict[str, Any] = {
            "responseMimeType": "application/json",
            "responseJsonSchema": for_gemini(req.schema),
            "maxOutputTokens": req.max_output_tokens,
        }
        if req.temperature is not None and self.conn.options.get("send_temperature"):
            gen["temperature"] = req.temperature
        if req.seed is not None and self.conn.options.get("send_seed"):
            gen["seed"] = req.seed
        payload = {
            "systemInstruction": {"parts": [{"text": req.system}]},
            "contents": [
                {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
                for m in req.messages
            ],
            "generationConfig": gen,
        }
        path = f"/models/{model_path(model)}:generateContent"
        with self.client(timeout=self.conn.timeout) as c:
            request = c.build_request("POST", path, json=payload, headers=self._auth_headers())
            body = self.json_body(self.send(c, request, inspect=inspect, generation=True))
        um = body.get("usageMetadata") or {}
        usage = Usage(
            input_tokens=um.get("promptTokenCount"),
            # Denk-Tokens werden als Ausgabe abgerechnet
            output_tokens=(um.get("candidatesTokenCount") or 0) + (um.get("thoughtsTokenCount") or 0)
            if um
            else None,
            cached_input_tokens=um.get("cachedContentTokenCount"),
            reasoning_tokens=um.get("thoughtsTokenCount"),
            reported=bool(um),
        )
        if (body.get("promptFeedback") or {}).get("blockReason"):
            return GenResult("", usage, "blocked", model)
        cands = body.get("candidates") or []
        if not cands:
            return GenResult("", usage, "other", model)
        cand = cands[0]
        fr = str(cand.get("finishReason") or "STOP")
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text") or "") for p in parts if not p.get("thought"))
        if fr in _BLOCKED:
            return GenResult("", usage, "blocked", model)
        if fr == "MAX_TOKENS":
            return GenResult(text, usage, "length", model)
        if fr not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
            return GenResult(text, usage, "other", model)
        return GenResult(text, usage, "stop", model)
