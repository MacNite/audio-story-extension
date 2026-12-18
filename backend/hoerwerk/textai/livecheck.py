"""Manuelle Live-Prüfung eines echten Text-KI-Anbieters (``python -m hoerwerk textai-live-check``).

Nur für den manuellen Workflow ``.github/workflows/textai-live.yml`` bzw. eine bewusste Prüfung durch
Administratoren. Kann Kosten verursachen und läuft daher nur mit ``--ich-bestaetige-kosten``.

* Schlüssel ausschließlich aus dem Server-Slot ``live`` (Datei ``hoerwerk_textai_key_live`` bzw.
  Umgebungsvariable ``HOERWERK_TEXTAI_KEY_LIVE``) – nie als Argument, nie in der Ausgabe.
* Gesendet werden nur erfundene deutsche Beispieldaten (keine Projektdaten), höchstens drei kurze
  Anfragen: Verbindungstest, Modellliste, ein Schema-Test ohne Wiederholung.
* Ausgabe: Status, Fehlerklasse, Token-Zahlen – keine Antworttexte, keine Schlüssel.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from . import secrets as sec
from .adapters import make_adapter
from .adapters.base import Connection
from .errors import ProviderError
from .netguard import resolve_policy
from .probe import (
    SCHEMA_TEST_OUTPUT_TOKENS,
    SCHEMA_TEST_SYSTEM,
    SCHEMA_TEST_TEXT,
    SchemaProbe,
    validate_probe,
)
from .structured import TextClient

LIVE_SLOT = "live"
KINDS = ("openai", "anthropic", "gemini", "openai_compat")
RESERVE = {"openai": 2048, "anthropic": 2048, "gemini": 2048}


def run(
    kind: str,
    model: str,
    base_url: str | None,
    *,
    confirmed: bool,
    timeout: float = 120.0,
    transport: httpx.BaseTransport | None = None,  # nur Tests
) -> int:
    out: dict[str, Any] = {"kind": kind, "model": model, "steps": []}

    def step(name: str, **data: Any) -> None:
        out["steps"].append({"step": name, **data})

    if not confirmed:
        print("Abgebrochen: --ich-bestaetige-kosten fehlt (echte Anfragen können Kosten verursachen).")
        return 2
    if kind not in KINDS:
        print(f"Unbekannter Anbietertyp: {kind}")
        return 2
    key = sec.read_slot(LIVE_SLOT)
    if not key:
        print(
            "Kein Schlüssel im Server-Slot „live“ "
            "(Datei hoerwerk_textai_key_live oder HOERWERK_TEXTAI_KEY_LIVE)."
        )
        return 2
    try:
        policy = resolve_policy(kind, base_url or None)
    except ProviderError as exc:
        fail = {**out, "ok": False, "error_kind": exc.kind, "message": exc.message}
        print(json.dumps(fail, ensure_ascii=False))
        return 1
    out["target"] = policy.target.hostport
    out["locality"] = policy.locality
    adapter = make_adapter(
        Connection(
            kind=kind,
            policy=policy,
            api_key=key,
            options={},
            transport=transport,
            timeout=timeout,
            label="Live-Prüfung",
        )
    )
    ok = True
    t0 = time.monotonic()
    chk = adapter.check()
    step("verbindung", ok=chk.ok, error_kind=chk.error_kind, seconds=round(time.monotonic() - t0, 2))
    ok &= chk.ok
    if chk.ok:
        try:
            models = adapter.list_models()
            step("modelle", ok=True, count=len(models), model_listed=any(m.id == model for m in models))
        except ProviderError as exc:
            step("modelle", ok=False, error_kind=exc.kind)
        client = TextClient(
            adapter,
            model,
            num_ctx=8192,
            send_num_ctx=False,
            transient_retries=0,
            reasoning_reserve=RESERVE.get(kind, 0),
        )
        t0 = time.monotonic()
        try:
            client.chat_json(
                SCHEMA_TEST_SYSTEM,
                SCHEMA_TEST_TEXT,
                SchemaProbe,
                validate=validate_probe,
                temperature=0.2,
                seed=3,
                max_retries=0,
                output_reserve=SCHEMA_TEST_OUTPUT_TOKENS,
            )
            schema_ok, kind_err = True, None
        except ProviderError as exc:
            schema_ok, kind_err = False, exc.kind
        usage = client.last_usage[-1] if client.last_usage else None
        step(
            "schema_test",
            ok=schema_ok,
            error_kind=kind_err,
            requests=client.requests,
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            usage_reported=bool(usage and usage.reported),
            seconds=round(time.monotonic() - t0, 2),
        )
        ok &= schema_ok
    out["ok"] = ok
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1
