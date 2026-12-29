"""Schritt 1 „Mehrere Hörbücher“ / „Kapitel desselben Hörbuchs“: Speicherung, Textkontext, Veraltung."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select, text

from hoerwerk.db import get_engine, session_scope
from hoerwerk.models import Project, Segment, Source, Speaker
from hoerwerk.services.source_context import bible_fingerprint
from hoerwerk.services.writing import fingerprint
from hoerwerk.textai import plan as ti_plan
from hoerwerk.textai.inputs import bible_input

from . import test_textai_flow as tf
from .test_textai_flow import VOICE_ONLY, all_local, assert_clean, hybrid, profiles

wire = tf.wire
api = tf.api

TEXTS = {
    "a": "Anton band am Morgen das Boot fest und wartete auf die Flut.",
    "b": "Berta öffnete am Mittag den Speicher und fand die alte Karte.",
    "c": "Clemens löschte am Abend die Laterne und ging ins Haus.",
}


def _project(api: Any, **kw: Any) -> tuple[str, dict[str, str]]:
    pid = api.post("/api/projects", {"title": "Werkkontext", **kw})["id"]
    ids = {}
    with session_scope() as db:
        for n, (key, body) in enumerate(TEXTS.items()):
            ids[key] = tf._source(db, pid, n, f"datei-{key}-geheim.m4b", [body]).id
        ids["stimme"] = tf._source(
            db, pid, 9, "nur-stimme.mp3", [VOICE_ONLY], use_text=False, use_voice=True
        ).id
    return pid, ids


def _bodies(wire: Any, title: str) -> list[str]:
    out = []
    for r in wire.ollama():
        if not r.url.path.endswith("/chat"):
            continue
        body = json.loads(r.content)
        if (body.get("format") or {}).get("title") == title:
            out.append("\n".join(m["content"] for m in body["messages"]))
    return out


def test_mode_is_validated_and_persisted(api: Any) -> None:
    pid, _ = _project(api)
    p = api.get(f"/api/projects/{pid}")
    assert p["source_mode"] == "separate_books" and p["existing_roles_only"] is False
    api.patch(f"/api/projects/{pid}", {"source_mode": "irgendwas"}, expect=422)
    assert api.patch(f"/api/projects/{pid}", {"source_mode": "same_book_chapters"})["source_mode"] == (
        "same_book_chapters"
    )
    # andere Änderungen lassen die Quellenart unberührt
    api.patch(f"/api/projects/{pid}", {"title": "Neu"})
    assert api.get(f"/api/projects/{pid}")["source_mode"] == "same_book_chapters"
    other = api.post("/api/projects", {"title": "Direkt", "source_mode": "same_book_chapters"})
    assert other["source_mode"] == "same_book_chapters"


def test_migration_defaults_for_existing_rows(api: Any) -> None:
    """Altprojekte (ohne die Spalten angelegt) erhalten das bisherige Verhalten aus den Vorgabewerten."""
    with get_engine().begin() as c:
        c.execute(
            text(
                "INSERT INTO projects (id, title, description, meta, last_step, created_at, updated_at) "
                "VALUES ('altprojekt0011', 'Alt', '', '{}', 1, now(), now())"
            )
        )
    try:
        with session_scope() as db:
            p = db.get(Project, "altprojekt0011")
            assert p is not None and p.source_mode == "separate_books" and p.existing_roles_only is False
    finally:
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM projects WHERE id = 'altprojekt0011'"))


def test_default_mode_keeps_existing_fingerprint_and_notes(api: Any) -> None:
    pid, ids = _project(api)
    with session_scope() as db:
        assert bible_fingerprint(db, pid) == fingerprint([(ids[k], 1) for k in "abc"])
        bi = bible_input(db, pid)
        assert bi.fingerprint == bible_fingerprint(db, pid)
        assert [it["context"] for it in bi.items] == ["", "", ""]
        assert [it["label"] for it in bi.items] == [
            "Werk 1, Kapitel 1",
            "Werk 2, Kapitel 1",
            "Werk 3, Kapitel 1",
        ]
        assert ti_plan.notes_scope(db, pid, bi.items[0]) == []


def test_order_and_mode_reach_the_model_and_mark_results_stale(api: Any, wire: Any, fake_ollama: str) -> None:
    local, _ = profiles(api, fake_ollama)
    all_local(api, local)
    pid, ids = _project(api)
    before_jobs = tf.job_count(pid)

    # Getrennte Werke: kein durchlaufender Kapitelkontext
    api.post(f"/api/projects/{pid}/bible/generate")
    merged = _bodies(wire, "Serienbibel")[-1]
    assert "3 eigenständigen Hörbüchern" in merged and "EINES Hörbuchs" not in merged
    assert "Werk 2, Kapitel 1" in merged
    assert all("desselben Hörbuchs" not in b for b in _bodies(wire, "KapitelNotizen"))
    v = api.post(
        f"/api/projects/{pid}/script/versions",
        {"mode": "template", "settings": {"chapters": 1, "target_minutes": 2}},
    )
    assert api.get(f"/api/jobs/{api.post(f'/api/script-versions/{v["id"]}/outline')['id']}")["status"] == (
        "succeeded"
    )
    assert api.get(f"/api/script-versions/{v['id']}")["stale_reasons"] == []

    # Umschalten: Ergebnisse bleiben, sind aber als veraltet erkennbar; keine neue Transkription
    revs = _revs(pid)
    api.patch(f"/api/projects/{pid}", {"source_mode": "same_book_chapters"})
    b = api.get(f"/api/projects/{pid}/bible")
    assert b["content"] and b["stale"] and any("Quellenart" in r for r in b["stale_reasons"])
    assert api.get(f"/api/script-versions/{v['id']}")["stale_reasons"]
    api.patch(f"/api/projects/{pid}", {"source_mode": "separate_books"})
    assert api.get(f"/api/projects/{pid}/bible")["stale"] is False
    api.patch(f"/api/projects/{pid}", {"source_mode": "same_book_chapters"})

    # C, A, B – auch im KI-Kontext, fortlaufend gezählt, ohne Dateinamen und ohne Nur-Stimme-Quelle
    order = [ids["c"], ids["a"], ids["b"], ids["stimme"]]
    api.post(f"/api/projects/{pid}/sources/order", {"ids": order})
    assert [s["id"] for s in api.get(f"/api/projects/{pid}/sources")["sources"]] == order
    wire.clear()
    job = api.post(f"/api/projects/{pid}/bible/generate")
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    notes = _bodies(wire, "KapitelNotizen")
    assert len(notes) == 3
    for n, (body, key) in enumerate(zip(notes, "cab", strict=True), start=1):
        assert TEXTS[key] in body and f"fortlaufendes Kapitel {n} von 3 desselben Hörbuchs" in body
    merged = _bodies(wire, "Serienbibel")[-1]
    assert "EINES Hörbuchs" in merged
    assert merged.index("Kapitel 1 von 3") < merged.index("Kapitel 2 von 3") < merged.index("Kapitel 3 von 3")
    everything = json.dumps([json.loads(r.content) for r in wire.ollama()], ensure_ascii=False)
    assert VOICE_ONLY[:40] not in everything and "geheim" not in everything
    assert api.get(f"/api/projects/{pid}/bible")["stale"] is False
    assert _revs(pid) == revs and tf.job_count(pid) == before_jobs + 3  # nur die drei Text-KI-Aufträge

    # Nur umsortieren genügt für „veraltet“
    api.post(f"/api/projects/{pid}/sources/order", {"ids": [ids["a"], ids["b"], ids["c"], ids["stimme"]]})
    b = api.get(f"/api/projects/{pid}/bible")
    assert b["stale"] and any("Reihenfolge" in r for r in b["stale_reasons"])


def _revs(pid: str) -> dict[str, tuple[int, str | None]]:
    with session_scope() as db:
        return {
            s.id: (s.transcript_rev, s.transcript_status)
            for s in db.scalars(select(Source).where(Source.project_id == pid))
        }


def test_mode_never_touches_speakers(api: Any) -> None:
    pid, ids = _project(api)
    with session_scope() as db:
        for key in "ab":
            sp = Speaker(
                project_id=pid, source_id=ids[key], name=f"Stimme {key}", label="S0", color="#123456"
            )
            db.add(sp)
            db.flush()
            for seg in db.scalars(select(Segment).where(Segment.source_id == ids[key])):
                seg.speaker_id = sp.id

    def state() -> list[Any]:
        with session_scope() as db:
            sps = db.scalars(select(Speaker).where(Speaker.project_id == pid).order_by(Speaker.id))
            segs = db.scalars(select(Segment).where(Segment.source_id.in_(ids.values())).order_by(Segment.id))
            return [[(s.id, s.merged_into_id) for s in sps], [(g.id, g.speaker_id) for g in segs]]

    before = state()
    api.patch(f"/api/projects/{pid}", {"source_mode": "same_book_chapters"})
    assert state() == before


def test_mode_change_invalidates_external_plan(api: Any, wire: Any, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    hybrid(api, local, ext)
    pid, _ = _project(api)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "excerpts"})
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible", "params": {}})
    api.patch(f"/api/projects/{pid}", {"source_mode": "same_book_chapters"})
    wire.clear()
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"}, expect=409)
    assert wire.cloud() == []
    assert_clean(wire.cloud())
