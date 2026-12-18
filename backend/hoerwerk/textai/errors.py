"""Einheitliche Fehler der Text-KI-Anbieter mit Fehlerart, Abhilfe und Wiederholbarkeit.

Fremde Fehlertexte werden nie ungeprüft übernommen: Anbieterantworten können Teile der Anfrage
(also Projekttexte) oder Schlüsselfragmente enthalten. Nach außen gehen nur feste deutsche Meldungen.
"""

from __future__ import annotations

import re
from typing import Literal

from ..errors import UserFacingError

# Typische Schlüsselformen (Bearer-Token, sk-…, Google-Schlüssel, key=…) – auch unbekannte entfernen
_SECRET_PATTERNS = (
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{6,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{6,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{10,}"),
    re.compile(r"(?i)(api[_-]?key|key|token)=[^&\s]+"),
)

ErrorKind = Literal[
    "connection",  # nicht erreichbar (vor dem Senden)
    "timeout_unclear",  # Zeitüberschreitung nach dem Senden – Ausgang unklar
    "auth",  # Schlüssel falsch/abgelaufen
    "permission",  # Schlüssel gültig, aber keine Berechtigung (Modell/Region/Organisation)
    "model_missing",  # Modell unbekannt bzw. nicht installiert
    "context_too_large",  # Anfrage passt nicht ins Kontextfenster
    "rate_limited",  # Ratenlimit (vorübergehend)
    "quota_exhausted",  # Guthaben/Kontingent erschöpft
    "server",  # Serverfehler/Überlastung beim Anbieter
    "blocked",  # Inhalt abgelehnt/gesperrt (Sicherheitsfilter, Ablehnung)
    "invalid_output",  # Antwort ungültig (kein/fehlerhaftes JSON, Schema/Regeln verletzt)
    "output_limit",  # Ausgabelimit erreicht, Antwort abgeschnitten
    "capability",  # Modell/Anbieter kann die geforderte Funktion nicht
    "key_missing",  # kein Schlüssel hinterlegt bzw. nicht entschlüsselbar
    "target_forbidden",  # Zieladresse nicht erlaubt
    "not_allowed",  # Freigabe/Cloud-Sperre/Datenumfang verbieten die Anfrage
    "budget",  # Projektlimit würde überschritten / Preis unbekannt
    "disabled",  # Verbindung deaktiviert oder gelöscht
    "consent_required",  # externe Übertragung ohne gültige Freigabe
]

# Bei diesen Fehlern darf ein ausdrücklich erlaubter lokaler Ersatz einspringen
# (technische Nichtverfügbarkeit).
FALLBACK_KINDS: frozenset[str] = frozenset({"connection", "server", "rate_limited", "model_missing"})
# Nur diese werden (begrenzt, mit Wartezeit) automatisch wiederholt
RETRYABLE_KINDS: frozenset[str] = frozenset({"connection", "server", "rate_limited"})

REMEDY: dict[str, str] = {
    "auth": "schluessel_ersetzen",
    "key_missing": "schluessel_ersetzen",
    "permission": "modell_wechseln",
    "model_missing": "modell_wechseln",
    "capability": "modell_wechseln",
    "context_too_large": "modell_wechseln",
    "output_limit": "modell_wechseln",
    "invalid_output": "modell_wechseln",
    "connection": "lokal_fortsetzen",
    "server": "lokal_fortsetzen",
    "rate_limited": "spaeter_erneut",
    "quota_exhausted": "lokal_fortsetzen",
    "blocked": "lokal_fortsetzen",
    "timeout_unclear": "verbrauch_klaeren",
    "budget": "budget_pruefen",
    "not_allowed": "freigabe_pruefen",
    "target_forbidden": "verbindung_pruefen",
    "disabled": "verbindung_pruefen",
    "consent_required": "freigabe_pruefen",
}


class ProviderError(UserFacingError):
    def __init__(
        self,
        kind: ErrorKind,
        message: str,
        hint: str | None = None,
        *,
        retry_after: float | None = None,
        status_code: int = 502,
        sent: bool = False,
    ) -> None:
        super().__init__(message, hint, status_code)
        self.kind: ErrorKind = kind
        self.retry_after = retry_after
        # True, wenn die Anfrage den Anbieter erreicht haben kann (Kosten möglich)
        self.sent = sent

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE_KINDS

    @property
    def remedy(self) -> str | None:
        return REMEDY.get(self.kind)


def sanitize(text: str, secrets: list[str] | None = None, limit: int = 200) -> str:
    """Kürzt fremde Texte und entfernt bekannte Geheimnisse (für Diagnose, nie für Inhalte)."""
    out = text or ""
    for s in secrets or []:
        if s and len(s) >= 4:
            out = out.replace(s, "•••")
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("•••", out)
    return out[:limit]
