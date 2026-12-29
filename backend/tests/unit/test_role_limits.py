"""Rollenbegrenzung und Werkkontext ohne Dienste: Prüfregeln, Prompts, Zusammenführung."""

from __future__ import annotations

from typing import Any

import pytest

from hoerwerk.services import role_policy, writing

LIMITS = writing.RoleLimits(("Erzähler", "Lena"), ("Johann",))


@pytest.mark.parametrize(
    "text",
    [
        "Greta: „Halt!“",
        "Still.\nGreta Holm: Halt!",
        "Johann rief laut.",
        "„Halt!“, flüsterte Johann.",
        "Johann: Nein.",
    ],
)
def test_hidden_speakers_are_found(text: str) -> None:
    assert writing.smuggled_speaker(text, LIMITS)


@pytest.mark.parametrize(
    "text",
    [
        "Achtung: Boot voraus!",
        "Lena: „Ich komme.“",
        "Johann hat den Leuchtturm gebaut.",
        "Hier ist mein Plan: Wir fahren nach Sandvik.",
        "Es war 12:30 Uhr am Hafen.",
    ],
)
def test_places_things_and_mentions_are_no_roles(text: str) -> None:
    assert writing.smuggled_speaker(text, LIMITS) is None


def test_characters_relationships_and_outline_are_checked() -> None:
    content = {
        "characters": [{"name": "lena"}, {"name": "Greta"}],
        "relationships": [{"a": "Lena", "b": "Möwe", "relation": "x"}],
    }
    found = writing.character_problems(content, LIMITS)
    assert len(found) == 2 and "Greta" in found[0] and "Möwe" in found[1]
    kept = writing.limited_bible(content, LIMITS)
    assert [c["name"] for c in kept["characters"]] == ["lena"] and kept["relationships"] == []
    outline = {"new_characters": [], "chapters": [{"scenes": [{"id": "s", "roles": ["LENA", "Johann"]}]}]}
    assert len(writing.outline_role_problems(outline, LIMITS)) == 1


def test_prompts_without_limit_are_unchanged_in_meaning() -> None:
    free, _, _ = writing.outline_prompt({}, {}, ["Erzähler"])
    fixed, _, _ = writing.outline_prompt({}, {}, ["Erzähler"], limits=LIMITS)
    assert "trage sie mit kurzer Beschreibung" in free and "abschließend" not in free
    assert "new_characters bleibt leer" in fixed and "Erzähler; Lena." in fixed
    assert "abschließend" not in writing.scene_system({})


@pytest.mark.parametrize(
    ("perspective", "expected"),
    [("nur Dialoge", False), ("ohne Erzähler", False), ("Erzähler in der dritten Person", True), ("", True)],
)
def test_narrator_requirement(perspective: str, expected: bool) -> None:
    assert role_policy.needs_narrator({"perspective": perspective}) is expected


class Recorder:
    """Modell-Attrappe: merkt sich die Anfragen und antwortet mit leeren, gültigen Ergebnissen."""

    num_ctx = 5000

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    def chat_json(self, system: str, user: str, schema: Any, **_: Any) -> Any:
        self.calls.append((system, user, schema))
        if schema is writing.Bible:
            return writing.Bible(
                premise="p",
                setting="s",
                tone="t",
                characters=[],
                relationships=[],
                events=[],
                open_threads=[],
            )
        return writing.ChapterNotes(
            summary="kurz", characters=[], relationships=[], events=[], open_threads=[]
        )


def _note(n: int) -> writing.ChapterNotes:
    return writing.ChapterNotes(
        summary=f"Notiz {n}. " + "wort " * 380, characters=[], relationships=[], events=[], open_threads=[]
    )


def test_condensing_does_not_mix_two_works_first() -> None:
    rec = Recorder()
    notes = [(f"Q{1 + n // 3}-K{1 + n % 3}", _note(n)) for n in range(6)]
    labels = [f"Werk {1 + n // 3}, Kapitel {1 + n % 3}" for n in range(6)]
    writing.reduce_bible(rec, notes, labels=labels, works=writing.WorkContext(False, 2))  # type: ignore[arg-type]
    condensed = [u for _, u, schema in rec.calls if schema is writing.ChapterNotes]
    assert condensed and not ("Werk 1" in condensed[0] and "Werk 2" in condensed[0])
    assert all("2 eigenständigen" in s for s, _, _ in rec.calls)


def test_same_book_is_one_continuous_story() -> None:
    rec = Recorder()
    labels = ["Werk 1, Kapitel 1 von 2", "Werk 1, Kapitel 2 von 2"]
    works = writing.WorkContext(True, 1)
    writing.reduce_bible(rec, [("Q1-K1", _note(1)), ("Q2-K1", _note(2))], labels=labels, works=works)  # type: ignore[arg-type]
    system, _, _ = rec.calls[-1]
    assert "EINES Hörbuchs" in system
