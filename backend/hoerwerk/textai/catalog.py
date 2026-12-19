"""Aufgaben der Text-KI, Datenarten, Datenumfang und Vorlagen."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TaskDef:
    id: str
    label: str
    job: str  # Auftragsart
    level: int  # benötigter Datenumfang: 1 = Zusammenfassungen/Vorgaben, 2 = Transkriptausschnitte
    categories: tuple[str, ...]
    description: str


TASKS: dict[str, TaskDef] = {
    t.id: t
    for t in (
        TaskDef(
            "suggest_roles",
            "Rollen vorschlagen",
            "suggest_roles",
            2,
            ("transkriptausschnitte", "kontextsegmente"),
            "Kurze Textproben je Sprecher (mit Kontext davor) aus freigegebenen Transkripten.",
        ),
        TaskDef(
            "voice_briefs",
            "Stimmen beschreiben",
            "voice_briefs",
            1,
            ("zusammenfassungen", "schreibvorgaben"),
            "Figurennamen mit Beschreibung aus der Freigabefassung der Serienbibel bzw. aus deinen "
            "Rollenangaben, Ton und Schauplatz – keine Transkripte, keine Audiodateien, keine Stimmen.",
        ),
        TaskDef(
            "chapter_notes",
            "Kapitel analysieren",
            "bible",
            2,
            ("transkriptausschnitte",),
            "Kapiteltexte aus freigegebenen Transkripten, abschnittsweise.",
        ),
        TaskDef(
            "series_bible",
            "Serienbibel zusammenführen",
            "bible",
            1,
            ("zusammenfassungen",),
            "Kapitelnotizen (Zusammenfassungen) mit neutralen Quellenbezügen, inkl. Zwischenverdichtung.",
        ),
        TaskDef(
            "outline",
            "Handlung planen",
            "outline",
            1,
            ("zusammenfassungen", "schreibvorgaben"),
            "Freigabefassung der Serienbibel, Vorlage (Handlung, Ton, Zielgruppe …) und Rollennamen.",
        ),
        TaskDef(
            "scenes",
            "Szenen schreiben",
            "scenes",
            1,
            ("zusammenfassungen", "schreibvorgaben", "skripttext"),
            "Freigabefassung der Serienbibel, Handlungsplan, bisheriger Verlauf, Rollennamen.",
        ),
        TaskDef(
            "rewrite_scene",
            "Szene überarbeiten",
            "rewrite_scene",
            1,
            ("zusammenfassungen", "schreibvorgaben", "skripttext"),
            "Wie „Szenen schreiben“, zusätzlich manuell bearbeitete Blöcke und deine Anweisung.",
        ),
        TaskDef(
            "sound_design",
            "Vertonung planen",
            "sound_design",
            1,
            ("skripttext",),
            "Skripttext je Szene (Rolle, Text, Regieanweisung) mit neutralen Blockbezügen – keine "
            "Quelltranskripte, keine Audiodateien.",
        ),
    )
}
TASK_IDS = list(TASKS)
DEFAULT_TASK = "_default"

JOB_TASKS: dict[str, list[str]] = {
    "suggest_roles": ["suggest_roles"],
    "voice_briefs": ["voice_briefs"],
    "bible": ["chapter_notes", "series_bible"],
    "outline": ["outline"],
    "scenes": ["scenes"],
    "rewrite_scene": ["rewrite_scene"],
    "sound_design": ["sound_design"],
}
TEXT_JOB_KINDS = frozenset(JOB_TASKS)

CATEGORY_LABEL = {
    "transkriptausschnitte": "Ausschnitte aus freigegebenen Transkripten",
    "kontextsegmente": "Kontextsätze vor den Textproben",
    "zusammenfassungen": "Geprüfte Zusammenfassungen (Kapitelnotizen bzw. Serienbibel)",
    "schreibvorgaben": "Schreibvorgaben (Vorlage, Rollennamen)",
    "skripttext": "Skripttext der Fortsetzung",
}

DATA_SCOPES: dict[str, tuple[int, str]] = {
    "local_only": (0, "Nur lokal"),
    "summaries": (1, "Nur geprüfte Zusammenfassungen und Schreibvorgaben"),
    "excerpts": (2, "Auch genehmigte Transkriptausschnitte"),
}

MODES = {
    "local": "Nur lokal",
    "hybrid": "Hybrid (lokal und extern)",
    "external": "Text-KI extern",
}

TEMPLATES = {
    "local": "Nur lokal",
    "hybrid": "Lokal analysieren, extern schreiben",
    "external": "Text-KI extern",
}
# Vorlage „Lokal analysieren, extern schreiben“
HYBRID_LOCAL_TASKS = ("suggest_roles", "voice_briefs", "chapter_notes", "series_bible", "sound_design")
HYBRID_EXTERNAL_TASKS = ("outline", "scenes", "rewrite_scene")

# Prompt- und Schemaversion für Cache-Schlüssel (bei inhaltlichen Prompt-Änderungen erhöhen)
PROMPT_VERSION = 2
