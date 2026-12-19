"""Besetzungsabgleich ohne Dienste: Namensabgleich, Regelvorgaben, Text-KI-Schemas (erfundene Figuren)."""

from __future__ import annotations

from typing import Any

import pytest

from hoerwerk.models import Role
from hoerwerk.services import casting, writing


def _role(rid: str, name: str, kind: str = "character", **kw: Any) -> Role:
    r = Role(id=rid, project_id="p", name=name, kind=kind, color="#335577", **kw)
    r.bible_name = kw.get("bible_name")
    return r


CHARS = [
    casting.Character("Lena Berg", "Junge Fischerin, Anfang zwanzig, neugierig."),
    casting.Character("Johann", "Lenas Großvater, alter Leuchtturmwärter, brummig."),
    casting.Character("Kapitän Ole", "Kapitän der Fähre, gemütlich."),
    casting.Character("Ole Svensson", "Fischhändler am Hafen."),
]


def test_match_exact_partial_and_linked() -> None:
    roles = [
        _role("r1", "Erzähler", "narrator"),
        _role("r2", "Lena"),  # Teilname, eindeutig
        _role("r3", "johann"),  # gleicher Name, andere Schreibweise
        _role("r4", "Ole"),  # „Kapitän Ole“ ist schon verknüpft → eindeutig „Ole Svensson“
        _role("r5", "Fährmann", bible_name="Kapitän Ole"),  # ausdrücklich verknüpft
    ]
    m = casting.match_characters(roles, CHARS)
    assert m["r2"] == (0, "partial")
    assert m["r3"] == (1, "name")
    assert m["r5"] == (2, "linked")
    assert m["r4"] == (3, "partial")
    assert "r1" not in m


def test_partial_match_needs_uniqueness() -> None:
    roles = [_role("a", "Ole")]
    m = casting.match_characters(roles, CHARS)
    assert m == {}  # „Kapitän Ole“ und „Ole Svensson“ – mehrdeutig, lieber keine Zuordnung
    roles = [_role("a", "Ole"), _role("b", "Svensson")]
    m = casting.match_characters(roles, CHARS)
    # „Svensson“ ist eindeutig; danach bleibt für „Ole“ nur noch „Kapitän Ole“
    assert m == {"b": (3, "partial"), "a": (2, "partial")}
    roles = [_role("a", "Ole"), _role("b", "Ole")]
    assert casting.match_characters(roles, CHARS[2:]) == {}


def test_titles_do_not_count_as_names() -> None:
    assert casting.name_tokens("Kommissarin Dr. Lena Berg") == {"lena", "berg"}
    assert casting.name_tokens("Der alte Johann") == {"johann"}


def test_rule_brief_derives_audible_traits() -> None:
    instruct, sample = casting.rule_brief("Lena Berg", "character", CHARS[0].description)
    assert instruct.startswith("Weibliche Stimme, jung und frisch")
    assert "Fischerin" in instruct and sample.startswith("Ich bin Lena.")
    instruct, _ = casting.rule_brief("Johann", "character", CHARS[1].description)
    assert instruct.startswith("Männliche Stimme, älter und reif")
    instruct, _ = casting.rule_brief("Mia", "character", "Ein 9-jähriges Mädchen")
    assert "kindlich" in instruct
    instruct, sample = casting.rule_brief("Erzähler", "narrator", "", tone="ruhig, geheimnisvoll")
    assert "Erzählstimme" in instruct and "ruhig, geheimnisvoll" in instruct
    assert "[" not in sample and len(sample) >= 5
    # lange Beschreibung wird gekürzt, Grenzen des Stimmdesigns bleiben eingehalten
    instruct, _ = casting.rule_brief("X", "character", "sehr " * 400)
    assert len(instruct) <= casting.MAX_INSTRUCT


def test_clean_sample_removes_direction() -> None:
    assert casting.clean_sample("Hallo [flüsternd] du (leise) da.") == "Hallo du da."


def test_brief_source_never_sends_suggestion_reason_externally() -> None:
    sug = _role("s", "Sprecher 2", description="Sagt im Segment: „wörtliches Zitat“", origin="speaker")
    sug.suggested = True
    manual = _role("m", "Greta", description="Hafenmeisterin", origin="manual")
    manual.suggested = False
    assert casting.brief_source(sug, None, external=True) == ""
    assert casting.brief_source(sug, None, external=False).startswith("Sagt")
    assert casting.brief_source(manual, None, external=True) == "Hafenmeisterin"
    assert casting.brief_source(manual, CHARS[0], external=True) == CHARS[0].description


# ---------------------------------------------------------------------------
# Text-KI: strukturierte Antworten werden serverseitig geprüft
# ---------------------------------------------------------------------------
class ScriptedClient:
    """Liefert vorbereitete Antworten nacheinander und sammelt die Prüfbefunde."""

    num_ctx = 8192

    def __init__(self, answers: list[dict[str, Any]]) -> None:
        self.answers = answers
        self.problems: list[list[str]] = []
        self.prompts: list[str] = []

    def chat_json(self, system: str, user: str, schema: Any, *, validate: Any = None, **kw: Any) -> Any:
        self.prompts.append(system + "\n" + user)
        for a in self.answers:
            obj = schema.model_validate(a)
            problems = validate(obj) if validate else []
            self.problems.append(problems)
            if not problems:
                return obj
        raise AssertionError(f"keine gültige Antwort: {self.problems}")


ITEMS = [
    {"ref": "F1", "name": "Erzähler", "kind": "narrator", "description": ""},
    {"ref": "F2", "name": "Greta Holm", "kind": "character", "description": "Hafenmeisterin"},
]


def test_voice_briefs_validation_requires_every_ref_without_brackets() -> None:
    bad = {"briefs": [{"ref": "F1", "instruct": "Ruhige Erzählstimme.", "sample": "Es war [leise] einmal."}]}
    good = {
        "briefs": [
            {"ref": "F1", "instruct": "Ruhige, warme Erzählstimme.", "sample": "Es war einmal ein Hafen."},
            {
                "ref": "F2",
                "instruct": "Weibliche, ältere, raue Stimme.",
                "sample": "Hier legt heute keiner ab.",
            },
        ]
    }
    c = ScriptedClient([bad, good])
    r = writing.voice_briefs(c, ITEMS, tone="ruhig")
    assert {b.ref for b in r.briefs} == {"F1", "F2"}
    assert any("Fehlende ref: F2" in p for p in c.problems[0])
    assert any("Klammern" in p for p in c.problems[0])
    # Inhalte nur als Daten markiert
    assert "<<<QUELLE>>>" in c.prompts[0] and "F2 | Greta Holm | Figur | Hafenmeisterin" in c.prompts[0]


def _outline(roles: list[str], new: list[dict[str, str]] | None = None) -> dict[str, Any]:
    return {
        "title": "Fortsetzung",
        "logline": "…",
        "chapters": [
            {
                "title": "Kapitel 1",
                "summary": "…",
                "scenes": [{"id": "s1", "summary": "…", "roles": roles, "target_words": 60}],
            }
        ],
        "new_characters": new or [],
    }


def test_outline_accepts_new_characters_and_rejects_unknown() -> None:
    unknown = _outline(["Erzähler", "Greta Holm"])
    good = _outline(
        ["erzähler", "Greta Holm", "LENA"],
        [{"name": "Greta Holm", "description": "Hafenmeisterin"}, {"name": "Lena", "description": "doppelt"}],
    )
    c = ScriptedClient([unknown, good])
    o = writing.make_outline(c, {"premise": "…"}, {"chapters": 1}, ["Erzähler", "Lena"])
    assert any("Unbekannte Rolle 'Greta Holm'" in p for p in c.problems[0])
    # vorhandene Rolle ist keine neue Figur; Schreibweise wird an die Rolle angeglichen
    assert [n.name for n in o.new_characters] == ["Greta Holm"]
    assert o.chapters[0].scenes[0].roles == ["Erzähler", "Greta Holm", "Lena"]
    assert "new_characters" in c.prompts[0]


@pytest.mark.parametrize(
    ("wanted", "expected"),
    [(["Lena"], "Rollen, die vorkommen sollen: Lena"), (["Erzähler", "Lena"], None), ([], None)],
)
def test_template_passes_wanted_roles(wanted: list[str], expected: str | None) -> None:
    txt = writing.template_text({"plot": "Sturm", "roles": wanted}, ["Erzähler", "Lena"])
    assert "Verfügbare Rollen: Erzähler, Lena" in txt
    if expected:
        assert expected in txt
    else:
        assert "vorkommen sollen" not in txt
