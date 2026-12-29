"""Schritt 5 „Nur vorhandene Rollen verwenden“: harte Grenze über alle Wege, ohne Teiländerungen."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from hoerwerk.db import session_scope
from hoerwerk.models import Role, ScriptBlock, ScriptVersion, SeriesBible

from . import test_textai_flow as tf
from .test_textai_flow import all_local, hybrid, profiles

wire = tf.wire
api = tf.api

NAMES = ["Erzähler", "Lena", "Johann"]
BIBLE = {
    "premise": "Lena sucht das Licht.",
    "setting": "Sandvik",
    "tone": "ruhig",
    "characters": [
        {"name": "Lena", "description": "Enkelin."},
        {"name": "Johann", "description": "Großvater."},
    ],
    "relationships": [{"a": "Lena", "b": "Johann", "relation": "Enkelin und Großvater"}],
    "events": [],
    "open_threads": [],
}
OUTLINE = {
    "title": "Das Licht",
    "logline": "Lena bricht auf.",
    "chapters": [
        {
            "title": "Kapitel 1",
            "summary": "Aufbruch.",
            "scenes": [
                {"id": "k1s1", "summary": "Am Hafen.", "roles": ["Lena"], "target_words": 60},
                {"id": "k1s2", "summary": "Am Turm.", "roles": ["Johann"], "target_words": 60},
            ],
        }
    ],
}


def fenced(obj: Any) -> str:
    return "```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```"


def scene(role: str = "Lena", text: str = "Dort brennt Licht.") -> dict[str, Any]:
    return {
        "blocks": [{"role": role, "text": text, "direction": "", "pause_ms": 300}],
        "scene_summary": "Licht.",
    }


@pytest.fixture()
def strict(api: Any) -> tuple[Any, str, dict[str, str]]:
    pid = api.post("/api/projects", {"title": "Rollenlimit", "existing_roles_only": True})["id"]
    roles = {
        n: api.post(
            f"/api/projects/{pid}/roles", {"name": n, "kind": "narrator" if n == "Erzähler" else "character"}
        )["id"]
        for n in NAMES
    }
    return api, pid, roles


def snapshot(pid: str) -> dict[str, Any]:
    """Alles, was ein abgelehntes Ergebnis nicht verändern darf."""
    with session_scope() as db:
        vs = db.scalars(select(ScriptVersion).where(ScriptVersion.project_id == pid)).all()
        b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == pid))
        return {
            "roles": sorted(db.scalars(select(Role.name).where(Role.project_id == pid))),
            "versions": sorted((v.id, json.dumps(v.outline, sort_keys=True)) for v in vs),
            "blocks": db.scalar(
                select(func.count(ScriptBlock.id)).where(ScriptBlock.version_id.in_([v.id for v in vs]))
            ),
            "bible": (b.version, json.dumps(b.content, sort_keys=True)) if b else None,
        }


def template(api: Any, pid: str, **settings: Any) -> str:
    v = api.post(
        f"/api/projects/{pid}/script/versions",
        {"mode": "template", "settings": {"chapters": 1, "target_minutes": 2, **settings}},
    )
    return str(v["id"])


def run(api: Any, url: str, body: Any = None) -> dict[str, Any]:
    return dict(api.get(f"/api/jobs/{api.post(url, body)['id']}"))


def seeded(api: Any, pid: str) -> None:
    with session_scope() as db:
        tf._source(
            db,
            pid,
            0,
            "quelle.m4b",
            ["Lena und Johann sahen das Licht.", "Der Kapitän rief nach der Möwe.", "Warum wurde es dunkel?"],
        )


# ---------------------------------------------------------------------------
# Lokale Erzeugung
# ---------------------------------------------------------------------------
def test_generation_uses_only_confirmed_roles(strict: Any, wire: Any, fake_ollama: str) -> None:
    api, pid, _ = strict
    all_local(api, profiles(api, fake_ollama)[0])
    seeded(api, pid)
    assert run(api, f"/api/projects/{pid}/bible/generate")["status"] == "succeeded"
    b = api.get(f"/api/projects/{pid}/bible")
    assert {c["name"] for c in b["content"]["characters"]} <= set(NAMES)  # Kapitän/Möwe bleiben namenlos
    assert b["role_problem"] is None
    vid = template(api, pid)
    assert run(api, f"/api/script-versions/{vid}/outline")["status"] == "succeeded"
    assert run(api, f"/api/script-versions/{vid}/scenes")["status"] == "succeeded"
    v = api.get(f"/api/script-versions/{vid}")
    sid = v["blocks"][0]["scene_id"]
    assert run(api, f"/api/script-versions/{vid}/scenes/{sid}/rewrite", {"instruction": "x"})["status"] == (
        "succeeded"
    )
    assert snapshot(pid)["roles"] == sorted(NAMES)
    assert not [p for p in v["approval_problems"] if p["reason"] == "role_conflict"]
    for r in wire.ollama():
        if r.url.path.endswith("/chat"):
            system = json.loads(r.content)["messages"][0]["content"]
            assert "Zulässige Rollen (abschließend): Erzähler; Lena; Johann." in system


def test_model_inventing_a_role_changes_nothing(strict: Any, wire: Any, fake_ollama: str) -> None:
    api, pid, _ = strict
    all_local(api, profiles(api, fake_ollama)[0])
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    vid = template(api, pid, plot="Bitte eine neue Figur einführen.")
    before = snapshot(pid)
    job = run(api, f"/api/script-versions/{vid}/outline")
    assert job["status"] == "failed"
    assert snapshot(pid) == before
    # Ohne Begrenzung gilt der bisherige Ablauf: Die neue Figur wird als Rolle angelegt
    api.patch(f"/api/projects/{pid}", {"existing_roles_only": False})
    assert run(api, f"/api/script-versions/{vid}/outline")["status"] == "succeeded"
    assert "Greta Holm" in snapshot(pid)["roles"]


def test_no_roles_or_no_narrator_blocks_with_next_step(api: Any, wire: Any, fake_ollama: str) -> None:
    all_local(api, profiles(api, fake_ollama)[0])
    pid = api.post("/api/projects", {"title": "Leer", "existing_roles_only": True})["id"]
    seeded(api, pid)
    r = api.post(f"/api/projects/{pid}/bible/generate", expect=409)
    assert "keine bestätigte Rolle" in r["message"] and "Schritt 3" in r["hint"]
    lena = api.post(f"/api/projects/{pid}/roles", {"name": "Lena"})["id"]
    api.put(f"/api/projects/{pid}/bible", {"content": {**BIBLE, "characters": [], "relationships": []}})
    vid = template(api, pid)
    r = api.post(f"/api/script-versions/{vid}/outline", expect=409)
    assert "Erzähler" in r["message"]
    assert snapshot(pid)["roles"] == ["Lena"]  # kein heimlicher Erzähler
    # ausdrücklich ohne Erzähler ist erlaubt; unbestätigte Rollen zählen nicht
    api.patch(f"/api/script-versions/{vid}", {"settings": {"perspective": "nur Dialoge, ohne Erzähler"}})
    assert run(api, f"/api/script-versions/{vid}/outline")["status"] == "succeeded"
    api.patch(f"/api/roles/{lena}", {"confirmed": False})
    api.post(f"/api/script-versions/{vid}/outline", expect=409)


def test_role_change_during_job_discards_result(strict: Any, wire: Any, fake_ollama: str) -> None:
    api, pid, roles = strict
    all_local(api, profiles(api, fake_ollama)[0])
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    vid = template(api, pid)
    before = snapshot(pid)

    def rename(request: httpx.Request) -> None:
        if request.url.path.endswith("/chat"):
            with session_scope() as db:
                r = db.get(Role, roles["Johann"])
                assert r is not None
                r.confirmed = False

    wire.hook = rename
    job = run(api, f"/api/script-versions/{vid}/outline")
    wire.hook = None
    assert job["status"] == "failed" and "veraltet" in job["error"]
    assert snapshot(pid) == before


def test_toggle_during_scenes_stops_before_next_write(strict: Any, wire: Any, fake_ollama: str) -> None:
    api, pid, _ = strict
    all_local(api, profiles(api, fake_ollama)[0])
    api.patch(f"/api/projects/{pid}", {"existing_roles_only": False})
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    vid = template(api, pid)
    assert run(api, f"/api/script-versions/{vid}/outline")["status"] == "succeeded"

    def switch_on(request: httpx.Request) -> None:
        if request.url.path.endswith("/chat"):
            from hoerwerk.models import Project

            with session_scope() as db:
                p = db.get(Project, pid)
                assert p is not None
                p.existing_roles_only = True

    before = snapshot(pid)
    wire.hook = switch_on
    job = run(api, f"/api/script-versions/{vid}/scenes")
    wire.hook = None
    assert job["status"] == "failed" and snapshot(pid) == before
    # Alte Grundlage wird benannt statt weiterverwendet
    v = api.get(f"/api/script-versions/{vid}")
    assert any("Handlungsplan" in r for r in v["stale_reasons"])
    assert api.get(f"/api/projects/{pid}/bible")["role_problem"]
    api.post(f"/api/script-versions/{vid}/scenes", expect=409)


def test_external_provider_same_rule_and_consent_binding(strict: Any, wire: Any, fake_ollama: str) -> None:
    api, pid, roles = strict
    hybrid(api, *profiles(api, fake_ollama))
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    vid = template(api, pid, plot="Bitte eine neue Figur einführen.")
    params = {"job_kind": "outline", "params": {"version_id": vid}}
    plan = api.post(f"/api/projects/{pid}/textai/plan", params)
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    before = snapshot(pid)
    job = run(api, f"/api/script-versions/{vid}/outline?plan_id={plan['plan_id']}")
    assert job["status"] == "failed" and snapshot(pid) == before
    assert wire.cloud() and all("abschließend" in r.content.decode() for r in wire.cloud())
    # Rollenstand gehört zur Freigabe
    plan = api.post(f"/api/projects/{pid}/textai/plan", params)
    api.patch(f"/api/roles/{roles['Johann']}", {"name": "Johannes"})
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"}, expect=409)


# ---------------------------------------------------------------------------
# Externer Chat, Importe, direkte API
# ---------------------------------------------------------------------------
def test_external_chat_rejects_foreign_roles_atomically(strict: Any) -> None:
    api, pid, _ = strict
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    vid = template(api, pid)
    url = f"/api/script-versions/{vid}/external/import"
    md = api.post(f"/api/script-versions/{vid}/external/export", {"task": "outline", "ack": True})["markdown"]
    assert "Zulässige Rollen (abschließend)" in md and "nur falls nötig" not in md

    def rejected(body: dict[str, Any], needle: str) -> None:
        before = snapshot(pid)
        res = api.post(url, body)
        assert res["ok"] is False and any(needle in p for p in res["problems"]), res
        assert snapshot(pid) == before

    greta = {**OUTLINE, "new_characters": [{"name": "Greta Holm", "description": "Neu."}]}
    rejected({"task": "outline", "text": fenced(greta)}, "new_characters")
    foreign = json.loads(json.dumps(OUTLINE))
    foreign["chapters"][0]["scenes"][1]["roles"] = ["Greta Holm"]
    rejected({"task": "outline", "text": fenced(foreign)}, "Greta Holm")
    assert api.post(url, {"task": "outline", "text": fenced(OUTLINE)})["ok"] is True

    # Kapitel: Eine ungültige zweite Szene verhindert auch die erste
    chapter = {"scenes": [{"id": "k1s1", **scene()}, {"id": "k1s2", **scene("Greta Holm")}]}
    rejected({"task": "chapter", "chapter_index": 0, "text": fenced(chapter)}, "Greta Holm")
    hidden = scene(text="Still.\nGreta: „Halt!“")
    rejected({"task": "scene", "scene_id": "k1s1", "text": fenced(hidden)}, "Greta")
    # Orte, Dinge und Erwähnungen sind keine Rollen
    harmless = scene(text="Achtung: Der Leuchtturm von Sandvik! Greta hat ihn gebaut.")
    assert api.post(url, {"task": "scene", "scene_id": "k1s1", "text": fenced(harmless)})["ok"] is True

    bible_url = f"/api/projects/{pid}/bible/external/import"
    before = snapshot(pid)
    bad = {**BIBLE, "characters": [*BIBLE["characters"], {"name": "Greta Holm", "description": "Neu."}]}
    res = api.post(bible_url, {"task": "bible", "text": fenced(bad)})
    assert res["ok"] is False and snapshot(pid) == before
    assert api.post(bible_url, {"task": "bible", "text": fenced(BIBLE)})["ok"] is True


def test_direct_api_and_imports_cannot_add_roles(strict: Any) -> None:
    api, pid, roles = strict
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    bad = {**BIBLE, "characters": [*BIBLE["characters"], {"name": "Greta Holm", "description": "Neu."}]}
    before = snapshot(pid)
    r = api.put(f"/api/projects/{pid}/bible", {"content": bad}, expect=409)
    assert r["code"] == "role_limit"
    r = api.post(f"/api/projects/{pid}/casting/roles", {"names": ["Lena"]}, expect=409)
    assert r["code"] == "role_limit"
    body = {"mode": "import", "text": "Es war still.\n\nLena: Hallo?\nGreta: Halt!\n"}
    r = api.post(f"/api/projects/{pid}/script/versions", body, expect=409)
    assert "Greta" in r["message"]
    assert snapshot(pid) == before
    body["text"] = "Es war still.\n\nLENA: Hallo?\n"
    v = api.post(f"/api/projects/{pid}/script/versions", body)
    assert {b["role_id"] for b in v["blocks"]} == {roles["Erzähler"], roles["Lena"]}
    assert snapshot(pid)["roles"] == sorted(NAMES)
    # Nachträglich entzogene Bestätigung: erkennbar vor der Freigabe
    api.patch(f"/api/roles/{roles['Lena']}", {"confirmed": False})
    v = api.get(f"/api/script-versions/{v['id']}")
    assert [p["role_name"] for p in v["approval_problems"] if p["reason"] == "role_conflict"] == ["Lena"]
    api.post(f"/api/script-versions/{v['id']}/approve", expect=(400, 409))
    first = next(b for b in v["blocks"] if b["role_id"] == roles["Erzähler"])
    api.patch(f"/api/blocks/{first['id']}", {"role_id": roles["Lena"]}, expect=409)


def test_role_selection_is_a_real_subset_with_stable_ids(strict: Any) -> None:
    api, pid, roles = strict
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    api.post(
        f"/api/projects/{pid}/script/versions",
        {"mode": "template", "settings": {"roles": ["Greta"]}},
        expect=409,
    )
    vid = template(api, pid, roles=["Erzähler", "Lena"])
    assert api.get(f"/api/script-versions/{vid}")["settings"]["role_ids"] == [
        roles["Erzähler"],
        roles["Lena"],
    ]
    res = api.post(
        f"/api/script-versions/{vid}/external/import", {"task": "outline", "text": fenced(OUTLINE)}
    )
    assert res["ok"] is False and any("Johann" in p for p in res["problems"])
    md = api.post(f"/api/script-versions/{vid}/external/export", {"task": "outline", "ack": True})["markdown"]
    assert "Großvater" not in md  # abgewählte Figur steht nicht in der Schreibgrundlage
    # Umbenannt: gleiche ID gilt weiter; gelöscht: klare Meldung statt freier Erzeugung
    api.patch(f"/api/roles/{roles['Lena']}", {"name": "Helena"})
    renamed = {**BIBLE, "characters": [{"name": "Helena", "description": "Enkelin."}], "relationships": []}
    api.put(f"/api/projects/{pid}/bible", {"content": renamed})
    md = api.post(f"/api/script-versions/{vid}/external/export", {"task": "outline", "ack": True})["markdown"]
    assert "Erzähler; Helena." in md
    api.req("DELETE", f"/api/roles/{roles['Lena']}")
    r = api.post(f"/api/script-versions/{vid}/external/export", {"task": "outline", "ack": True}, expect=409)
    assert r["code"] == "role_limit"


def test_foreign_project_role_ids_are_ignored(strict: Any) -> None:
    api, pid, _ = strict
    other = api.post("/api/projects", {"title": "Fremd"})["id"]
    alien = api.post(f"/api/projects/{other}/roles", {"name": "Lena"})["id"]
    v = api.post(
        f"/api/projects/{pid}/script/versions",
        {"mode": "template", "settings": {"roles": ["Lena"], "role_ids": [alien]}},
    )
    assert alien not in v["settings"]["role_ids"]
