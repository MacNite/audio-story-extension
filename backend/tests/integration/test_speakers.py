"""Sprechererkennung gegen echte Datenbank und API: Entscheidungen bleiben, Korrekturen sind umkehrbar.

Die Stimmen sind feste Vektoren (kein Modell); Hörproben werden nicht erzeugt (nur Textquellen).
"""

from __future__ import annotations

import wave
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from sqlalchemy import func, select

from hoerwerk import storage
from hoerwerk.db import session_scope
from hoerwerk.models import (
    DiarizationTurn,
    Role,
    Segment,
    Source,
    Speaker,
    SpeakerConstraint,
    SpeakerMatch,
    SpeakerSample,
    utcnow,
)
from hoerwerk.services import acoustics as ac

RNG = np.random.default_rng(11)
BASIS = np.linalg.qr(RNG.normal(size=(32, 32)))[0]
Plan = list[tuple[float, float, int]]  # Beginn, Ende, Stimme


def vec(k: int, noise: float = 0.2) -> np.ndarray:
    n = RNG.normal(size=32)
    v = ac.normalize(BASIS[k] + noise * n / np.linalg.norm(n))
    assert v is not None
    return v


class Stage:
    """Projekt mit Quellen; ``plans`` bestimmt, was die Analyse je Quelle „hört“."""

    def __init__(self, client: Any, headers: dict[str, str], name: str) -> None:
        self.c, self.h = client, headers
        self.pid = self.post("/api/projects", {"title": name})["id"]
        self.plans: dict[str, Plan] = {}
        self.model = "test-a"

    def req(self, method: str, url: str, body: Any = None, status: int = 200) -> Any:
        r = self.c.request(method, url, json=body, headers=self.h)
        assert r.status_code == status, f"{method} {url}: {r.status_code} {r.text}"
        return r.json()

    def get(self, url: str) -> Any:
        return self.req("GET", url)

    def post(self, url: str, body: Any = None, status: int = 200) -> Any:
        return self.req("POST", url, body, status)

    def source(self, plan: Plan) -> str:
        with session_scope() as db:
            n = db.scalar(select(func.count()).select_from(Source).where(Source.project_id == self.pid))
            src = Source(
                project_id=self.pid,
                display_name=f"Folge {n + 1}",
                original_filename=f"folge{n + 1}.wav",
                ext=".wav",
                sha256="0" * 64,
                size_bytes=0,
                stored_path="",
                duration_s=max(p[1] for p in plan) + 1,
                sort_order=n,
                status="ready",
                transcript_status="ready",
                use_text=True,
                use_voice=False,
                rights_confirmed_at=utcnow(),
            )
            db.add(src)
            db.flush()
            path = storage.project_dir(self.pid) / "sources" / src.id / "analysis.wav"
            path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(bytes(int(src.duration_s * 32000)))
            src.analysis_path = src.stored_path = storage.rel(path)
            self._segments(db, src.id, plan)
            self.plans[src.id] = plan
            return src.id

    @staticmethod
    def _segments(db: Any, source_id: str, plan: Plan) -> None:
        for i, (a, b, k) in enumerate(plan):
            db.add(
                Segment(
                    source_id=source_id,
                    chapter_idx=0,
                    position=i * 10,
                    start_s=a,
                    end_s=b,
                    text=f"Satz {i} Stimme {k}.",
                    words=[],
                )
            )

    def diarize(self, **body: Any) -> dict[str, Any]:
        force = body.pop("force", True)
        job = self.post(f"/api/projects/{self.pid}/diarize?force={str(force).lower()}", body)
        job = self.get(f"/api/jobs/{job['id']}")
        assert job["status"] == "succeeded", job
        return dict(job["result"])

    def speakers(self) -> dict[str, dict[str, Any]]:
        return {s["id"]: s for s in self.get(f"/api/projects/{self.pid}/speakers")["speakers"]}

    def who(self, source_id: str) -> list[str | None]:
        """Sprecher je Abschnitt (zeitlich)."""
        return [s["speaker_id"] for s in self.get(f"/api/sources/{source_id}/speaker-timeline")["segments"]]

    def segs(self, source_id: str) -> list[dict[str, Any]]:
        return list(self.get(f"/api/sources/{source_id}/speaker-timeline")["segments"])

    def state(self) -> Any:
        """Vollständiger fachlicher Stand (für „Rückgängig stellt alles wieder her“)."""
        with session_scope() as db:
            segs = sorted(
                (s.source_id, s.start_s, s.speaker_id, s.speaker_manual)
                for s in db.scalars(select(Segment).where(Segment.source_id.in_(self.plans)))
            )
            turns = sorted(
                (t.source_id, t.start_s, t.end_s, t.speaker_id, t.manual)
                for t in db.scalars(select(DiarizationTurn).where(DiarizationTurn.source_id.in_(self.plans)))
            )
            speakers = sorted(
                (s.id, s.merged_into_id or "", s.name, round(s.speech_seconds, 1))
                for s in db.scalars(select(Speaker).where(Speaker.project_id == self.pid))
            )
            rules = sorted(
                (c.speaker_a_id, c.speaker_b_id)
                for c in db.scalars(select(SpeakerConstraint).where(SpeakerConstraint.project_id == self.pid))
            )
            samples = sorted(
                (s.id, s.speaker_id)
                for s in db.scalars(select(SpeakerSample).where(SpeakerSample.project_id == self.pid))
            )
            roles = sorted(
                (r.id, tuple(r.speaker_ids))
                for r in db.scalars(select(Role).where(Role.project_id == self.pid))
            )
        return segs, turns, speakers, rules, samples, roles


@pytest.fixture()
def stage(authed: Any, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Stage]:
    from hoerwerk.worker import tasks

    stages: list[Stage] = []

    def fake_turns(ctx: Any, dia: Any, analysis: Any, duration: float, report: Any) -> list[ac.VoiceTurn]:
        sid = analysis.parent.name
        plan = next(s.plans[sid] for s in stages if sid in s.plans)
        return [ac.VoiceTurn(a, b, b - a, vec(k)) for a, b, k in plan]

    monkeypatch.setattr(tasks, "_voice_turns", fake_turns)

    def make(name: str) -> Stage:
        stages.append(Stage(*authed, name))
        return stages[-1]

    return make


def talk(voices: list[int], rounds: int = 4, sec: float = 5.0) -> Plan:
    out, t = [], 0.0
    for _ in range(rounds):
        for k in voices:
            out.append((t, t + sec, k))
            t += sec + 1
    return out


# --- Analyse und Wiederholung ------------------------------------------------------------------
def test_no_maximum_is_enforced_and_mismatch_is_reported(stage: Any) -> None:
    s = stage("Viele Stimmen")
    a = s.source(talk(list(range(14))))
    s.post(f"/api/projects/{s.pid}/diarize", {"max_speakers": 3, "expected_speakers": 5})
    assert len(s.speakers()) == 14
    data = s.get(f"/api/projects/{s.pid}/speakers")
    assert "14 Stimmen erkannt, 5 erwartet" in data["sources"][0]["hint"]
    assert data["analysis"]["expected_speakers"] == 5
    assert data["limits"]["max_speakers"] == 3  # alter Client sieht seinen Wert, er wirkt aber nicht
    assert len(set(s.who(a))) == 14


def test_reanalysis_keeps_identities_and_manual_decisions(stage: Any) -> None:
    s = stage("Wiederholung")
    plan = talk([0, 1, 2])
    a = s.source(plan)
    s.diarize()
    first = s.who(a)
    ids = list(dict.fromkeys(first))
    s.req("PATCH", f"/api/speakers/{ids[0]}", {"name": "Anna", "aliases": ["Die Neue"]})
    role = s.post(f"/api/projects/{s.pid}/roles", {"name": "Lena", "speaker_ids": [ids[1]]})
    segs = s.segs(a)
    # Handzuordnung gegen die Akustik: ein Abschnitt von Stimme 2 gehört laut Nutzer zu Stimme 0
    s.post("/api/segments/bulk-assign", {"segment_ids": [segs[2]["id"]], "speaker_id": ids[0]})
    want = [ids[0] if i == 2 else x for i, x in enumerate(first)]
    for _ in range(3):
        s.diarize()
        assert s.who(a) == want
    now = s.speakers()
    assert set(now) == set(ids) and now[ids[0]]["name"] == "Anna" and now[ids[0]]["aliases"] == ["Die Neue"]
    roles = s.get(f"/api/projects/{s.pid}/speakers")["roles"]
    assert next(r for r in roles if r["id"] == role["id"])["speaker_ids"] == [ids[1]]


def test_reanalysis_with_changed_result_moves_only_unprotected(stage: Any) -> None:
    s = stage("Bessere Analyse")
    # Erste Analyse verwechselt Stimme 1 und 2, die zweite trennt sie
    plan = talk([0, 1, 2])
    a = s.source(plan)
    s.plans[a] = [(x, y, 1 if k == 2 else k) for x, y, k in plan]
    s.diarize()
    ids = list(dict.fromkeys(s.who(a)))
    assert len(ids) == 2
    s.req("PATCH", f"/api/speakers/{ids[0]}", {"verified": True})
    s.plans[a] = plan
    s.diarize()
    who = s.who(a)
    assert who[0] == ids[0] and len(set(who)) == 3
    # Bestätigt: bleibt auch dann eine Person, wenn die Analyse sie nun zerlegt
    s.plans[a] = [(x, y, 7 if k == 0 and x > 20 else k) for x, y, k in plan]
    s.diarize()
    assert [w for w, p in zip(s.who(a), plan, strict=True) if p[2] == 0] == [ids[0]] * 4


def test_preview_changes_nothing(stage: Any) -> None:
    s = stage("Vorschau")
    a = s.source(talk([0, 1]))
    s.diarize()
    ids = list(dict.fromkeys(s.who(a)))
    s.req("PATCH", f"/api/speakers/{ids[0]}", {"verified": True})
    before = s.state()
    p = s.post(f"/api/projects/{s.pid}/diarize/preview", {})
    assert (p["kept_segments"], p["recomputed_segments"], p["protected_speakers"]) == (4, 4, 1)
    assert p["reasons"] == {"verified": 1}
    m = s.post("/api/speakers/merge/preview", {"target_id": ids[0], "other_ids": [ids[1]]})
    assert m["moved_segments"] == 4 and m["conflicts"] == []
    assert s.state() == before


def test_retranscription_keeps_speakers(stage: Any) -> None:
    from hoerwerk.services import identities as idn
    from hoerwerk.services import speakers as spk

    s = stage("Neu transkribiert")
    plan = talk([0, 1, 2])
    a = s.source(plan)
    s.diarize()
    first = s.who(a)
    segs = s.segs(a)
    s.post("/api/segments/bulk-assign", {"segment_ids": [segs[4]["id"]], "speaker_id": first[0]})
    want = s.who(a)
    with session_scope() as db:  # wie der Auftrag „transcribe“: Abschnitte ersetzen
        src = db.get(Source, a)
        idn.carry_over(db, src)
        for g in db.scalars(select(Segment).where(Segment.source_id == a)).all():
            db.delete(g)
        db.flush()
        s._segments(db, a, plan)
        db.flush()
        spk.assign_from_turns(db, src)
    assert s.who(a) == want
    assert [g["manual"] for g in s.segs(a)] == [i == 4 for i in range(len(plan))]
    s.diarize()
    assert s.who(a) == want


# --- Zusammenführen, Aufteilen, Rückgängig -----------------------------------------------------
def test_merge_split_assign_are_reversible(stage: Any) -> None:
    s = stage("Rückgängig")
    a, b = s.source(talk([0, 1, 2])), s.source(talk([0, 3]))
    s.diarize()
    ids_a, ids_b = list(dict.fromkeys(s.who(a))), list(dict.fromkeys(s.who(b)))
    s.post(f"/api/projects/{s.pid}/roles", {"name": "Lena", "speaker_ids": [ids_b[0]]})
    states = [s.state()]
    s.post("/api/speakers/merge", {"target_id": ids_a[0], "other_ids": [ids_b[0]]})
    states.append(s.state())
    third = [g["id"] for g in s.segs(a) if g["speaker_id"] == ids_a[2]]
    new = s.post(f"/api/speakers/{ids_a[2]}/split", {"segment_ids": third[:2], "name": "Gast"})
    assert s.speakers()[new["id"]]["name"] == "Gast"
    states.append(s.state())
    s.post("/api/segments/bulk-assign", {"segment_ids": [s.segs(b)[1]["id"]], "speaker_id": ids_a[1]})
    states.append(s.state())
    s.diarize()
    s.plans[a] = [(x, y, 5) for x, y, _ in s.plans[a]]
    s.diarize()
    for _ in range(4):  # zwei Analysen × zwei Quellen
        s.post(f"/api/projects/{s.pid}/speakers/undo")
    # Stimmproben werden nach einer zurückgenommenen Analyse neu berechnet, alles andere ist identisch
    strip = lambda st: st[:4] + st[5:]  # noqa: E731
    assert strip(s.state()) == strip(states[3])
    for want in reversed(states[:3]):
        s.post(f"/api/projects/{s.pid}/speakers/undo")
        assert strip(s.state()) == strip(want)
    s.post(f"/api/projects/{s.pid}/speakers/undo", status=400)


def test_undo_keeps_later_decisions(stage: Any) -> None:
    s = stage("Später")
    a, b = s.source(talk([0, 1])), s.source(talk([0, 1]))
    s.diarize()
    x, y = list(dict.fromkeys(s.who(a)))
    x2 = s.who(b)[0]
    s.post("/api/speakers/merge", {"target_id": x, "other_ids": [x2]})
    seg = s.segs(b)[0]
    s.req("PATCH", f"/api/segments/{seg['id']}", {"speaker_id": y})  # spätere Einzelentscheidung
    s.req("PATCH", f"/api/speakers/{x}", {"name": "Anna"})
    s.post(f"/api/projects/{s.pid}/speakers/undo")
    who = s.who(b)
    assert who[0] == y and who[2] == x2
    assert s.speakers()[x]["name"] == "Anna"
    s.diarize()
    assert s.who(b)[0] == y


def test_split_remembers_different_and_recomputes_profiles(stage: Any) -> None:
    s = stage("Aufteilen")
    plan = talk([0, 1])
    a = s.source(plan)
    s.plans[a] = [(x, y, k) for x, y, k in plan]
    s.diarize()
    x, y = list(dict.fromkeys(s.who(a)))
    s.post("/api/speakers/merge", {"target_id": x, "other_ids": [y], "override": True})
    items = s.get(f"/api/projects/{s.pid}/speakers/review")["items"]
    assert items[0]["kind"] == "mixed" and items[0]["speaker_ids"] == [x]
    ids = [g["id"] for g, p in zip(s.segs(a), plan, strict=True) if p[2] == 1]
    s.post(f"/api/speakers/{x}/split", {"segment_ids": [g["id"] for g in s.segs(a)]}, status=400)
    new = s.post(f"/api/speakers/{x}/split", {"segment_ids": ids})["id"]
    with session_scope() as db:
        old_v, new_v = (np.array(db.get(Speaker, i).embedding) for i in (x, new))
        assert abs(old_v @ BASIS[0]) > 0.9 and abs(new_v @ BASIS[1]) > 0.9
        assert (
            db.scalar(
                select(func.count())
                .select_from(SpeakerConstraint)
                .where(SpeakerConstraint.project_id == s.pid)
            )
            == 1
        )
    r = s.post("/api/speakers/merge", {"target_id": x, "other_ids": [new]}, status=409)
    assert "verschiedene Stimmen" in r["message"]
    # Eine Analyse, die beide für gleich hält, fasst sie trotzdem nicht zusammen
    s.plans[a] = [(p, q, 0) for p, q, _ in plan]
    s.diarize()
    assert len(set(s.who(a))) == 2
    s.post("/api/speakers/merge", {"target_id": x, "other_ids": [new], "override": True})
    assert set(s.who(a)) == {x}


# --- Vergleich zwischen Quellen ----------------------------------------------------------------
def test_cross_episode_matches_and_constraints(stage: Any) -> None:
    s = stage("Folgen")
    a, b, c = (s.source(talk(v)) for v in ([0, 1], [0, 2], [0, 1]))
    s.diarize()
    data = s.get(f"/api/projects/{s.pid}/speakers")
    first = {k: list(dict.fromkeys(s.who(k))) for k in (a, b, c)}
    pairs = {frozenset((m["a"], m["b"])) for m in data["matches"]}
    assert pairs == {
        frozenset(p)
        for p in (
            (first[a][0], first[b][0]),
            (first[a][0], first[c][0]),
            (first[b][0], first[c][0]),
            (first[a][1], first[c][1]),
        )
    }
    assert {m["tier"] for m in data["matches"]} == {"reliable"}
    # Ablehnen gilt dauerhaft – auch über Dritte: b0 ≠ c0
    m = next(m for m in data["matches"] if {m["a"], m["b"]} == {first[b][0], first[c][0]})
    s.post(f"/api/speaker-matches/{m['id']}/reject")
    s.post(f"/api/speaker-matches/{m['id']}/accept", status=409)
    res = s.post(f"/api/projects/{s.pid}/speaker-matches/accept-reliable")
    assert res == {"merged": 2, "skipped": 1}  # der transitive Weg b0–a0–c0 bleibt gesperrt
    assert s.who(b)[0] != s.who(c)[0]
    s.diarize()
    assert s.who(b)[0] != s.who(c)[0]
    left = s.get(f"/api/projects/{s.pid}/speakers")["matches"]
    assert not any({s.who(b)[0], s.who(c)[0]} == {m["a"], m["b"]} for m in left)


def test_match_states_later_and_unsure_survive(stage: Any) -> None:
    s = stage("Später prüfen")
    s.source(talk([0]))
    s.source(talk([0]))
    s.diarize()
    m = s.get(f"/api/projects/{s.pid}/speakers")["matches"][0]
    for state in ("later", "unsure"):
        s.post(f"/api/speaker-matches/{m['id']}/{state}")
        s.post(f"/api/projects/{s.pid}/speakers/refresh")
        now = s.get(f"/api/projects/{s.pid}/speakers")["matches"]
        assert [(x["id"], x["status"]) for x in now] == [(m["id"], state)]
    s.post(f"/api/speaker-matches/{m['id']}/quatsch", status=400)


def test_same_source_duplicate_is_suggested_and_simultaneous_warned(stage: Any) -> None:
    s = stage("Doppelt")
    a = s.source(
        [*talk([0], 3), (18, 24, 9), (20, 26, 0), *[(x + 30, y + 30, 4) for x, y, _ in talk([4], 3)]]
    )
    s.diarize()
    with session_scope() as db:  # Stimme 4 klingt nun wie Stimme 0 (Zersplitterung innerhalb der Quelle)
        four = s.who(a)[-1]
        for smp in db.scalars(select(SpeakerSample).where(SpeakerSample.speaker_id == four)):
            smp.vector = vec(0).tolist()
    s.post("/api/segments/bulk-assign", {"segment_ids": [s.segs(a)[0]["id"]], "speaker_id": s.who(a)[0]})
    q = s.get(f"/api/projects/{s.pid}/speakers/review")["items"]
    dup = next(x for x in q if x["kind"] == "duplicate")
    assert set(dup["speaker_ids"]) == {s.who(a)[0], four}
    nine = s.who(a)[3]
    p = s.post("/api/speakers/merge/preview", {"target_id": s.who(a)[0], "other_ids": [nine]})
    assert any("gleichzeitig" in w for w in p["warnings"])


def test_incompatible_and_invalid_vectors_are_not_compared(stage: Any) -> None:
    s = stage("Modellstand")
    a, b = s.source(talk([0])), s.source(talk([0]))
    s.diarize()
    assert len(s.get(f"/api/projects/{s.pid}/speakers")["matches"]) == 1

    def change(edit: Any) -> int:
        with session_scope() as db:
            for smp in db.scalars(select(SpeakerSample).where(SpeakerSample.source_id == b)):
                edit(smp)
        from hoerwerk.services import identities as idn

        with session_scope() as db:
            idn.after_change(db, s.pid)
        return len(s.get(f"/api/projects/{s.pid}/speakers")["matches"])

    assert change(lambda x: setattr(x, "model", "test-anderer-stand")) == 0
    s.post(f"/api/projects/{s.pid}/speakers/refresh")  # berechnet Proben des aktuellen Modells dazu
    with session_scope() as db:
        models = set(db.scalars(select(SpeakerSample.model).where(SpeakerSample.source_id == a)))
        assert models == {"test-tonhoehe-1"}
        for smp in db.scalars(select(SpeakerSample).where(SpeakerSample.source_id == b)).all():
            if smp.model != "test-anderer-stand":
                db.delete(smp)
    assert change(lambda x: setattr(x, "model", "test-tonhoehe-1")) == 1
    assert change(lambda x: setattr(x, "vector", [0.0] * 32)) == 0
    assert change(lambda x: setattr(x, "vector", [1.0, 0.0])) == 0


def test_legacy_embedding_is_flagged_not_compared(stage: Any) -> None:
    s = stage("Altbestand")
    a, b = s.source(talk([0])), s.source(talk([0]))
    s.diarize()
    with session_scope() as db:
        for smp in db.scalars(select(SpeakerSample).where(SpeakerSample.project_id == s.pid)).all():
            db.delete(smp)
        for sp in db.scalars(select(Speaker).where(Speaker.project_id == s.pid)):
            sp.embedding, sp.embedding_model = vec(0).tolist(), ""
        db.flush()
        from hoerwerk.services import identities as idn

        idn.after_change(db, s.pid)
        assert all(sp.embedding for sp in db.scalars(select(Speaker).where(Speaker.project_id == s.pid)))
    assert not s.get(f"/api/projects/{s.pid}/speakers")["matches"]
    weak = [x for x in s.get(f"/api/projects/{s.pid}/speakers/review")["items"] if x["kind"] == "weak"]
    assert len(weak) == 2 and all(x["action"] == "refresh" for x in weak)
    assert {s.who(a)[0], s.who(b)[0]} == {i for x in weak for i in x["speaker_ids"]}


# --- Quellen, Wiedergabe, Projekte -------------------------------------------------------------
def test_segments_name_their_source_after_merge(stage: Any) -> None:
    s = stage("Wiedergabe")
    a, b = s.source(talk([0])), s.source(talk([0]))
    s.diarize()
    x, y = s.who(a)[0], s.who(b)[0]
    s.post("/api/speakers/merge", {"target_id": x, "other_ids": [y]})
    rows = s.get(f"/api/speakers/{x}/segments")
    assert [r["source_id"] for r in rows].count(a) == [r["source_id"] for r in rows].count(b) == 4
    assert {r["source_id"] for r in s.get(f"/api/speakers/{x}/segments?source_id={b}")} == {b}
    cmp_sources = {q["id"] for q in s.speakers()[x]["sources"]}
    assert cmp_sources == {a, b}


def test_deleting_source_keeps_person_heard_elsewhere(stage: Any) -> None:
    s = stage("Löschen")
    a, b = s.source(talk([0, 1])), s.source(talk([0]))
    s.diarize()
    x, y = s.who(a)[0], s.who(b)[0]
    s.post("/api/speakers/merge", {"target_id": x, "other_ids": [y]})
    s.req("PATCH", f"/api/speakers/{x}", {"name": "Anna"})
    s.req("DELETE", f"/api/sources/{a}")
    s.plans.pop(a)
    now = s.speakers()
    assert set(now) == {x} and now[x]["name"] == "Anna" and set(s.who(b)) == {x}
    assert now[x]["speech_seconds"] == 20.0


def test_projects_are_isolated(stage: Any) -> None:
    one, two = stage("Privat A"), stage("Privat B")
    a, b = one.source(talk([0])), two.source(talk([0]))
    one.diarize()
    two.diarize()
    x, y = one.who(a)[0], two.who(b)[0]
    assert not one.get(f"/api/projects/{one.pid}/speakers")["matches"]
    for url, body in (
        ("/api/speakers/merge", {"target_id": x, "other_ids": [y]}),
        ("/api/speakers/merge/preview", {"target_id": x, "other_ids": [y]}),
        ("/api/speakers/compare", {"a": x, "b": y}),
        ("/api/speakers/different", {"a": x, "b": y}),
        ("/api/segments/bulk-assign", {"segment_ids": [one.segs(a)[0]["id"]], "speaker_id": y}),
        (f"/api/projects/{one.pid}/diarize", {"source_ids": [b]}),
    ):
        one.post(url, body, status=400)


def test_other_users_cannot_reach_speaker_data(stage: Any, app: Any) -> None:
    from fastapi.testclient import TestClient

    from hoerwerk.models import User
    from hoerwerk.security import hash_password

    s = stage("Fremd")
    a = s.source(talk([0, 1]))
    s.diarize()
    x, y = list(dict.fromkeys(s.who(a)))
    with session_scope() as db:
        db.add(User(username="gast-sprecher", password_hash=hash_password("ein-langes-passwort")))
    with TestClient(app, base_url="http://testserver") as c:
        r = c.post("/api/auth/login", json={"username": "gast-sprecher", "password": "ein-langes-passwort"})
        assert r.status_code == 200, r.text
        h = {"X-CSRF-Token": str(c.cookies.get("hoerwerk_csrf"))}
        for method, url, body in (
            ("GET", f"/api/projects/{s.pid}/speakers", None),
            ("GET", f"/api/projects/{s.pid}/speakers/review", None),
            ("GET", f"/api/sources/{a}/speaker-timeline", None),
            ("GET", f"/api/speakers/{x}/segments", None),
            ("GET", f"/api/media/sources/{a}/dialogue", None),
            ("POST", "/api/speakers/compare", {"a": x, "b": y}),
            ("POST", "/api/speakers/different", {"a": x, "b": y}),
            ("POST", f"/api/projects/{s.pid}/speakers/undo", None),
            ("POST", f"/api/projects/{s.pid}/diarize/preview", {}),
            ("POST", f"/api/speakers/{x}/split/suggest", None),
            ("POST", f"/api/sources/{a}/dialogue", None),
        ):
            assert c.request(method, url, json=body, headers=h).status_code == 404, url


# --- Aufträge ----------------------------------------------------------------------------------
def test_split_suggestion_changes_nothing_and_separates(stage: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hoerwerk.worker import tasks

    s = stage("Vorschlag")
    plan = talk([0, 1])
    a = s.source([(x, y, 0) for x, y, _ in plan])
    s.diarize()
    x = s.who(a)[0]

    def described(ctx: Any, dia: Any, rows: Any, paths: Any, report: Any) -> list[ac.VoiceTurn]:
        kind = {p[0]: p[2] for p in plan}
        return [ac.VoiceTurn(p, q, q - p, vec(kind[p])) for _src, p, q in rows]

    monkeypatch.setattr(tasks, "_described", described)
    before = s.state()
    job = s.post(f"/api/speakers/{x}/split/suggest")
    res = s.get(f"/api/jobs/{job['id']}")["result"]
    assert s.state() == before
    want = [g["id"] for g, p in zip(s.segs(a), plan, strict=True) if p[2] == 1]
    rest = [g["id"] for g, p in zip(s.segs(a), plan, strict=True) if p[2] == 0]
    assert res["level"] == "clear" and sorted(res["segment_ids"]) in (sorted(want), sorted(rest))


def test_dialogue_track_is_separate_and_original_untouched(stage: Any) -> None:
    s = stage("Dialogspur")
    a = s.source(talk([0]))
    with session_scope() as db:
        path = storage.resolve(db.get(Source, a).stored_path)
    before = path.read_bytes()
    assert s.c.get(f"/api/media/sources/{a}/dialogue").status_code == 404
    s.post(f"/api/sources/{a}/dialogue")
    r = s.c.get(f"/api/media/sources/{a}/dialogue", headers={"Range": "bytes=0-3"})
    assert r.status_code == 206 and r.content == b"RIFF"
    assert path.read_bytes() == before
    assert s.get(f"/api/projects/{s.pid}/speakers")["sources"][0]["dialogue_track"] is True
    s.diarize(isolated=True)
    assert s.get(f"/api/projects/{s.pid}/speakers")["sources"][0]["isolated"] is True
    s.req("DELETE", f"/api/sources/{a}/dialogue")
    assert s.c.get(f"/api/media/sources/{a}/dialogue").status_code == 404


def test_missing_model_is_reported_not_replaced(stage: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hoerwerk.api import routes_speakers
    from hoerwerk.config import get_settings

    s = stage("Modell fehlt")
    s.source(talk([0]))
    prod = get_settings().model_copy(update={"test_mode": False})
    monkeypatch.setattr(routes_speakers, "get_settings", lambda: prod)
    monkeypatch.setattr("hoerwerk.engines.catalog.get_settings", lambda: prod)
    r = s.post(f"/api/projects/{s.pid}/diarize", {"preset": "accurate"}, status=409)
    assert "ERes2Net" in r["message"] and "Einrichtung" in r["hint"]
    r = s.post(f"/api/projects/{s.pid}/diarize", {"isolated": True}, status=409)
    assert "Dialogspur" in r["message"]


def test_rejected_history_survives_in_matches(stage: Any) -> None:
    s = stage("Verlauf")
    s.source(talk([0]))
    s.source(talk([0]))
    s.diarize()
    m = s.get(f"/api/projects/{s.pid}/speakers")["matches"][0]
    s.post("/api/speakers/different", {"a": m["a"], "b": m["b"]})
    assert not s.get(f"/api/projects/{s.pid}/speakers")["matches"]
    with session_scope() as db:
        assert db.get(SpeakerMatch, m["id"]).status == "rejected"
    s.post(f"/api/projects/{s.pid}/speakers/undo")
    assert len(s.get(f"/api/projects/{s.pid}/speakers")["matches"]) == 1


# --- Rollenvorschläge --------------------------------------------------------------------------
def test_role_suggestions_never_change_confirmed_roles(stage: Any) -> None:
    from hoerwerk.services import roles as role_svc
    from hoerwerk.services.writing import Evidence, RoleSuggestion
    from hoerwerk.textai.inputs import roles_input

    s = stage("Rollen")
    a = s.source(talk([0, 1, 2]))
    s.diarize()
    ids = list(dict.fromkeys(s.who(a)))
    with session_scope() as db:
        rows = db.scalars(select(Segment).where(Segment.source_id == a).order_by(Segment.start_s)).all()
        rows[1].text = "Ich bin Lena, die Enkelin."
        rows[2].text = "Das habe ich nicht gesehen."
        rows[0].text = "Hast du Lena gesehen?"
    role = s.post(f"/api/projects/{s.pid}/roles", {"name": "Lena", "speaker_ids": [ids[0]]})

    def suggest(*items: tuple[int, str, float]) -> dict[str, int]:
        with session_scope() as db:
            ri = roles_input(db, s.pid, external=False)
            label = {v: k for k, v in ri.label_map.items()}
            out = []
            for k, name, conf in items:
                p = next(x for x in ri.payload if x["label"] == label[ids[k]])["samples"][0]
                ev = [Evidence(segment_id=p["segment_id"], quote=p["text"][:20])]
                out.append(
                    RoleSuggestion(
                        speaker_label=label[ids[k]],
                        name=name,
                        kind="character",
                        confidence=conf,
                        reason="Test",
                        evidence=ev,
                    )
                )
            return role_svc.apply_suggestions(db, s.pid, out, ri, "local")

    def roles() -> dict[str, Any]:
        return {r["name"]: r for r in s.get(f"/api/projects/{s.pid}/speakers")["roles"]}

    # Mehrere Rollen je Sprecher sind möglich; ohne tragfähigen Beleg sinkt die Sicherheit
    assert suggest((1, "Lena", 0.9), (2, "Möwe", 0.99), (2, "Kapitän", 0.99)) == {"created": 2, "proposed": 1}
    now = roles()
    assert now["Lena"]["speaker_ids"] == [ids[0]] and now["Lena"]["confirmed"]
    offer = now["Lena"]["proposals"][0]
    assert offer["speaker_id"] == ids[1] and offer["evidence"][0]["kind"] == "self"
    assert now["Möwe"]["speaker_ids"] == now["Kapitän"]["speaker_ids"] == [ids[2]]
    assert now["Möwe"]["confidence"] <= 0.35 and now["Möwe"]["evidence"][0]["kind"] == "speech"
    # Abgelehntes kommt nicht wieder
    s.post(f"/api/roles/{role['id']}/proposals/{ids[1]}/reject")
    assert suggest((1, "Lena", 0.9)) == {"created": 0, "proposed": 0}
    assert roles()["Lena"]["proposals"] == []
    s.post(f"/api/roles/{role['id']}/proposals/{ids[2]}/accept", status=404)
    # Bereits bestätigt besetzt + schwacher Beleg → keine neue Vermutung
    assert suggest((0, "Unbekannt", 0.9)) == {"created": 0, "proposed": 0}


def test_role_proposal_accept_links_second_speaker(stage: Any) -> None:
    s = stage("Zwei Stimmen, eine Figur")
    a = s.source(talk([0, 1]))
    s.diarize()
    x, y = list(dict.fromkeys(s.who(a)))
    r = s.post(f"/api/projects/{s.pid}/roles", {"name": "Lena", "speaker_ids": [x]})
    with session_scope() as db:
        db.get(Role, r["id"]).proposals = [{"speaker_id": y, "status": "open", "confidence": 0.7}]
    got = s.post(f"/api/roles/{r['id']}/proposals/{y}/accept")
    assert set(got["speaker_ids"]) == {x, y} and got["proposals"] == []


def test_export_as_reference_has_no_names(stage: Any, tmp_path: Any) -> None:
    import json

    from hoerwerk.evaluation import export, metrics

    s = stage("Messung")
    a, b = s.source(talk([0, 1])), s.source(talk([0]))
    s.diarize()
    x, y = s.who(a)[0], s.who(b)[0]
    s.post("/api/speakers/merge", {"target_id": x, "other_ids": [y]})
    s.req("PATCH", f"/api/speakers/{x}", {"name": "Geheimer Name"})
    assert export.export(s.pid, tmp_path) == 2
    eps = json.loads((tmp_path / "manifest.json").read_text())["episodes"]
    one, two = (metrics.read_rttm(tmp_path / e["rttm"]) for e in eps)
    assert {t[2] for t in two} < {t[2] for t in one} and len({t[2] for t in one}) == 2
    assert "Geheim" not in "".join(p.read_text() for p in tmp_path.iterdir())
