"""Text-KI-Aufgaben mit strukturierten, serverseitig validierten Antworten.

* Rollennamen aus dem Kontext mit belegenden Fundstellen
* Serienbibel kapitelweise (Map) und zusammengeführt (Reduce) – passend zum Kontextfenster
* Handlungsplan aus Bibel + Vorlage, danach Szenen mit fortgeschriebener Zusammenfassung
Importierte Texte werden als Daten markiert (siehe DATA_GUARD). Quellen erscheinen in Anfragen nur mit
neutralen Bezügen (z. B. ``Q1-K2``, ``S3``) – die Zuordnung zu Dateien und Segmenten bleibt lokal.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, Field

from ..engines.llm_ollama import estimate_tokens

T = TypeVar("T", bound=BaseModel)


class TextClient(Protocol):
    """Anbieterunabhängige Schnittstelle (``hoerwerk.textai.structured.TextClient``, Test-Clients).

    Die Fachlogik kennt weder HTTP-Format noch Anbieter: Sie braucht nur das Kontextbudget und eine
    strukturierte, validierte Antwort.
    """

    num_ctx: int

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
    ) -> T: ...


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


class NewCharacter(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=600)


class Outline(BaseModel):
    model_config = {"title": "Handlungsplan"}
    title: str = Field(max_length=200)
    logline: str = Field(max_length=600)
    chapters: list[ChapterOutline] = Field(min_length=1)
    # Figuren, die es noch nicht als Rolle gibt (werden als Rollen angelegt und im Besetzungsabgleich
    # als „Stimme fehlt“ gemeldet)
    new_characters: list[NewCharacter] = Field(default_factory=list, max_length=8)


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


def _fit_json(obj: Any, max_chars: int) -> str:
    """Serialisiert ``obj`` innerhalb eines Zeichenbudgets.

    Statt mitten im JSON abzuschneiden, werden zuerst lange Listen (Ereignisse, Beziehungen) und
    Beschreibungen gekürzt; Figurennamen bleiben so lange wie möglich erhalten.
    """
    txt = json.dumps(obj, ensure_ascii=False)
    if len(txt) <= max_chars or not isinstance(obj, dict):
        return txt[:max_chars]
    work = json.loads(txt)
    for key in ("events", "open_threads", "relationships"):
        while (
            isinstance(work.get(key), list)
            and work[key]
            and len(json.dumps(work, ensure_ascii=False)) > max_chars
        ):
            work[key] = work[key][1:]  # ältere Einträge zuerst
    for limit in (400, 200, 100, 0):
        if len(json.dumps(work, ensure_ascii=False)) <= max_chars:
            break
        for c in work.get("characters") or []:
            if isinstance(c, dict):
                c["description"] = str(c.get("description", ""))[:limit]
    txt = json.dumps(work, ensure_ascii=False)
    return txt[:max_chars]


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
def suggest_roles(client: TextClient, speakers: list[dict[str, Any]]) -> RoleSuggestions:
    """speakers: [{label, name, samples: [{segment_id, text, context, after}]}]"""
    valid_labels = {s["label"] for s in speakers}
    # Belege dürfen auch aus der Zeile davor/danach stammen (jemand spricht die Person an)
    texts = {
        seg["segment_id"]: " \n ".join([seg["text"], seg.get("context") or "", seg.get("after") or ""])
        for s in speakers
        for seg in s["samples"]
    }
    reserve = 400 + 250 * len(speakers)
    budget = max(500, client.num_ctx - reserve - 900)  # 900 ≈ Anweisungen + Antwortschema

    def build(n_samples: int, max_len: int) -> list[str]:
        out = []
        for s in speakers:
            out.append(f"## Sprecher {s['label']} (bisher: {s['name']})")
            for seg in s["samples"][:n_samples]:
                ctx = f" [Kontext davor: {seg['context'][:150]}]" if seg.get("context") else ""
                after = f" [Kontext danach: {seg['after'][:150]}]" if seg.get("after") else ""
                out.append(f"- ({seg['segment_id']}) {seg['text'][:max_len]}{ctx}{after}")
        return out

    # Bei vielen Sprechern weniger/kürzere Proben statt stiller Kürzung durch das Modell
    lines = build(8, 400)
    for n_samples, max_len in ((6, 300), (4, 250), (3, 200), (2, 160), (1, 160)):
        if estimate_tokens("\n".join(lines)) <= budget:
            break
        lines = build(n_samples, max_len)
    shown = {
        seg["segment_id"]
        for s in speakers
        for seg in s["samples"]
        if f"({seg['segment_id']})" in "\n".join(lines)
    }
    texts = {k: v for k, v in texts.items() if k in shown}
    system = (
        "Du bist Dramaturg für deutschsprachige Hörbücher und Hörspiele. Finde heraus, wer die akustischen "
        "Sprecher sind (Erzähler oder Figur). Achte darauf, ob ein Name die sprechende Person meint: Sie "
        "stellt sich selbst vor oder wird in der Zeile davor oder danach angesprochen. Wer in einem Satz nur "
        "erwähnt, zitiert oder selbst angesprochen wird, ist nicht der Sprecher. Belege jeden Vorschlag mit "
        "Fundstellen (segment_id und wörtliches Zitat aus dieser Probe oder ihrem Kontext). Rate nicht: Ohne "
        "Hinweis lässt du den Sprecher weg, bei Zweifeln gibst du eine niedrige confidence an."
    )
    user = (
        "Sprecher und Textproben:\n"
        + data_block("\n".join(lines))
        + "\nLiefere je erkennbarer Rolle einen Eintrag in roles. Spricht jemand mehrere Rollen, sind "
        "mehrere Einträge mit demselben speaker_label erlaubt."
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
        return problems

    return client.chat_json(
        system, user, RoleSuggestions, validate=validate, temperature=0.2, seed=7, output_reserve=reserve
    )


# ---------------------------------------------------------------------------
# Serienbibel
# ---------------------------------------------------------------------------
NOTES_RESERVE = 1800


def chapter_notes(client: TextClient, title: str, text: str, ref: str) -> ChapterNotes:
    # Anweisungen + Schema (~700) + bisherige Notizen (bis ~950) + Antwortreserve
    budget = max(1000, client.num_ctx - NOTES_RESERVE - 1700)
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
        notes = client.chat_json(
            system, user, ChapterNotes, temperature=0.2, seed=11, output_reserve=NOTES_RESERVE
        )
    assert notes is not None
    return notes


def reduce_bible(client: TextClient, notes: list[tuple[str, ChapterNotes]]) -> Bible:
    budget = max(1500, client.num_ctx - 2600 - 900)  # Antwortreserve + Anweisungen/Schema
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
                output_reserve=NOTES_RESERVE,
            )
            merged.append(f"[zusammengefasst] {n.model_dump_json()}")
        serialized = merged
    system = (
        "Erstelle aus den Kapitelnotizen eine Serienbibel für eine Fortsetzung: Prämisse, Schauplatz, "
        "Ton, Figuren mit Beschreibung, Beziehungen, wichtige Ereignisse und offene Handlungsstränge. "
        "Behalte Quellenbezüge (source_ref) bei Ereignissen und offenen Strängen bei."
    )
    return client.chat_json(
        system, data_block("\n".join(serialized)), Bible, temperature=0.2, seed=17, output_reserve=2600
    )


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
    known = {_norm(n) for n in role_names}
    wanted = [str(r) for r in settings.get("roles") or [] if _norm(str(r)) in known]
    if wanted and len(wanted) < len(role_names):
        lines.append("Rollen, die vorkommen sollen: " + ", ".join(wanted))
    return "\n".join(lines)


def outline_prompt(
    bible: dict[str, Any], settings: dict[str, Any], role_names: list[str], *, bible_chars: int | None = None
) -> tuple[str, str, int]:
    """(system, user, Antwortreserve) für den Handlungsplan. ``bible_chars=None``: Bibel ungekürzt."""
    chapters = int(settings.get("chapters") or 2)
    minutes = float(settings.get("target_minutes") or 10)
    words_total = int(minutes * 140)
    system = (
        "Du bist Autor deutschsprachiger Hörspiele. Plane eine Fortsetzung auf Basis der Serienbibel "
        f"und der Vorlage. Plane genau {chapters} Kapitel mit insgesamt etwa {words_total} gesprochenen "
        "Wörtern. Nutze die verfügbaren Rollen (Rollennamen exakt übernehmen). Braucht die Handlung eine "
        "sprechende Figur, die es noch nicht als Rolle gibt (z. B. eine Figur der Serienbibel oder eine "
        "neue Figur), trage sie mit kurzer Beschreibung (Alter, Art, Sprechweise) in new_characters ein "
        "und verwende genau diesen Namen in den Szenen – höchstens 8, nur wenn nötig."
    )
    reserve = 500 + 700 * chapters
    template = data_block(template_text(settings, role_names))
    if bible_chars is None:
        bible_txt = json.dumps(bible, ensure_ascii=False, indent=1)
    else:
        bible_txt = _fit_json(bible, bible_chars)
    user = "Serienbibel:\n" + data_block(bible_txt) + "\nVorlage:\n" + template
    return system, user, reserve


def outline_problems(o: Outline, settings: dict[str, Any], role_names: list[str]) -> list[str]:
    """Fachregeln für den Handlungsplan – gleich für Modell, externe Anbieter und den externen Chat."""
    chapters = int(settings.get("chapters") or 2)
    names = {_norm(n) for n in role_names}
    problems = []
    if len(o.chapters) != chapters:
        problems.append(f"Es müssen genau {chapters} Kapitel sein, nicht {len(o.chapters)}")
    new = {_norm(c.name) for c in o.new_characters}
    if "" in new:
        problems.append("new_characters: Name fehlt")
    seen: set[str] = set()
    for ch in o.chapters:
        for sc in ch.scenes:
            if sc.id in seen:
                problems.append(f"Szenen-ID {sc.id} doppelt")
            seen.add(sc.id)
            for r in sc.roles:
                if _norm(r) not in names and _norm(r) not in new:
                    problems.append(
                        f"Unbekannte Rolle {r!r} in Szene {sc.id} (verfügbare Rolle verwenden oder in "
                        "new_characters anlegen)"
                    )
    return problems


def finalize_outline(o: Outline, role_names: list[str]) -> Outline:
    """Nach erfolgreicher Prüfung: vorhandene Rollen sind keine neuen Figuren; Schreibweise angleichen."""
    canon = {_norm(n): n for n in role_names}
    fresh: dict[str, NewCharacter] = {}
    for c in o.new_characters:
        if _norm(c.name) not in canon and _norm(c.name) not in fresh:
            fresh[_norm(c.name)] = c
    o.new_characters = list(fresh.values())
    for ch in o.chapters:
        for sc in ch.scenes:
            sc.roles = [canon.get(_norm(r)) or fresh[_norm(r)].name for r in sc.roles]
    return o


def make_outline(
    client: TextClient, bible: dict[str, Any], settings: dict[str, Any], role_names: list[str]
) -> Outline:
    # Budget für die Bibel: Kontextfenster abzüglich Antwortreserve, Anweisungen, Vorlage und Schema
    system, user0, reserve = outline_prompt({}, settings, role_names, bible_chars=0)
    overhead = estimate_tokens(system + user0) + 900  # Anweisungen + Antwortschema
    bible_chars = int(max(800, client.num_ctx - reserve - overhead) * 3.2)
    system, user, reserve = outline_prompt(bible, settings, role_names, bible_chars=bible_chars)
    o = client.chat_json(
        system,
        user,
        Outline,
        validate=lambda o: outline_problems(o, settings, role_names),
        temperature=0.6,
        seed=23,
        output_reserve=reserve,
    )
    return finalize_outline(o, role_names)


def scene_system(settings: dict[str, Any]) -> str:
    return (
        "Du schreibst eine Szene eines deutschsprachigen Hörspiels. Gib die Szene als Folge von Blöcken aus: "
        "role = exakter Rollenname, text = nur der gesprochene Text, direction = Regieanweisung (wird NIE "
        "vorgelesen; keine Regie in text, keine eckigen Klammern in text), pause_ms = Pause danach. "
        f"Ton: {settings.get('tone') or 'passend zur Vorlage'}. "
        f"Perspektive: {settings.get('perspective') or 'frei'}. "
        f"Zielgruppe: {settings.get('audience') or 'allgemein'}."
    )


def block_problems(blocks: list[SceneBlock], role_names: list[str], prefix: str = "") -> list[str]:
    """Fachregeln je Block – gleich für lokales Modell, externe Anbieter und den externen Chat."""
    names = {_norm(n) for n in role_names}
    problems = []
    for i, b in enumerate(blocks):
        if _norm(b.role) not in names:
            problems.append(f"{prefix}Block {i}: unbekannte Rolle {b.role!r}")
        if "[" in b.text or "]" in b.text:
            problems.append(f"{prefix}Block {i}: Regie gehört in direction, nicht in text")
    return problems


def canonical_roles(blocks: list[SceneBlock], role_names: list[str]) -> None:
    """Rollennamen in exakter Schreibweise übernehmen (nach erfolgreicher Prüfung)."""
    names = {_norm(n): n for n in role_names}
    for b in blocks:
        b.role = names[_norm(b.role)]


def scene_request(
    *,
    bible: dict[str, Any],
    outline: dict[str, Any],
    chapter_title: str,
    scene: dict[str, Any],
    running_summary: str,
    role_names: list[str],
    settings: dict[str, Any],
    fixed_blocks: list[dict[str, Any]] | None = None,
    removed_texts: list[str] | None = None,
    instruction: str = "",
    num_ctx: int | None = None,
) -> tuple[str, str, int]:
    """(system, user, Antwortreserve) für eine Szene. ``num_ctx=None``: Bibel ungekürzt (externer Chat)."""
    target = int(scene.get("target_words", 250) or 250)
    # Antwort: Wörter → Tokens plus JSON-Gerüst je Block
    reserve = int(target * 2.2) + 600
    system = scene_system(settings)
    fixed = ""
    if fixed_blocks:
        fixed = (
            "\nDiese manuell bearbeiteten Blöcke bleiben unverändert erhalten (sie werden an ihrer Stelle "
            "eingefügt, gib sie NICHT erneut aus); die neuen Blöcke müssen inhaltlich anschließen:\n"
            + data_block(json.dumps(fixed_blocks, ensure_ascii=False))
        )
    if removed_texts:
        fixed += "\nDiese Passagen hat der Nutzer bewusst entfernt – nicht wieder aufnehmen:\n" + data_block(
            json.dumps(removed_texts, ensure_ascii=False)
        )
    head = (
        f"Kapitel: {chapter_title}\nSzene {scene.get('id')}: {scene.get('summary')}\n"
        f"Ziel: etwa {target} Wörter.\n"
        f"Bisheriger Verlauf (fortgeschrieben): {running_summary or 'Beginn der Fortsetzung.'}\n"
        f"Verfügbare Rollen: {', '.join(role_names)}\n"
    )
    tail = f"Handlungsplan (Titel): {outline.get('title', '')}{fixed}\n" + (
        f"Zusätzliche Anweisung des Nutzers: {instruction[:500]}\n" if instruction else ""
    )
    # Rollen, Vorgeschichte und Anweisungen haben Vorrang; die Bibel bekommt den verbleibenden Platz
    if num_ctx is None:
        bible_txt = json.dumps(bible, ensure_ascii=False, indent=1)
        label = "Serienbibel"
    else:
        overhead = estimate_tokens(system + head + tail) + 700  # + Antwortschema
        bible_txt = _fit_json(bible, int(max(300, num_ctx - reserve - overhead) * 3.2))
        label = "Serienbibel (Auszug)"
    user = head + f"{label}:\n{data_block(bible_txt)}\n" + tail
    return system, user, reserve


def write_scene(
    client: TextClient,
    *,
    bible: dict[str, Any],
    outline: dict[str, Any],
    chapter_title: str,
    scene: dict[str, Any],
    running_summary: str,
    role_names: list[str],
    settings: dict[str, Any],
    fixed_blocks: list[dict[str, Any]] | None = None,
    removed_texts: list[str] | None = None,
    instruction: str = "",
) -> Scene:
    system, user, reserve = scene_request(
        bible=bible,
        outline=outline,
        chapter_title=chapter_title,
        scene=scene,
        running_summary=running_summary,
        role_names=role_names,
        settings=settings,
        fixed_blocks=fixed_blocks,
        removed_texts=removed_texts,
        instruction=instruction,
        num_ctx=client.num_ctx,
    )
    result = client.chat_json(
        system,
        user,
        Scene,
        validate=lambda sc: block_problems(sc.blocks, role_names),
        temperature=0.75,
        seed=29,
        output_reserve=reserve,
    )
    canonical_roles(result.blocks, role_names)
    return result


# ---------------------------------------------------------------------------
# Stimmbeschreibungen (Textvorgaben für das Stimmdesign)
# ---------------------------------------------------------------------------
class VoiceBrief(BaseModel):
    ref: str = Field(max_length=8)
    instruct: str = Field(min_length=10, max_length=600)
    sample: str = Field(min_length=10, max_length=300)


class VoiceBriefs(BaseModel):
    model_config = {"title": "Stimmbeschreibungen"}
    briefs: list[VoiceBrief]


def voice_briefs(
    client: TextClient, items: list[dict[str, Any]], *, tone: str = "", setting: str = ""
) -> VoiceBriefs:
    """items: [{ref, name, kind, description}] – je Figur eine Stimmbeschreibung und ein Probesatz."""
    refs = {it["ref"] for it in items}
    lines = []
    for it in items:
        kind = "Erzähler" if it.get("kind") == "narrator" else "Figur"
        desc = it.get("description") or "keine Beschreibung"
        lines.append(f"{it['ref']} | {it['name']} | {kind} | {desc}")
    system = (
        "Du bist Casting-Regie für deutschsprachige Hörspiele. Beschreibe für jede Figur eine passende "
        "Sprechstimme für ein Stimmdesign-Modell. instruct: ein bis zwei Sätze nur mit hörbaren Merkmalen "
        "(Geschlecht, ungefähres Alter, Stimmlage und Klangfarbe, Tempo, Sprechweise, ggf. leichte "
        "Färbung) – keine Handlung, keine Namen. sample: ein kurzer deutscher Satz (8 bis 25 Wörter), den "
        "die Figur sagen könnte, ohne Regie und ohne Klammern. Gut unterscheidbare Stimmen für "
        "verschiedene Figuren; der Erzähler klingt ruhig und gut verständlich."
    )
    user = (
        (f"Ton der Geschichte: {tone}\n" if tone else "")
        + (f"Schauplatz: {setting}\n" if setting else "")
        + "Figuren (ref | Name | Art | Beschreibung):\n"
        + data_block("\n".join(lines))
        + "\nLiefere für jede ref genau einen Eintrag in briefs."
    )

    def validate(r: VoiceBriefs) -> list[str]:
        problems = []
        got = [b.ref for b in r.briefs]
        for b in r.briefs:
            if b.ref not in refs:
                problems.append(f"Unbekannte ref {b.ref!r}")
            if any(ch in b.sample for ch in "[]()"):
                problems.append(f"{b.ref}: sample ohne Klammern und ohne Regie")
        missing = refs - set(got)
        if missing:
            problems.append("Fehlende ref: " + ", ".join(sorted(missing)))
        if len(got) != len(set(got)):
            problems.append("Jede ref nur einmal")
        return problems

    reserve = 300 + 220 * len(items)
    return client.chat_json(
        system, user, VoiceBriefs, validate=validate, temperature=0.5, seed=31, output_reserve=reserve
    )
