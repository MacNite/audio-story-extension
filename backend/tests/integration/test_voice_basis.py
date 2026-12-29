"""Schritt 4: Referenzstimmen aus den Hörproben der Rolle – Empfehlung, Herkunft, Sperren, TTS-Eingabe."""

from __future__ import annotations

import uuid
from typing import Any

import numpy as np
import pytest

from hoerwerk import audio, storage
from hoerwerk.db import session_scope
from hoerwerk.engines import get_tts
from hoerwerk.models import Role, Source, Speaker, SpeakerClip, VoiceVersion

from . import test_textai_flow as tf

wire = tf.wire
api = tf.api


def _clip(db: Any, pid: str, src: str, speaker: str, tone: float, **kw: Any) -> str:
    c = SpeakerClip(
        speaker_id=speaker, source_id=src, start_s=1.0, end_s=4.0, path="", ref_text=f"Probe {tone}", **kw
    )
    db.add(c)
    db.flush()
    path = storage.ensure_dir(storage.project_dir(pid) / "clips") / f"{c.id}.wav"
    t = np.arange(24000 * 3) / 24000
    audio.write_wav(path, (0.2 * np.sin(2 * np.pi * tone * t)).astype(np.float32), 24000)
    c.path = storage.rel(path)
    return str(c.id)


@pytest.fixture()
def cast(api: Any) -> dict[str, Any]:
    pid = api.post("/api/projects", {"title": f"Stimmen {uuid.uuid4().hex[:4]}"})["id"]
    d: dict[str, Any] = {"api": api, "pid": pid}
    with session_scope() as db:
        src = tf._source(db, pid, 0, "buch-eins.m4b", ["Text."], use_voice=True)
        d["src"] = src.id
        for key in "AB":
            sp = Speaker(project_id=pid, source_id=src.id, name=f"Person {key}", label=key, color="#123456")
            db.add(sp)
            db.flush()
            d[f"sp{key}"] = sp.id
        d["best"] = _clip(db, pid, src.id, d["spA"], 220, score=0.9)
        d["fav"] = _clip(db, pid, src.id, d["spA"], 330, score=0.5, favorite=True)
        d["clipB"] = _clip(db, pid, src.id, d["spB"], 440, score=0.8)
    for key in "AB":
        d[key] = api.post(
            f"/api/projects/{pid}/roles", {"name": f"Rolle {key}", "speaker_ids": [d[f"sp{key}"]]}
        )["id"]
    d["solo"] = api.post(f"/api/projects/{pid}/roles", {"name": "Ohne Probe"})["id"]
    return d


def basis(d: dict[str, Any], role: str) -> dict[str, Any]:
    return dict(d["api"].get(f"/api/projects/{d['pid']}/voices")["role_basis"][d[role]])


def reference(d: dict[str, Any], role: str = "A", speaker: str = "spA") -> str:
    api, pid = d["api"], d["pid"]
    v = api.post(f"/api/projects/{pid}/voices", {"name": "Ref", "kind": "reference", "role_id": d[role]})
    consent(d, v["id"], speaker)
    return str(v["id"])


def consent(d: dict[str, Any], voice: str, speaker: str) -> dict[str, Any]:
    st = d["api"].get(f"/api/projects/{d['pid']}/voices")["consent_statement"]
    return dict(
        d["api"].post(
            f"/api/voices/{voice}/consent", {"statement": st, "scope": "privat", "speaker_id": d[speaker]}
        )
    )


def current(d: dict[str, Any], voice: str) -> dict[str, Any]:
    v = next(x for x in d["api"].get(f"/api/projects/{d['pid']}/voices")["voices"] if x["id"] == voice)
    return next(dict(x) for x in v["versions"] if x["id"] == v["current_version_id"])


def test_recommendation_is_deterministic_and_only_valid(cast: Any) -> None:
    b = basis(cast, "A")
    assert b["required"] and b["suggested_clip_id"] == cast["fav"]
    first = b["clips"][0]
    assert first["speaker_name"] == "Person A" and first["source_name"] == "buch-eins"
    assert [c["id"] for c in b["clips"]] == [cast["fav"], cast["best"]]
    with session_scope() as db:
        c = db.get(SpeakerClip, cast["fav"])
        assert c is not None
        storage.resolve(c.path).unlink()
    b = basis(cast, "A")
    assert b["suggested_clip_id"] == cast["best"] and "fehlt" in b["clips"][0]["problem"]
    # Gleichstand: stabile Reihenfolge nach ID
    with session_scope() as db:
        x = _clip(db, cast["pid"], cast["src"], cast["spA"], 250, score=0.9)
    assert basis(cast, "A")["suggested_clip_id"] == min(x, cast["best"])
    solo = basis(cast, "solo")
    assert solo["required"] is False and "Schritt 3" in solo["message"]


def test_exact_clip_reaches_engine_and_stays_after_new_favourite(cast: Any, monkeypatch: Any) -> None:
    api = cast["api"]
    voice = reference(cast)
    made = api.post(f"/api/voices/{voice}/versions", {"clip_id": cast["best"]})
    api.post(f"/api/voice-versions/{made['version_id']}/confirm")
    engine = get_tts("test-tts")
    seen: list[tuple[bytes, str]] = []
    real = type(engine).clone

    def spy(self: Any, text: str, ref_audio: Any, ref_text: str, *a: Any, **kw: Any) -> Any:
        from pathlib import Path

        seen.append((Path(ref_audio).read_bytes(), ref_text))
        return real(self, text, ref_audio, ref_text, *a, **kw)

    monkeypatch.setattr(type(engine), "clone", spy)
    job = api.post(f"/api/voice-versions/{made['version_id']}/test", {"text": f"Satz {uuid.uuid4().hex}."})
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    with session_scope() as db:
        c = db.get(SpeakerClip, cast["best"])
        assert c is not None
        assert seen == [(storage.resolve(c.path).read_bytes(), c.ref_text)]
    # Favorit wechselt und Probe wird gelöscht – die aktive Herkunft bleibt
    api.patch(f"/api/clips/{cast['fav']}", {"favorite": True})
    cur = current(cast, voice)
    assert cur["origin"]["clip_id"] == cast["best"] and cur["basis"]["status"] == "current"
    assert cur["basis"]["speaker_name"] == "Person A"
    api.req("DELETE", f"/api/clips/{cast['best']}")
    cur = current(cast, voice)
    assert cur["origin"]["clip_id"] == cast["best"] and cur["basis"]["status"] == "clip_deleted"


def test_no_design_or_standard_for_roles_with_clips(cast: Any) -> None:
    api, pid = cast["api"], cast["pid"]
    for kind in ("design", "standard"):
        r = api.post(
            f"/api/projects/{pid}/voices", {"name": "X", "kind": kind, "role_id": cast["A"]}, expect=409
        )
        assert r["code"] == "reference_required"
    free = api.post(f"/api/projects/{pid}/voices", {"name": "Frei", "kind": "standard"})["id"]
    api.patch(f"/api/roles/{cast['A']}", {"voice_id": free}, expect=409)
    # Sammelaktion: keine Ersatzstimme, Grund je Rolle; Rolle ohne Probe wird entworfen
    res = api.post(f"/api/projects/{pid}/casting/voices", {"role_ids": [cast["A"], cast["solo"]], "count": 1})
    assert [s["name"] for s in res["skipped"]] == ["Rolle A"] and "Referenz" in res["skipped"][0]["reason"]
    assert [s["name"] for s in res["started"]] == ["Ohne Probe"]
    persons = {p["name"]: p for p in api.get(f"/api/projects/{pid}/casting")["persons"]}
    assert persons["Rolle A"]["reference_required"] and not persons["Ohne Probe"]["reference_required"]
    # Ungeeignete Probe öffnet keinen Ausweg
    with session_scope() as db:
        s = db.get(Source, cast["src"])
        assert s is not None
        s.use_voice = False
    b = basis(cast, "A")
    assert (
        b["required"] and b["suggested_clip_id"] is None and "nicht für Stimmen" in b["clips"][0]["problem"]
    )
    api.post(f"/api/projects/{pid}/voices", {"name": "X", "kind": "design", "role_id": cast["A"]}, expect=409)


def test_foreign_clip_consent_and_project_are_rejected(cast: Any) -> None:
    api, pid = cast["api"], cast["pid"]
    voice = reference(cast)
    api.post(f"/api/voices/{voice}/versions", {"clip_id": cast["clipB"]}, expect=403)
    # Auch mit Einwilligung für Person B bleibt die Probe für Rolle A unzulässig
    consent(cast, voice, "spB")
    r = api.post(f"/api/voices/{voice}/versions", {"clip_id": cast["clipB"]}, expect=409)
    assert r["code"] == "reference_mismatch"
    other = api.post("/api/projects", {"title": "Fremd"})["id"]
    alien = api.post(f"/api/projects/{other}/voices", {"name": "F", "kind": "reference"})["id"]
    api.post(f"/api/voices/{alien}/versions", {"clip_id": cast["best"]}, expect=(403, 404))
    consent(cast, voice, "spA")
    made = api.post(f"/api/voices/{voice}/versions", {"clip_id": cast["fav"]})
    api.post(f"/api/voice-versions/{made['version_id']}/confirm")
    # Gemeinsame Nutzung: passt nicht zu Rolle B
    r = api.patch(f"/api/roles/{cast['B']}", {"voice_id": voice}, expect=409)
    assert r["code"] == "reference_mismatch" and "eigene" in r["hint"]
    api.post(f"/api/voices/{voice}/consent/revoke")
    api.post(f"/api/voice-versions/{made['version_id']}/test", {"text": "Gesperrt?"}, expect=403)
    assert pid


def test_reassignment_is_shown_and_blocks_adoption(cast: Any) -> None:
    api, pid = cast["api"], cast["pid"]
    voice = reference(cast)
    made = api.post(f"/api/voices/{voice}/versions", {"clip_id": cast["fav"]})
    draft = api.post(f"/api/voices/{voice}/versions", {"clip_id": cast["best"]})
    api.post(f"/api/voice-versions/{made['version_id']}/confirm")
    api.patch(f"/api/roles/{cast['A']}", {"speaker_ids": [cast["spB"]]})
    cur = current(cast, voice)
    assert cur["basis"]["status"] == "speaker_mismatch" and cur["origin"]["clip_id"] == cast["fav"]
    api.post(f"/api/voice-versions/{draft['version_id']}/confirm", expect=409)
    r = api.post(f"/api/projects/{pid}/voices/adopt", expect=400)
    assert "nicht (mehr) zugeordnet" in r["message"]


def test_confirmed_legacy_design_voice_stays_until_switched(cast: Any) -> None:
    """Vor der Regel bestätigte Stimme: bleibt nutzbar, neue Design-Varianten sind gesperrt."""
    api, pid = cast["api"], cast["pid"]
    with session_scope() as db:
        r = db.get(Role, cast["A"])
        assert r is not None
        r.speaker_ids = []
    v = api.post(f"/api/projects/{pid}/voices", {"name": "Alt", "kind": "design", "role_id": cast["A"]})["id"]
    text = {"instruct": "Ruhige Stimme", "text": "Guten Abend.", "count": 1}
    job = api.get(f"/api/jobs/{api.post(f'/api/voices/{v}/design', text)['id']}")
    sel = api.post(f"/api/voices/{v}/candidates/{job['result']['candidates'][0]}/select")
    again = api.post(f"/api/voices/{v}/candidates/{job['result']['candidates'][0]}/select")
    api.post(f"/api/voice-versions/{sel['version_id']}/confirm")
    api.patch(f"/api/roles/{cast['A']}", {"speaker_ids": [cast["spA"]]})
    job = api.post(f"/api/voice-versions/{sel['version_id']}/test", {"text": "Bleibt nutzbar."})
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    api.post(f"/api/voice-versions/{again['version_id']}/confirm", expect=409)
    api.post(f"/api/voices/{v}/design", text, expect=409)
    api.post(f"/api/voices/{v}/versions", {"from_version_id": sel["version_id"]}, expect=409)
    with session_scope() as db:
        vv = db.get(VoiceVersion, sel["version_id"])
        assert vv is not None and vv.confirmed_at is not None
    # bewusste Umstellung auf die Hörprobe
    new = reference(cast)
    assert api.get(f"/api/projects/{pid}/speakers")["roles"][0]["voice_id"] == new
