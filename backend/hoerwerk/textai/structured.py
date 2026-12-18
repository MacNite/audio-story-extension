"""Anbieterunabhängige strukturierte Anfragen (``TextClient``).

Implementiert die von ``services.writing`` genutzte Schnittstelle (``num_ctx`` und ``chat_json``):

* Anfrage passt samt Schema, Verlauf und Antwortreserve ins Kontextfenster – sonst klarer Fehler.
* Antwort wird immer mit dem ursprünglichen Pydantic-Modell und den Fachregeln geprüft; ungültige Antworten
  werden nie gespeichert, sondern gezielt korrigiert (neue Anfrage, neue Versuchs-ID).
* Ablehnung, Sperre und Ausgabelimit werden nicht wiederholt (kein Umgehen von Ablehnungen).
* Vorübergehende Fehler (Verbindung, Server, Ratenlimit) werden begrenzt mit Wartezeit wiederholt.
* ``Hooks`` prüfen vor jeder einzelnen Anfrage Pause/Abbruch, Freigabe, Budget und den tatsächlich
  serialisierten Inhalt.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from ..config import get_settings
from ..engines.llm_ollama import DATA_GUARD, estimate_tokens
from .adapters.base import Adapter
from .errors import ProviderError
from .types import GenRequest, GenResult, Message, Usage

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)


@dataclass
class AttemptInfo:
    key: str  # stabil je Anfrageinhalt, Korrekturrunde und Wiederholung
    schema_name: str
    est_input_tokens: int
    max_output_tokens: int
    round: int
    try_no: int
    model: str


class Hooks:
    """Standard: keine Prüfungen (z. B. Werkzeuge). Aufträge nutzen ``runtime.JobHooks``."""

    def before_send(self, info: AttemptInfo) -> str | None:
        """Darf abbrechen (Exception). Gibt ein bereits gültiges, gespeichertes Ergebnis zurück oder None."""
        return None

    def inspect(self, request: Any) -> None:
        """Prüft die fertig serialisierte HTTP-Anfrage unmittelbar vor dem Senden."""

    def after_send(self, info: AttemptInfo, result: GenResult | None, error: ProviderError | None) -> None:
        pass

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def _msgs_tokens(system: str, messages: list[Message]) -> int:
    return estimate_tokens(system) + 8 + sum(estimate_tokens(m.content) + 8 for m in messages)


def strip_fences(text: str) -> str:
    m = _FENCE.match(text or "")
    return m.group(1) if m else (text or "").strip()


class TextClient:
    def __init__(
        self,
        adapter: Adapter,
        model: str,
        *,
        num_ctx: int,
        hooks: Hooks | None = None,
        send_num_ctx: bool = False,
        send_sampling: bool = True,
        reasoning_reserve: int = 0,
        transient_retries: int | None = None,
    ) -> None:
        s = get_settings()
        self.adapter = adapter
        self.model = model
        self.num_ctx = int(num_ctx)
        self.hooks = hooks or Hooks()
        self.send_num_ctx = send_num_ctx
        self.send_sampling = send_sampling
        self.reasoning_reserve = max(0, int(reasoning_reserve))
        self.transient_retries = s.textai_max_retries if transient_retries is None else transient_retries
        self.max_wait = float(s.textai_retry_max_wait_seconds)
        self.last_usage: list[Usage] = []
        self.requests = 0

    # ------------------------------------------------------------------
    def _fit(self, system: str, messages: list[Message], reserve: int) -> list[Message]:
        if _msgs_tokens(system, messages) + reserve <= self.num_ctx:
            return messages
        base, history = messages[:1], messages[1:]
        trimmed = [*base, *history[-1:]] if history else base
        if _msgs_tokens(system, trimmed) + reserve <= self.num_ctx:
            return trimmed
        need = _msgs_tokens(system, base) + reserve
        raise ProviderError(
            "context_too_large",
            f"Die Anfrage ist zu groß für das Kontextfenster des Textmodells (ca. {need} von "
            f"{self.num_ctx} Tokens).",
            "Kontextgrenze im Profil erhöhen, ein Modell mit größerem Kontext wählen oder Vorlage, "
            "Serienbibel bzw. Zielwortzahl kürzen.",
            status_code=400,
        )

    def _key(self, system: str, messages: list[Message], schema_name: str, rnd: int) -> str:
        raw = json.dumps(
            [
                self.adapter.kind,
                self.model,
                system,
                [(m.role, m.content) for m in messages],
                schema_name,
                rnd,
            ],
            ensure_ascii=False,
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:24]

    def _send(self, req: GenRequest, base_key: str, rnd: int) -> GenResult:
        est = _msgs_tokens(req.system, req.messages) + estimate_tokens(json.dumps(req.schema))
        for t in range(self.transient_retries + 1):
            info = AttemptInfo(
                key=f"{base_key}:{t}",
                schema_name=req.schema_name,
                est_input_tokens=est,
                max_output_tokens=req.max_output_tokens,
                round=rnd,
                try_no=t,
                model=self.model,
            )
            cached = self.hooks.before_send(info)
            if cached is not None:
                return GenResult(cached, Usage(), "stop", self.model)
            try:
                self.requests += 1
                res = self.adapter.generate(req, self.model, inspect=self.hooks.inspect)
            except ProviderError as exc:
                self.hooks.after_send(info, None, exc)
                if exc.retryable and t < self.transient_retries:
                    wait = exc.retry_after if exc.retry_after is not None else 2.0 * (2**t)
                    if wait > self.max_wait:
                        raise
                    log.info("Text-KI: vorübergehender Fehler (%s), neuer Versuch in %.0fs", exc.kind, wait)
                    self.hooks.sleep(wait)
                    continue
                raise
            self.last_usage.append(res.usage)
            self.hooks.after_send(info, res, None)
            return res
        raise AssertionError("unreachable")

    def chat_json(
        self,
        system: str,
        user: str,
        schema: type[T],
        *,
        validate: Callable[[T], list[str]] | None = None,
        temperature: float | None = None,
        seed: int | None = None,
        max_retries: int | None = None,
        output_reserve: int = 1500,
    ) -> T:
        s = get_settings()
        retries = s.llm_max_retries if max_retries is None else max_retries
        sys_full = f"{system}\n\n{DATA_GUARD}\nAntworte ausschließlich mit JSON gemäß Schema."
        messages: list[Message] = [Message("user", user)]
        json_schema = schema.model_json_schema()
        schema_name = str(json_schema.get("title") or schema.__name__)
        schema_tokens = estimate_tokens(json.dumps(json_schema, ensure_ascii=False))
        last_problem = ""
        temp = s.llm_temperature if temperature is None else temperature
        for rnd in range(retries + 1):
            messages = self._fit(sys_full, messages, schema_tokens + output_reserve)
            req = GenRequest(
                system=sys_full,
                messages=list(messages),
                schema_name=schema_name,
                schema=json_schema,
                max_output_tokens=output_reserve + self.reasoning_reserve,
                temperature=temp if self.send_sampling else None,
                seed=seed if self.send_sampling else None,
                num_ctx=self.num_ctx if self.send_num_ctx else None,
            )
            res = self._send(req, self._key(sys_full, messages, schema_name, rnd), rnd)
            if res.finish in ("refusal", "blocked"):
                raise ProviderError(
                    "blocked",
                    f"{self.adapter.label}: Das Modell hat die Anfrage abgelehnt "
                    "bzw. der Inhalt wurde gesperrt.",
                    "Lokal fortsetzen oder den Text prüfen. Eine Ablehnung wird nicht automatisch umgangen.",
                    sent=True,
                )
            if res.finish == "length":
                raise ProviderError(
                    "output_limit",
                    "Die Antwort des Textmodells wurde am Ausgabelimit abgeschnitten.",
                    "Kontextgrenze bzw. Ausgabereserve im Profil erhöhen oder die Zielwortzahl verringern.",
                    sent=True,
                )
            content = strip_fences(res.text)
            problems: list[str]
            parsed: T | None
            if not content:
                parsed, problems = None, ["Leere Antwort"]
            else:
                try:
                    parsed = schema.model_validate_json(content)
                    problems = validate(parsed) if validate else []
                except ValidationError as exc:
                    parsed = None
                    problems = [
                        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:8]
                    ] or ["Ungültiges JSON"]
            if not problems and parsed is not None:
                return parsed
            last_problem = "; ".join(problems)[:600]
            log.info("Ungültige Modellantwort (Runde %d): %d Probleme", rnd + 1, len(problems))
            messages = [
                *messages,
                Message("assistant", content[:4000] or "{}"),
                Message(
                    "user",
                    "Die Antwort war ungültig: "
                    + last_problem
                    + "\nKorrigiere genau diese Punkte und antworte erneut nur mit gültigem JSON.",
                ),
            ]
        raise ProviderError(
            "invalid_output",
            "Das Textmodell hat auch nach Wiederholungen keine gültige Antwort geliefert – "
            "nichts gespeichert.",
            "Erneut versuchen oder ein leistungsfähigeres Modell wählen.",
            sent=True,
        )
