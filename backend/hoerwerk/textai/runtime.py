"""Ausführung im Worker: feste Auswahl je Auftrag, Prüfungen vor jeder Einzelanfrage, lokaler Ersatz.

Vor jeder einzelnen Anfrage werden Pause/Abbruch, Verbindung (aktiv, gleiche Revision), Betriebsart,
Datenumfang, Freigabe, Quellenstand und Budget geprüft – auch nach Neustart, Wiederholung oder Fortsetzung.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from ..db import session_scope
from ..errors import UserFacingError
from ..models import TextAIConsent, TextAIProfile
from . import costs
from .catalog import DATA_SCOPES, TASKS
from .errors import FALLBACK_KINDS, ProviderError
from .inputs import build_guard
from .privacy import PayloadGuard
from .store import (
    DEFAULT_REASONING_RESERVE,
    adapter_for,
    data_scope,
    external_allowed,
    profile_locality,
    profile_target,
)
from .structured import AttemptInfo, Hooks, TextClient
from .types import GenResult

log = logging.getLogger(__name__)
T = TypeVar("T")

TEXTAI_PARAM = "_textai"


def selection(params: dict[str, Any], task: str) -> dict[str, Any]:
    sel = ((params or {}).get(TEXTAI_PARAM) or {}).get("selection", {}).get(task)
    if not sel:
        raise UserFacingError(
            "Dieser Auftrag hat keine gültige Text-KI-Auswahl (z. B. vor dem Update angelegt).",
            "Starte den Schritt erneut – dann gilt die aktuelle Zuordnung.",
            409,
        )
    return dict(sel)


def consent_id(params: dict[str, Any], task: str) -> str | None:
    return ((params or {}).get(TEXTAI_PARAM) or {}).get("consents", {}).get(task)


def _disabled() -> ProviderError:
    return ProviderError(
        "disabled",
        "Die Verbindung wurde deaktiviert, gelöscht oder geändert – dieser Auftrag sendet nichts mehr.",
        "Schritt neu starten: Dann gilt die aktuelle Zuordnung (bei externen Zielen mit neuer Freigabe).",
        status_code=409,
    )


def _not_allowed(msg: str, hint: str) -> ProviderError:
    return ProviderError("not_allowed", msg, hint, status_code=409)


class JobHooks(Hooks):
    def __init__(
        self,
        run: TaskRun,
        *,
        profile_id: str,
        revision: int,
        locality: str,
        consent: str | None,
        guard: PayloadGuard | None,
        profile_name: str,
        kind: str,
    ) -> None:
        self.run = run
        self.profile_id = profile_id
        self.revision = revision
        self.locality = locality
        self.consent = consent
        self.guard = guard
        self.profile_name = profile_name
        self.kind = kind

    def _key(self, info: AttemptInfo) -> str:
        return f"{self.run.job_id or '-'}:{self.run.task}:{info.key}"[:110]

    def before_send(self, info: AttemptInfo) -> str | None:
        if self.run.check is not None:
            self.run.check()
        with session_scope() as db:
            p = db.get(TextAIProfile, self.profile_id)
            if p is None or not p.enabled or p.revision != self.revision:
                raise _disabled()
            if self.locality != "external":
                return None
            tgt = profile_target(p)
            if tgt is None or tgt[1] != self.run.sel.get("target_fp"):
                raise _disabled()
            if not external_allowed(db):
                raise _not_allowed(
                    "Betriebsart „Nur lokal“ – es werden keine weiteren Daten übertragen.",
                    "Betriebsart ändern oder lokal fortsetzen.",
                )
            pid = self.run.project_id
            if DATA_SCOPES[data_scope(db, pid)][0] < TASKS[self.run.task].level:
                raise _not_allowed(
                    "Der Datenumfang des Projekts erlaubt diese Übertragung nicht mehr.",
                    "KI-Einstellungen des Projekts prüfen oder lokal fortsetzen.",
                )
            c = db.get(TextAIConsent, self.consent) if self.consent else None
            sel = self.run.sel
            if (
                c is None
                or c.revoked_at is not None
                or (c.scope == "job" and c.job_id not in (None, self.run.job_id))
                or c.profile_id != self.profile_id
                or c.profile_revision != self.revision
                or c.target_fp != sel.get("target_fp")
                or c.model != sel.get("model")
            ):
                raise _not_allowed(
                    "Die Freigabe für diese Übertragung wurde widerrufen oder passt nicht mehr – "
                    "es wurde nichts weiter gesendet. Bereits übertragene Inhalte können "
                    "nicht zurückgeholt werden.",
                    "Übertragungsvorschau erneut öffnen und neu freigeben oder lokal fortsetzen.",
                )
            from .plan import task_source_fp  # zyklenfrei

            if task_source_fp(db, pid, self.run.task) != c.source_fp:
                raise _not_allowed(
                    "Neues oder geändertes Material außerhalb der Freigabe – der Auftrag wurde angehalten.",
                    "Übertragungsvorschau erneut öffnen, prüfen und neu freigeben.",
                )
            _row, cached = costs.reserve(
                db,
                attempt_key=self._key(info),
                project_id=pid,
                job_id=self.run.job_id,
                task=self.run.task,
                profile_id=self.profile_id,
                profile_name=self.profile_name,
                kind=self.kind,
                model=info.model,
                est_input=info.est_input_tokens,
                max_output=info.max_output_tokens,
            )
            return cached

    def inspect(self, request: Any) -> None:
        if self.guard is not None:
            self.guard.check(request)

    def after_send(self, info: AttemptInfo, result: GenResult | None, error: ProviderError | None) -> None:
        with session_scope() as db:
            if self.locality != "external":
                if result is not None:
                    costs.record_local(
                        db,
                        attempt_key=self._key(info),
                        project_id=self.run.project_id,
                        job_id=self.run.job_id,
                        task=self.run.task,
                        profile_id=self.profile_id,
                        profile_name=self.profile_name,
                        kind=self.kind,
                        model=info.model,
                        usage=result.usage,
                    )
                return
            if result is not None:
                costs.settle(
                    db, self._key(info), result.usage, result.text if result.finish == "stop" else None
                )
            elif error is not None:
                unclear = error.kind == "timeout_unclear"
                costs.fail(db, self._key(info), unclear=unclear, note=f"Fehler: {error.kind}")

    def sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.run.check is not None:
                self.run.check()
            time.sleep(min(1.0, max(0.0, end - time.monotonic())))


@dataclass
class Used:
    profile_name: str
    kind: str
    model: str
    locality: str


class TaskRun:
    """Eine Teilaufgabe eines Auftrags (z. B. „Kapitel analysieren“) mit fester Auswahl und optionalem
    lokalen Ersatz bei technischer Nichtverfügbarkeit."""

    def __init__(
        self,
        task: str,
        *,
        project_id: str,
        job_id: str | None,
        params: dict[str, Any],
        check: Callable[[], None] | None = None,
        on_switch: Callable[[str], None] | None = None,
    ) -> None:
        self.task = task
        self.project_id = project_id
        self.job_id = job_id
        self.check = check
        self.on_switch = on_switch
        self.sel = selection(params, task)
        self.consent = consent_id(params, task)
        self._primary: TextClient | None = None
        self._fallback: TextClient | None = None
        self.active: str = "primary"
        self.fallback_info: dict[str, Any] | None = None
        self.used: Used | None = None

    def _build(self, profile_id: str, revision: int, model: str, *, primary: bool) -> TextClient:
        with session_scope() as db:
            p = db.get(TextAIProfile, profile_id)
            if p is None or not p.enabled or p.revision != revision:
                raise _disabled()
            locality = profile_locality(p)
            if not primary and locality != "local":
                raise _disabled()
            adapter = adapter_for(db, p)
            guard = None
            if locality == "external":
                guard = build_guard(
                    db, self.project_id, level=TASKS[self.task].level, auth_key=adapter.conn.api_key
                )
            opts = dict(p.options or {})
            ctx_tokens, kind, name = int(p.context_tokens or 8192), p.kind, p.name
        if kind == "ollama":
            info = adapter.model_info(model)
            if info is None:
                raise ProviderError(
                    "model_missing",
                    f"Das Modell {model} ist in Ollama nicht installiert.",
                    "Einrichtung → KI-Anbieter → „Modell herunterladen“ oder Modell wechseln.",
                )
            if info.context_tokens:
                ctx_tokens = min(ctx_tokens, info.context_tokens)
        hooks = JobHooks(
            self,
            profile_id=profile_id,
            revision=revision,
            locality=locality,
            consent=self.consent if primary else None,
            guard=guard,
            profile_name=name,
            kind=kind,
        )
        client = TextClient(
            adapter,
            model,
            num_ctx=ctx_tokens,
            hooks=hooks,
            send_num_ctx=kind == "ollama",
            reasoning_reserve=int(opts.get("reasoning_reserve", DEFAULT_REASONING_RESERVE.get(kind, 0))),
        )
        client.used = Used(name, kind, model, locality)  # type: ignore[attr-defined]
        return client

    def client(self) -> TextClient:
        if self.active == "fallback" and self._fallback is not None:
            return self._fallback
        if self._primary is None:
            self._primary = self._build(
                self.sel["profile_id"], int(self.sel["revision"]), self.sel["model"], primary=True
            )
        return self._primary

    def call(self, fn: Callable[[TextClient], T]) -> T:
        """Führt eine Arbeitseinheit aus; bei technischer Nichtverfügbarkeit ggf. mit dem lokalen Ersatz."""
        try:
            c = self.client()
            res = fn(c)
            self.used = c.used  # type: ignore[attr-defined]
            return res
        except ProviderError as exc:
            fb = self.sel.get("fallback")
            if self.active == "fallback" or not fb or exc.kind not in FALLBACK_KINDS:
                raise
            log.info("Text-KI: Wechsel auf lokalen Ersatz (%s) für %s", exc.kind, self.task)
            self._fallback = self._build(fb["profile_id"], int(fb["revision"]), fb["model"], primary=False)
            self.active = "fallback"
            self.fallback_info = {
                "reason": exc.kind,
                "from": f"{self.sel.get('profile_name')} · {self.sel.get('model')}",
                "to": f"{fb.get('profile_name')} · {fb['model']}",
            }
            if self.on_switch:
                self.on_switch(f"Lokaler Ersatz aktiv: {self.fallback_info['to']}")
            res = fn(self._fallback)
            self.used = self._fallback.used  # type: ignore[attr-defined]
            return res

    def summary(self) -> dict[str, Any]:
        u = self.used
        return {
            "task": self.task,
            "selected": {
                "profile_name": self.sel.get("profile_name"),
                "kind": self.sel.get("kind"),
                "model": self.sel.get("model"),
                "locality": self.sel.get("locality"),
            },
            "used": None
            if u is None
            else {"profile_name": u.profile_name, "kind": u.kind, "model": u.model, "locality": u.locality},
            "fallback": self.fallback_info,
        }
