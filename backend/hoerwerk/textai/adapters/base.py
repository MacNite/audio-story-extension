"""Gemeinsame Basis der Anbieter-Adapter: HTTP über den Zielschutz, einheitliche Fehler, kein Klartext-Echo.

Adapter wiederholen nichts selbst (keine versteckten SDK-Wiederholungen). Wiederholungen entscheidet der
Strukturlauf (``structured.py``) – nur bei geeigneten, vorübergehenden Fehlern und mit neuer Versuchs-ID.
"""

from __future__ import annotations

import email.utils
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

import httpx

from ..errors import ProviderError
from ..netguard import Policy, build_client
from ..types import KIND_LABEL, CheckResult, GenRequest, GenResult, ModelInfo, ProviderCapabilities

log = logging.getLogger(__name__)

# Wird unmittelbar vor dem Senden mit der fertig serialisierten Anfrage aufgerufen (Datenschutzprüfung)
Inspect = Callable[[httpx.Request], None]

_CONTEXT_MARKERS = (
    "context_length_exceeded",
    "context length",
    "context window",
    "prompt is too long",
    "too many tokens",
    "maximum context",
    "exceeds the maximum number of tokens",
    "input token count",
)


@dataclass
class Connection:
    """Alles, was ein Adapter für eine Verbindung braucht. Der Schlüssel liegt nur im Speicher."""

    kind: str
    policy: Policy
    api_key: str | None = field(default=None, repr=False)
    options: dict[str, Any] = field(default_factory=dict)
    transport: httpx.BaseTransport | None = None  # nur Tests
    timeout: float = 600.0
    label: str = ""


def parse_retry_after(headers: httpx.Headers) -> float | None:
    ms = headers.get("retry-after-ms")
    if ms:
        try:
            return max(0.0, float(ms) / 1000)
        except ValueError:
            pass
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        try:
            dt = email.utils.parsedate_to_datetime(raw)
            return max(0.0, dt.timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def _error_fields(resp: httpx.Response) -> tuple[str, str]:
    """(Code/Typ, Text) aus der Fehlerantwort – nur zur Einordnung, nie zur Anzeige."""
    try:
        body = resp.json()
    except ValueError:
        return "", resp.text[:2000].lower()
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, str):
        return "", err.lower()
    if isinstance(err, dict):
        code = str(err.get("code") or err.get("type") or err.get("status") or "")
        msg = str(err.get("message") or "")
        details = json.dumps(err.get("details") or "", ensure_ascii=False)[:1000]
        return code.lower(), f"{msg} {details}".lower()
    return "", json.dumps(body, ensure_ascii=False)[:2000].lower()


class Adapter:
    kind: ClassVar[str]
    caps: ClassVar[ProviderCapabilities]

    def __init__(self, conn: Connection) -> None:
        self.conn = conn
        self._models_cache: list[ModelInfo] | None = None

    # ------------------------------------------------------------------
    @property
    def label(self) -> str:
        return self.conn.label or KIND_LABEL.get(self.kind, self.kind)

    def _auth_headers(self) -> dict[str, str]:
        return {}

    def _require_key(self) -> str:
        if not self.conn.api_key:
            raise ProviderError(
                "key_missing",
                f"{self.label}: Kein API-Schlüssel verfügbar.",
                "Einrichtung → KI-Anbieter → Schlüssel hinterlegen "
                "(Secret-Datei oder verschlüsselte Eingabe).",
                status_code=409,
            )
        return self.conn.api_key

    def client(self, timeout: float | None = None) -> httpx.Client:
        return build_client(self.conn.policy, timeout=timeout, transport=self.conn.transport)

    def send(
        self,
        client: httpx.Client,
        request: httpx.Request,
        *,
        inspect: Inspect | None = None,
        generation: bool = False,
    ) -> httpx.Response:
        if inspect is not None:
            inspect(request)
        try:
            resp = client.send(request)
        except ProviderError:
            raise
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise ProviderError(
                "connection",
                f"{self.label} ist nicht erreichbar.",
                "Netzwerk, Adresse und Dienst prüfen (Einrichtung → „Verbindung testen“).",
                status_code=503,
            ) from exc
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError, httpx.ReadError) as exc:
            if generation:
                raise ProviderError(
                    "timeout_unclear",
                    f"{self.label}: Zeitüberschreitung nach dem Senden – ob die Anfrage verarbeitet und "
                    "berechnet wurde, ist unklar.",
                    "Verbrauch in der Übersicht klären, danach bewusst erneut starten.",
                    status_code=504,
                    sent=True,
                ) from exc
            raise ProviderError(
                "connection", f"{self.label} antwortet nicht.", "Später erneut versuchen.", status_code=503
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                "connection", f"{self.label}: Verbindungsfehler.", "Netzwerk prüfen.", status_code=503
            ) from exc
        if resp.is_redirect:
            raise ProviderError(
                "target_forbidden",
                f"{self.label}: Weiterleitungen werden nicht verfolgt.",
                "Die Basisadresse muss direkt auf die API zeigen.",
                status_code=502,
                sent=generation,
            )
        if resp.status_code >= 400:
            raise self.map_error(resp, sent=generation)
        return resp

    def map_error(self, resp: httpx.Response, *, sent: bool = False) -> ProviderError:
        code, text = _error_fields(resp)
        st = resp.status_code
        ra = parse_retry_after(resp.headers)
        lab = self.label
        log.info("Text-KI-Fehler: anbieter=%s status=%s code=%s", self.kind, st, code[:40])

        def err(kind: str, msg: str, hint: str, status: int = 502) -> ProviderError:
            # Bei Statusfehlern wurde die Anfrage abgelehnt, ist also nicht abrechnungsrelevant gelaufen
            return ProviderError(kind, msg, hint, retry_after=ra, status_code=status)  # type: ignore[arg-type]

        if any(m in text or m in code for m in _CONTEXT_MARKERS) or st == 413:
            return err(
                "context_too_large",
                f"{lab}: Die Anfrage ist zu groß für das Kontextfenster des Modells.",
                "Kontextgrenze im Profil verringern, ein Modell mit größerem Kontext wählen "
                "oder Vorlage kürzen.",
                400,
            )
        if st == 401 or "api_key_invalid" in text or "api key not valid" in text:
            return err("auth", f"{lab}: Der API-Schlüssel wurde abgelehnt.", "Schlüssel ersetzen.", 502)
        if st == 402 or code in ("insufficient_quota", "billing_error") or "credit balance" in text:
            return err(
                "quota_exhausted",
                f"{lab}: Guthaben oder Kontingent ist erschöpft.",
                "Abrechnung beim Anbieter prüfen oder lokal fortsetzen.",
            )
        if st == 403:
            return err(
                "permission",
                f"{lab}: Keine Berechtigung für dieses Modell bzw. diese Funktion.",
                "Modell wechseln oder Berechtigungen im Anbieterkonto prüfen.",
            )
        if st == 404:
            return err(
                "model_missing",
                f"{lab}: Modell oder Endpunkt nicht gefunden.",
                "Modell wechseln bzw. Modellliste neu abrufen.",
            )
        if st == 429:
            if "quota" in code or "billing" in text or "exceeded your current quota" in text:
                return err(
                    "quota_exhausted",
                    f"{lab}: Kontingent erschöpft.",
                    "Abrechnung bzw. Kontingent beim Anbieter prüfen oder lokal fortsetzen.",
                )
            return err("rate_limited", f"{lab}: Ratenlimit erreicht.", "Später erneut versuchen.", 429)
        if st >= 500:
            return err(
                "server",
                f"{lab}: Der Dienst ist gestört oder überlastet (HTTP {st}).",
                "Später erneut versuchen oder lokal fortsetzen.",
                503,
            )
        if st in (400, 422):
            if "safety" in text or "content_filter" in code or "blocked" in text:
                return err(
                    "blocked", f"{lab}: Die Anfrage wurde vom Anbieter blockiert.", "Lokal fortsetzen."
                )
            return err(
                "capability",
                f"{lab}: Die Anfrage wurde als ungültig abgelehnt (HTTP {st}).",
                "Ein Modell mit strukturierter Ausgabe wählen oder die erweiterten Optionen prüfen.",
                400,
            )
        return err("server", f"{lab}: Unerwartete Antwort (HTTP {st}).", "Später erneut versuchen.")

    def json_body(self, resp: httpx.Response) -> dict[str, Any]:
        try:
            body = resp.json()
        except ValueError as exc:
            raise ProviderError(
                "invalid_output", f"{self.label}: Antwort ist kein JSON.", "Später erneut versuchen."
            ) from exc
        if not isinstance(body, dict):
            raise ProviderError("invalid_output", f"{self.label}: Unerwartete Antwort.", None)
        return body

    # ------------------------------------------------------------------
    # Schnittstelle
    # ------------------------------------------------------------------
    def check(self) -> CheckResult:
        """Verbindungstest ohne kostenpflichtige Generierung (Modellliste bzw. Version)."""
        try:
            models = self.list_models()
        except ProviderError as exc:
            return CheckResult(False, exc.message, exc.hint, error_kind=exc.kind)
        return CheckResult(
            True, f"{self.label}: Verbindung erfolgreich.", None, models_available=bool(models)
        )

    def list_models(self) -> list[ModelInfo]:
        raise NotImplementedError

    def model_info(self, model: str) -> ModelInfo | None:
        if self._models_cache is None:
            try:
                self._models_cache = self.list_models()
            except ProviderError:
                self._models_cache = []
        return next((m for m in self._models_cache if m.id == model), None)

    def generate(self, req: GenRequest, model: str, *, inspect: Inspect | None = None) -> GenResult:
        raise NotImplementedError

    def pull(self, model: str, progress: Callable[[float, str], None] | None = None) -> None:
        raise ProviderError("capability", f"{self.label}: Modelle können hier nicht geladen werden.", None)
