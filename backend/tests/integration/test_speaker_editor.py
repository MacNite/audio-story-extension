"""Manueller Editor gegen echte Datenbank und API: rein von Hand, 1:1, mehrere Rollen, Schnitte, Undo."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select

from hoerwerk.db import session_scope
from hoerwerk.models import (
    DiarizationTurn,
    Job,
    Role,
    ScriptBlock,
    Segment,
    Source,
    Speaker,
    SpeakerClip,
    SpeakerOperation,
    TranscriptOp,
    VoiceConsent,
    VoiceProfile,
    utcnow,
)

from .test_speakers import Plan, Stage, talk
from .test_speakers import stage as stage

LINES = [
    "Es war ein stiller Morgen.",
    "„Guten Tag“, sagte Anna leise.",
    "Was machst du hier?",
    "Ich warte auf Ben.",
    "Dann schwieg sie.",
]


def timed(text: str, start: float, step: float = 0.5) -> list[dict[str, Any]]:
    """Wortzeiten: 0,4 s Wort, 0,1 s Pause."""
    return [
        {"w": w, "s": round(start + i * step, 3), "e": round(start + i * step + 0.4, 3), "p": 0.99}
        for i, w in enumerate(text.split())
    ]


class Ed(Stage):
    def book(self, lines: list[str] = LINES, words: bool = True) -> str:
        """Transkribierte Quelle ohne jede Sprecheranalyse."""
        plan: Plan = [(i * 5.0, i * 5.0 + 4.0, i % 2) for i in range(len(lines))]
        sid = self.source(plan)
        with session_scope() as db:
            rows = db.scalars(select(Segment).where(Segment.source_id == sid).order_by(Segment.position))
            for i, (g, text) in enumerate(zip(rows, lines, strict=True)):
                g.text, g.words = text, timed(text, i * 5.0) if words else []
        return sid

    def tl(self, sid: str) -> dict[str, Any]:
        return dict(self.get(f"/api/sources/{sid}/speaker-timeline?detail=true"))

    def assign(self, sid: str, ids: list[str], status: int = 200, **body: Any) -> dict[str, Any]:
        body.setdefault("expected_revision", self.tl(sid)["revision"])
        url = f"/api/projects/{self.pid}/speaker-editor/assign"
        return dict(self.post(url, {"source_id": sid, "segment_ids": ids, **body}, status))

    def undo(self, status: int = 200) -> dict[str, Any]:
        return dict(self.post(f"/api/projects/{self.pid}/speakers/undo", status=status))

    def mode(self, mode: str, status: int = 200) -> dict[str, Any]:
        return dict(self.req("PUT", f"/api/projects/{self.pid}/speaker-editor/mode", {"mode": mode}, status))

    def info(self) -> dict[str, Any]:
        return dict(self.get(f"/api/projects/{self.pid}/speaker-editor"))

    def everything(self) -> Any:
        """Alles, was eine Aktion berühren kann – für „keine Teilwirkung“ und „vollständig zurück“."""
        with session_scope() as db:
            segs = [
                (
                    s.id,
                    s.position,
                    s.start_s,
                    s.end_s,
                    s.text,
                    s.words,
                    s.speaker_id,
                    s.speaker_manual,
                    s.role_id,
                    s.role_manual,
                    s.speaker_ambiguous,
                    s.edited,
                )
                for s in db.scalars(
                    select(Segment)
                    .join(Source, Source.id == Segment.source_id)
                    .where(Source.project_id == self.pid)
                    .order_by(Segment.source_id, Segment.position)
                )
            ]
            turns = sorted(
                (t.id, t.start_s, t.end_s, t.speaker_id, t.manual)
                for t in db.scalars(select(DiarizationTurn).where(DiarizationTurn.source_id.in_(self.plans)))
            )
            speakers = sorted(
                (s.id, s.name) for s in db.scalars(select(Speaker).where(Speaker.project_id == self.pid))
            )
            roles = sorted(
                (r.id, r.name, tuple(r.speaker_ids))
                for r in db.scalars(select(Role).where(Role.project_id == self.pid))
            )
            ops = db.scalar(
                select(func.count())
                .select_from(SpeakerOperation)
                .where(SpeakerOperation.project_id == self.pid)
            )
            marks = db.scalar(
                select(func.count()).select_from(TranscriptOp).where(TranscriptOp.source_id.in_(self.plans))
            )
        return segs, turns, speakers, roles, ops, marks


@pytest.fixture()
def ed(authed: Any, stage: Any) -> Callable[[str], Ed]:
    def make(name: str) -> Ed:
        s = stage(name)
        s.__class__ = Ed
        return s  # type: ignore[no-any-return]

    return make


def new(name: str, **kw: Any) -> dict[str, Any]:
    return {"action": "create", "name": name, **kw}


def use(id_: str) -> dict[str, Any]:
    return {"action": "assign", "id": id_}


CLEAR = {"action": "clear"}


# --- Rein von Hand -----------------------------------------------------------------------------
def test_purely_manual_from_zero_to_step_four(ed: Any) -> None:
    s = ed("Nur von Hand")
    a = s.book()
    t = s.tl(a)
    ids = [g["id"] for g in t["segments"]]
    assert t["turns"] == [] and all(g["speaker_id"] is None and g["word_times"] for g in t["segments"])
    s.mode("one_to_one")
    r = s.assign(a, ids[:2], speaker=new("Erzähler"), role=new("Erzähler", kind="narrator"))
    spk, role = r["created_speaker_id"], r["created_role_id"]
    assert spk and role and r["segment_ids"] == ids[:2]
    assert r["progress"]["done"] == 2 and r["progress"]["manual"] == 2 and r["progress"]["automatic"] == 0
    # Dieselbe Kombination noch einmal: keine Duplikate, die Rolle folgt dem Sprecher
    s.assign(a, ids[2:], speaker=use(spk))
    data = s.get(f"/api/projects/{s.pid}/speakers")
    assert [x["id"] for x in data["speakers"]] == [spk] and [x["id"] for x in data["roles"]] == [role]
    assert data["roles"][0]["speaker_ids"] == [spk] and data["roles"][0]["kind"] == "narrator"
    now = s.tl(a)["segments"]
    assert [(g["id"], g["speaker_id"], g["role_id"], g["manual"], g["role_manual"]) for g in now] == [
        (i, spk, role, True, True) for i in ids
    ]
    # Kein vorgetäuschtes Analyseergebnis, keine Aufforderung zu Stimmabdrücken
    src = next(x for x in s.info()["sources"] if x["id"] == a)
    assert src["analyzed"] is False and src["progress"]["done"] == len(LINES)
    assert s.get(f"/api/projects/{s.pid}/speakers/review")["items"] == []
    with session_scope() as db:
        assert db.get(Source, a).diarization_status == "none"
        assert db.get(Speaker, spk).embedding == [] and db.get(Speaker, spk).verified_at is None
        assert not db.scalar(select(VoiceConsent.id).where(VoiceConsent.project_id == s.pid))
    assert s.post(f"/api/projects/{s.pid}/speakers/confirm")["open"]["segments"] == 0
    steps = s.get(f"/api/projects/{s.pid}")["steps"]
    assert steps[2]["status"] == "fertig" and steps[3]["status"] == "offen"


def test_several_roles_per_speaker_reach_the_script(ed: Any) -> None:
    s = ed("Mehrere Rollen")
    a = s.book()
    ids = [g["id"] for g in s.tl(a)["segments"]]
    r = s.assign(
        a,
        [ids[0]],
        speaker=new("Person A"),
        role=new("Erzähler", kind="narrator"),
        link_speaker_to_role=True,
    )
    person_a, narrator = r["created_speaker_id"], r["created_role_id"]
    # Eine neue Beziehung verlangt Zustimmung und ändert ohne sie nichts
    before = s.everything()
    err = s.assign(a, [ids[1]], 409, speaker=use(person_a), role=new("Anna"))
    assert err["code"] == "link_required" and "„Person A“ als „Anna“" in err["message"]
    assert s.everything() == before
    r = s.assign(a, [ids[1]], speaker=use(person_a), role=new("Anna"), link_speaker_to_role=True)
    anna = r["created_role_id"]
    assert r["linked"] == [{"speaker_id": person_a, "role_id": anna}]
    r = s.assign(a, [ids[2]], speaker=new("Person B"), role=new("Ben"), link_speaker_to_role=True)
    person_b, ben = r["created_speaker_id"], r["created_role_id"]
    # Nur Sprecher: Person A hat zwei Rollen – die Passage bleibt offen, geraten wird nicht
    r = s.assign(a, ids[3:], speaker=use(person_a))
    assert (r["progress"]["unclear_role"], r["progress"]["no_role"], r["progress"]["no_speaker"]) == (2, 2, 0)
    s.post(f"/api/sources/{a}/transcript/approve")
    body = {"mode": "transcript", "title": "Import"}
    err = s.post(f"/api/projects/{s.pid}/script/versions", body, 409)
    assert err["code"] == "unclear_roles" and "2 Abschnitten" in err["message"]
    s.assign(a, [ids[3]], role=use(narrator))
    s.assign(a, [ids[4]], role=use(anna))
    v = s.post(f"/api/projects/{s.pid}/script/versions", body)
    with session_scope() as db:
        rows = db.scalars(
            select(ScriptBlock).where(ScriptBlock.version_id == v["id"]).order_by(ScriptBlock.position)
        )
        got = [(b.role_id, b.text) for b in rows]
    assert got == list(zip([narrator, anna, ben, narrator, anna], LINES, strict=True))
    # Rolle ändern lässt den Sprecher stehen, Sprecher ändern lässt die Rolle stehen
    s.assign(a, [ids[4]], role=use(narrator))
    g = s.tl(a)["segments"][4]
    assert (g["speaker_id"], g["role_id"]) == (person_a, narrator)
    s.assign(a, [ids[4]], speaker=use(person_b), link_speaker_to_role=True)
    g = s.tl(a)["segments"][4]
    assert (g["speaker_id"], g["role_id"]) == (person_b, narrator)
    # Der Import bleibt, wie er ist – der Schritt weist auf die spätere Änderung hin
    with session_scope() as db:
        rows = db.scalars(
            select(ScriptBlock).where(ScriptBlock.version_id == v["id"]).order_by(ScriptBlock.position)
        )
        assert [(b.role_id, b.text) for b in rows] == got
    assert any("seit dem Import geändert" in x for x in s.get(f"/api/projects/{s.pid}")["steps"][4]["stale"])


def test_unclear_roles_go_to_the_narrator_only_on_request(ed: Any) -> None:
    s = ed("Bewusst Erzähler")
    a = s.book()
    ids = [g["id"] for g in s.tl(a)["segments"]]
    r = s.assign(a, ids, speaker=new("A"), role=new("Anna"), link_speaker_to_role=True)
    s.assign(a, ids[:1], role=CLEAR)  # bewusst ohne Rolle: auch die eindeutige Verknüpfung gilt nicht
    s.post(f"/api/sources/{a}/transcript/approve")
    body = {"mode": "transcript", "title": "Import"}
    s.post(f"/api/projects/{s.pid}/script/versions", body, 409)
    v = s.post(f"/api/projects/{s.pid}/script/versions", {**body, "unclear_to_narrator": True})
    with session_scope() as db:
        rows = db.scalars(
            select(ScriptBlock).where(ScriptBlock.version_id == v["id"]).order_by(ScriptBlock.position)
        ).all()
        assert db.get(Role, rows[0].role_id).kind == "narrator"
        assert {b.role_id for b in rows[1:]} == {r["created_role_id"]}


def test_clear_each_dimension_independently(ed: Any) -> None:
    s = ed("Leeren")
    a = s.book()
    ids = [g["id"] for g in s.tl(a)["segments"]]
    r = s.assign(a, ids[:1], speaker=new("A"), role=new("Anna"), link_speaker_to_role=True)
    spk, role = r["created_speaker_id"], r["created_role_id"]

    def state() -> tuple[Any, ...]:
        g = s.tl(a)["segments"][0]
        return g["speaker_id"], g["role_id"], g["manual"], g["role_manual"]

    s.assign(a, ids[:1], speaker=CLEAR)
    assert state() == (None, role, True, True)
    assert s.tl(a)["turns"] == []
    s.assign(a, ids[:1], speaker=use(spk))
    s.assign(a, ids[:1], role=CLEAR)
    assert state() == (spk, None, True, True)
    s.assign(a, ids[:1], 400)  # nichts gewählt
    s.assign(a, ids[:1], 422, speaker={"action": "assign"})
    s.assign(a, ids[:1], 422, role={"action": "clear", "id": role})


# --- Modus -------------------------------------------------------------------------------------
def test_mode_switch_is_checked_on_the_server(ed: Any) -> None:
    s = ed("Moduswechsel")
    a = s.book()
    ids = [g["id"] for g in s.tl(a)["segments"]]
    assert s.info()["mode"] == "separate" and s.info()["mode_chosen"] is False
    s.mode("one_to_one")
    r = s.assign(a, ids[:1], speaker=new("A"), role=new("Anna"))
    spk, anna = r["created_speaker_id"], r["created_role_id"]
    ben = s.post(f"/api/projects/{s.pid}/roles", {"name": "Ben"})["id"]  # unbelegte Rolle: erlaubt
    # Kein Schreibweg darf eine zweite Beziehung erzeugen
    for method, url, body in (
        ("PATCH", f"/api/roles/{ben}", {"speaker_ids": [spk]}),
        ("POST", f"/api/projects/{s.pid}/roles", {"name": "Cora", "speaker_ids": [spk]}),
        ("PATCH", f"/api/segments/{ids[0]}", {"role_id": ben}),
    ):
        before = s.everything()
        assert s.req(method, url, body, 409)["code"] == "speaker_mode_conflict", url
        assert s.everything() == before
    before = s.everything()
    assert s.assign(a, ids[1:2], 409, speaker=use(spk), role=use(ben))["code"] == "speaker_mode_conflict"
    s.assign(a, ids[1:2], 409, role=use(ben))  # Rolle ohne Sprecher
    s.assign(a, ids[1:2], 409, speaker=new("a"), role=new("Dora"))  # Name schon vergeben
    s.assign(a, ids[1:2], 400, speaker=new("Neu"))
    assert s.everything() == before
    # Vorhandene Rolle ohne Sprecher ausdrücklich mit neuem Sprecher verbinden
    s.assign(a, ids[1:2], speaker=new("B"), role=use(ben))
    kept = s.everything()
    s.mode("separate")
    assert s.everything() == kept and s.info()["mode"] == "separate"
    s.mode("one_to_one")  # konfliktfrei zurück
    s.mode("separate")
    s.assign(a, ids[2:3], speaker=use(spk), role=use(ben), link_speaker_to_role=True)
    kept = s.everything()
    err = s.mode("one_to_one", 409)
    assert err["code"] == "speaker_mode_conflict" and "„A“" in err["message"]
    assert s.everything() == kept and s.info()["mode"] == "separate"
    found = {(c["kind"], c["name"]): c for c in s.info()["conflicts"]}
    assert set(found) == {("speaker", "A"), ("role", "Ben")}
    p = next(x for x in found[("speaker", "A")]["partners"] if x["id"] == ben)
    assert p["segments"] == 1 and p["linked"] and p["example"] == {"source_id": a, "start": 10.0}
    s.undo()
    assert s.info()["conflicts"] == []
    s.mode("one_to_one")
    s.mode("quatsch", 422)
    assert anna in {r["id"] for r in s.get(f"/api/projects/{s.pid}/speakers")["roles"]}


def test_one_to_one_guards_merge_and_suggestions(ed: Any) -> None:
    s = ed("1:1 überall")
    a = s.source(talk([0, 1, 2]))
    s.diarize()
    ids = list(dict.fromkeys(s.who(a)))
    s.mode("one_to_one")
    s.post(f"/api/projects/{s.pid}/roles", {"name": "Anna", "speaker_ids": [ids[0]]})
    r2 = s.post(f"/api/projects/{s.pid}/roles", {"name": "Ben", "speaker_ids": [ids[1]]})
    before = s.state()
    s.post("/api/speakers/merge", {"target_id": ids[0], "other_ids": [ids[1]]}, 409)
    assert s.state() == before
    with session_scope() as db:
        db.get(Role, r2["id"]).proposals = [{"speaker_id": ids[2], "status": "open"}]
    s.post(f"/api/roles/{r2['id']}/proposals/{ids[2]}/accept", status=409)
    s.post("/api/speakers/merge", {"target_id": ids[0], "other_ids": [ids[2]]})  # ohne Rolle: erlaubt
    # Automatisch erkannt + eindeutige Verknüpfung = vollständig, ohne die Herkunft zu verwischen
    c = s.info()["sources"][0]["progress"]
    assert c["done"] == c["total"] == c["automatic"] and c["manual"] == 0


# --- Schnitte ----------------------------------------------------------------------------------
def test_cut_inside_one_segment_at_two_word_boundaries(ed: Any) -> None:
    s = ed("Zwei Grenzen")
    a = s.book(["Er sah auf. Guten Tag sagte Anna leise."])
    seg = s.tl(a)["segments"][0]
    text = seg["text"]
    before = s.everything()
    f, t = text.index("Guten"), text.index(" sagte")
    r = s.assign(
        a,
        [],
        parts=[{"segment_id": seg["id"], "from_char": f, "to_char": t}],
        speaker=new("Anna"),
        role=new("Anna"),
        link_speaker_to_role=True,
    )
    g = s.tl(a)["segments"]
    assert [x["text"] for x in g] == ["Er sah auf.", "Guten Tag", "sagte Anna leise."]
    assert " ".join(x["text"] for x in g) == text
    assert g[0]["id"] == seg["id"] and r["segment_ids"] == [g[1]["id"]]
    assert {x["id"] for x in r["segments"]} == {x["id"] for x in g}
    # Grenzen liegen in den Pausen zwischen den Wörtern, ohne Lücke oder Überlappung
    assert [(x["start"], x["end"]) for x in g] == [(0.0, 1.45), (1.45, 2.45), (2.45, 4.0)]
    assert [x["speaker_id"] for x in g] == [None, r["created_speaker_id"], None]
    assert [x["role_id"] for x in g] == [None, r["created_role_id"], None]
    words = s.get(f"/api/sources/{a}/speaker-timeline/words?start=0&end=5")["words"]
    assert [[w[0] for w in words[x["id"]]] for x in g] == [x["text"].split() for x in g]
    assert s.tl(a)["turns"] == [[1.45, 2.45, r["created_speaker_id"], 1, 0]]
    s.undo()
    assert s.everything() == before


def test_cut_over_several_segments_keeps_the_rest(ed: Any) -> None:
    s = ed("Rand links und rechts")
    a = s.book()
    g = s.tl(a)["segments"]
    before = s.everything()
    r = s.assign(
        a,
        [g[2]["id"]],
        parts=[
            {"segment_id": g[1]["id"], "from_char": LINES[1].index("sagte")},
            {"segment_id": g[3]["id"], "to_char": 9, "to_time": 15.95},
        ],
        speaker=new("B"),
    )
    now = s.tl(a)["segments"]
    spk = r["created_speaker_id"]
    assert [(x["text"], x["speaker_id"]) for x in now] == [
        (LINES[0], None),
        ("„Guten Tag“,", None),
        ("sagte Anna leise.", spk),
        (LINES[2], spk),
        ("Ich warte", spk),
        ("auf Ben.", None),
        (LINES[4], None),
    ]
    assert now[4]["end"] == 15.95
    s.undo()
    assert s.everything() == before


def test_unreliable_word_times_need_a_confirmed_time(ed: Any) -> None:
    s = ed("Ohne Wortzeiten")
    a = s.book(words=False)
    b = s.book()
    s.req("PATCH", f"/api/segments/{s.tl(b)['segments'][0]['id']}", {"text": "Es war ein heller Morgen."})
    for sid in (a, b):
        seg = s.tl(sid)["segments"][0]
        assert seg["word_times"] is False
        cut = {"segment_id": seg["id"], "to_char": seg["text"].index("ein")}
        before = s.everything()
        err = s.assign(sid, [], 400, parts=[cut], speaker=new("X"))
        assert "keine zuverlässigen Wortzeiten" in err["message"]
        for bad in (0.0, 4.0, 99.0):
            s.assign(sid, [], 400, parts=[{**cut, "to_time": bad}], speaker=new("X"))
        assert s.everything() == before
        s.assign(sid, [], parts=[{**cut, "to_time": 1.234}], speaker=new(f"X {sid[:4]}"))
        now = s.tl(sid)["segments"]
        assert (now[0]["text"], now[0]["end"], now[1]["start"]) == ("Es war", 1.234, 1.234)
        assert now[0]["text"] + " " + now[1]["text"] == seg["text"]
        s.undo()
        assert s.everything() == before


@pytest.mark.parametrize(
    "part",
    [
        {"from_char": 4},  # mitten im Wort „war“
        {"from_char": 999},
        {"from_char": 7, "to_char": 3},
        {"to_char": 6, "to_time": 3.0},  # Zeit passt nicht zur Wortgrenze
        {"from_char": 6, "to_char": 7},  # nur Leerraum
    ],
)
def test_invalid_cuts_change_nothing(ed: Any, part: dict[str, Any]) -> None:
    s = ed("Ungültige Schnitte")
    a = s.book()
    g = s.tl(a)["segments"]
    before = s.everything()
    s.assign(a, [g[2]["id"]], 400, parts=[{"segment_id": g[0]["id"], **part}], speaker=new("X"))
    assert s.everything() == before


# --- Rückgängig --------------------------------------------------------------------------------
def test_undo_restores_every_kind_of_action(ed: Any) -> None:
    s = ed("Rückgängig")
    a = s.source(talk([0, 1]))
    s.diarize()
    g = s.tl(a)["segments"]
    x, y = list(dict.fromkeys(s.who(a)))
    states = [s.everything()]
    r = s.assign(a, [g[0]["id"], g[3]["id"]], speaker=new("N"), role=new("R"), link_speaker_to_role=True)
    states.append(s.everything())
    s.assign(a, [g[1]["id"]], role=use(r["created_role_id"]), link_speaker_to_role=True)
    states.append(s.everything())
    s.assign(a, [g[1]["id"], g[2]["id"]], speaker=use(x), role=CLEAR)
    states.append(s.everything())
    s.assign(a, [g[0]["id"]], speaker=CLEAR, role=CLEAR)
    states.append(s.everything())
    s.post("/api/segments/bulk-assign", {"segment_ids": [g[4]["id"]], "speaker_id": y})
    labels = []
    for want in reversed(states):
        labels.append(s.undo()["undone"])
        assert s.everything() == want
    assert labels[-1] == "2 Abschnitte → N / R"
    s.undo(400)


def test_undo_from_the_transcript_is_the_same_operation(ed: Any) -> None:
    s = ed("Ein Verlauf")
    a = s.book()
    g = s.tl(a)["segments"]
    s.req("PATCH", f"/api/segments/{g[0]['id']}", {"text": "Es war ein lauter Morgen."})
    before = s.everything()
    s.assign(a, [], parts=[{"segment_id": g[1]["id"], "from_char": 13}], speaker=new("A"))
    assert s.get(f"/api/sources/{a}/transcript")["undo_available"] == 2
    assert s.post(f"/api/sources/{a}/transcript/undo")["undone"] == "editor"
    assert s.everything() == before
    s.undo(400)  # nicht noch einmal
    s.post(f"/api/sources/{a}/transcript/undo")
    assert s.tl(a)["segments"][0]["text"] == LINES[0]


def test_undo_keeps_later_independent_decisions(ed: Any) -> None:
    s = ed("Spätere Entscheidung")
    a = s.book()
    g = s.tl(a)["segments"]
    x = s.assign(a, [g[4]["id"]], speaker=new("X"))["created_speaker_id"]
    y = s.assign(a, [g[0]["id"], g[1]["id"]], speaker=use(x))
    assert y["created_speaker_id"] is None
    s.req("PATCH", f"/api/segments/{g[0]['id']}", {"text": "Neuer Text."})
    s.undo()  # nimmt nur die Zuordnung zurück, der spätere Text bleibt
    now = s.tl(a)["segments"]
    assert now[0]["text"] == "Neuer Text." and now[0]["speaker_id"] is None
    s.post(f"/api/sources/{a}/transcript/undo")
    now = s.tl(a)["segments"]
    assert (now[0]["text"], now[0]["speaker_id"], now[4]["speaker_id"]) == (LINES[0], None, x)


def test_unsafe_undo_is_refused_completely(ed: Any) -> None:
    s = ed("Unsicher")
    a = s.book()
    g = s.tl(a)["segments"]
    r = s.assign(a, [g[0]["id"]], speaker=new("A"), role=new("Anna"), link_speaker_to_role=True)
    spk, role = r["created_speaker_id"], r["created_role_id"]
    with session_scope() as db:
        voice = VoiceProfile(project_id=s.pid, name="Stimme", kind="reference")
        db.add(voice)
        db.flush()
        db.add(
            VoiceConsent(
                project_id=s.pid,
                voice_id=voice.id,
                speaker_id=spk,
                source_ids=[a],
                scope="project",
                statement="Test",
                confirmed_by="admin",
            )
        )
    before = s.everything()
    assert "inzwischen" in s.undo(409)["message"]
    assert s.everything() == before
    with session_scope() as db:
        for c in db.scalars(select(VoiceConsent).where(VoiceConsent.project_id == s.pid)).all():
            db.delete(c)
        db.add(
            ScriptBlock(
                version_id=_version(db, s.pid)[0],
                chapter_id=_version(db, s.pid)[1],
                position=0,
                role_id=role,
                text="Hallo",
            )
        )
    assert "Rolle" in s.undo(409)["message"]
    assert s.everything() == before
    # Geteilter Abschnitt danach bearbeitet: erst die spätere Änderung zurücknehmen
    s.assign(a, [], parts=[{"segment_id": g[1]["id"], "from_char": 13}], speaker=use(spk))
    s.req("PATCH", f"/api/segments/{g[1]['id']}", {"text": "Geändert."})
    before = s.everything()
    s.undo(409)
    assert s.everything() == before
    s.post(f"/api/sources/{a}/transcript/undo")
    s.undo()
    assert s.tl(a)["segments"][1]["text"] == LINES[1]


def _version(db: Any, pid: str) -> tuple[str, str]:
    from hoerwerk.models import ScriptChapter, ScriptVersion
    from hoerwerk.services import script as ss

    v = db.scalar(select(ScriptVersion).where(ScriptVersion.project_id == pid))
    if v is None:
        v = ss.create_version(db, pid, "template", {}, "T")
        ss.add_chapter(db, v, "K")
    ch = db.scalar(select(ScriptChapter).where(ScriptChapter.version_id == v.id))
    return v.id, ch.id


def test_undo_expects_the_step_it_shows(ed: Any) -> None:
    s = ed("Zwei Tabs")
    a = s.book()
    g = s.tl(a)["segments"]
    old = s.assign(a, [g[0]["id"]], speaker=new("A"))["undo"]["id"]
    s.assign(a, [g[1]["id"]], speaker=new("B"))
    before = s.everything()
    s.post(f"/api/projects/{s.pid}/speakers/undo", {"operation_id": old}, 409)
    assert s.everything() == before
    assert s.info()["undo"]["label"] == "1 Abschnitt → B"


def test_old_undo_snapshots_still_work(ed: Any) -> None:
    """Schnappschüsse vor Revision 0008: ohne Rollenkennung, „assign“ als Vollbild des Projekts."""
    s = ed("Alter Verlauf")
    a = s.source(talk([0, 1]))
    s.diarize()
    from hoerwerk.services import identities as idn

    ids = list(dict.fromkeys(s.who(a)))
    want = s.state()
    with session_scope() as db:
        segs = db.scalars(select(Segment).where(Segment.source_id == a).order_by(Segment.start_s)).all()
        rec = idn.Recorder(db, s.pid, "assign", "1 Abschnitt → alt", {a})
        idn.move_segments(db, [segs[0]], db.get(Speaker, ids[1]))
        rec.finish()
        # alter Textschritt ohne „role_manual“
        snap = {
            "id": segs[1].id,
            "source_id": a,
            "chapter_idx": 0,
            "position": 10,
            "start_s": segs[1].start_s,
            "end_s": segs[1].end_s,
            "text": "Alter Text.",
            "words": [],
            "uncertain": False,
            "edited": False,
            "speaker_id": segs[1].speaker_id,
            "role_id": None,
            "speaker_overlap": False,
            "speaker_ambiguous": False,
            "speaker_manual": False,
        }
        db.add(TranscriptOp(source_id=a, op="speaker", before=[snap], after_ids=[segs[1].id]))
    s.undo()
    assert s.state() == want
    s.post(f"/api/sources/{a}/transcript/undo")
    assert s.tl(a)["segments"][1]["text"] == "Alter Text."


# --- Sicherheit, Sperren, keine Teilwirkung ----------------------------------------------------
def test_rejected_requests_leave_no_trace(ed: Any) -> None:
    s, other = ed("Eigenes"), ed("Anderes")
    a, a2, b = s.book(), s.book(), other.book()
    g, g2, gb = (x.tl(i)["segments"] for x, i in ((s, a), (s, a2), (other, b)))
    foreign = other.assign(b, [gb[0]["id"]], speaker=new("F"), role=new("FR"), link_speaker_to_role=True)
    before, before_b = s.everything(), other.everything()
    first = [g[0]["id"]]
    for ids, body, status in (
        ([*first, gb[1]["id"]], {"speaker": new("X")}, 400),  # fremder Abschnitt in gültiger Auswahl
        ([*first, g2[0]["id"]], {"speaker": new("X")}, 400),  # andere Folge
        ([*first, "0" * 32], {"speaker": new("X")}, 400),
        ([*first, *first], {"speaker": new("X")}, 400),
        ([], {"speaker": new("X")}, 400),
        (first, {"speaker": use(foreign["created_speaker_id"])}, 400),
        (first, {"speaker": new("X"), "role": use(foreign["created_role_id"])}, 400),
        (first, {"speaker": new("X"), "expected_revision": "veraltet"}, 409),
        (first, {"speaker": new("  ")}, 422),
        (first, {"speaker": new("***")}, 400),
        (["x"] * 2001, {"speaker": new("X")}, 422),
    ):
        r = s.assign(a, ids, status, **body)
        assert r["message"], body
        assert s.everything() == before
    s.post(
        f"/api/projects/{s.pid}/speaker-editor/assign",
        {"source_id": b, "expected_revision": "x", "segment_ids": [gb[0]["id"]], "speaker": CLEAR},
        404,
    )
    assert other.everything() == before_b
    # ohne Anmeldung und ohne CSRF
    url = f"/api/projects/{s.pid}/speaker-editor/assign"
    assert s.c.post(url, json={}).status_code == 403
    s.c.cookies.clear()
    assert s.c.post(url, json={}, headers=s.h).status_code in (401, 403)
    assert s.c.get(f"/api/projects/{s.pid}/speaker-editor").status_code == 401


def test_other_users_cannot_edit(ed: Any, app: Any) -> None:
    from fastapi.testclient import TestClient

    from hoerwerk.models import User
    from hoerwerk.security import hash_password

    s = ed("Fremder Editor")
    a = s.book()
    with session_scope() as db:
        db.add(User(username="gast-editor", password_hash=hash_password("ein-langes-passwort")))
    with TestClient(app, base_url="http://testserver") as c:
        r = c.post("/api/auth/login", json={"username": "gast-editor", "password": "ein-langes-passwort"})
        h = {"X-CSRF-Token": str(c.cookies.get("hoerwerk_csrf"))}
        assert r.status_code == 200
        body = {"source_id": a, "expected_revision": "x", "segment_ids": ["x"], "speaker": CLEAR}
        for method, url, data in (
            ("GET", f"/api/projects/{s.pid}/speaker-editor", None),
            ("GET", f"/api/sources/{a}/speaker-timeline?detail=true", None),
            ("GET", f"/api/sources/{a}/speaker-timeline/words?start=0&end=5", None),
            ("PUT", f"/api/projects/{s.pid}/speaker-editor/mode", {"mode": "separate"}),
            ("POST", f"/api/projects/{s.pid}/speaker-editor/assign", body),
        ):
            assert c.request(method, url, json=data, headers=h).status_code == 404, url


def test_revision_covers_role_only_changes(ed: Any) -> None:
    s = ed("Revision")
    a = s.book()
    g = s.tl(a)["segments"]
    role = s.post(f"/api/projects/{s.pid}/roles", {"name": "Anna"})["id"]
    seen = {s.tl(a)["revision"]}
    s.assign(a, [g[0]["id"]], role=use(role))
    seen.add(s.tl(a)["revision"])
    s.post("/api/segments/bulk-assign", {"segment_ids": [g[1]["id"]], "role_id": role})
    seen.add(s.tl(a)["revision"])
    s.req("PATCH", f"/api/segments/{g[2]['id']}", {"role_id": role})
    seen.add(s.tl(a)["revision"])
    s.req("PATCH", f"/api/segments/{g[2]['id']}", {"text": "Neu."})
    seen.add(s.tl(a)["revision"])
    s.req("DELETE", f"/api/roles/{role}")
    seen.add(s.tl(a)["revision"])
    assert len(seen) == 6


def test_rights_and_purpose_are_required(ed: Any) -> None:
    s = ed("Rechte")
    a = s.book()
    g = s.tl(a)["segments"]
    for change, blocked in (
        ({"rights_confirmed_at": None}, "rights"),
        ({"rights_confirmed_at": utcnow(), "use_text": False}, "unused"),
        ({"use_text": True, "transcript_status": "running"}, "transcript"),
    ):
        with session_scope() as db:
            for k, v in change.items():
                setattr(db.get(Source, a), k, v)
        assert s.info()["sources"][0]["blocked"] == blocked
        before = s.everything()
        s.assign(a, [g[0]["id"]], 409 if blocked == "transcript" else 403, speaker=new("A"))
        assert s.everything() == before


@pytest.mark.parametrize("status", ["queued", "running", "paused"])
def test_running_jobs_lock_only_their_source(ed: Any, status: str) -> None:
    s = ed("Sperre")
    a, b = s.book(), s.book()
    ga, gb = s.tl(a)["segments"], s.tl(b)["segments"]
    s.assign(a, [ga[0]["id"]], speaker=new("A"))
    with session_scope() as db:
        job = Job(
            kind="diarize",
            queue="asr",
            dedupe_key="",
            project_id=s.pid,
            status=status,
            params={"source_ids": [a], "force": True},
        )
        db.add(job)
        db.flush()
        jid = job.id
    before = s.everything()
    assert "Sprechererkennung" in s.assign(a, [ga[1]["id"]], 409, speaker=CLEAR)["message"]
    s.post("/api/segments/bulk-assign", {"segment_ids": [ga[0]["id"]], "role_id": ""}, 409)
    s.req("PATCH", f"/api/segments/{ga[0]['id']}", {"text": "Neu"}, 409)
    s.post(f"/api/segments/{ga[0]['id']}/split", {"char_offset": 6}, 409)
    s.post(f"/api/segments/{ga[0]['id']}/merge-next", status=409)
    s.post(f"/api/sources/{a}/transcript/undo", status=409)
    s.undo(409)
    s.post(f"/api/projects/{s.pid}/transcribe", {"source_ids": [a], "force": True}, 409)
    assert s.everything() == before
    info = {x["id"]: x for x in s.info()["sources"]}
    assert info[a]["busy"]["kind"] == "diarize" and info[b]["busy"] is None
    s.assign(b, [gb[0]["id"]], speaker=new("B"))
    with session_scope() as db:
        db.get(Job, jid).status = "cancelled"
    s.assign(a, [ga[1]["id"]], speaker=CLEAR)


# --- Zusammenspiel mit Aufträgen ---------------------------------------------------------------
def test_manual_work_survives_the_first_and_later_analyses(ed: Any) -> None:
    s = ed("Vor der ersten Analyse")
    plan = talk([0, 1, 2])
    a = s.source(plan)
    g = s.tl(a)["segments"]
    r = s.assign(a, [g[1]["id"]], speaker=new("Hand"), role=new("Anna"), link_speaker_to_role=True)
    hand, anna = r["created_speaker_id"], r["created_role_id"]
    s.assign(a, [g[2]["id"]], speaker=CLEAR, role=CLEAR)
    s.assign(a, [g[3]["id"]], role=use(anna))
    before = s.everything()
    p = s.post(f"/api/projects/{s.pid}/diarize/preview", {})
    assert p["manual_segments"] == 1 and p["empty_segments"] == 1

    def check() -> None:
        now = s.tl(a)["segments"]
        assert (now[1]["speaker_id"], now[1]["role_id"], now[1]["manual"]) == (hand, anna, True)
        assert (now[2]["speaker_id"], now[2]["role_id"], now[2]["manual"]) == (None, None, True)
        assert now[3]["role_id"] == anna and now[3]["role_manual"] and now[3]["speaker_id"]
        assert not any(t[0] < now[2]["end"] and t[1] > now[2]["start"] for t in s.tl(a)["turns"])

    s.diarize()
    check()
    s.diarize()
    check()
    assert s.speakers()[hand]["name"] == "Hand"
    s.undo()
    check()
    s.undo()  # auch die erste Analyse ist umkehrbar
    after = s.everything()
    assert after[0] == before[0] and after[2] == before[2]
    # Bewusst wieder freigeben
    s.diarize(reopen_empty=True)
    now = s.tl(a)["segments"][2]
    assert now["speaker_id"] and not now["manual"]


def test_roles_and_cuts_survive_a_new_transcription(ed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hoerwerk.worker import tasks

    s = ed("Neu transkribiert")
    a = s.book()
    g = s.tl(a)["segments"]
    r = s.assign(
        a,
        [],
        parts=[{"segment_id": g[1]["id"], "to_char": LINES[1].index(" sagte")}],
        speaker=new("P"),
        role=new("Anna"),
        link_speaker_to_role=True,
    )
    spk, anna = r["created_speaker_id"], r["created_role_id"]
    rest = s.tl(a)["segments"][2]["id"]
    n = s.assign(a, [rest], speaker=use(spk), role=new("Erzähler"), link_speaker_to_role=True)
    s.assign(a, [g[4]["id"]], speaker=CLEAR, role=CLEAR)
    s.post(f"/api/sources/{a}/transcript/approve")

    class Asr:
        engine_id, model_id = "test", "neu"

        def transcribe(self, *_: Any, **__: Any) -> list[Any]:
            rows = [w for i, text in enumerate(LINES) for w in timed(text, i * 5.0 + 0.03)]
            return [SimpleNamespace(to_dict=lambda w=w: w) for w in rows]

    monkeypatch.setattr(tasks, "get_asr", Asr)
    job = s.post(f"/api/projects/{s.pid}/transcribe", {"source_ids": [a], "force": True})[0]
    job = s.get(f"/api/jobs/{job['id']}")
    assert job["status"] == "succeeded" and job["result"]["manual"] == {"kept": 3, "open": 0}, job
    now = s.tl(a)["segments"]
    assert [(x["text"], x["speaker_id"], x["role_id"]) for x in now] == [
        (LINES[0], None, None),
        ("„Guten Tag“,", spk, anna),
        ("sagte Anna leise.", spk, n["created_role_id"]),
        (LINES[2], None, None),
        (LINES[3], None, None),
        (LINES[4], None, None),
    ]
    assert now[5]["manual"] and now[5]["role_manual"] and not now[0]["manual"]
    s.undo(400)  # Verlauf gilt nur innerhalb einer Transkription


def test_samples_and_clips_follow_the_assignment(ed: Any) -> None:
    s = ed("Hörproben")
    a = s.source(talk([0, 1]))
    s.diarize()
    g = s.tl(a)["segments"]
    x, y = list(dict.fromkeys(s.who(a)))
    with session_scope() as db:
        clip = SpeakerClip(
            speaker_id=x,
            source_id=a,
            start_s=g[0]["start"],
            end_s=g[0]["end"],
            path="",
            ref_text="",
            manual=True,
        )
        db.add(clip)
        db.flush()
        cid = clip.id
    before = s.state()
    s.assign(a, [g[0]["id"]], speaker=use(y))
    with session_scope() as db:
        assert db.get(SpeakerClip, cid).speaker_id == y
    s.undo()
    assert s.state() == before
    s.assign(a, [g[0]["id"]], speaker=CLEAR)
    with session_scope() as db:
        assert db.get(SpeakerClip, cid).warnings
    assert len(s.state()[4]) == len(before[4]) - 1  # Stimmprobe einer geleerten Passage gilt nicht mehr
    s.undo()
    assert s.state() == before
    with session_scope() as db:
        assert db.get(SpeakerClip, cid).warnings == [] and db.get(SpeakerClip, cid).speaker_id == x


# --- Abschluss ---------------------------------------------------------------------------------
def test_confirmation_names_reasons_and_becomes_stale(ed: Any) -> None:
    s = ed("Abschluss")
    a, b = s.book(), s.book()
    url = f"/api/projects/{s.pid}/speakers/confirm"
    ga, gb = s.tl(a)["segments"], s.tl(b)["segments"]
    s.post(url, status=400)
    r = s.assign(a, [x["id"] for x in ga], speaker=new("A"))
    check = s.info()["confirmation"]
    assert check["blockers"] == ["Es gibt noch keine Rolle (z. B. „Erzähler“)."]
    s.assign(a, [x["id"] for x in ga[1:]], role=new("Anna"), link_speaker_to_role=True)
    # Eine eindeutige Verknüpfung genügt für ga[0]; offen ist nur die zweite Folge
    check = s.info()["confirmation"]
    assert check["blockers"] == [] and [(x["id"], x["open"]) for x in check["sources"]] == [(b, len(gb))]
    err = s.post(url, status=409)
    assert err["code"] == "open_passages" and "5 Abschnitte" in err["message"]
    with session_scope() as db:  # bewusst ausgeschlossene Quelle zählt nicht
        db.get(Source, b).use_text = False
    assert s.info()["confirmation"]["open"]["segments"] == 0
    with session_scope() as db:
        db.get(Source, b).use_text = True
    assert s.post(url, {"acknowledge_open": True})["open"]["segments"] == 5
    step = s.get(f"/api/projects/{s.pid}")["steps"][2]
    assert step["status"] == "fertig" and "5 Abschnitte bewusst offen" in step["detail"]
    s.assign(b, [gb[0]["id"]], speaker=use(r["created_speaker_id"]))
    step = s.get(f"/api/projects/{s.pid}")["steps"][2]
    assert step["status"] == "veraltet" and step["stale"] and s.info()["confirmation"]["stale"]
    s.undo()  # exakt der bestätigte Stand
    assert s.get(f"/api/projects/{s.pid}")["steps"][2]["status"] == "fertig"


def test_changes_are_announced_after_commit(ed: Any, monkeypatch: Any) -> None:
    """Andere Ansichten laden erst nach dem Speichern neu; der auslösende Tab ist erkennbar."""
    from hoerwerk import events

    s = ed("Melden")
    a = s.book()
    g = s.tl(a)["segments"]
    seen: list[Any] = []

    def record(pid: str, what: str, extra: Any = None) -> None:
        with session_scope() as db:  # eigene Verbindung: sieht nur Gespeichertes
            seen.append((pid, what, extra, db.get(Segment, g[0]["id"]).speaker_id))

    changes = f"/api/projects/{s.pid}/changes"
    before = s.get(changes)["revision"]
    real = events.project_event
    monkeypatch.setattr(events, "project_event", record)
    s.h["X-Client-Id"] = "tab-12345678"
    r = s.assign(a, [g[0]["id"]], speaker=new("A"))
    assert seen == [(s.pid, "speakers", {"origin": "tab-12345678"}, r["created_speaker_id"])]
    s.assign(a, [g[0]["id"]], speaker=use("fremd"), status=400)
    assert len(seen) == 1, "abgelehnte Änderungen melden nichts"
    s.undo()
    assert [x[3] for x in seen] == [r["created_speaker_id"], None]
    monkeypatch.setattr(events, "project_event", real)
    assert s.get(changes)["revision"] == before
    s.mode("separate")
    assert s.get(changes)["revision"] not in ("", before)


def test_large_source_stays_quick(ed: Any) -> None:
    """Tausende Abschnitte: Laden und Zuordnen ohne Arbeit, die mit der Folge quadratisch wächst."""
    import time

    s = ed("Lang")
    a = s.book([f"Satz Nummer {i} hier." for i in range(4000)])
    t0 = time.perf_counter()
    g = s.tl(a)["segments"]
    s.assign(a, [g[2000]["id"]], speaker=new("A"), role=new("R"), link_speaker_to_role=True)
    s.undo()
    assert len(g) == 4000 and time.perf_counter() - t0 < 6
