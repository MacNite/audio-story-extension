"""Besetzungsabgleich Ende zu Ende im Prozess: Figuren der Serienbibel, Skript und Handlungsplan → Rollen →
Stimmvorgaben (regelbasiert/Text-KI) → Stimmvarianten. Erfundene Figuren, Test-Engines, Test-Server."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from hoerwerk.db import session_scope
from hoerwerk.models import Role

from . import test_textai_flow as tf
from .test_textai_flow import Wire, all_local, assert_clean, hybrid, profiles

# Fixtures des Text-KI-Ablaufs (aufgezeichneter Transport, API-Hilfe) wiederverwenden
wire = tf.wire
api = tf.api

BIBLE = {
    "premise": "Ein erloschenes Leuchtfeuer an der Küste von Möwenhausen.",
    "setting": "Fischerdorf mit Hafen und Leuchtturm.",
    "tone": "ruhig, geheimnisvoll",
    "characters": [
        {"name": "Frieda Larsen", "description": "Junge Fischerin, Anfang zwanzig, neugierig und mutig."},
        {"name": "Jonte", "description": "Friedas Großvater, alter Leuchtwärter, brummig, warmherzig."},
        {"name": "Hafenkatze Mimi", "description": "Streunende Katze, spricht nie."},
    ],
    "relationships": [],
    "events": [],
    "open_threads": [],
}
REASON_MARKER = "Zitat aus dem Transkript über den Kutter Seeschwalbe"


def _project(api: Any, title: str = "Möwenhausen – Besetzung") -> str:
    pid = str(api.post("/api/projects", {"title": title})["id"])
    api.put(f"/api/projects/{pid}/bible", {"content": BIBLE})
    return pid


def _role(api: Any, pid: str, name: str, kind: str = "character", **kw: Any) -> dict[str, Any]:
    return dict(api.post(f"/api/projects/{pid}/roles", {"name": name, "kind": kind, **kw}))


def _persons(ov: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in ov["persons"]}


def test_casting_matches_bible_script_and_designs_missing_voices(api: Any) -> None:
    pid = _project(api)
    narrator = _role(api, pid, "Erzähler", "narrator")
    frieda = _role(api, pid, "Frieda")
    ov = api.get(f"/api/projects/{pid}/casting")
    p = _persons(ov)
    # Teilname „Frieda“ ↔ Bibel „Frieda Larsen“; Jonte nur in der Bibel → Rolle fehlt
    assert p["Frieda"]["bible_name"] == "Frieda Larsen" and p["Frieda"]["bible_match"] == "partial"
    assert p["Frieda"]["status"] == "voice_missing" and p["Erzähler"]["status"] == "voice_missing"
    assert p["Jonte"]["status"] == "role_missing" and p["Jonte"]["role_id"] is None
    assert ov["summary"]["role_missing"] == 2 and ov["script"] is None

    # Stumme Figur ausblenden (bleibt sichtbar markiert, zählt aber nicht mehr als offen)
    ov = api.post(f"/api/projects/{pid}/casting/ignore", {"name": "Hafenkatze Mimi"})
    assert _persons(ov)["Hafenkatze Mimi"]["ignored"] and ov["summary"]["role_missing"] == 1

    # Rolle aus der Bibel: Beschreibung, Verknüpfung und regelbasierte Stimmvorgabe
    res = api.post(f"/api/projects/{pid}/casting/roles", {"names": ["Jonte"]})
    assert [r["name"] for r in res["created"]] == ["Jonte"]
    jonte = res["created"][0]
    assert jonte["origin"] == "bible" and jonte["bible_name"] == "Jonte"
    assert jonte["voice_instruct"].startswith("Männliche Stimme, älter und reif")
    assert jonte["voice_brief_origin"] == "rules" and jonte["voice_sample"].startswith("Ich bin Jonte.")
    # doppelt anlegen ändert nichts, unbekannte Namen sind ein Fehler
    assert api.post(f"/api/projects/{pid}/casting/roles", {"names": ["Jonte"]})["created"] == []
    api.post(f"/api/projects/{pid}/casting/roles", {"names": ["Niemand"]}, expect=400)

    # Manuelle Vorgabe bleibt bei regelbasierter Erzeugung erhalten – außer ausdrücklich ersetzen
    api.patch(f"/api/roles/{frieda['id']}", {"voice_instruct": "Helle, schnelle Stimme einer jungen Frau."})
    ids = [narrator["id"], frieda["id"], jonte["id"]]
    res = api.post(f"/api/projects/{pid}/casting/briefs", {"role_ids": ids, "method": "rules"})
    p = _persons(res)
    assert p["Frieda"]["brief"] == {
        "instruct": "Helle, schnelle Stimme einer jungen Frau.",
        "sample": "",
        "origin": "manual",
    }
    assert "Erzählstimme" in p["Erzähler"]["brief"]["instruct"]
    assert "ruhig, geheimnisvoll" in p["Erzähler"]["brief"]["instruct"]  # Ton aus der Bibel

    # Skript mit einer neuen Figur aus dem Manuskript → Rolle ohne Stimme, Blöcke gezählt
    v = api.post(
        f"/api/projects/{pid}/script/versions",
        {
            "mode": "import",
            "title": "Fortsetzung",
            "text": "Der Nebel kam früh.\n\nFrieda: Siehst du das Licht?\nJonte: Das brennt seit Jahren "
            "nicht mehr.\nWiebke: Ich habe es auch gesehen.\n",
        },
    )
    ov = api.get(f"/api/projects/{pid}/casting")
    p = _persons(ov)
    assert ov["script"]["version_id"] == v["id"]
    assert p["Wiebke"]["role_origin"] == "import" and p["Wiebke"]["blocks"] == 1
    assert p["Frieda"]["blocks"] == 1 and p["Erzähler"]["blocks"] == 1
    assert ov["summary"]["script_missing"] == 4
    missing = {m["role_name"] for m in v["approval_problems"] if m["reason"] == "missing_casting"}
    assert missing == {"Erzähler", "Frieda", "Jonte", "Wiebke"}

    # Eine Rolle hat schon eine bestätigte Standardstimme → wird beim Entwurf übersprungen
    std = api.post(
        f"/api/projects/{pid}/voices", {"name": "Erzähler Std", "kind": "standard", "role_id": narrator["id"]}
    )
    res = api.post(f"/api/voices/{std['id']}/versions", {"standard_voice": "de_DE-thorsten-medium"})
    api.post(f"/api/voice-versions/{res['version_id']}/confirm")

    wiebke = p["Wiebke"]["role_id"]
    res = api.post(
        f"/api/projects/{pid}/casting/voices",
        {"role_ids": [narrator["id"], frieda["id"], jonte["id"], wiebke], "count": 2},
    )
    assert [s["name"] for s in res["skipped"]] == ["Erzähler"]
    assert {s["name"] for s in res["started"]} == {"Frieda", "Jonte", "Wiebke"}
    for s in res["started"]:
        assert api.get(f"/api/jobs/{s['job']['id']}")["status"] == "succeeded"
    voices = {v["id"]: v for v in api.get(f"/api/projects/{pid}/voices")["voices"]}
    by_role = {s["name"]: voices[s["voice_id"]] for s in res["started"]}
    # Varianten entstehen exakt aus der Vorgabe; fehlende Vorgaben wurden vorher regelbasiert ergänzt
    fr = by_role["Frieda"]
    assert fr["kind"] == "design" and len(fr["candidates"]) == 2
    assert fr["candidates"][0]["instruct"] == "Helle, schnelle Stimme einer jungen Frau."
    assert fr["candidates"][0]["text"].startswith("Ich bin Frieda.")  # Probesatz ergänzt
    with session_scope() as db:
        w = db.scalar(select(Role).where(Role.project_id == pid, Role.name == "Wiebke"))
        assert w is not None and w.voice_brief_origin == "rules" and w.voice_id
    p = _persons(api.get(f"/api/projects/{pid}/casting"))
    assert p["Frieda"]["status"] == "confirm" and p["Frieda"]["voice"]["candidates"] == 2
    assert p["Erzähler"]["status"] == "ready"

    # Nichts wird automatisch übernommen: auswählen und bestätigen bleibt eine bewusste Entscheidung
    for name in ("Frieda", "Jonte", "Wiebke"):
        voice = by_role[name]
        sel = api.post(f"/api/voices/{voice['id']}/candidates/{voice['candidates'][0]['id']}/select")
        api.post(f"/api/voice-versions/{sel['version_id']}/confirm")
    ov = api.get(f"/api/projects/{pid}/casting")
    assert ov["summary"]["script_missing"] == 0
    v = api.get(f"/api/script-versions/{v['id']}")
    assert not [m for m in v["approval_problems"] if m["reason"] == "missing_casting"]
    # Ein zweiter Entwurf für bereits besetzte Rollen startet nichts
    res = api.post(f"/api/projects/{pid}/casting/voices", {"role_ids": [frieda["id"]]})
    assert res["started"] == [] and res["skipped"][0]["reason"] == "bereits besetzt"


def test_roles_belong_to_project(api: Any) -> None:
    a, b = _project(api, "Projekt A"), _project(api, "Projekt B")
    r = _role(api, a, "Frieda")
    api.post(f"/api/projects/{b}/casting/briefs", {"role_ids": [r["id"]], "method": "rules"}, expect=400)
    api.post(f"/api/projects/{b}/casting/voices", {"role_ids": [r["id"]]}, expect=400)


def test_voice_briefs_via_text_ai_local_and_external(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    all_local(api, local)
    pid = _project(api, "Möwenhausen – Stimmen beschreiben")
    narrator = _role(api, pid, "Erzähler", "narrator")
    frieda = _role(api, pid, "Frieda")
    manual = _role(api, pid, "Wiebke", description="Kapitänin, um die sechzig, kräftige Stimme.")
    api.patch(f"/api/roles/{manual['id']}", {"voice_instruct": "Eigene Vorgabe bleibt."})
    # Rollenvorschlag mit Begründung (kann Transkriptzitate enthalten) – nie nach extern
    with session_scope() as db:
        sug = Role(
            project_id=pid,
            name="Sprecher 3",
            kind="character",
            color="#335577",
            description=REASON_MARKER,
            suggested=True,
            confirmed=True,
            origin="speaker",
        )
        db.add(sug)
        db.flush()
        sug_id = sug.id
    ids = [narrator["id"], frieda["id"], manual["id"], sug_id]

    plan = api.post(
        f"/api/projects/{pid}/textai/plan",
        {"job_kind": "voice_briefs", "params": {"role_ids": ids, "overwrite": False}},
    )
    st = plan["subtasks"][0]
    assert st["task"] == "voice_briefs" and st["locality"] == "local" and plan["usable"]
    assert st["estimate"]["requests"] == 1 and "Casting-Regie" in st["estimate"]["preview"]
    res = api.post(f"/api/projects/{pid}/casting/briefs", {"role_ids": ids, "method": "ai"})
    job = api.get(f"/api/jobs/{res['job']['id']}")
    assert job["status"] == "succeeded", job
    assert job["result"]["updated"] == 3  # manuelle Vorgabe bleibt
    assert wire.cloud() == [] and [r for r in wire.ollama() if r.url.path == "/api/chat"]
    p = _persons(api.get(f"/api/projects/{pid}/casting"))
    assert p["Frieda"]["brief"]["origin"] == "ai" and "Stimme" in p["Frieda"]["brief"]["instruct"]
    assert p["Frieda"]["brief"]["sample"].startswith("Ich bin Frieda")
    assert p["Erzähler"]["brief"]["instruct"].startswith("Ruhige, warme Erzählstimme")
    assert p["Wiebke"]["brief"] == {"instruct": "Eigene Vorgabe bleibt.", "sample": "", "origin": "manual"}

    # Extern: nur nach Freigabe, Datenumfang „Zusammenfassungen“, ohne Vorschlagsbegründungen
    wire.clear()
    hybrid(api, local, ext)
    api.put(f"/api/projects/{pid}/textai/tasks/voice_briefs", {"profile_id": ext["id"]})
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    params = {"role_ids": ids, "overwrite": True}
    r = api.post(
        f"/api/projects/{pid}/casting/briefs",
        {"role_ids": ids, "method": "ai", "overwrite": True},
        expect=409,
    )
    assert r["code"] == "consent_required" and wire.cloud() == []
    stored = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "voice_briefs", "params": params})
    assert stored["consent_required"] and stored["subtasks"][0]["locality"] == "external"
    assert REASON_MARKER not in json.dumps(stored)
    api.post(f"/api/textai/plans/{stored['plan_id']}/consent", {"scope": "job"})
    res = api.post(
        f"/api/projects/{pid}/casting/briefs?plan_id={stored['plan_id']}",
        {"role_ids": ids, "method": "ai", "overwrite": True},
    )
    job = api.get(f"/api/jobs/{res['job']['id']}")
    assert job["status"] == "succeeded", job
    cloud = wire.cloud()
    assert len(cloud) == 1
    assert_clean(cloud, REASON_MARKER)
    sent = json.dumps(json.loads(cloud[0].content), ensure_ascii=False)
    # Beschreibung aus der Freigabefassung der Bibel, Rollenname als Schreibvorgabe
    assert "Frieda | Figur | Junge Fischerin" in sent and "Kapitänin, um die sechzig" in sent
    p = _persons(api.get(f"/api/projects/{pid}/casting"))
    assert p["Wiebke"]["brief"]["origin"] == "ai"  # ausdrücklich ersetzt
    assert {t["task"]: t for t in job["result"]["textai"]}["voice_briefs"]["used"]["locality"] == "external"


def test_outline_new_character_becomes_role_without_voice(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, _ = profiles(api, fake_ollama)
    all_local(api, local)
    pid = _project(api, "Möwenhausen – neue Figur")
    _role(api, pid, "Erzähler", "narrator")
    _role(api, pid, "Frieda")
    v = api.post(
        f"/api/projects/{pid}/script/versions",
        {
            "mode": "template",
            "title": "Fortsetzung",
            "settings": {"plot": "Eine neue Figur taucht im Hafen auf.", "chapters": 1, "roles": ["Frieda"]},
        },
    )
    job = api.post(f"/api/script-versions/{v['id']}/outline")
    job = api.get(f"/api/jobs/{job['id']}")
    assert job["status"] == "succeeded", job
    new_ids = job["result"]["new_role_ids"]
    assert len(new_ids) == 1
    # Gewünschte Rollen gingen an die Text-KI
    chat = [json.loads(r.content) for r in wire.ollama() if r.url.path == "/api/chat"][-1]
    assert "Rollen, die vorkommen sollen: Frieda" in json.dumps(chat, ensure_ascii=False)
    p = _persons(api.get(f"/api/projects/{pid}/casting"))
    greta = p["Greta Holm"]
    assert greta["role_id"] == new_ids[0]
    assert greta["role_origin"] == "outline" and greta["status"] == "voice_missing" and greta["scenes"] == 1
    assert greta["brief"]["origin"] == "rules" and "Hafenmeisterin" in greta["brief"]["instruct"]
    # Szenen dürfen die neue Rolle verwenden → fehlende Besetzung wird bei der Freigabe gemeldet
    job = api.post(f"/api/script-versions/{v['id']}/scenes")
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    v = api.get(f"/api/script-versions/{v['id']}")
    names = {m["role_name"] for m in v["approval_problems"] if m["reason"] == "missing_casting"}
    assert "Greta Holm" in names
    # Ein erneuter Plan legt die Rolle nicht doppelt an
    job = api.post(f"/api/script-versions/{v['id']}/outline")
    assert api.get(f"/api/jobs/{job['id']}")["result"]["new_role_ids"] == []
    with session_scope() as db:
        assert (
            len(db.scalars(select(Role).where(Role.project_id == pid, Role.name == "Greta Holm")).all()) == 1
        )
