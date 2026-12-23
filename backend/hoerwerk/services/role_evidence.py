"""Belege für „Wer ist das?“: Auswahl aussagekräftiger Textstellen und nachvollziehbare Prüfung.

Die Text-KI schlägt Namen vor, die Einordnung der Belege geschieht hier regelbasiert: Stellt sich jemand
selbst vor, wird er angesprochen, fällt der Name nur nebenbei – oder in einem Zitat? Eine hohe Sicherheit
gibt es nur, wenn eine Textstelle den Namen wirklich mit dieser Stimme verbindet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

SELF = re.compile(
    r"\b(?:ich bin|ich heiße|ich heisse|mein name ist|ich nenne mich|nennt mich|nennen sie mich|nenn mich|"
    r"hier spricht|hier ist)\b[\s,:–-]+((?:\w+[\s.]+){0,3}\w+)",
    re.IGNORECASE,
)
NARRATION = re.compile(
    r"\b(?:sagte|fragte|rief|antwortete|flüsterte|murmelte|erwiderte|dachte|meinte|erzählte|schrie|seufzte|"
    r"nickte|lächelte|blickte|ging|stand|kapitel)\b",
    re.IGNORECASE,
)
QUOTED = re.compile(r"[„“\"»]([^„“”\"»«]{2,})[“”\"«]")
VOCATIVE = re.compile(r"(?:^|[.!?…,–-]\s*)([A-ZÄÖÜ][\wäöüß]+(?:\s[A-ZÄÖÜ][\wäöüß]+)?)\s*(?=[,!?…]|\.?$)")

# Obergrenze der angezeigten Sicherheit je stärkstem Beleg
CAPS = {"self": 0.95, "narration": 0.85, "addressed": 0.75, "quoted": 0.4, "mentioned": 0.4, "speech": 0.35}
STRENGTH = list(CAPS)
LABELS = {
    "self": "stellt sich selbst vor",
    "narration": "erzählt in der dritten Person",
    "addressed": "wird angesprochen",
    "quoted": "Name nur im Zitat",
    "mentioned": "Name wird nur erwähnt",
    "speech": "kein direkter Beleg",
}


@dataclass
class Line:
    """Abschnitt eines Sprechers mit den Nachbarzeilen anderer Sprecher."""

    id: str
    text: str
    before: str = ""
    after: str = ""


def _tokens(name: str) -> list[str]:
    return [t for t in re.findall(r"\w+", name.lower()) if len(t) >= 3]


def _has(text: str, tokens: list[str]) -> bool:
    words = set(re.findall(r"\w+", text.lower()))
    return bool(tokens) and any(t in words for t in tokens)


def _outside_quotes(text: str) -> str:
    return QUOTED.sub(" ", text)


def classify(name: str, kind: str, line: Line) -> str:
    """Stärkste Beziehung zwischen Name und Sprecher, die diese Textstelle hergibt."""
    if kind == "narrator":
        return "narration" if NARRATION.search(_outside_quotes(line.text)) else "speech"
    tok = _tokens(name)
    if any(_has(m.group(1), tok) for m in SELF.finditer(_outside_quotes(line.text))):
        return "self"
    for near in (line.before, line.after):
        if any(_has(m.group(1), tok) for m in VOCATIVE.finditer(near.strip())):
            return "addressed"
    if _has(line.text, tok):
        inner = " ".join(QUOTED.findall(line.text))
        return "quoted" if _has(inner, tok) and not _has(_outside_quotes(line.text), tok) else "mentioned"
    if _has(line.before, tok) or _has(line.after, tok):
        return "mentioned"
    return "speech"


def assess(name: str, kind: str, lines: list[Line]) -> tuple[str, str | None]:
    """Stärkster Beleg über alle Textstellen: (Art, Abschnitt)."""
    best: tuple[str, str | None] = ("speech", None)
    for ln in lines:
        k = classify(name, kind, ln)
        if STRENGTH.index(k) < STRENGTH.index(best[0]):
            best = (k, ln.id)
    return best


def score(line: Line) -> float:
    """Wie viel eine Textstelle voraussichtlich über die Identität verrät (Länge zählt nur nebenbei)."""
    own = _outside_quotes(line.text)
    s = min(len(line.text), 300) / 300
    if SELF.search(own):
        s += 5
    s += 2 * any(VOCATIVE.search(x.strip()) for x in (line.before, line.after) if x)
    s += 1 if NARRATION.search(own) else 0
    return s


def select(lines: list[Line], limit: int = 8) -> list[Line]:
    """Aussagekräftige Stellen zuerst, dazu mindestens zwei lange Textproben für den Tonfall."""
    ranked = sorted(lines, key=score, reverse=True)
    longest = sorted(lines, key=lambda x: -len(x.text))[:2]
    chosen = ranked[: max(0, limit - len(longest))]
    chosen += [x for x in longest if x not in chosen]
    chosen += [x for x in ranked if x not in chosen]
    return chosen[:limit]


def describe(kind: str) -> str:
    return LABELS.get(kind, LABELS["speech"])


def where(quote: str, line: Any, norm: Any) -> str | None:
    """Steht das Zitat im Abschnitt selbst (``text``) oder in einer Nachbarzeile?"""
    q = norm(quote)
    for part in ("text", "before", "after"):
        if q and q in norm(getattr(line, part)):
            return part
    return None
