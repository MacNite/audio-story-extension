"""Lizenzen von Geräuschen: Normalisierung, Richtlinie und Namensnennung.

Grundsätze
----------
* Die Nutzungsbedingungen einer Anbieter-API sind nicht die Lizenz einer Datei – maßgeblich ist die
  Lizenz, die der Anbieter je Datei meldet.
* CC0 und Public-Domain-Kennzeichnung werden bevorzugt.
* „ND“ (keine Bearbeitung) ist nie zulässig: das Mischen (Schnitt, Pegel, Hall) ist eine Bearbeitung.
* „NC“ (nicht kommerziell) nur, wenn das Projekt ausdrücklich nicht kommerziell ist und NC erlaubt.
* Unbekannte Lizenzen werden nie ungeprüft verwendet: „other“ braucht eine manuelle Bestätigung.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Code → (Anzeige, braucht Namensnennung, kommerziell erlaubt, Bearbeitung erlaubt, Weitergabe unter
# gleichen Bedingungen)
LICENSES: dict[str, tuple[str, bool, bool, bool, bool]] = {
    "cc0": ("CC0 (gemeinfrei gewidmet)", False, True, True, False),
    "pdm": ("Public Domain Mark", False, True, True, False),
    "by": ("CC BY (Namensnennung)", True, True, True, False),
    "by-sa": ("CC BY-SA (Namensnennung, Weitergabe unter gleichen Bedingungen)", True, True, True, True),
    "by-nc": ("CC BY-NC (Namensnennung, nicht kommerziell)", True, False, True, False),
    "by-nc-sa": ("CC BY-NC-SA (nicht kommerziell, gleiche Bedingungen)", True, False, True, True),
    "by-nd": ("CC BY-ND (keine Bearbeitung)", True, True, False, False),
    "by-nc-nd": ("CC BY-NC-ND (nicht kommerziell, keine Bearbeitung)", True, False, False, False),
    "sampling+": ("Sampling+ (veraltet)", True, True, True, False),
    "nc-sampling+": ("NC Sampling+ (veraltet, nicht kommerziell)", True, False, True, False),
    "own": ("Eigene Aufnahme", False, True, True, False),
    "other": ("Andere, manuell bestätigte Lizenz", False, True, True, False),
    "unknown": ("Unbekannt", True, False, False, False),
}

CC_URL = {
    "cc0": "https://creativecommons.org/publicdomain/zero/{v}/",
    "pdm": "https://creativecommons.org/publicdomain/mark/{v}/",
    "sampling+": "https://creativecommons.org/licenses/sampling+/{v}/",
    "nc-sampling+": "https://creativecommons.org/licenses/nc-sampling+/{v}/",
}
DEFAULT_VERSION = {"cc0": "1.0", "pdm": "1.0", "sampling+": "1.0", "nc-sampling+": "1.0"}

# Freesound meldet Lizenzen als Namen („Attribution“, „Creative Commons 0“) oder als URL
_FREESOUND_NAMES = {
    "creative commons 0": "cc0",
    "attribution": "by",
    "attribution noncommercial": "by-nc",
    "attribution non-commercial": "by-nc",
    "sampling+": "sampling+",
    "noncommercial sampling+": "nc-sampling+",
}
_CC_URL_RE = re.compile(
    r"creativecommons\.org/(?:licenses|publicdomain)/(?P<code>[a-z+-]+)/(?P<ver>\d+(?:\.\d+)?)", re.I
)


@dataclass(frozen=True)
class LicenseInfo:
    code: str
    version: str
    url: str

    @property
    def label(self) -> str:
        return license_label(self.code, self.version)


def catalog() -> list[dict[str, Any]]:
    """Lizenzübersicht für die Oberfläche."""
    return [
        {
            "code": code,
            "label": label,
            "attribution": attr,
            "commercial": commercial,
            "modification": modification,
            "share_alike": sa,
        }
        for code, (label, attr, commercial, modification, sa) in LICENSES.items()
    ]


def license_url(code: str, version: str) -> str:
    if code in ("own", "other", "unknown"):
        return ""
    v = version or DEFAULT_VERSION.get(code, "4.0")
    if code in CC_URL:
        return CC_URL[code].format(v=v)
    return f"https://creativecommons.org/licenses/{code}/{v}/"


def license_label(code: str, version: str = "") -> str:
    base = LICENSES.get(code, LICENSES["unknown"])[0]
    return f"{base} {version}".strip() if version and code not in ("own", "other") else base


def from_url(url: str) -> LicenseInfo | None:
    m = _CC_URL_RE.search(url or "")
    if not m:
        return None
    code = m.group("code").lower()
    if code == "zero":
        code = "cc0"
    if code == "mark":
        code = "pdm"
    if code not in LICENSES:
        return None
    ver = m.group("ver")
    return LicenseInfo(code, ver, license_url(code, ver))


def normalize_freesound(value: str) -> LicenseInfo:
    """Freesound-Lizenzangabe (Name oder URL) → Code. Unbekanntes bleibt „unknown“."""
    v = (value or "").strip()
    if "creativecommons.org" in v.lower():
        info = from_url(v)
        if info:
            return info
    code = _FREESOUND_NAMES.get(v.lower())
    if code:
        ver = DEFAULT_VERSION.get(code, "")
        return LicenseInfo(code, ver, license_url(code, ver) if ver else "")
    return LicenseInfo("unknown", "", "")


def normalize_openverse(code: str, version: str, url: str = "") -> LicenseInfo:
    c = (code or "").strip().lower()
    if c not in LICENSES or c in ("own", "other"):
        info = from_url(url)
        return info or LicenseInfo("unknown", "", "")
    ver = (version or "").strip()[:10]
    return LicenseInfo(c, ver, url if url.startswith("https://creativecommons.org/") else license_url(c, ver))


@dataclass(frozen=True)
class Policy:
    commercial_use: bool = False
    allow_nc: bool = False
    allow_by_sa: bool = True

    @classmethod
    def of(cls, settings: Any | None) -> Policy:
        if settings is None:
            return cls()
        return cls(
            commercial_use=bool(settings.commercial_use),
            allow_nc=bool(settings.allow_nc),
            allow_by_sa=bool(settings.allow_by_sa),
        )

    def provider_codes(self) -> list[str]:
        """Lizenzcodes, nach denen bei Anbietern gesucht werden darf."""
        return [c for c in ("cc0", "pdm", "by", "by-sa", "by-nc", "by-nc-sa") if self.check(c)[0]]

    def check(self, code: str, *, confirmed: bool = False) -> tuple[bool, str]:
        """(zulässig, Begründung) für die Verwendung im Projekt."""
        info = LICENSES.get(code)
        if info is None or code == "unknown":
            return False, "Lizenz unbekannt – nur nach manueller Prüfung verwendbar."
        if code == "other" and not confirmed:
            return False, "Andere Lizenz – erst nach manueller Bestätigung verwendbar."
        _, _, commercial, modification, share_alike = info
        if not modification:
            return False, "Die Lizenz erlaubt keine Bearbeitung (ND); Mischen ist eine Bearbeitung."
        if not commercial:
            if self.commercial_use:
                return False, "Nicht-kommerzielle Lizenz (NC) – das Projekt ist als kommerziell markiert."
            if not self.allow_nc:
                return False, "Nicht-kommerzielle Lizenzen (NC) sind in diesem Projekt nicht erlaubt."
        if share_alike and not self.allow_by_sa:
            return False, "„Weitergabe unter gleichen Bedingungen“ (SA) ist in diesem Projekt nicht erlaubt."
        return True, "zulässig"


def auto_importable(code: str, policy: Policy) -> bool:
    """Automatischer Import nur für eindeutig freie bzw. geprüft zulässige Lizenzen – nie NC, nie
    unbekannt, nie „other“."""
    if code in ("unknown", "other"):
        return False
    ok, _ = policy.check(code)
    if not ok:
        return False
    return LICENSES[code][2]  # kommerziell nutzbar (also kein NC)


def license_rank(code: str) -> float:
    """Vorliebe für die Bewertung: CC0/PD vor BY vor BY-SA vor NC."""
    return {
        "cc0": 1.0,
        "pdm": 1.0,
        "own": 1.0,
        "by": 0.8,
        "sampling+": 0.6,
        "by-sa": 0.6,
        "other": 0.5,
        "by-nc": 0.4,
        "nc-sampling+": 0.35,
        "by-nc-sa": 0.3,
    }.get(code, 0.0)


def needs_attribution(code: str) -> bool:
    return LICENSES.get(code, LICENSES["unknown"])[1]


def attribution_text(*, title: str, author: str, code: str, version: str, url: str, source_url: str) -> str:
    """TASL-Namensnennung (Titel, Autor, Quelle, Lizenz)."""
    parts = [f"„{title or 'Ohne Titel'}“"]
    if author:
        parts.append(f"von {author}")
    if source_url:
        parts.append(f"({source_url})")
    lic = license_label(code, version)
    lic_url = url or license_url(code, version)
    parts.append(f"– Lizenz: {lic}" + (f" ({lic_url})" if lic_url else ""))
    return " ".join(parts)
