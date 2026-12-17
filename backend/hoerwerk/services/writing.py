"""Text-KI-Aufgaben mit strukturierten, serverseitig validierten Antworten.

* Rollennamen aus dem Kontext mit belegenden Fundstellen
* Serienbibel kapitelweise (Map) und zusammengeführt (Reduce) – passend zum Kontextfenster
* Handlungsplan aus Bibel + Vorlage, danach Szenen mit fortgeschriebener Zusammenfassung
Importierte Texte werden als Daten markiert (siehe DATA_GUARD).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

from pydantic import BaseModel, Field

from ..engines.llm_ollama import OllamaClient, estimate_tokens


# ---------------------------------------------------------------------------
# Schemas (Titel werden auch vom Test-Ollama genutzt)
# ---------------------------------------------------------------------------
class Evidence(BaseModel):
    segment_id: str
    quote: str = Field(max_length=300)


class RoleSuggestion(BaseModel):
    speaker_label: str
    name: str = Field(min_length=1, max_length=80)
    kind: str = Field(pattern="^(narrator|character)$")
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(max_length=400)
    evidence: list[Evidence] = Field(default_factory=list, max_length=5)


class RoleSuggestions(BaseModel):
    model_config = {"title": "RollenVorschlaege"}
    roles: list[RoleSuggestion]


class NamedThing(BaseModel):
    name: str = Field(max_length=120)
    description: str = Field(default="", max_length=800)


class Relation(BaseModel):
    a: str
    b: str
    relation: str = Field(max_length=200)


class EventItem(BaseModel):
    description: str = Field(max_length=500)
    source_ref: str = Field(default="", max_length=120)


class ChapterNotes(BaseModel):
    model_config = {"title": "KapitelNotizen"}
    summary: str = Field(max_length=2000)
    characters: list[NamedThing] = Field(default_factory=list)
    relationships: list[Relation] = Field(default_factory=list)
    events: list[EventItem] = Field(default_factory=list)
    open_threads: list[EventItem] = Field(default_factory=list)


class Bible(BaseModel):
    model_config = {"title": "Serienbibel"}
    premise: str = Field(max_length=2000)
    setting: str = Field(default="", max_length=1500)
    tone: str = Field(default="", max_length=500)
    characters: list[NamedThing]
    relationships: list[Relation] = Field(default_factory=list)
    events: list[EventItem] = Field(default_factory=list)
    open_threads: list[EventItem] = Field(default_factory=list)


class SceneOutline(BaseModel):
    id: str = Field(max_length=40)
    summary: str = Field(max_length=800)
    roles: list[str] = Field(default_factory=list)
    target_words: int = Field(ge=30, le=3000)


class ChapterOutline(BaseModel):
    title: str = Field(max_length=200)
    summary: str = Field(max_length=1200)
    scenes: list[SceneOutline] = Field(min_length=1)


class Outline(BaseModel):
    model_config = {"title": "Handlungsplan"}
    title: str = Field(max_length=200)
    logline: str = Field(max_length=600)
    chapters: list[ChapterOutline] = Field(min_length=1)


class SceneBlock(BaseModel):
    role: str = Field(max_length=80)
    text: str = Field(min_length=1, max_length=2500)
    direction: str = Field(default="", max_length=400)
    pause_ms: int = Field(default=400, ge=0, le=5000)


class Scene(BaseModel):
    model_config = {"title": "Szene"}
    blocks: list[SceneBlock] = Field(min_length=1)
    scene_summary: str = Field(max_length=1200)


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------
def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def data_block(text: str) -> str:
    clean = text.replace("<<<", "‹‹‹").replace(">>>", "›››")
    return f"<<<QUELLE>>>\n{clean}\n<<<ENDE>>>"


def fingerprint(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def split_for_context(text: str, budget_tokens: int) -> list[str]:
    """Teilt langen Kapiteltext an Absatz-/Satzgrenzen in Stücke, die ins Kontextfenster passen."""
    if estimate_tokens(text) <= budget_tokens:
        return [text]
    max_chars = int(budget_tokens * 3.2)
    parts: list[str] = []
    cur = ""
    for sent in re.split(r"(?<=[.!?…])\s+", text):
        if len(cur) + len(sent) + 1 > max_chars and cur:
            parts.append(cur)
            cur = ""
        while len(sent) > max_chars:
            parts.append(sent[:max_chars])
            sent = sent[max_chars:]
        cur = f"{cur} {sent}".strip()
    if cur:
        parts.append(cur)
    return parts


# ---------------------------------------------------------------------------
# Rollennamen
# ---------------------------------------------------------------------------
def suggest_roles(client: OllamaClient, speakers: list[dict[str, Any]]) -> RoleSuggestions:
    """speakers: [{label, name, samples: [{segment_id, text, context}]}]"""
    valid_labels = {s["label"] for s in speakers}
    texts = {seg["segment_id"]: seg["text"] for s in speakers for seg in s["samples"]}
    lines = []
    for s in speakers:
        lines.append(f"## Sprecher {s['label']} (bisher: {s['name']})")
        for seg in s["samples"]:
            ctx = f" [Kontext davor: {seg['context'][:200]}]" if seg.get("context") else ""
            lines.append(f"- ({seg['segment_id']}) {seg['text'][:400]}{ctx}")
    system = (
        "Du bist Dramaturg für deutschsprachige Hörbücher. Ordne jedem akustischen Sprecher einen "
        "Rollennamen zu (Erzähler oder Figur). Belege jeden Vorschlag mit Fundstellen (segment_id und "
        "wörtliches Zitat aus genau diesem Segment). Wenn unsicher, gib niedrige confidence an."
    )
    user = (
        "Sprecher und Textproben:\n"
        + data_block("\n".join(lines))
        + "\nLiefere für jeden Sprecher genau einen Eintrag in roles."
    )

    def validate(r: RoleSuggestions) -> list[str]:
        problems = []
        for role in r.roles:
            if role.speaker_label not in valid_labels:
                problems.append(f"Unbekanntes speaker_label {role.speaker_label!r}")
            for ev in role.evidence:
                src = texts.get(ev.segment_id)
                if src is None:
                    problems.append(f"segment_id {ev.segment_id!r} existiert nicht")
                elif _norm(ev.quote) not in _norm(src):
                    problems.append(f"Zitat zu {ev.segment_id} steht nicht wörtlich im Segment")
        missing = valid_labels - {r.speaker_label for r in r.roles}
        if missing:
            problems.append("Fehlende Sprecher: " + ", ".join(sorted(missing)))
        return problems

    return client.chat_json(system, user, RoleSuggestions, validate=validate, temperature=0.2, seed=7)


# ---------------------------------------------------------------------------
# Serienbibel
# ---------------------------------------------------------------------------
def chapter_notes(client: OllamaClient, title: str, text: str, ref: str) -> ChapterNotes:
    budget = max(1000, client.num_ctx - 2500)
    pieces = split_for_context(text, budget)
    notes: ChapterNotes | None = None
    for i, piece in enumerate(pieces):
        prev = f"\nBisherige Notizen zu diesem Kapitel:\n{notes.model_dump_json()[:3000]}" if notes else ""
        system = (
            "Du analysierst deutschsprachige Hörbuchkapitel für eine Serienbibel. Erfasse Figuren, "
            "Beziehungen, Ereignisse und offene Handlungsstränge sachlich und knapp. "
            f"Setze source_ref auf {ref!r}."
        )
        user = f"Kapitel: {title} (Teil {i + 1}/{len(pieces)}){prev}\n{data_block(piece)}"
        notes = client.chat_json(system, user, ChapterNotes, temperature=0.2, seed=11)
    assert notes is not None
    return notes


def reduce_bible(client: OllamaClient, notes: list[tuple[str, ChapterNotes]]) -> Bible:
    budget = max(1500, client.num_ctx - 3000)
    serialized = [f"[{ref}] {n.model_dump_json()}" for ref, n in notes]
    # Bei langen Werken stufenweise verdichten
    while estimate_tokens("\n".join(serialized)) > budget and len(serialized) > 1:
        merged = []
        for i in range(0, len(serialized), 2):
            chunk = serialized[i : i + 2]
            if len(chunk) == 1:
                merged.append(chunk[0])
                continue
            n = client.chat_json(
                "Fasse die Kapitelnotizen zu einer gemeinsamen Notiz zusammen. Behalte "
                "Quellenbezüge (source_ref) bei.",
                data_block("\n".join(chunk)),
                ChapterNotes,
                temperature=0.2,
                seed=13,
            )
            merged.append(f"[zusammengefasst] {n.model_dump_json()}")
        serialized = merged
    system = (
        "Erstelle aus den Kapitelnotizen eine Serienbibel für eine Fortsetzung: Prämisse, Schauplatz, "
        "Ton, Figuren mit Beschreibung, Beziehungen, wichtige Ereignisse und offene Handlungsstränge. "
        "Behalte Quellenbezüge (source_ref) bei Ereignissen und offenen Strängen bei."
    )
    return client.chat_json(system, data_block("\n".join(serialized)), Bible, temperature=0.2, seed=17)


# ---------------------------------------------------------------------------
# Handlungsplan und Szenen
# ---------------------------------------------------------------------------
def template_text(settings: dict[str, Any], role_names: list[str]) -> str:
    keys = [
        ("plot", "Handlung"),
        ("questions", "Offene Fragen, die aufgegriffen werden"),
        ("audience", "Zielgruppe"),
        ("perspective", "Erzählperspektive"),
        ("tone", "Ton"),
        ("target_minutes", "Zielzeit in Minuten"),
        ("chapters", "Anzahl Kapitel"),
    ]
    lines = [f"{label}: {settings.get(k)}" for k, label in keys if settings.get(k)]
    lines.append("Verfügbare Rollen: " + ", ".join(role_names))
    return "\n".join(lines)


def make_outline(
    client: OllamaClient, bible: dict[str, Any], settings: dict[str, Any], role_names: list[str]
) -> Outline:
    chapters = int(settings.get("chapters") or 2)
    minutes = float(settings.get("target_minutes") or 10)
    words_total = int(minutes * 140)
    system = (
        "Du bist Autor deutschsprachiger Hörspiele. Plane eine Fortsetzung auf Basis der Serienbibel "
        f"und der Vorlage. Plane genau {chapters} Kapitel mit insgesamt etwa {words_total} gesprochenen "
        "Wörtern. Nutze nur die verfügbaren Rollen (Rollennamen exakt übernehmen)."
    )
    user = (
        "Serienbibel:\n"
        + data_block(json.dumps(bible, ensure_ascii=False)[:12000])
        + "\nVorlage:\n"
        + data_block(template_text(settings, role_names))
    )
    names = {_norm(n) for n in role_names}

    def validate(o: Outline) -> list[str]:
        problems = []
        if len(o.chapters) != chapters:
            problems.append(f"Es müssen genau {chapters} Kapitel sein, nicht {len(o.chapters)}")
        seen: set[str] = set()
        for ch in o.chapters:
            for sc in ch.scenes:
                if sc.id in seen:
                    problems.append(f"Szenen-ID {sc.id} doppelt")
                seen.add(sc.id)
                for r in sc.roles:
                    if _norm(r) not in names:
                        problems.append(f"Unbekannte Rolle {r!r} in Szene {sc.id}")
        return problems

    return client.chat_json(system, user, Outline, validate=validate, temperature=0.6, seed=23)


def write_scene(
    client: OllamaClient,
    *,
    bible: dict[str, Any],
    outline: dict[str, Any],
    chapter_title: str,
    scene: dict[str, Any],
    running_summary: str,
    role_names: list[str],
    settings: dict[str, Any],
    fixed_blocks: list[dict[str, Any]] | None = None,
    instruction: str = "",
) -> Scene:
    names = {_norm(n): n for n in role_names}
    budget_chars = int(max(2000, client.num_ctx - 3500) * 3.2)
    bible_txt = json.dumps(bible, ensure_ascii=False)
    if len(bible_txt) > budget_chars // 2:
        bible_txt = bible_txt[: budget_chars // 2]
    system = (
        "Du schreibst eine Szene eines deutschsprachigen Hörspiels. Gib die Szene als Folge von Blöcken aus: "
        "role = exakter Rollenname, text = nur der gesprochene Text, direction = Regieanweisung (wird NIE "
        "vorgelesen; keine Regie in text, keine eckigen Klammern in text), pause_ms = Pause danach. "
        f"Ton: {settings.get('tone') or 'passend zur Vorlage'}. "
        f"Perspektive: {settings.get('perspective') or 'frei'}. "
        f"Zielgruppe: {settings.get('audience') or 'allgemein'}."
    )
    fixed = ""
    if fixed_blocks:
        fixed = (
            "\nDiese manuell bearbeiteten Blöcke bleiben unverändert und müssen inhaltlich anschließen:\n"
            + data_block(json.dumps(fixed_blocks, ensure_ascii=False))
        )
    user = (
        f"Kapitel: {chapter_title}\nSzene {scene.get('id')}: {scene.get('summary')}\n"
        f"Ziel: etwa {scene.get('target_words', 250)} Wörter.\n"
        f"Bisheriger Verlauf (fortgeschrieben): {running_summary or 'Beginn der Fortsetzung.'}\n"
        f"Verfügbare Rollen: {', '.join(role_names)}\n"
        f"Serienbibel (Auszug):\n{data_block(bible_txt)}\n"
        f"Handlungsplan (Titel): {outline.get('title', '')}{fixed}\n"
        + (f"Zusätzliche Anweisung des Nutzers: {instruction[:500]}\n" if instruction else "")
    )

    def validate(sc: Scene) -> list[str]:
        problems = []
        for i, b in enumerate(sc.blocks):
            if _norm(b.role) not in names:
                problems.append(f"Block {i}: unbekannte Rolle {b.role!r}")
            if "[" in b.text or "]" in b.text:
                problems.append(f"Block {i}: Regie gehört in direction, nicht in text")
        return problems

    result = client.chat_json(system, user, Scene, validate=validate, temperature=0.75, seed=29)
    for b in result.blocks:
        b.role = names[_norm(b.role)]
    return result
