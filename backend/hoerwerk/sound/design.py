"""KI-Aufgabe „Vertonung planen“ (``sound_design``): szenenweise Geräuschregie.

Die Text-KI erhält je Szene nur den Skripttext (Rolle, Text, Regieanweisung) mit neutralen
Blockbezügen ``B1``, ``B2`` … – keine Quelltranskripte, keine Dateinamen. Sie liefert strukturiertes
JSON (Schema „Vertonungsplan“), das serverseitig geprüft wird:

* nur bekannte Blockbezüge, gültige Typen/Anker, englische Suchbegriffe ohne URLs oder Kennungen
  (Asset-IDs/URLs vergibt ausschließlich das Backend);
* nur tatsächlich in der Szene hörbare Ereignisse: erwähnte, erinnerte oder vorgestellte Geräusche
  („Er erinnerte sich an das Gewitter …“) werden verworfen – zusätzlich zur Einstufung der KI prüft
  eine Regel Erinnerungs-/Erwähnungsmarker im zitierten Satz;
* Dichte nach Intensität (Minimalistisch … Filmisch), Sprachverständlichkeit vor Effektdichte.

Ohne Text-KI steht – ausdrücklich gewählt, nie als stiller Ersatz – die regelbasierte Übernahme
eindeutiger Regieanweisungen zur Verfügung (``from_directions``).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..engines.llm_ollama import estimate_tokens
from ..services.writing import data_block, fingerprint

EventType = Literal["effect", "foley", "ambience", "transition", "music", "silence"]
Reality = Literal["actual", "dialog", "mentioned", "remembered", "imagined"]
Anchor = Literal[
    "before_block",
    "block_start",
    "during_block",
    "after_block",
    "sentence_start",
    "sentence_end",
    "scene_start",
    "scene_end",
]


class PlannedSound(BaseModel):
    block: str = Field(max_length=8, description="Blockbezug, z. B. B3")
    end_block: str | None = Field(default=None, max_length=8)
    sentence: int | None = Field(default=None, ge=1, le=50)
    type: EventType
    reality: Reality
    description_de: str = Field(max_length=200)
    query_en: str = Field(max_length=80)
    alternatives_en: list[str] = Field(default_factory=list, max_length=3)
    category: str = Field(default="", max_length=40)
    occurrence: Literal["once", "recurring", "continuous"] = "once"
    anchor: Anchor = "block_start"
    offset_ms: int = Field(default=0, ge=-5000, le=20000)
    duration_ms: int | None = Field(default=None, ge=0, le=600000)
    priority: Literal["required", "normal", "optional"] = "normal"
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(default="", max_length=300)
    quote: str = Field(default="", max_length=200)


class SoundDesign(BaseModel):
    model_config = {"title": "Vertonungsplan"}
    events: list[PlannedSound] = Field(default_factory=list, max_length=40)
    silent_scene: bool = False


# Höchstzahl je Szene: (Effekte/Foley/Übergänge, Atmosphären, Musik erlaubt, optionale erlaubt)
INTENSITY: dict[str, tuple[int, int, bool, bool]] = {
    "minimal": (2, 1, False, False),
    "balanced": (5, 1, True, False),
    "atmospheric": (8, 2, True, True),
    "cinematic": (14, 3, True, True),
}
INTENSITY_LABEL = {
    "minimal": "Minimalistisch",
    "balanced": "Ausgewogen",
    "atmospheric": "Atmosphärisch",
    "cinematic": "Filmisch",
}
DEFAULT_GAIN = {
    "effect": -8.0,
    "foley": -12.0,
    "transition": -10.0,
    "ambience": -20.0,
    "music": -18.0,
    "silence": 0.0,
}

# Erinnerung, Erwähnung, Vorstellung, Vergleich → kein tatsächliches Geräusch in der Szene
MEMORY_RE = re.compile(
    r"\b(erinner\w*|gedacht\w*|dachte\w*|träum\w*|traum\w*|erzählt\w*|berichtet\w*|früher|damals|"
    r"als ob|als wäre|wie ein\w*|stellte sich \w+ vor|vorgestellt|fürchtete\w*|befürchtet\w*|"
    r"hatte \w+ gehört|gehört hatte|in gedanken|wird kommen|würde\w*|könnte\w*)\b",
    re.I,
)
_URL_RE = re.compile(r"(https?://|www\.|\.(com|org|net|de)\b|freesound|openverse|\b\d{4,}\b)", re.I)
_ASCII_RE = re.compile(r"^[A-Za-z][A-Za-z ,'-]{1,79}$")
_SENT_SPLIT = re.compile(r"(?<=[.!?…])[\"'»«“”)]*\s+")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def scene_lines(blocks: list[dict[str, Any]]) -> tuple[str, dict[str, dict[str, Any]]]:
    """Szenentext mit neutralen Bezügen und Zuordnung Bezug → Block."""
    refs: dict[str, dict[str, Any]] = {}
    lines = []
    for i, b in enumerate(blocks, start=1):
        ref = f"B{i}"
        refs[ref] = b
        parts = [ref, b.get("role") or "–", (b.get("text") or "").replace("\n", " ")]
        if b.get("direction"):
            parts.append("Regie: " + str(b["direction"]).replace("\n", " "))
        lines.append(" | ".join(parts))
    return "\n".join(lines), refs


def design_scene(
    client: Any,
    *,
    chapter_title: str,
    scene_id: str,
    blocks: list[dict[str, Any]],
    intensity: str,
    use_sfx: bool,
    use_ambience: bool,
    use_music: bool,
) -> tuple[SoundDesign, dict[str, dict[str, Any]]]:
    text, refs = scene_lines(blocks)
    caps = INTENSITY.get(intensity, INTENSITY["balanced"])
    allowed = []
    if use_sfx:
        allowed += ["effect", "foley", "transition"]
    if use_ambience:
        allowed.append("ambience")
    if use_music and caps[2]:
        allowed.append("music")
    allowed.append("silence")
    system = (
        "Du bist Sounddesigner für ein deutschsprachiges Hörspiel. Plane Geräusche für EINE Szene. "
        "Regeln: (1) Nur Geräusche, die in der Szene TATSÄCHLICH zu hören sind (reality=actual) oder durch "
        "eine Figur im Dialog unmittelbar entstehen (reality=dialog). Erwähnte, erinnerte, geträumte oder "
        "vorgestellte Geräusche markierst du mit reality=mentioned/remembered/imagined – sie werden nicht "
        "vertont (Beispiel: „Er erinnerte sich an das Gewitter“ → remembered; „Ein Donner erschütterte das "
        "Haus“ → actual). (2) Sprachverständlichkeit hat Vorrang: lieber wenige, passende Geräusche; "
        "Einzeleffekte bevorzugt in Sprechpausen (anchor before_block/after_block). (3) Atmosphäre "
        "(type=ambience) als durchgehendes Bett mit block=erster und end_block=letzter Block, "
        "anchor=scene_start, occurrence=continuous. (4) Reine Dialogszenen dürfen ohne Geräusche bleiben "
        "(silent_scene=true). (5) query_en: kurze englische Suchbegriffe für eine Geräuschbibliothek "
        "(2–5 Wörter, ohne Namen, ohne URLs, ohne IDs); alternatives_en: bis zu 3 Alternativen. "
        "(6) quote: der Satz aus dem Text bzw. der Regie, der das Geräusch belegt. "
        f"Erlaubte Typen: {', '.join(allowed)}. Intensität: {INTENSITY_LABEL.get(intensity, intensity)} "
        f"(höchstens {caps[0]} Einzelgeräusche und {caps[1]} Atmosphäre(n))."
    )
    user = (
        f"Kapitel: {chapter_title}\nSzene: {scene_id or '–'}\n"
        "Blöcke (Bezug | Rolle | Text | Regie):\n" + data_block(text)
    )

    def validate(res: SoundDesign) -> list[str]:
        return validation_problems(res, refs)

    reserve = 300 + 220 * min(40, caps[0] + caps[1] + 4)
    result = client.chat_json(
        system, user, SoundDesign, validate=validate, temperature=0.3, seed=17, output_reserve=reserve
    )
    return result, refs


def validation_problems(res: SoundDesign, refs: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    order = list(refs)
    for i, ev in enumerate(res.events):
        if ev.block not in refs:
            problems.append(f"Ereignis {i}: unbekannter Blockbezug {ev.block!r}")
        if ev.end_block and ev.end_block not in refs:
            problems.append(f"Ereignis {i}: unbekannter end_block {ev.end_block!r}")
        elif ev.end_block and ev.block in refs and order.index(ev.end_block) < order.index(ev.block):
            problems.append(f"Ereignis {i}: end_block liegt vor block")
        if ev.type != "silence":
            q = ev.query_en.strip()
            if not _ASCII_RE.match(q) or len(q.split()) > 8:
                problems.append(f"Ereignis {i}: query_en muss ein kurzer englischer Suchbegriff sein")
        for field_value in (ev.query_en, *ev.alternatives_en, ev.description_de):
            if _URL_RE.search(field_value or ""):
                problems.append(f"Ereignis {i}: keine URLs, Anbieter oder Kennungen angeben")
                break
    return problems


def is_memory(quote: str, block: dict[str, Any]) -> bool:
    """Prüft, ob der belegende Satz eine Erinnerung/Erwähnung ist (Regel zusätzlich zur KI)."""
    q = _norm(quote)
    text = str(block.get("text") or "")
    if not q:
        return False
    for sent in _SENT_SPLIT.split(text):
        ns = _norm(sent)
        if ns and (q in ns or ns in q):
            return bool(MEMORY_RE.search(sent))
    return bool(MEMORY_RE.search(quote))


def quote_found(quote: str, block: dict[str, Any]) -> bool:
    q = _norm(quote)
    if len(q) < 4:
        return False
    hay = _norm(f"{block.get('text') or ''} {block.get('direction') or ''}")
    return q in hay or any(w in hay for w in q.split() if len(w) > 5)


def postprocess(
    res: SoundDesign,
    refs: dict[str, dict[str, Any]],
    *,
    intensity: str,
    use_sfx: bool,
    use_ambience: bool,
    use_music: bool,
    chapter_sid: str,
    scene_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Gültige KI-Vorschläge → Ereignisdaten. Liefert (übernommen, verworfen mit Grund)."""
    caps = INTENSITY.get(intensity, INTENSITY["balanced"])
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    order = list(refs)
    seen: set[tuple[str, str, str]] = set()
    for ev in res.events:
        block = refs.get(ev.block)
        if block is None:
            continue
        reason = None
        if ev.reality in ("mentioned", "remembered", "imagined"):
            reason = "nur erwähnt/erinnert – nicht hörbar"
        elif ev.type != "ambience" and is_memory(ev.quote, block):
            reason = "Erinnerung oder Erwähnung im Text erkannt"
        elif ev.type in ("effect", "foley", "transition") and not use_sfx:
            reason = "Geräusche im Projekt abgeschaltet"
        elif ev.type == "ambience" and not use_ambience:
            reason = "Atmosphäre im Projekt abgeschaltet"
        elif ev.type == "music" and (not use_music or not caps[2]):
            reason = "Musik abgeschaltet bzw. nicht zur Intensität passend"
        elif ev.priority == "optional" and not caps[3]:
            reason = "optional – zur gewählten Intensität zu dicht"
        key = (ev.block, ev.type, _norm(ev.query_en))
        if reason is None and key in seen:
            reason = "doppelt"
        if reason:
            dropped.append({"description": ev.description_de, "query_en": ev.query_en[:80], "reason": reason})
            continue
        seen.add(key)
        conf = float(ev.confidence)
        if ev.quote and not quote_found(ev.quote, block):
            conf *= 0.7  # Beleg nicht im Text gefunden → geringere Sicherheit
        end_sid = None
        if ev.end_block and ev.end_block in refs:
            end_sid = refs[ev.end_block]["sid"]
        if ev.type == "ambience" and end_sid is None:
            end_sid = refs[order[-1]]["sid"]
        anchor = ev.anchor
        if ev.type in ("ambience", "music") and anchor not in ("scene_start", "block_start"):
            anchor = "scene_start" if ev.block == order[0] else "block_start"
        kept.append(
            {
                "chapter_sid": chapter_sid,
                "scene_id": scene_id,
                "block_sid": block["sid"],
                "end_block_sid": end_sid if ev.type in ("ambience", "music", "silence") else None,
                "sentence_index": (ev.sentence - 1) if ev.sentence else None,
                "text_ref": (ev.quote or "")[:200],
                "description": ev.description_de.strip()[:200],
                "query_en": " ".join(ev.query_en.split())[:80],
                "alt_queries": [" ".join(a.split())[:80] for a in ev.alternatives_en if a.strip()][:3],
                "event_type": ev.type,
                "category": ev.category.strip()[:40],
                "occurrence": "continuous" if ev.type in ("ambience", "music") else ev.occurrence,
                "rationale": ev.rationale.strip()[:300],
                "duration_ms": ev.duration_ms,
                "anchor": anchor,
                "offset_ms": ev.offset_ms,
                "gain_db": DEFAULT_GAIN[ev.type],
                "loop": ev.type in ("ambience", "music") or ev.occurrence == "continuous",
                "fade_in_ms": 1500 if ev.type in ("ambience", "music") else 0,
                "fade_out_ms": 2000 if ev.type in ("ambience", "music") else 0,
                "priority": ev.priority,
                "confidence": round(max(0.0, min(1.0, conf)), 3),
                "origin": "ai",
                "block_fp": block.get("fp", ""),
            }
        )
    return _apply_caps(kept, caps, dropped), dropped


def _apply_caps(
    kept: list[dict[str, Any]], caps: tuple[int, int, bool, bool], dropped: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    prio = {"required": 0, "normal": 1, "optional": 2}
    fx = sorted(
        [e for e in kept if e["event_type"] in ("effect", "foley", "transition")],
        key=lambda e: (prio[e["priority"]], -e["confidence"]),
    )
    amb = sorted([e for e in kept if e["event_type"] == "ambience"], key=lambda e: -e["confidence"])
    rest = [e for e in kept if e["event_type"] in ("music", "silence")]
    for e in fx[caps[0] :] + amb[caps[1] :]:
        dropped.append(
            {
                "description": e["description"],
                "query_en": e["query_en"],
                "reason": "zu dicht für die gewählte Intensität",
            }
        )
    chosen = fx[: caps[0]] + amb[: caps[1]] + rest[:2]
    ids = {id(e) for e in chosen}
    return [e for e in kept if id(e) in ids]


# ---------------------------------------------------------------------------
# Regelbasierte Übernahme eindeutiger Regieanweisungen (ohne KI, ausdrücklich gewählt)
# ---------------------------------------------------------------------------
_DIRECTION_SOUNDS: list[tuple[str, str, str, str]] = [
    # (Muster in der Regie, Typ, englischer Suchbegriff, deutsche Beschreibung)
    (r"tür\w*.*(knarr|quietsch)|knarr\w*.*tür", "effect", "door creak", "Tür knarrt"),
    (r"tür\w*.*(schlägt|knall|zu)", "effect", "door slam", "Tür fällt ins Schloss"),
    (r"klopf", "effect", "door knock", "Klopfen"),
    (r"donner|gewitter", "effect", "thunder", "Donner"),
    (r"regen", "ambience", "rain ambience", "Regen"),
    (r"sturm|wind", "ambience", "wind howling", "Wind"),
    (r"schritt", "foley", "footsteps", "Schritte"),
    (r"glocke|läut", "effect", "bell ringing", "Glocke"),
    (r"telefon|klingel", "effect", "phone ringing", "Telefon klingelt"),
    (r"hund|bell(t|en)", "effect", "dog barking", "Hund bellt"),
    (r"vögel|vogel|zwitscher", "ambience", "birds chirping", "Vogelgezwitscher"),
    (r"meer|wellen|brandung", "ambience", "sea waves", "Meeresrauschen"),
    (r"feuer|kamin|knister", "ambience", "fire crackling", "Feuerknistern"),
    (r"uhr|tick", "effect", "clock ticking", "Uhr tickt"),
    (r"glas.*(klirr|zerbr)|klirr", "effect", "glass breaking", "Glas klirrt"),
    (r"möwe", "effect", "seagulls", "Möwen"),
    (r"nebelhorn", "effect", "foghorn", "Nebelhorn"),
    (r"wasser|plätscher|bach", "ambience", "water stream", "Plätschern"),
    (r"stille", "silence", "", "Stille"),
]


def from_directions(
    blocks: list[dict[str, Any]], *, chapter_sid: str, scene_id: str, use_sfx: bool, use_ambience: bool
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for b in blocks:
        direction = str(b.get("direction") or "")
        if not direction:
            continue
        low = direction.lower()
        for pattern, etype, query, desc in _DIRECTION_SOUNDS:
            if not re.search(pattern, low):
                continue
            if etype in ("effect", "foley") and not use_sfx:
                continue
            if etype == "ambience" and not use_ambience:
                continue
            if (b["sid"], query) in seen:
                continue
            seen.add((b["sid"], query))
            span = etype in ("ambience", "silence")
            out.append(
                {
                    "chapter_sid": chapter_sid,
                    "scene_id": scene_id,
                    "block_sid": b["sid"],
                    "end_block_sid": blocks[-1]["sid"] if span else None,
                    "sentence_index": None,
                    "text_ref": direction[:200],
                    "description": desc,
                    "query_en": query,
                    "alt_queries": [],
                    "event_type": etype,
                    "category": "",
                    "occurrence": "continuous" if span else "once",
                    "rationale": "Aus der Regieanweisung übernommen (ohne KI).",
                    "duration_ms": None,
                    "anchor": "block_start" if span else "before_block",
                    "offset_ms": 0,
                    "gain_db": DEFAULT_GAIN[etype],
                    "loop": etype == "ambience",
                    "fade_in_ms": 1500 if etype == "ambience" else 0,
                    "fade_out_ms": 2000 if etype == "ambience" else 0,
                    "priority": "normal",
                    "confidence": 0.8,
                    "origin": "rule",
                    "block_fp": b.get("fp", ""),
                }
            )
    return out


def scene_fingerprint(blocks: list[dict[str, Any]], settings_key: Any) -> str:
    return fingerprint([[b.get("fp") for b in blocks], settings_key])


def estimate_scene_tokens(blocks: list[dict[str, Any]]) -> int:
    text, _ = scene_lines(blocks)
    return estimate_tokens(text) + 900
