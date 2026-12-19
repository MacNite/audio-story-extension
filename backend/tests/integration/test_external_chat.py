"""Externer Chat: Paket exportieren, Antwort geprüft übernehmen – ohne dass die App etwas sendet."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from hoerwerk.db import session_scope
from hoerwerk.models import ScriptBlock, Segment, Source, utcnow

RAW = (
    "Frieda stand am Kai von Möwenhausen und zählte die Kutter, die im Nebel heimkehrten, "
    "während der alte Leuchtturm dunkel über dem Hafen aufragte."
)
FILENAME = "privates-hoerbuch-externer-chat.m4b"

BIBLE = {
    "premise": "Frieda sucht das Geheimnis des dunklen Leuchtturms.",
    "setting": "Ein Fischerdorf an der Küste.",
    "tone": "ruhig, geheimnisvoll",
    "characters": [{"name": "Frieda", "description": "Neugierige Fischerstochter."}],
    "relationships": [],
    "events": [{"description": "Frieda findet ein Logbuch.", "source_ref": "Q1-K1"}],
    "open_threads": [{"description": "Wer war der Leuchtwärter?", "source_ref": ""}],
}

OUTLINE = {
    "title": "Das Licht von Möwenhausen",
    "logline": "Frieda bringt den Leuchtturm wieder zum Leuchten.",
    "chapters": [
        {
            "title": "Kapitel 1: Das Logbuch",
            "summary": "Frieda liest das Logbuch.",
            "scenes": [
                {
                    "id": "k1s1",
                    "summary": "Frieda öffnet das Logbuch.",
                    "roles": ["Frieda"],
                    "target_words": 80,
                },
                {"id": "k1s2", "summary": "Frieda geht zum Turm.", "roles": ["Erzähler"], "target_words": 80},
            ],
        }
    ],
}


def fenced(obj: Any) -> str:
    return "Hier ist die Antwort:\n```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```\nViel Erfolg!"


@pytest.fixture()
def setup(authed: tuple[Any, dict[str, str]]) -> tuple[Any, dict[str, str], str, str]:
    c, h = authed
    pid = c.post("/api/projects", json={"title": f"Extern {uuid.uuid4().hex[:6]}"}, headers=h).json()["id"]
    with session_scope() as db:
        s = Source(
            project_id=pid,
            original_filename=FILENAME,
            display_name="Band 1",
            ext="m4b",
            stored_path=f"sources/{uuid.uuid4().hex}/original.m4b",
            sha256=uuid.uuid4().hex * 2,
            size_bytes=1000,
            sort_order=0,
            status="ready",
            transcript_status="approved",
            transcript_rev=1,
            rights_confirmed_at=utcnow(),
            transcript_approved_at=utcnow(),
        )
        db.add(s)
        db.flush()
        db.add(Segment(source_id=s.id, chapter_idx=0, position=0, start_s=0, end_s=5, text=RAW))
    assert c.post(f"/api/projects/{pid}/roles", json={"name": "Frieda"}, headers=h).status_code == 200
    assert c.put(f"/api/projects/{pid}/bible", json={"content": BIBLE}, headers=h).status_code == 200
    r = c.post(
        f"/api/projects/{pid}/script/versions",
        json={"mode": "template", "settings": {"chapters": 1, "target_minutes": 2, "tone": "ruhig"}},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return c, h, pid, r.json()["id"]


def test_export_requires_ack_and_contains_only_released_data(setup: Any) -> None:
    c, h, _pid, vid = setup
    r = c.post(f"/api/script-versions/{vid}/external/export", json={"task": "outline"}, headers=h)
    assert r.status_code == 400
    assert "bestätige" in r.json()["message"]

    r = c.post(
        f"/api/script-versions/{vid}/external/export", json={"task": "outline", "ack": True}, headers=h
    )
    assert r.status_code == 200, r.text
    pkg = r.json()
    md = pkg["markdown"]
    assert pkg["filename"].endswith(".md") and "Möwenhausen" not in pkg["filename"]
    assert "Handlungsplan" in md and '"title": "Handlungsplan"' in md
    assert "Neugierige Fischerstochter" in md  # Bibel ungekürzt
    assert "Frieda" in md and "Erzähler" in md
    assert FILENAME not in md and "zählte die Kutter" not in md
    assert any("Zusammenfassungen" in cat for cat in pkg["categories"])


def test_export_blocks_raw_transcript_or_filename_in_bible(setup: Any) -> None:
    c, h, pid, vid = setup
    leaky = {**BIBLE, "premise": RAW}
    assert c.put(f"/api/projects/{pid}/bible", json={"content": leaky}, headers=h).status_code == 200
    r = c.post(
        f"/api/script-versions/{vid}/external/export", json={"task": "outline", "ack": True}, headers=h
    )
    assert r.status_code == 409, r.text
    assert "rohes Transkript" in r.json()["message"]

    leaky = {**BIBLE, "setting": f"Siehe {FILENAME}"}
    assert c.put(f"/api/projects/{pid}/bible", json={"content": leaky}, headers=h).status_code == 200
    r = c.post(f"/api/projects/{pid}/bible/external/export", json={"task": "bible", "ack": True}, headers=h)
    assert r.status_code == 409
    assert "Dateiname" in r.json()["message"]


def test_outline_and_chapter_roundtrip_with_correction(setup: Any) -> None:
    c, h, _pid, vid = setup
    url = f"/api/script-versions/{vid}/external/import"

    # Ungültig: falsche Kapitelzahl und unbekannte Rolle → nichts gespeichert, Korrektur-Prompt
    bad = json.loads(json.dumps(OUTLINE))
    bad["chapters"].append(bad["chapters"][0] | {"title": "Zu viel"})
    bad["chapters"][0]["scenes"][0]["roles"] = ["Kapitän"]
    r = c.post(url, json={"task": "outline", "text": fenced(bad)}, headers=h)
    assert r.status_code == 200
    res = r.json()
    assert res["ok"] is False
    assert any("genau 1 Kapitel" in p for p in res["problems"])
    assert any("Kapitän" in p for p in res["problems"])
    assert "```json" in res["correction_prompt"]
    assert not c.get(f"/api/script-versions/{vid}").json()["outline"].get("chapters")

    r = c.post(url, json={"task": "outline", "text": fenced(OUTLINE)}, headers=h)
    res = r.json()
    assert res["ok"] is True, res
    v = res["version"]
    assert v["title"] == OUTLINE["title"]
    assert len(v["chapters"]) == 1
    assert v["outline"]["provenance"]["external_chat"] is True

    # Kapitelpaket: nur fehlende Szenen
    r = c.post(
        f"/api/script-versions/{vid}/external/export",
        json={"task": "chapter", "chapter_index": 0, "ack": True},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["scene_ids"] == ["k1s1", "k1s2"]
    assert "KapitelSzenen" in r.json()["markdown"]

    # Teilergebnis mit Regie im Text → abgelehnt
    reply = {
        "scenes": [
            {
                "id": "k1s1",
                "blocks": [
                    {"role": "frieda", "text": "Ein Logbuch! [flüstert]", "direction": "", "pause_ms": 300}
                ],
                "scene_summary": "Frieda findet Einträge.",
            }
        ]
    }
    res = c.post(url, json={"task": "chapter", "chapter_index": 0, "text": fenced(reply)}, headers=h).json()
    assert res["ok"] is False and any("Regie" in p for p in res["problems"])

    reply["scenes"][0]["blocks"][0]["text"] = "Ein Logbuch!"
    reply["scenes"][0]["blocks"][0]["direction"] = "flüstert"
    res = c.post(url, json={"task": "chapter", "chapter_index": 0, "text": fenced(reply)}, headers=h).json()
    assert res["ok"] is True, res
    assert res["written"] == ["k1s1"] and res["missing"] == ["k1s2"]
    blocks = res["version"]["blocks"]
    assert len(blocks) == 1 and blocks[0]["origin"] == "external" and blocks[0]["scene_id"] == "k1s1"

    # Danach enthält das Kapitelpaket nur noch die fehlende Szene
    r = c.post(
        f"/api/script-versions/{vid}/external/export",
        json={"task": "chapter", "chapter_index": 0, "ack": True},
        headers=h,
    )
    assert r.json()["scene_ids"] == ["k1s2"]
    assert "Frieda findet Einträge." in r.json()["markdown"]  # Vorgeschichte

    # Vorhandene Szene wird ohne replace_existing übersprungen
    res = c.post(url, json={"task": "chapter", "chapter_index": 0, "text": fenced(reply)}, headers=h).json()
    assert res["ok"] is True and res["skipped"] == ["k1s1"] and res["written"] == []

    # Einzelne Szene neu schreiben: manuell bearbeitete Blöcke bleiben erhalten
    bid = blocks[0]["id"]
    assert c.patch(f"/api/blocks/{bid}", json={"text": "Mein eigener Satz."}, headers=h).status_code == 200
    r = c.post(
        f"/api/script-versions/{vid}/external/export",
        json={"task": "scene", "scene_id": "k1s1", "instruction": "spannender", "ack": True},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert "Mein eigener Satz." in r.json()["markdown"] and "spannender" in r.json()["markdown"]
    scene = {
        "blocks": [{"role": "Erzähler", "text": "Der Wind heulte.", "direction": "", "pause_ms": 500}],
        "scene_summary": "Neu.",
    }
    res = c.post(url, json={"task": "scene", "scene_id": "k1s1", "text": fenced(scene)}, headers=h).json()
    assert res["ok"] is True, res
    texts = [b["text"] for b in res["version"]["blocks"]]
    assert "Mein eigener Satz." in texts and "Der Wind heulte." in texts
    with session_scope() as db:
        rows = db.query(ScriptBlock).filter_by(version_id=vid, origin="external").all()
        assert sorted(b.manual for b in rows) == [False, True]


def test_bible_roundtrip(setup: Any) -> None:
    c, h, pid, _vid = setup
    r = c.post(f"/api/projects/{pid}/bible/external/export", json={"task": "bible", "ack": True}, headers=h)
    assert r.status_code == 200, r.text
    assert "Serienbibel" in r.json()["markdown"]
    url = f"/api/projects/{pid}/bible/external/import"
    res = c.post(url, json={"task": "bible", "text": fenced({"premise": "x"})}, headers=h).json()
    assert res["ok"] is False and any("characters" in p for p in res["problems"])
    better = {**BIBLE, "premise": "Frieda will den Leuchtturm wieder entzünden."}
    res = c.post(url, json={"task": "bible", "text": fenced(better)}, headers=h).json()
    assert res["ok"] is True
    b = c.get(f"/api/projects/{pid}/bible").json()
    assert b["content"]["premise"].startswith("Frieda will")
    assert b["provenance"]["external_chat"] is True and b["edited"] is True


def test_approved_version_is_read_only(setup: Any) -> None:
    c, h, _pid, vid = setup
    with session_scope() as db:
        from hoerwerk.models import ScriptVersion

        v = db.get(ScriptVersion, vid)
        assert v is not None
        v.status = "approved"
    r = c.post(
        f"/api/script-versions/{vid}/external/export", json={"task": "outline", "ack": True}, headers=h
    )
    assert r.status_code in (400, 409)
    r = c.post(
        f"/api/script-versions/{vid}/external/import",
        json={"task": "outline", "text": fenced(OUTLINE)},
        headers=h,
    )
    assert r.status_code in (400, 409)


def test_export_requires_external_ai_permission(authed: tuple[Any, dict[str, str]], app: Any) -> None:
    from .conftest import create_user, user_client

    c, h = authed
    name = f"redaktion-{uuid.uuid4().hex[:6]}"
    create_user(c, h, name)
    uc, uh = user_client(app, name)
    pid = uc.post("/api/projects", json={"title": "Ohne Freigabe"}, headers=uh).json()["id"]
    r = uc.post(f"/api/projects/{pid}/bible/external/export", json={"task": "bible", "ack": True}, headers=uh)
    assert r.status_code == 403
    assert "Externe Text-KI" in r.json()["hint"]


def test_outline_with_new_character_creates_role(setup: Any) -> None:
    """Wie beim Modell: Neue Figuren aus new_characters werden Rollen (Besetzungsabgleich)."""
    c, h, pid, vid = setup
    outline = json.loads(json.dumps(OUTLINE))
    outline["chapters"][0]["scenes"][1]["roles"] = ["kapitän"]
    outline["new_characters"] = [{"name": "Kapitän", "description": "alter Seebär, raue Stimme"}]
    res = c.post(
        f"/api/script-versions/{vid}/external/import",
        json={"task": "outline", "text": fenced(outline)},
        headers=h,
    ).json()
    assert res["ok"] is True, res
    assert len(res["new_role_ids"]) == 1
    assert res["version"]["outline"]["chapters"][0]["scenes"][1]["roles"] == ["Kapitän"]
    roles = c.get(f"/api/projects/{pid}/speakers").json()["roles"]
    assert "Kapitän" in {r["name"] for r in roles}
