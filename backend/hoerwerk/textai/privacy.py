"""Prüfung des tatsächlich serialisierten Anfrageinhalts vor jeder externen Übertragung.

Die Aufgabenlogik verwendet bereits neutrale Quellen-IDs und gibt nur freigegebene Felder weiter. Diese
Prüfung ist die zweite, unabhängige Sicherung: Sie durchsucht URL, Header (außer dem Schlüsselfeld des
Anbieters) und Body nach gesperrten Inhalten – etwa Text aus „nur Stimme“-Quellen, rohen Transkripten (wenn
nur Zusammenfassungen erlaubt sind), Referenztexten, echten Dateinamen, internen Pfaden oder anderen
Schlüsseln. Bei einem Treffer wird nichts gesendet.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import httpx

from .errors import ProviderError

WINDOW = 32
STEP = 16
_AUTH_HEADERS = {"authorization", "x-api-key", "x-goog-api-key"}


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").casefold()
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", t)).strip()


def _strings(obj: Any, out: list[str]) -> None:
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.append(str(k))
            _strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _strings(v, out)


def request_haystack(request: httpx.Request, *, auth_key: str | None) -> tuple[str, str]:
    """(normalisierter Gesamttext, Rohtext) aus URL, Headern (ohne Schlüsselfeld) und Body."""
    parts: list[str] = [str(request.url)]
    raw_parts: list[str] = [str(request.url)]
    for k, v in request.headers.items():
        if k.lower() in _AUTH_HEADERS:
            continue
        parts.append(f"{k} {v}")
        raw_parts.append(v)
    body = request.content or b""
    text = body.decode("utf-8", errors="replace")
    raw_parts.append(text)
    try:
        decoded: list[str] = []
        _strings(json.loads(text), decoded)
        parts.extend(decoded)
        raw_parts.extend(decoded)
    except ValueError:
        parts.append(text)
    return norm(" | ".join(parts)), "\n".join(raw_parts)


def required_hits(category: str, total_windows: int) -> int:
    """Wie viele 32-Zeichen-Ausschnitte eines gesperrten Texts vorkommen müssen.

    Streng (≈ ab 48 zusammenhängenden Zeichen) für „nur Stimme“, Quellen ohne Freigabe und Referenztexte.
    Für rohe Transkripte bei erlaubten Zusammenfassungen erst ab der Hälfte des Segments – Zusammenfassungen
    übernehmen einzelne Wendungen, aber keine ganzen Sätze.
    """
    if total_windows <= 2:
        return 1
    if category == "transkript":
        return max(2, (total_windows + 1) // 2)
    return 2


@dataclass
class PayloadGuard:
    """``terms``: kurze Begriffe (Dateinamen, Pfade) – Treffer als Teilzeichenkette.
    ``texts``: längere gesperrte Texte – Treffer, wenn ein Ausschnitt von 32 Zeichen vorkommt.
    ``secrets``: Schlüssel, die nirgends außer im Schlüsselfeld stehen dürfen."""

    terms: dict[str, str] = field(default_factory=dict)  # Begriff → Kategorie
    texts: list[tuple[str, str]] = field(default_factory=list)  # (Text, Kategorie)
    secrets: list[str] = field(default_factory=list)
    auth_key: str | None = None

    def add_term(self, term: str | None, category: str) -> None:
        n = norm(term or "")
        if len(n) >= 6:
            self.terms[n] = category

    def add_text(self, text: str | None, category: str) -> None:
        n = norm(text or "")
        if len(n) >= WINDOW:
            self.texts.append((n, category))

    def violation(self, request: httpx.Request) -> str | None:
        hay, raw = request_haystack(request, auth_key=self.auth_key)
        for s in [*self.secrets, *([self.auth_key] if self.auth_key else [])]:
            if s and len(s) >= 8 and s in raw:
                return "schluessel"
        for term, cat in self.terms.items():
            if term in hay:
                return cat
        if self.texts:
            shingles = {hay[i : i + WINDOW] for i in range(0, max(0, len(hay) - WINDOW + 1))}
            for text, cat in self.texts:
                windows = range(0, len(text) - WINDOW + 1, STEP)
                total = len(windows)
                hits = sum(1 for i in windows if text[i : i + WINDOW] in shingles)
                if hits and hits >= required_hits(cat, total):
                    return cat
        return None

    def check(self, request: httpx.Request) -> None:
        cat = self.violation(request)
        if cat:
            raise ProviderError(
                "not_allowed",
                "Die Anfrage enthielte Inhalte außerhalb der Freigabe "
                f"({CATEGORY_LABEL.get(cat, cat)}) – es wurde nichts gesendet.",
                "Datenumfang und Freigabefassung prüfen oder die Aufgabe lokal ausführen.",
                status_code=409,
            )


CATEGORY_LABEL = {
    "nur_stimme": "Text einer Quelle „nur Stimme“",
    "transkript": "rohes Transkript",
    "referenztext": "Referenztext einer Stimme",
    "dateiname": "Dateiname",
    "pfad": "interner Pfad",
    "schluessel": "Zugangsschlüssel",
    "ohne_rechte": "Text einer Quelle ohne Freigabe",
}
