"""Externer Chat: Antwort-Erkennung, Schema- und Fachprüfung, Korrektur-Prompt, gleiche Prompts."""

from __future__ import annotations

import json

import pytest

from hoerwerk.services import external_chat as xc
from hoerwerk.services import writing

ROLES = ["Erzähler", "Frieda"]


def test_extract_json_prefers_fenced_block_and_ignores_prose() -> None:
    reply = 'Gern! Hier ist das Ergebnis:\n```json\n{"a": 1}\n```\nViel Spaß damit {nicht json}'
    assert xc.extract_json(reply) == {"a": 1}


def test_extract_json_without_fence_and_with_surrounding_text() -> None:
    assert xc.extract_json('Antwort: {"b": [1, 2]} – fertig') == {"b": [1, 2]}


@pytest.mark.parametrize("reply", ["", "   ", "Leider kann ich das nicht.", '```json\n{"a": \n```'])
def test_extract_json_reports_problem(reply: str) -> None:
    with pytest.raises(xc.ReplyProblems) as exc:
        xc.extract_json(reply)
    assert exc.value.problems


def test_scene_rules_are_shared_with_model_path() -> None:
    sc = writing.Scene(
        blocks=[
            writing.SceneBlock(role="frieda", text="Hallo [lacht]"),
            writing.SceneBlock(role="Unbekannt", text="Wer da?"),
        ],
        scene_summary="x",
    )
    problems = writing.block_problems(sc.blocks, ROLES)
    assert any("Regie gehört in direction" in p for p in problems)
    assert any("unbekannte Rolle 'Unbekannt'" in p for p in problems)
    ok = [writing.SceneBlock(role="frieda", text="Hallo")]
    assert writing.block_problems(ok, ROLES) == []
    writing.canonical_roles(ok, ROLES)
    assert ok[0].role == "Frieda"


def test_outline_rules() -> None:
    o = writing.Outline.model_validate(
        {
            "title": "T",
            "logline": "L",
            "chapters": [
                {
                    "title": "K1",
                    "summary": "s",
                    "scenes": [
                        {"id": "s1", "summary": "a", "roles": ["Frieda"], "target_words": 100},
                        {"id": "s1", "summary": "b", "roles": ["Niemand"], "target_words": 100},
                    ],
                }
            ],
        }
    )
    problems = writing.outline_problems(o, {"chapters": 2}, ROLES)
    assert any("genau 2 Kapitel" in p for p in problems)
    assert any("doppelt" in p for p in problems)
    assert any("Niemand" in p for p in problems)


def test_parse_reports_schema_errors_with_location() -> None:
    reply = json.dumps({"scenes": [{"id": "s1", "blocks": [], "scene_summary": "x"}]})
    with pytest.raises(xc.ReplyProblems) as exc:
        xc._parse("chapter", reply)
    assert any(p.startswith("scenes.0.blocks") for p in exc.value.problems)


def test_correction_prompt_lists_problems_and_demands_json() -> None:
    text = xc.correction_prompt("scene", ["Block 0: unbekannte Rolle 'X'"])
    assert "- Block 0: unbekannte Rolle 'X'" in text
    assert "```json" in text and "Szene" in text


def test_full_prompt_is_identical_to_model_prompt_except_bible_budget() -> None:
    """Der externe Chat bekommt dieselben Anweisungen – nur die Bibel ungekürzt."""
    bible = {"premise": "P " * 3000, "characters": [{"name": "Frieda", "description": "D"}]}
    settings = {"chapters": 1, "tone": "heiter"}
    s_full, u_full, _ = writing.outline_prompt(bible, settings, ROLES)
    s_cut, u_cut, _ = writing.outline_prompt(bible, settings, ROLES, bible_chars=500)
    assert s_full == s_cut
    assert len(u_full) > len(u_cut)
    kw = {
        "bible": bible,
        "outline": {"title": "T"},
        "chapter_title": "K",
        "scene": {"id": "s1", "summary": "x", "target_words": 100},
        "running_summary": "",
        "role_names": ROLES,
        "settings": settings,
    }
    sys_a, user_a, _ = writing.scene_request(**kw)  # type: ignore[arg-type]
    sys_b, user_b, _ = writing.scene_request(**kw, num_ctx=4096)  # type: ignore[arg-type]
    assert sys_a == sys_b
    assert "Serienbibel:\n" in user_a and "Serienbibel (Auszug):" in user_b
    assert len(user_a) > len(user_b)


def test_markdown_package_contains_schema_example_and_rules() -> None:
    md = xc._md("chapter", "SYSTEM", "AUFGABE", "MATERIAL")
    assert "KapitelSzenen" in md
    assert "ausschließlich" in md
    assert md.count("```json") >= 2
