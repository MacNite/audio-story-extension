"""Gemeinsame Typen der Geräuschanbieter."""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from ..errors import UserFacingError

ProviderName = Literal["local", "freesound", "openverse"]
PROVIDERS: tuple[str, ...] = ("local", "freesound", "openverse")
ONLINE_PROVIDERS: tuple[str, ...] = ("freesound", "openverse")
PROVIDER_LABEL = {"local": "Lokale Bibliothek", "freesound": "Freesound", "openverse": "Openverse"}

ErrorKind = Literal[
    "not_configured",  # kein Schlüssel / nicht eingerichtet
    "disabled",  # von der Administration abgeschaltet
    "offline",  # globale Offline-Konfiguration oder Modus „Nur lokal“
    "not_allowed",  # Benutzer- oder Projektfreigabe fehlt
    "rate_limited",  # Ratenlimit (eigene Grenze oder HTTP 429)
    "unreachable",  # Verbindung/Serverfehler
    "auth",  # Schlüssel/Token abgelehnt
    "invalid_response",  # Antwort nicht im erwarteten Format
    "forbidden_target",  # Download-Ziel nicht erlaubt (SSRF-Schutz)
    "too_large",  # Größen- oder Zeitlimit überschritten
    "invalid_audio",  # keine gültige/zu lange Audiodatei
    "download_failed",  # Download fehlgeschlagen
    "license",  # Lizenz nicht zulässig
]

# Fallback auf den nächsten Anbieter bei diesen Fehlern (technisch/organisatorisch nicht verfügbar)
FALLBACK_KINDS = frozenset(
    {
        "not_configured",
        "disabled",
        "rate_limited",
        "unreachable",
        "auth",
        "invalid_response",
        "download_failed",
    }
)

FALLBACK_REASON = {
    "not_configured": "kein API-Schlüssel eingerichtet",
    "disabled": "von der Administration abgeschaltet",
    "rate_limited": "Ratenlimit erreicht",
    "unreachable": "nicht erreichbar",
    "auth": "Schlüssel abgelehnt",
    "invalid_response": "ungültige Antwort",
    "download_failed": "Download fehlgeschlagen",
    "no_results": "keine passenden Treffer",
    "license": "Lizenz passt nicht zur Projektrichtlinie",
}


class SoundProviderError(UserFacingError):
    def __init__(
        self,
        kind: ErrorKind,
        message: str,
        hint: str | None = None,
        *,
        provider: str = "",
        retry_after: float | None = None,
        status_code: int = 502,
    ) -> None:
        super().__init__(message, hint, status_code)
        self.kind: ErrorKind = kind
        self.provider = provider
        self.retry_after = retry_after

    @property
    def fallback(self) -> bool:
        return self.kind in FALLBACK_KINDS


_TAG_RE = re.compile(r"<[^>]{0,200}>")
_WS_RE = re.compile(r"\s+")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: Any, limit: int) -> str:
    """Externe Metadaten sind nicht vertrauenswürdig: nur Klartext, ohne Markup, gekürzt."""
    if not isinstance(value, str | int | float):
        return ""
    text = html.unescape(_TAG_RE.sub(" ", str(value)))
    text = _CTRL_RE.sub("", text)
    return _WS_RE.sub(" ", text).strip()[:limit]


def clean_tags(values: Any, limit: int = 30) -> list[str]:
    out: list[str] = []
    if not isinstance(values, list):
        return out
    for v in values:
        name = v.get("name") if isinstance(v, dict) else v
        t = clean_text(name, 40).lower()
        if t and t not in out:
            out.append(t)
        if len(out) >= limit:
            break
    return out


@dataclass
class SoundHit:
    """Ein Suchtreffer (Metadaten). Download- und Vorschau-URLs stammen immer aus der Anbieterantwort
    und werden vor jeder Verbindung erneut gegen die Freigabeliste geprüft."""

    provider: str
    item_id: str
    title: str
    author: str = ""
    author_url: str = ""
    source_url: str = ""
    description: str = ""
    license_code: str = "unknown"
    license_version: str = ""
    license_url: str = ""
    tags: list[str] = field(default_factory=list)
    category: str = ""
    duration_s: float = 0.0
    channels: int = 0
    sample_rate: int = 0
    format: str = ""
    filesize: int = 0
    preview_url: str = ""
    download_url: str = ""
    original_needs_oauth: bool = False
    upstream_source: str = ""
    rating: float | None = None
    downloads: int | None = None
    dedupe_key: str = ""
    library_id: str | None = None  # bereits lokal vorhanden

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SoundHit:
        known = {k: data[k] for k in cls.__dataclass_fields__ if k in data}
        return cls(**known)

    def public(self) -> dict[str, Any]:
        """Für den Browser: ohne externe URLs zum direkten Abruf (Vorschau läuft über den Server)."""
        d = self.to_dict()
        d.pop("preview_url", None)
        d.pop("download_url", None)
        return d


@dataclass
class SearchQuery:
    text: str
    event_type: str = "effect"
    min_duration: float | None = None
    max_duration: float | None = None
    licenses: list[str] = field(default_factory=list)
    limit: int = 15


@dataclass
class Downloaded:
    path: Any  # Path
    quality: str  # original|preview
    ext: str
