"""Zusätzliche Audioressourcen Ende zu Ende: Upload, Platzierung, Produktion, echte Exportdateien.

Die Prüfungen vergleichen dekodierte Samples der fertigen Exporte mit den Originalen – nicht nur
Metadaten. Alle Dateien sind selbst erzeugte Töne bzw. Rauschfolgen.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import func, select

from hoerwerk import audio, storage
from hoerwerk.db import session_scope
from hoerwerk.models import (
    AudioCue,
    AudioResource,
    Job,
    Production,
    RenderClip,
    Role,
    ScriptBlock,
    ScriptChapter,
    ScriptVersion,
    Segment,
    Source,
    VoiceProfile,
    VoiceVersion,
)

from .conftest import create_user, user_client
from .test_sound_flow import _job, _project

RATE = 44100


def _clip(seed: int, seconds: float = 0.5, channels: int = 2, rate: int = RATE, lead: float = 0.0) -> bytes:
    """Unverwechselbare Rauschfolge (optional mit Stille am Anfang und Ende), 16 Bit."""
    n = int(rate * seconds)
    x = np.random.default_rng(seed).integers(-9000, 9000, size=(n, channels), dtype=np.int16)
    k = int(rate * lead)
    if k:
        x[:k] = 0
        x[-k:] = 0
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(x.astype("<i2").tobytes())
    return buf.getvalue()


def _frames(data: bytes) -> bytes:
    with wave.open(io.BytesIO(data)) as w:
        return w.readframes(w.getnframes())


def upload(api: Any, pid: str, data: bytes, kind: str, name: str, *, rights: bool = True) -> dict[str, Any]:
    u = api.post(
        f"/api/projects/{pid}/uploads",
        {"filename": name, "size": len(data), "purpose": "resource", "resource_type": kind},
    )
    half = len(data) // 2
    for off, part in ((0, data[:half]), (half, data[half:])):
        r = api.client.patch(
            f"/api/uploads/{u['id']}", content=part, headers={**api.headers, "Upload-Offset": str(off)}
        )
        assert r.status_code == 200, r.text
    res = dict(api.post(f"/api/uploads/{u['id']}/complete"))
    if rights:
        api.post(f"/api/resources/{res['id']}/rights", {"confirmed": True})
    return res


def script(pid: str, chapters: int = 3, blocks: int = 3, status: str = "approved") -> str:
    with session_scope() as db:
        role = db.scalar(select(Role).where(Role.project_id == pid))
        if role is None:
            voice = VoiceProfile(project_id=pid, name="Teststimme", kind="standard")
            db.add(voice)
            db.flush()
            vv = VoiceVersion(
                voice_id=voice.id, version=1, engine="piper", model_id="test", standard_voice="test-tief"
            )
            db.add(vv)
            db.flush()
            voice.current_version_id = vv.id
            role = Role(project_id=pid, name="Erzähler", kind="narrator", color="#335577", voice_id=voice.id)
            db.add(role)
            db.flush()
        n = int(db.scalar(select(func.max(ScriptVersion.number)).where(ScriptVersion.project_id == pid)) or 0)
        v = ScriptVersion(project_id=pid, number=n + 1, status=status, title="Drei Kapitel")
        db.add(v)
        db.flush()
        for c in range(chapters):
            ch = ScriptChapter(version_id=v.id, idx=c, title=f"Kapitel {c + 1}", stable_id=f"kap{c + 1}")
            db.add(ch)
            db.flush()
            for b in range(blocks):
                db.add(
                    ScriptBlock(
                        version_id=v.id,
                        chapter_id=ch.id,
                        stable_id=f"k{c + 1}b{b + 1}",
                        position=b,
                        scene_id=f"k{c + 1}s{1 if b < 2 else 2}",
                        role_id=role.id,
                        text=f"Satz {b + 1} in Kapitel {c + 1}.",
                        pause_ms=400,
                    )
                )
        return v.id


def set_status(vid: str, status: str) -> None:
    with session_scope() as db:
        v = db.get(ScriptVersion, vid)
        assert v is not None
        v.status = status


def cues(api: Any, vid: str) -> dict[str, Any]:
    return dict(api.get(f"/api/script-versions/{vid}/cues"))


def save(api: Any, vid: str, layer: str, expect: int = 200, **change: Any) -> dict[str, Any]:
    cur = cues(api, vid)["layers"][layer]
    return dict(api.put(f"/api/script-versions/{vid}/cues/{layer}", {**cur, **change}, expect=expect))


def order_of(view: dict[str, Any], what: str = "production") -> list[str]:
    out = []
    for c in view[what]["sequence"]:
        out += [e["title"] if e["kind"] == "insert" else f"<{c['sid']}>" for e in c["entries"]]
    return out


def start(api: Any, pid: str, vid: str, **kw: Any) -> dict[str, Any]:
    st = api.post(
        f"/api/projects/{pid}/production/start",
        {"version_id": vid, "confirm": True, "without_sound": True, **kw},
    )
    job = _job(api, st["job"])
    return {"id": st["production_id"], "result": job["result"], "det": _det(api, st["production_id"])}


def _det(api: Any, prod_id: str) -> dict[str, Any]:
    return dict(api.get(f"/api/productions/{prod_id}"))


def export_path(prod_id: str, kind: str, idx: int | None = None) -> Path:
    from hoerwerk.models import ExportFile

    with session_scope() as db:
        q = select(ExportFile.path).where(ExportFile.production_id == prod_id, ExportFile.kind == kind)
        if idx is not None:
            q = q.where(ExportFile.chapter_idx == idx)
        return storage.resolve(str(db.scalars(q).one()))


def positions(master: bytes, clip: bytes) -> list[int]:
    """Alle Fundstellen (Frame) der exakten Samplefolge."""
    out, at = [], master.find(clip)
    while at >= 0:
        assert at % 4 == 0
        out.append(at // 4)
        at = master.find(clip, at + 4)
    return out


@pytest.fixture()
def book(api: Any) -> dict[str, Any]:
    pid = _project(api, "audiobook")
    vid = script(pid)
    clips = {
        "Intro": _clip(1, 0.7),
        "Titelmusik": _clip(2, 0.9, lead=0.1),
        "Trenner": _clip(3, 0.4),
        "Outro": _clip(4, 0.6),
    }
    ids = {}
    # Absichtlich in „falscher“ Reihenfolge hochgeladen: Vorgabe ist trotzdem Intro vor Titelmusik
    for title, kind in (
        ("Titelmusik", "theme"),
        ("Outro", "outro"),
        ("Trenner", "transition"),
        ("Intro", "intro"),
    ):
        ids[title] = upload(api, pid, clips[title], kind, f"{title}.wav")["id"]
    return {"pid": pid, "vid": vid, "clips": clips, "ids": ids}


# ---------------------------------------------------------------------------
def test_defaults_full_production_with_real_exports(api: Any, book: dict[str, Any]) -> None:
    pid, vid = book["pid"], book["vid"]
    lib = api.get(f"/api/projects/{pid}/resources")["resources"]
    assert [r["title"] for r in lib] == ["Intro", "Titelmusik", "Trenner", "Outro"]
    assert all(r["status"] == "ready" and r["duration_s"] > 0 for r in lib)
    for r in lib:
        assert r["sha256"] == hashlib.sha256(book["clips"][r["title"]]).hexdigest()
    view = cues(api, vid)
    expected = ["Intro", "Titelmusik", "<kap1>", "Trenner", "<kap2>", "Trenner", "<kap3>", "Outro"]
    assert order_of(view) == expected and view["production"]["problems"] == []

    p = start(api, pid, vid)
    assert p["result"]["inserts"] == 5 and p["det"]["resources"]["count"] == 5
    with wave.open(str(export_path(p["id"], "wav_master"))) as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (2, RATE, 2)
        total = w.getnframes()
        master = w.readframes(total)
    at = {t: positions(master, _frames(d)) for t, d in book["clips"].items()}
    assert [len(at[t]) for t in ("Intro", "Titelmusik", "Trenner", "Outro")] == [1, 1, 2, 1]
    n = {t: len(_frames(d)) // 4 for t, d in book["clips"].items()}
    # Reihenfolge und vollständige, überlappungsfreie Länge
    assert at["Intro"] == [0] and at["Titelmusik"] == [n["Intro"]]
    assert n["Intro"] + n["Titelmusik"] < at["Trenner"][0]
    assert at["Trenner"][0] + n["Trenner"] < at["Trenner"][1]
    assert at["Trenner"][1] + n["Trenner"] < at["Outro"][0]
    assert at["Outro"][0] + n["Outro"] == total, "nach dem Outro folgt nichts mehr"

    # Alle Ausgaben enthalten dieselbe Folge; Kapitelmarken aus den echten Kapiteldauern
    kinds = {e["kind"]: e for e in p["det"]["exports"] if e["kind"] != "mp3_chapter"}
    chapters = sorted(
        (e for e in p["det"]["exports"] if e["kind"] == "mp3_chapter"), key=lambda e: e["chapter_idx"]
    )
    assert len(chapters) == 3
    assert abs(sum(c["duration"] for c in chapters) + 2 * 1.5 - total / RATE) < 0.3
    for kind in ("mp3_full", "m4b"):
        assert abs(kinds[kind]["duration"] - total / RATE) < 0.25
    marks = audio.probe(export_path(p["id"], "m4b"))["chapters"]
    assert len(marks) == 3 and marks[0]["start"] == 0
    # Der Übergang gehört zum vorangehenden Kapitel: das nächste beginnt 1,5 s nach dessen Ende
    for i in (0, 1):
        end = (at["Trenner"][i] + n["Trenner"]) / RATE
        assert abs(marks[i + 1]["start"] - end - 1.5) < 0.01
    assert abs(marks[2]["end"] - total / RATE) < 0.01
    # Komprimierte Ausgaben: Trenner hörbar an derselben Stelle (Korrelation statt Bitgleichheit)
    ref = audio.decode(export_path(p["id"], "wav_master"), sr=RATE)
    for kind in ("mp3_full", "m4b"):
        dec = audio.decode(export_path(p["id"], kind), sr=RATE)
        for s in at["Trenner"]:
            a = ref[s : s + n["Trenner"]]
            best = max(float(np.corrcoef(a, dec[s + d : s + d + a.size])[0, 1]) for d in range(-1200, 2400))
            assert best > 0.5, (kind, best)

    # Original unverändert, keine Quelle, keine Analyse, keine Transkription
    with session_scope() as db:
        for t, rid in book["ids"].items():
            r = db.get(AudioResource, rid)
            assert r is not None and storage.resolve(r.stored_path).read_bytes() == book["clips"][t]
        assert db.scalar(select(func.count()).select_from(Source).where(Source.project_id == pid)) == 0
        assert (
            db.scalar(
                select(func.count()).select_from(Segment).where(Segment.source_id.in_(book["ids"].values()))
            )
            == 0
        )
        kinds_run = set(db.scalars(select(Job.kind).where(Job.project_id == pid)))
    assert kinds_run == {"prepare_resource", "production"}
    assert api.get(f"/api/projects/{pid}/sources")["sources"] == []
    # Nie als gesprochener Text im Plan
    texts = json.dumps([s["text"] for c in p["det"]["chapters"] for b in c["blocks"] for s in b["sentences"]])
    assert "Trenner" not in texts and "Titelmusik" not in texts


def test_placement_change_reuses_speech_and_old_production_stays(api: Any, book: dict[str, Any]) -> None:
    pid, vid, ids = book["pid"], book["vid"], book["ids"]
    first = start(api, pid, vid)
    old_master = export_path(first["id"], "wav_master").read_bytes()
    with session_scope() as db:
        clips = db.scalar(select(func.count()).select_from(RenderClip).where(RenderClip.project_id == pid))
    # Unverändert: dieselbe Produktion, nichts neu
    again = start(api, pid, vid)
    assert again["id"] == first["id"] and again["result"]["reused"]
    # Szene, Textabschnitt und Reihenfolge am selben Punkt
    new = [
        {"id": "cue00001", "resource_id": ids["Trenner"], "scope": "scene_start", "target_sid": "k2s2"},
        {"id": "cue00002", "resource_id": ids["Intro"], "scope": "block_after", "target_sid": "k3b1"},
        {"id": "cue00003", "resource_id": ids["Outro"], "scope": "block_before", "target_sid": "k3b2"},
    ]
    save(api, vid, "production", cues=new, order={"book_start": [f"default:{ids['Titelmusik']}"]})
    view = cues(api, vid)
    assert order_of(view) == [
        *("Titelmusik", "Intro", "<kap1>", "Trenner", "<kap2>", "Trenner", "<kap2>", "Trenner"),
        *("<kap3>", "Intro", "Outro", "<kap3>", "Outro"),
    ]
    assert "Audioressourcen" in " ".join(_det(api, first["id"])["stale_reasons"])
    api.post(f"/api/productions/{first['id']}/update", expect=409)
    second = start(api, pid, vid)
    assert second["id"] != first["id"]
    assert second["result"]["rendered"] == 0, "Platzierungsänderung vertont nichts neu"
    with session_scope() as db:
        assert clips == db.scalar(
            select(func.count()).select_from(RenderClip).where(RenderClip.project_id == pid)
        )
    data = _frames(export_path(second["id"], "wav_master").read_bytes())
    found = sorted((s, t) for t, d in book["clips"].items() for s in positions(data, _frames(d)))
    assert [t for _, t in found] == [t for t in order_of(view) if not t.startswith("<")]
    assert export_path(first["id"], "wav_master").read_bytes() == old_master
    assert _det(api, second["id"])["stale_reasons"] == []
    # Fortsetzen der alten Produktion nutzt weiterhin deren eingefrorene Folge
    with session_scope() as db:
        p = db.get(Production, first["id"])
        assert p is not None and len(p.plan["inserts"]["items"]) == 5


def test_inserting_never_cuts_speech(api: Any, book: dict[str, Any]) -> None:
    """Ohne die Einfügungen bleibt exakt die Sprachmischung übrig (bis auf Blenden in den Pausen)."""
    from hoerwerk.inserts import assembly

    pid, vid, ids = book["pid"], book["vid"], book["ids"]
    save(
        api,
        vid,
        "production",
        cues=[
            {"id": "cutcue01", "resource_id": ids["Trenner"], "scope": "block_after", "target_sid": "k1b1"},
            {"id": "cutcue02", "resource_id": ids["Trenner"], "scope": "scene_end", "target_sid": "k1s2"},
        ],
    )
    p = start(api, pid, vid)
    folder = storage.project_dir(pid) / "exports" / p["id"] / "kapitel"
    speech = np.frombuffer(_frames((folder / "kapitel-01.wav").read_bytes()), "<i2").reshape(-1, 2)
    joined = _frames((folder / "montage-01.wav").read_bytes())
    for t in ("Intro", "Titelmusik", "Trenner"):
        joined = joined.replace(_frames(book["clips"][t]), b"")
    rest = np.frombuffer(joined, "<i2").reshape(-1, 2)
    assert rest.shape == speech.shape
    layout = assembly.read_layout(folder / "kapitel-01.wav")
    assert layout is not None
    for b in layout["blocks"]:
        a, z = int(b["start"] * RATE) + 1, int(b["end"] * RATE)
        assert np.array_equal(rest[a:z], speech[a:z]), "gesprochener Text bleibt samplegenau erhalten"
        assert np.abs(speech[a:z]).max() > 500
    # Zeitplan der Mischung stimmt mit dem Ton überein: vor dem ersten Block ist Stille
    first = int(layout["blocks"][0]["start"] * RATE)
    assert np.abs(speech[: first - 400]).max() < 200


def test_without_resources_and_frozen_choice(api: Any, book: dict[str, Any]) -> None:
    pid, vid = book["pid"], book["vid"]
    p = start(api, pid, vid, without_resources=True)
    det = p["det"]
    assert det["resources"] == {
        **{"skipped": True, "count": 0, "seconds": 0, "outside": None, "boundary": False, "titles": []}
    }
    data = _frames(export_path(p["id"], "wav_master").read_bytes())
    assert all(not positions(data, _frames(d)) for d in book["clips"].values())
    assert det["stale_reasons"] == [], "ausdrücklich ohne Ressourcen ist nicht veraltet"
    # Gespeicherte Wahl aus Schritt 7 gilt ohne Angabe – und lässt die Skriptebene unberührt
    save(api, vid, "production", skip_all=True)
    assert start(api, pid, vid)["id"] == p["id"]
    view = cues(api, vid)
    assert order_of(view) == ["<kap1>", "<kap2>", "<kap3>"] and len(order_of(view, "script")) == 8
    with_res = start(api, pid, vid, without_resources=False)
    assert with_res["id"] != p["id"] and with_res["det"]["resources"]["count"] == 5
    assert with_res["det"]["stale_reasons"] == [], "beim Start ausdrücklich mit Ressourcen verlangt"


def test_switching_resources_off_or_on_marks_productions_stale(api: Any, book: dict[str, Any]) -> None:
    pid, vid = book["pid"], book["vid"]
    full = start(api, pid, vid)
    assert full["det"]["stale_reasons"] == []
    save(api, vid, "production", skip_all=True)
    assert "Audioressourcen" in " ".join(_det(api, full["id"])["stale_reasons"])
    step = api.get(f"/api/projects/{pid}")["steps"][6]
    assert step["status"] == "veraltet" and step["stale"]
    api.post(f"/api/productions/{full['id']}/update", expect=409)
    bare = start(api, pid, vid)
    assert bare["id"] != full["id"] and bare["det"]["resources"]["skipped"]
    assert bare["det"]["stale_reasons"] == [] and bare["result"]["rendered"] == 0
    # Schalter zurück: jetzt passt wieder die erste Produktion, nicht die ohne Ressourcen
    save(api, vid, "production", skip_all=False)
    assert _det(api, full["id"])["stale_reasons"] == []
    assert "Audioressourcen" in " ".join(_det(api, bare["id"])["stale_reasons"])


def test_changed_license_proof_marks_production_stale(api: Any, book: dict[str, Any]) -> None:
    pid, vid, intro = book["pid"], book["vid"], book["ids"]["Intro"]
    api.patch(f"/api/resources/{intro}", {"license_note": "Nur für mich"})
    first = start(api, pid, vid)
    api.patch(f"/api/resources/{intro}", {"license_note": "Andere Notiz"})
    assert _det(api, first["id"])["stale_reasons"] == [], "Notiz zur eigenen Datei steht in keinem Export"
    api.patch(f"/api/resources/{intro}", {"license_code": "other", "license_note": "Rechnung 17"})
    second = start(api, pid, vid)
    assert second["id"] != first["id"] and second["det"]["stale_reasons"] == []
    api.patch(f"/api/resources/{intro}", {"license_note": "Rechnung 18"})
    assert "Audioressourcen" in " ".join(_det(api, second["id"])["stale_reasons"])
    third = start(api, pid, vid)
    assert third["id"] != second["id"] and third["result"]["rendered"] == 0, "nichts neu gesprochen"


def test_order_rejects_outdated_base(api: Any, book: dict[str, Any]) -> None:
    pid = book["pid"]
    url = f"/api/projects/{pid}/resources/order"
    ids = [r["id"] for r in api.get(f"/api/projects/{pid}/resources")["resources"]]
    first, second = ids[::-1], [*ids[1:], ids[0]]
    api.post(url, {"ids": first, "base": ids})
    err = api.post(url, {"ids": second, "base": ids}, expect=409)
    assert "inzwischen" in err["message"]
    assert [r["id"] for r in api.get(f"/api/projects/{pid}/resources")["resources"]] == first
    api.post(url, {"ids": second, "base": first})
    api.post(url, {"ids": ids})  # ältere Oberfläche ohne Ausgangsstand


def test_single_chapter_and_no_resources(api: Any) -> None:
    pid = _project(api, "audiobook")
    vid = script(pid, chapters=1)
    plain = start(api, pid, vid)
    plain_wav = export_path(plain["id"], "wav_master").read_bytes()
    folder = storage.project_dir(pid) / "exports" / plain["id"] / "kapitel"
    assert not list(folder.glob("montage-*")), "ohne Ressourcen unveränderter Ablauf"
    with session_scope() as db:
        p = db.get(Production, plain["id"])
        assert p is not None and set(p.mix_fingerprints) == {"0"}
    sep = _clip(9, 0.4)
    upload(api, pid, sep, "transition", "trenner.wav")
    view = cues(api, vid)
    assert order_of(view) == ["<kap1>"] and view["production"]["problems"] == []
    assert (
        "Ein" in view["production"]["uses"][0]["inactive_reason"]
        or view["production"]["uses"][0]["count"] == 0
    )
    assert start(api, pid, vid)["id"] == plain["id"], "Trenner bei einem Kapitel ändert nichts"
    assert export_path(plain["id"], "wav_master").read_bytes() == plain_wav


def test_layers_precedence_duplicates_and_stale_targets(api: Any, book: dict[str, Any]) -> None:
    pid, ids = book["pid"], book["ids"]
    draft = script(pid, status="draft")
    # Skript: Trenner stattdessen am Kapitelanfang, Kapitel 2 auslassen, zusätzlich vor Szene k1s2
    save(
        api,
        draft,
        "script",
        rules={ids["Trenner"]: {"placement": "chapter_start", "skip": ["kap2"], "excluded": None}},
        cues=[
            {"id": "scriptc1", "resource_id": ids["Outro"], "scope": "scene_start", "target_sid": "k1s2"},
            {"id": "scriptc2", "resource_id": ids["Intro"], "scope": "book_start", "target_sid": None},
        ],
    )
    view = cues(api, draft)
    uses = {u["key"]: u for u in view["production"]["uses"]}
    assert uses[f"default:{ids['Trenner']}"]["origin"] == "script"
    assert uses[f"default:{ids['Trenner']}"]["count"] == 2
    assert uses[f"default:{ids['Intro']}"]["count"] == 0, "Einzelplatzierung ersetzt die Regel, kein Doppel"
    assert order_of(view).count("Intro") == 1
    # Produktion übersteuert: Trenner wieder dazwischen, Skript-Platzierung abgeschaltet, Outro ausgeschlossen
    save(
        api,
        draft,
        "production",
        rules={
            ids["Trenner"]: {"placement": "between", "skip": [], "excluded": None},
            ids["Titelmusik"]: {"placement": None, "skip": None, "excluded": True},
        },
        cues=[
            {
                "id": "prodcue1",
                "base_cue_id": "scriptc1",
                "resource_id": ids["Outro"],
                "scope": "scene_start",
                "target_sid": "k1s2",
                "enabled": False,
            }
        ],
    )
    view = cues(api, draft)
    assert order_of(view) == ["Intro", "<kap1>", "Trenner", "<kap2>", "Trenner", "<kap3>", "Outro"]
    assert {u["origin"] for u in view["production"]["uses"] if u["key"] == "cue:scriptc1"} == {"production"}
    assert "Outro" in order_of(view, "script")[:5], "Skriptebene bleibt unverändert"

    # Neue Fassung übernimmt beide Ebenen mit denselben Zielen
    set_status(draft, "approved")
    fork = api.post(f"/api/script-versions/{draft}/fork", {})
    fv = cues(api, fork["id"])
    assert order_of(fv) == order_of(view) and order_of(fv, "script") == order_of(view, "script")
    assert not {c["id"] for c in fv["layers"]["script"]["cues"]} & {"scriptc1", "scriptc2"}
    api.req("DELETE", f"/api/script-versions/{fork['id']}")
    set_status(draft, "draft")

    # Ziel verschwindet: gemeldet, nicht verschoben; Produktion gesperrt, bis ausgeschlossen
    save(
        api,
        draft,
        "production",
        rules={},
        cues=[{"id": "prodcue2", "resource_id": ids["Intro"], "scope": "block_after", "target_sid": "k2b2"}],
    )
    with session_scope() as db:
        b = db.scalar(
            select(ScriptBlock).where(ScriptBlock.version_id == draft, ScriptBlock.stable_id == "k2b2")
        )
        db.delete(b)
    view = cues(api, draft)
    stale = [p for p in view["production"]["problems"] if p["code"] == "stale"]
    assert len(stale) == 1 and stale[0]["blocking"] and "Satz 2 in Kapitel 2" in stale[0]["message"]
    assert not any(
        e.get("key") == "cue:prodcue2" for c in view["production"]["sequence"] for e in c["entries"]
    )
    set_status(draft, "approved")
    r = api.post(f"/api/projects/{pid}/production/start", {"version_id": draft, "confirm": True}, expect=409)
    assert "Das Ziel gibt es nicht mehr" in r["message"]
    plan = api.get(f"/api/projects/{pid}/production/plan?version_id={draft}")
    assert not plan["ready"] and any(p["kind"] == "resource" for p in plan["problems"])
    # Freigegebene Fassung: Skriptebene gesperrt, Produktionsebene weiterhin änderbar
    save(api, draft, "script", expect=409)
    cur = cues(api, draft)["layers"]["production"]["cues"]
    save(api, draft, "production", cues=[{**cur[0], "enabled": False}])
    assert cues(api, draft)["production"]["problems"] == []


def test_problems_only_block_when_used(api: Any) -> None:
    pid = _project(api, "audiobook")
    vid = script(pid, chapters=2)
    manual = upload(api, pid, _clip(20), "other", "lager.wav", rights=False)
    assert manual["default_placement"] == "manual"
    p = start(api, pid, vid)
    assert p["det"]["resources"]["count"] == 0, "ungenutzter Clip ohne Rechte sperrt nichts"
    intro = upload(api, pid, _clip(21), "intro", "intro.wav", rights=False)
    r = api.post(f"/api/projects/{pid}/production/start", {"version_id": vid, "confirm": True}, expect=409)
    assert "Nutzungsrechte" in r["message"]
    api.post(f"/api/projects/{pid}/production/preview", {"version_id": vid}, expect=409)
    api.post(f"/api/resources/{intro['id']}/rights", {"confirmed": True})
    # Lizenz: ND nie, NC nicht in kommerziellen Projekten, unbekannt nie, Namensnennung nötig
    for code, extra, blocked in (
        ("by-nd", {"author": "A"}, True),
        ("unknown", {}, True),
        ("other", {}, True),
        ("by", {"author": ""}, True),
        ("by-nc", {"author": "A"}, False),
        ("by", {"author": "Ada Beispiel", "license_version": "4.0"}, False),
    ):
        got = api.patch(f"/api/resources/{intro['id']}", {"license_code": code, **extra})
        assert bool(got["license_problem"]) is blocked, code
    api.put(f"/api/projects/{pid}/sound/settings", {"commercial_use": True})
    assert api.patch(f"/api/resources/{intro['id']}", {"license_code": "by-nc"})["license_problem"]
    api.patch(f"/api/resources/{intro['id']}", {"license_code": "by"})
    api.patch(f"/api/resources/{intro['id']}", {"source_url": "javascript:alert(1)"}, expect=400)
    p = start(api, pid, vid)
    text = export_path(p["id"], "credits_txt").read_text()
    assert "Ada Beispiel" in text and "Unverändert und vollständig eingefügt" in text


def test_missing_or_changed_original_keeps_last_export(api: Any, book: dict[str, Any]) -> None:
    pid, vid, ids = book["pid"], book["vid"], book["ids"]
    p = start(api, pid, vid)
    before = export_path(p["id"], "wav_master").read_bytes()
    with session_scope() as db:
        r = db.get(AudioResource, ids["Intro"])
        assert r is not None
        path = storage.resolve(r.stored_path)
    good = path.read_bytes()
    os.chmod(path, 0o640)
    path.write_bytes(good[:-2] + bytes([good[-2] ^ 1, good[-1]]))  # gleiche Größe, anderer Inhalt
    r = api.post(f"/api/projects/{pid}/production/start", {"version_id": vid, "confirm": True}, expect=400)
    assert "Intro" in r["message"] and "verändert" in r["message"]
    job = _job(api, api.post(f"/api/productions/{p['id']}/update"), status="failed")
    assert "Intro" in job["error"]
    path.unlink()
    assert any(x["code"] == "missing" for x in cues(api, vid)["production"]["problems"])
    lib = {x["id"]: x for x in api.get(f"/api/projects/{pid}/resources")["resources"]}
    assert lib[ids["Intro"]]["file_missing"]
    _job(api, _verify(api, pid, ids["Intro"]), status="failed")
    assert export_path(p["id"], "wav_master").read_bytes() == before
    # Neu hochgeladen: dieselbe Produktion läuft mit frischer Datei weiter
    api.req("DELETE", f"/api/resources/{ids['Intro']}?force=true")
    upload(api, pid, book["clips"]["Intro"], "intro", "Intro.wav")
    again = start(api, pid, vid)
    assert again["id"] == p["id"] and again["det"]["status"] == "done"


def _verify(api: Any, pid: str, rid: str) -> dict[str, Any]:
    assert api.post(f"/api/resources/{rid}/verify")["id"] == rid
    jobs = [j for j in api.get(f"/api/jobs?project_id={pid}") if j["kind"] == "prepare_resource"]
    return dict(max(jobs, key=lambda j: j["created_at"]))


def test_preview_range_boundary_and_options(api: Any, book: dict[str, Any]) -> None:
    pid, vid, ids = book["pid"], book["vid"], book["ids"]

    def run(**kw: Any) -> dict[str, Any]:
        job = _job(api, api.post(f"/api/projects/{pid}/production/preview", {"version_id": vid, **kw}))
        return _det(api, job["result"]["production_id"])

    # Kurzes Buch: Vorschau reicht über alle Blöcke, enthält also alles
    full = run()
    assert full["kind"] == "preview" and full["resources"]["count"] == 5
    assert full["resources"]["outside"] == 0
    plain = run(without_resources=True)
    assert plain["resources"]["count"] == 0
    assert full["exports"][0]["duration"] > plain["exports"][0]["duration"] + 2.5
    # Übergang zwischen Kapitel 1 und 2: Trenner mit Sprache davor und danach
    seq = cues(api, vid)["production"]["sequence"]
    e = next(x for x in seq[0]["entries"] if x.get("title") == "Trenner")
    with session_scope() as db:
        for b in db.scalars(select(ScriptBlock).where(ScriptBlock.version_id == vid)):
            b.text = b.text + " " + "Langer Nachsatz zum Auffüllen. " * 8
    part = run(insert=f"{e['key']}@{e['anchor']}")
    assert part["resources"]["boundary"] and part["resources"]["titles"] == ["Trenner"]
    assert part["resources"]["outside"] == 4
    assert [len(c["blocks"]) for c in part["chapters"]] == [1, 1]
    short = run()
    # Ausschnitt: ganzes Kapitel 1 und der Anfang von Kapitel 2 – zweiter Trenner und Outro fehlen
    assert [len(c["blocks"]) for c in short["chapters"]] == [3, 1]
    assert short["resources"]["titles"] == ["Intro", "Titelmusik", "Trenner"]
    assert (short["resources"]["count"], short["resources"]["outside"]) == (3, 2)
    api.post(
        f"/api/projects/{pid}/production/preview",
        {"version_id": vid, "insert": f"cue:gibtsnicht@{ids['Intro']}"},
        expect=409,
    )


def test_soundstudio_and_resources_together(api: Any) -> None:
    """Beides in einer Produktion: Geräusch liegt in der Mischung, die Ressource bleibt samplegenau."""
    from .test_sound_flow import _upload

    pid = _project(api, "radio_play")
    vid = script(pid, chapters=2)
    clip = _clip(30, 0.5)
    upload(api, pid, clip, "transition", "trenner.wav")
    with session_scope() as db:
        b = db.scalar(
            select(ScriptBlock).where(ScriptBlock.version_id == vid, ScriptBlock.stable_id == "k1b2")
        )
        assert b is not None
        b.direction = "es klopft"
    job = _job(
        api, api.post(f"/api/projects/{pid}/sound/analyze", {"version_id": vid, "method": "directions"})
    )
    plan = api.get(f"/api/sound/plans/{job['result']['plan_id']}")
    knock = next(e for e in plan["events"] if e["query_en"] == "door knock")
    api.post(f"/api/sound/events/{knock['id']}/assign", {"asset_id": _upload(api)["id"]})
    api.post(f"/api/sound/plans/{plan['id']}/approve", {"skip_unresolved": True})
    both = start(api, pid, vid, without_sound=False)
    assert both["det"]["sound"]["events"] >= 1 and both["det"]["resources"]["count"] == 1
    data = _frames(export_path(both["id"], "wav_master").read_bytes())
    assert len(positions(data, _frames(clip))) == 1
    only_sound = start(api, pid, vid, without_sound=False, without_resources=True)
    assert only_sound["det"]["sound"] and only_sound["det"]["resources"]["skipped"]
    only_res = start(api, pid, vid, without_sound=True, without_resources=False)
    assert only_res["det"]["sound"] is None and only_res["det"]["resources"]["count"] == 1
    assert len({both["id"], only_sound["id"], only_res["id"]}) == 3


def test_library_edit_order_delete_and_references(api: Any, book: dict[str, Any]) -> None:
    pid, vid, ids = book["pid"], book["vid"], book["ids"]
    r = api.patch(f"/api/resources/{ids['Outro']}", {"title": "Abspann", "resource_type": "chapter_outro"})
    assert r["default_placement"] == "chapter_end" and r["title"] == "Abspann"
    api.patch(f"/api/resources/{ids['Outro']}", {"default_placement": "book_end"})
    r = api.patch(f"/api/resources/{ids['Outro']}", {"resource_type": "outro"})
    r = api.patch(f"/api/resources/{ids['Outro']}", {"default_placement": "manual"})
    r = api.patch(f"/api/resources/{ids['Outro']}", {"resource_type": "transition"})
    assert r["default_placement"] == "manual", "eigene Wahl bleibt beim Wechsel der Art"
    api.patch(f"/api/resources/{ids['Trenner']}", {"enabled": False})
    assert order_of(cues(api, vid)) == ["Intro", "Titelmusik", "<kap1>", "<kap2>", "<kap3>"]
    order = [ids["Titelmusik"], ids["Intro"], ids["Trenner"], ids["Outro"]]
    api.post(f"/api/projects/{pid}/resources/order", {"ids": order})
    assert order_of(cues(api, vid))[:2] == ["Titelmusik", "Intro"]
    api.post(f"/api/projects/{pid}/resources/order", {"ids": order[:2]}, expect=400)

    p = start(api, pid, vid)
    with session_scope() as db:
        row = db.get(AudioResource, ids["Intro"])
        assert row is not None
        intro_path = storage.resolve(row.stored_path)
    r = api.req("DELETE", f"/api/resources/{ids['Intro']}", expect=409)
    assert "1 Produktion" in r["message"]
    assert api.req("DELETE", f"/api/resources/{ids['Intro']}?force=true")["file_removed"] is False
    assert intro_path.exists(), "eingefrorene Produktion braucht das Original"
    assert ids["Intro"] not in [x["id"] for x in api.get(f"/api/projects/{pid}/resources")["resources"]]
    api.get(f"/api/media/resources/{ids['Intro']}", expect=404)
    api.req("DELETE", f"/api/productions/{p['id']}")
    assert not intro_path.exists(), "nach der letzten Produktion aufgeräumt"
    save(
        api,
        vid,
        "production",
        cues=[
            {"id": "delcue01", "resource_id": ids["Trenner"], "scope": "chapter_start", "target_sid": "kap2"}
        ],
    )
    r = api.req("DELETE", f"/api/resources/{ids['Trenner']}", expect=409)
    assert "1 Einzelplatzierung" in r["message"]
    assert api.req("DELETE", f"/api/resources/{ids['Trenner']}?force=true")["file_removed"]
    with session_scope() as db:
        assert db.get(AudioCue, "delcue01") is None


def test_uploads_separate_validated_and_streamed(api: Any) -> None:
    pid = _project(api, "audiobook")
    url = f"/api/projects/{pid}/uploads"
    api.post(url, {"filename": "x.wav", "size": 10, "purpose": "anders"}, expect=422)
    api.post(
        url, {"filename": "x.wav", "size": 10, "purpose": "resource", "resource_type": "jingle"}, expect=400
    )
    api.post(url, {"filename": "x.exe", "size": 10, "purpose": "resource"}, expect=400)
    u = api.post(url, {"filename": "../../boese.wav", "size": 8, "purpose": "resource"})
    assert u["filename"] == "boese.wav" and u["resource_type"] == "other"
    assert [x["id"] for x in api.get(f"{url}?purpose=resource")] == [u["id"]]
    assert api.get(url) == [], "erscheint nicht unter den Hörbuchquellen"
    api.client.patch(
        f"/api/uploads/{u['id']}", content=b"keinwav!", headers={**api.headers, "Upload-Offset": "0"}
    )
    api.post(f"/api/uploads/{u['id']}/complete", expect=400)
    data = _clip(40, 1.0, channels=1)
    r = upload(api, pid, data, "intro", "mono.wav", rights=False)
    assert api.post(f"/api/uploads/{r['id']}/complete")["id"] == r["id"], "wiederholter Abschluss"
    res = api.client.get(r["url"], headers={"Range": "bytes=0-99"})
    assert res.status_code == 206 and res.content == data[:100]
    res = api.client.get(r["download"])
    assert res.content == data and "mono.wav" in res.headers["content-disposition"]
    # Mono: voller Pegel auf beiden Kanälen
    from hoerwerk.inserts import assembly

    pcm = np.frombuffer(_frames(assembly.pcm_path(pid, r["sha256"]).read_bytes()), "<i2").reshape(-1, 2)
    mono = np.frombuffer(_frames(data), "<i2")
    assert np.array_equal(pcm[:, 0], mono) and np.array_equal(pcm[:, 1], mono)
    # Schritt 1 bleibt ohne Hörbuchquelle offen, eine Ressource erfüllt ihn nicht
    steps = api.get(f"/api/projects/{pid}")["steps"]
    assert steps[0]["status"] == "offen" or "Quelle" in steps[0]["detail"] + steps[0]["next_action"]


def test_technical_check_reports_clipping_and_damage(api: Any, tmp_path: Path) -> None:
    pid = _project(api, "audiobook")
    loud = tmp_path / "laut.wav"
    subprocess.run(
        [
            *("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1:r=48000"),
            *("-af", "volume=30dB:precision=float", "-c:a", "pcm_f32le", str(loud)),
        ],
        check=True,
    )
    r = upload(api, pid, loud.read_bytes(), "intro", "laut.wav")
    got = api.get(f"/api/projects/{pid}/resources")["resources"][0]
    assert got["id"] == r["id"] and got["status"] == "ready"
    assert any("abgeschnitten" in n for n in got["notes"]) and any("48000" in n for n in got["notes"])
    flac = tmp_path / "x.flac"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=3:r=44100", str(flac)], check=True
    )
    cut = flac.read_bytes()
    upload(api, pid, cut[: len(cut) // 2], "outro", "kaputt.flac")
    bad = next(
        x for x in api.get(f"/api/projects/{pid}/resources")["resources"] if x["resource_type"] == "outro"
    )
    assert bad["status"] == "error" and "beschädigt" in bad["error"]


def test_isolation_and_input_validation(api: Any, app: Any, book: dict[str, Any]) -> None:
    pid, vid, ids = book["pid"], book["vid"], book["ids"]
    name = f"gast{pid[:6]}"
    create_user(api.client, api.headers, name)
    c, h = user_client(app, name)
    for method, url, body in (
        ("GET", f"/api/projects/{pid}/resources", None),
        ("PATCH", f"/api/resources/{ids['Intro']}", {"title": "x"}),
        ("DELETE", f"/api/resources/{ids['Intro']}?force=true", None),
        ("POST", f"/api/resources/{ids['Intro']}/rights", {"confirmed": True}),
        ("GET", f"/api/media/resources/{ids['Intro']}", None),
        ("GET", f"/api/script-versions/{vid}/cues", None),
        ("PUT", f"/api/script-versions/{vid}/cues/production", {"revision": 0}),
    ):
        assert c.request(method, url, json=body, headers=h).status_code == 404, url
    assert api.client.patch(f"/api/resources/{ids['Intro']}", json={"title": "x"}).status_code == 403, "CSRF"
    other = _project(api, "audiobook")
    foreign = upload(api, other, _clip(50), "intro", "fremd.wav")["id"]
    cue = {"id": "isolate1", "resource_id": foreign, "scope": "book_start", "target_sid": None}
    save(api, vid, "production", expect=400, cues=[cue])
    save(api, vid, "production", expect=400, rules={foreign: {"excluded": True}})
    own = {**cue, "resource_id": ids["Intro"]}
    save(api, vid, "production", expect=400, cues=[{**own, "scope": "irgendwo"}])
    save(api, vid, "production", expect=400, cues=[{**own, "scope": "block_after", "target_sid": None}])
    save(api, vid, "production", expect=400, cues=[{**own, "scope": "block_after", "target_sid": "../x"}])
    save(api, vid, "production", expect=400, cues=[{**own, "base_cue_id": "nichtda1"}])
    save(api, vid, "production", expect=400, cues=[own, own])
    save(api, vid, "production", cues=[own])
    # Gleichzeitige Änderung: alter Stand wird abgewiesen
    save(api, vid, "production", expect=409, revision=0)
    ov = script(other)
    save(api, ov, "production", expect=400, cues=[{**own, "resource_id": foreign}])
