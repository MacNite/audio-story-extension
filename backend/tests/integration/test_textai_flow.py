"""Text-KI-Konfiguration Ende zu Ende im Prozess: echte Adapter, echter Zielschutz, deterministischer
Test-Server (alle fünf API-Formate). Nur erfundene deutsche Texte und Testschlüssel; kein Internet.

Jede ausgehende HTTP-Anfrage der Adapter wird aufgezeichnet (URL, Header, Body), damit geprüft werden
kann, was tatsächlich gesendet würde.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from hoerwerk.config import get_settings
from hoerwerk.db import session_scope
from hoerwerk.models import (
    AppSetting,
    ChapterNote,
    Job,
    Project,
    Segment,
    Source,
    SourceChapter,
    TextAIConsent,
    TextAIProfile,
    TextAISecret,
    TextAITaskSetting,
    TextAIUsage,
    utcnow,
)
from hoerwerk.textai import costs, store
from hoerwerk.textai.netguard import GuardedTransport

from .conftest import create_user, user_client

TEST_KEY = "test-cloud-schluessel-7f3a9c2e"
MASTER = "pytest-master-schluessel-0123456789abcdef"

# Erfundene Markierungen, die nie an einen externen Dienst gehen dürfen
VOICE_ONLY = "Kapitänin Wiebke vergrub den Messingschlüssel unter der dritten Planke des alten Bootsstegs."
NO_RIGHTS = "Der Apotheker Hinnerk mischte heimlich Sanddornsaft mit Rum und verkaufte ihn als Hustensaft."
RAW_Q1 = (
    "Frieda stand im Morgengrauen am Kai von Möwenhausen und zählte die Kisten, die der Fischkutter "
    "über Nacht an Land gebracht hatte."
)
FILENAME = "privat-hoerbuch-original-alpha.m4b"


# ---------------------------------------------------------------------------
# Aufzeichnung ausgehender Anfragen (echter, geschützter Transport darunter)
# ---------------------------------------------------------------------------
class Capture(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport, log: list[httpx.Request], hook: Any) -> None:
        self.inner, self.log, self.hook = inner, log, hook

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.log.append(request)
        if self.hook is not None:
            resp = self.hook(request)
            if resp is not None:
                return resp
        return self.inner.handle_request(request)

    def close(self) -> None:
        self.inner.close()


class Wire:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.hook: Callable[[httpx.Request], httpx.Response | None] | None = None

    def cloud(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.startswith(("/v1", "/v1beta"))]

    def ollama(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.startswith("/api/")]

    def clear(self) -> None:
        self.requests.clear()
        self.hook = None


@pytest.fixture()
def wire(monkeypatch: pytest.MonkeyPatch, fake_ollama: str) -> Iterator[Wire]:
    w = Wire()

    def transport_for(p: TextAIProfile) -> httpx.BaseTransport:
        return Capture(GuardedTransport(store.profile_policy(p)), w.requests, lambda r: w.hook and w.hook(r))

    monkeypatch.setattr(store, "_transport_for", transport_for)
    monkeypatch.setenv("HOERWERK_TEXTAI_KEY_TESTCLOUD", TEST_KEY)
    monkeypatch.setenv("HOERWERK_TEXTAI_MASTER_KEY", MASTER)
    get_settings.cache_clear()
    yield w
    get_settings.cache_clear()


@pytest.fixture()
def api(authed: tuple[Any, dict[str, str]], wire: Wire) -> Iterator[Any]:
    c, h = authed

    class A:
        client = c
        headers = h

        def req(self, method: str, url: str, expect: int | tuple[int, ...] = 200, **kw: Any) -> Any:
            r = c.request(method, url, headers=h, **kw)
            exp = expect if isinstance(expect, tuple) else (expect,)
            assert r.status_code in exp, f"{method} {url} → {r.status_code}: {r.text[:800]}"
            return r.json() if r.headers.get("content-type", "").startswith("application/json") else r

        def get(self, url: str, **kw: Any) -> Any:
            return self.req("GET", url, **kw)

        def post(self, url: str, body: Any = None, **kw: Any) -> Any:
            return self.req("POST", url, json=body, **kw)

        def put(self, url: str, body: Any = None, **kw: Any) -> Any:
            return self.req("PUT", url, json=body, **kw)

        def patch(self, url: str, body: Any = None, **kw: Any) -> Any:
            return self.req("PATCH", url, json=body, **kw)

    a = A()
    yield a
    # Globale Einstellungen zurücksetzen (andere Tests erwarten lokalen Betrieb)
    with session_scope() as db:
        db.execute(TextAITaskSetting.__table__.delete().where(TextAITaskSetting.scope_key == "global"))
        row = db.get(AppSetting, "textai")
        if row is not None:
            row.value = {**dict(row.value or {}), "mode": "local"}
        for p in db.scalars(select(TextAIProfile)).all():
            p.enabled = False


# ---------------------------------------------------------------------------
# Testdaten
# ---------------------------------------------------------------------------
def _source(db: Any, pid: str, n: int, name: str, texts: list[str], **kw: Any) -> Source:
    s = Source(
        project_id=pid,
        original_filename=name,
        display_name=name.rsplit(".", 1)[0],
        ext="m4b",
        stored_path=f"sources/{uuid.uuid4().hex}/original.m4b",
        sha256=uuid.uuid4().hex * 2,
        size_bytes=1000,
        sort_order=n,
        status="ready",
        transcript_status="approved",
        transcript_rev=1,
        rights_confirmed_at=utcnow(),
        transcript_approved_at=utcnow(),
        **kw,
    )
    db.add(s)
    db.flush()
    chapters = 2 if len(texts) > 2 else 1
    for ci in range(chapters):
        db.add(
            SourceChapter(
                source_id=s.id, idx=ci, title=f"Kapitel {ci + 1}", start_s=ci * 10, end_s=ci * 10 + 10
            )
        )
    for i, t in enumerate(texts):
        ci = 0 if chapters == 1 else (0 if i < len(texts) // 2 else 1)
        db.add(Segment(source_id=s.id, chapter_idx=ci, position=i, start_s=i, end_s=i + 1, text=t))
    return s


def seed_project(api: Any, title: str = "Möwenhausen – Test") -> str:
    pid = api.post("/api/projects", {"title": title})["id"]
    with session_scope() as db:
        _source(
            db,
            pid,
            0,
            FILENAME,
            [
                RAW_Q1,
                "Ihr Großvater Jonte erzählte von einem Leuchtfeuer, das seit Jahren nicht mehr brannte.",
                "Am Abend fand Frieda in der Kajüte ein Logbuch mit verblichenen Einträgen.",
                "Warum hatte niemand im Dorf je nach dem Leuchtwärter gefragt?",
            ],
        )
        _source(
            db,
            pid,
            1,
            "zweites-buch-beta.mp3",
            ["Im Herbst kehrte Frieda zurück und brachte eine Laterne aus dem Logbuch mit nach Hause."],
        )
        _source(db, pid, 2, "nur-stimme-gamma.mp3", [VOICE_ONLY], use_text=False, use_voice=True)
        s = _source(db, pid, 3, "ohne-rechte-delta.mp3", [NO_RIGHTS])
        s.rights_confirmed_at = None
    return pid


def profiles(api: Any, fake: str) -> tuple[dict[str, Any], dict[str, Any]]:
    local = api.post(
        "/api/textai/profiles",
        {
            "name": f"Lokal {uuid.uuid4().hex[:4]}",
            "kind": "ollama",
            "base_url": fake,
            "default_model": "qwen3:4b",
        },
    )
    ext = api.post(
        "/api/textai/profiles",
        {
            "name": f"OpenAI Test {uuid.uuid4().hex[:4]}",
            "kind": "openai",
            "default_model": "test-cloud-modell",
        },
    )
    api.put(f"/api/textai/profiles/{ext['id']}/key-slot", {"slot": "testcloud"})
    return local, ext


def all_local(api: Any, local: dict[str, Any]) -> None:
    api.post("/api/textai/templates/local", {"local_profile_id": local["id"], "apply": True})


def hybrid(api: Any, local: dict[str, Any], ext: dict[str, Any]) -> None:
    api.put("/api/textai/mode", {"mode": "hybrid"})
    api.post(
        "/api/textai/templates/hybrid",
        {"local_profile_id": local["id"], "profile_id": ext["id"], "apply": True},
    )


def assert_clean(requests: list[httpx.Request], *extra: str) -> None:
    """Keine gesperrten Inhalte in URL, Headern (außer Schlüsselfeld) oder Body."""
    for r in requests:
        headers = {k: v for k, v in r.headers.items() if k.lower() not in ("authorization", "x-api-key")}
        hay = (str(r.url) + json.dumps(headers) + r.content.decode("utf-8")).casefold()
        hay_unescaped = json.dumps(json.loads(r.content), ensure_ascii=False).casefold() if r.content else ""
        for marker in (
            VOICE_ONLY[:40],
            NO_RIGHTS[:40],
            FILENAME,
            FILENAME.rsplit(".", 1)[0],
            TEST_KEY,
            *extra,
        ):
            m = marker.casefold()
            assert m not in hay and m not in hay_unescaped, f"Gesperrter Inhalt gesendet: {marker[:30]}"
        assert "sources/" not in hay_unescaped  # keine internen Pfade


def job_count(pid: str) -> int:
    with session_scope() as db:
        return len(db.scalars(select(Job).where(Job.project_id == pid)).all())


# ---------------------------------------------------------------------------
# Lokaler Betrieb
# ---------------------------------------------------------------------------
def test_local_mode_sends_nothing_external(api: Any, wire: Wire, fake_ollama: str) -> None:
    api.put("/api/textai/mode", {"mode": "local"})
    local, ext = profiles(api, fake_ollama)
    all_local(api, local)
    wire.clear()
    # Der Testserver zählt über die ganze Sitzung: nur Zuwächse dieses Tests zählen
    before = httpx.get(f"{fake_ollama}/_stats").json()["paths"]
    # Seitenaufrufe und Statusabfragen lösen keine Anfragen aus
    api.get("/api/textai")
    assert wire.requests == []
    api.get("/api/setup")  # prüft nur den zugeordneten lokalen Ollama-Dienst
    assert wire.cloud() == []
    assert {r.url.path for r in wire.requests} <= {"/api/version", "/api/tags", "/api/show"}
    # Externe Verbindung: weder Test, noch Modellliste, noch Schema-Test im Modus „Nur lokal“
    r = api.post(f"/api/textai/profiles/{ext['id']}/test", expect=409)
    assert r["code"] == "not_allowed"
    api.get(f"/api/textai/profiles/{ext['id']}/models", expect=409)
    api.post(
        f"/api/textai/profiles/{ext['id']}/schema-test",
        {"model": "test-cloud-modell", "confirm": True},
        expect=409,
    )
    # Externe Zuordnung ist im lokalen Betrieb gesperrt
    api.put("/api/textai/tasks/scenes", {"profile_id": ext["id"]}, expect=(400, 409))
    assert wire.cloud() == []
    # Bibel komplett lokal
    pid = seed_project(api)
    job = api.post(f"/api/projects/{pid}/bible/generate")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "succeeded", j
    assert wire.cloud() == [] and wire.ollama()
    assert {r.url.path for r in wire.ollama()} <= {"/api/chat", "/api/show", "/api/tags", "/api/version"}
    # Lokale Anfragen enthalten nie Texte von „nur Stimme“ oder ohne Rechte
    for r in wire.ollama():
        body = r.content.decode()
        assert "Wiebke" not in body and "Hinnerk" not in body
    stats = httpx.get(f"{fake_ollama}/_stats").json()["paths"]
    grown = [p for p, n in stats.items() if n > before.get(p, 0)]
    assert not any(p.startswith(("/v1", "/v1beta")) for p in grown)
    usage = api.get(f"/api/textai/usage?project_id={pid}")
    assert usage["summary"] and all(g["locality"] == "local" and g["cost"] is None for g in usage["summary"])


def test_ollama_cloud_model_is_rejected(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, _ = profiles(api, fake_ollama)
    api.patch(
        f"/api/textai/profiles/{local['id']}", {"default_model": "gpt-oss:120b-cloud"}, expect=(400, 409)
    )
    api.put(
        "/api/textai/tasks/outline",
        {"profile_id": local["id"], "model": "kimi-k2:1t-cloud"},
        expect=(400, 409),
    )


# ---------------------------------------------------------------------------
# Hybrid: Kapitel lokal, Zusammenführung extern nach Freigabe
# ---------------------------------------------------------------------------
def test_hybrid_bible_separate_consent_and_no_leaks(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    # Vorlage „Lokal analysieren, extern schreiben“ analysiert vollständig lokal
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    by = {st["task"]: st for st in plan["subtasks"]}
    assert by["chapter_notes"]["locality"] == "local" and by["series_bible"]["locality"] == "local"
    # Zusammenführung bewusst extern zuordnen (Projektebene)
    api.put(f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"]})
    # Projekt-Datenumfang steht standardmäßig auf „Nur lokal“ → extern gesperrt
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    assert not plan["usable"]
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    by = {st["task"]: st for st in plan["subtasks"]}
    assert by["chapter_notes"]["locality"] == "local"
    assert by["series_bible"]["locality"] == "external" and by["series_bible"]["consent_required"]
    assert plan["consent_required"] and plan["external"]
    est = by["series_bible"]["estimate"]
    assert est["cost"]["basis"] == "nicht_verfuegbar" and est["cost"]["expected"] is None  # nie „0“
    assert by["chapter_notes"]["estimate"]["cost"]["basis"] == "lokal"
    # Vorschau selbst sendet nichts
    assert wire.cloud() == []
    n_jobs = job_count(pid)
    # Ohne Freigabe: kein Auftrag, keine Anfrage
    r = api.post(f"/api/projects/{pid}/bible/generate", expect=409)
    assert r["code"] == "consent_required"
    # Abgebrochener Dialog = nur Plan, keine Freigabe → kein Auftrag
    stored = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    assert job_count(pid) == n_jobs and wire.cloud() == []
    # „confirmed=true“ o. Ä. reicht nicht – nur eine serverseitig gebundene Freigabe
    api.post(f"/api/projects/{pid}/bible/generate?confirmed=true", expect=409)
    api.post(f"/api/textai/plans/{stored['plan_id']}/consent", {"scope": "job"})
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={stored['plan_id']}")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "succeeded", j
    cloud = wire.cloud()
    assert len(cloud) == 1 and cloud[0].url.path == "/v1/responses"
    assert cloud[0].headers["authorization"] == f"Bearer {TEST_KEY}"
    body = json.loads(cloud[0].content)
    assert body["store"] is False and body["model"] == "test-cloud-modell"
    # Kapitelnotizen liefen lokal, vor der externen Zusammenführung
    chats = [r for r in wire.ollama() if r.url.path == "/api/chat"]
    assert len(chats) == 3  # Q1 (2 Kapitel) + Q2 (1 Kapitel); „nur Stimme“ und „ohne Rechte“ fehlen
    assert wire.requests.index(cloud[0]) > wire.requests.index(chats[-1])
    # Datenschutz: neutrale Quellen-IDs, keine Rohtexte, Dateinamen, Pfade, Schlüssel
    assert_clean(cloud, RAW_Q1[:60], "zweites-buch-beta")
    assert "Q1-K1" in cloud[0].content.decode()
    # Job-Freigabe gilt nur für diesen Auftrag
    r = api.post(f"/api/projects/{pid}/bible/generate?force=true", expect=409)
    assert r["code"] == "consent_required"
    # Ergebnis zeigt Auswahl und tatsächlich genutzten Anbieter getrennt
    tasks = {t["task"]: t for t in j["result"]["textai"]}
    assert tasks["series_bible"]["used"]["locality"] == "external"
    assert tasks["chapter_notes"]["used"]["locality"] == "local"
    bible = api.get(f"/api/projects/{pid}/bible")
    assert bible["provenance"]["locality"] == "external"


def test_consent_bound_to_target_model_and_sources(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    api.put(f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"]})
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    consents = api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "task"})
    assert consents["consents"]
    # Gemerkt für die Aufgabe → nächster Plan braucht keine neue Freigabe
    again = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    assert not again["consent_required"]
    # Modellwechsel → alte Freigabe gilt nicht mehr
    api.put(
        f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"], "model": "anderes-modell"}
    )
    changed = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    assert changed["consent_required"]
    api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}", expect=409)
    api.put(
        f"/api/projects/{pid}/textai/tasks/series_bible",
        {"profile_id": ext["id"], "model": "test-cloud-modell"},
    )
    assert not api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})["consent_required"]
    # Neues Material (neue Transkriptrevision) außerhalb der Freigabe → neu freigeben
    with session_scope() as db:
        s = db.scalars(select(Source).where(Source.project_id == pid, Source.sort_order == 1)).one()
        s.transcript_rev = 2
    assert api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})["consent_required"]
    with session_scope() as db:
        s = db.scalars(select(Source).where(Source.project_id == pid, Source.sort_order == 1)).one()
        s.transcript_rev = 1
    # Zieländerung beim Profil (Revision) → ungültig
    api.patch(f"/api/textai/profiles/{ext['id']}", {"context_tokens": 64000})
    assert api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})["consent_required"]
    # Widerruf
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "task"})
    info = api.get(f"/api/projects/{pid}/textai")
    active = [c for c in info["consents"] if not c["revoked_at"]]
    assert active
    for c in active:
        api.post(f"/api/projects/{pid}/textai/consents/{c['id']}/revoke")
    r = api.post(f"/api/projects/{pid}/bible/generate", expect=409)
    assert r["code"] == "consent_required"
    assert wire.cloud() == []


def test_revocation_between_two_requests_stops_next(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    # Auch Kapitelanalyse extern (genehmigte Transkriptausschnitte) → mehrere externe Teilanfragen
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "excerpts"})
    api.put(f"/api/projects/{pid}/textai/tasks/chapter_notes", {"profile_id": ext["id"]})
    api.put(f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"]})
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    by = {st["task"]: st for st in plan["subtasks"]}
    assert by["chapter_notes"]["estimate"]["requests"] >= 3
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "task"})

    def revoke_after_first(r: httpx.Request) -> None:
        if r.url.path == "/v1/responses" and len(wire.cloud()) == 1:
            with session_scope() as db:
                for c in db.scalars(select(TextAIConsent).where(TextAIConsent.project_id == pid)):
                    c.revoked_at = utcnow()
        return None

    wire.hook = revoke_after_first
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "failed"
    assert j["error_code"] == "not_allowed" and j["error_remedy"] == "freigabe_pruefen"
    assert len(wire.cloud()) == 1  # nach dem Widerruf wurde nichts weiter gesendet
    # Erneuter Versuch über die Wiederholen-Route prüft identisch
    r = api.post(f"/api/jobs/{job['id']}/retry", {}, expect=409)
    assert r["code"] == "consent_required"
    assert len(wire.cloud()) == 1
    # Genehmigte Ausschnitte gingen raus, gesperrte Quellen nie
    assert_clean(wire.cloud())


def test_excerpt_scope_still_blocks_voice_only_and_unapproved(api: Any, wire: Wire, fake_ollama: str) -> None:
    """Auch bei „Auch genehmigte Transkriptausschnitte“: nicht freigegebene Transkripte bleiben lokal."""
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    with session_scope() as db:
        s = db.scalars(select(Source).where(Source.project_id == pid, Source.sort_order == 1)).one()
        s.transcript_status = "draft"
        s.transcript_approved_at = None
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "excerpts"})
    api.put(f"/api/projects/{pid}/textai/tasks/chapter_notes", {"profile_id": ext["id"]})
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    sent = " ".join(r.content.decode() for r in wire.cloud())
    assert "Laterne" not in sent  # nicht freigegebenes Transkript (Quelle 2)
    assert_clean(wire.cloud())


# ---------------------------------------------------------------------------
# Schlüssel und Ziele
# ---------------------------------------------------------------------------
def test_keys_never_leave_server_and_bind_to_target(api: Any, wire: Wire, app: Any, fake_ollama: str) -> None:
    from fastapi.testclient import TestClient

    compat = api.post(
        "/api/textai/profiles",
        {
            "name": "Kompatibel",
            "kind": "openai_compat",
            "base_url": f"{fake_ollama}/v1",
            "default_model": "x",
        },
    )
    # Über unverschlüsseltes HTTP (kein Loopback) ist die Webeingabe gesperrt
    r = api.put(f"/api/textai/profiles/{compat['id']}/key", {"api_key": "sk-test-webeingabe-1"}, expect=403)
    assert "sk-test" not in json.dumps(r)
    # HTTPS: Eingabe möglich, Schlüssel wird nie zurückgegeben
    with TestClient(app, base_url="https://testserver") as c:
        c.post(
            "/api/auth/login", json={"username": "admin", "password": os.environ["HOERWERK_ADMIN_PASSWORD"]}
        )
        h = {"X-CSRF-Token": c.cookies.get("hoerwerk_csrf") or ""}
        res = c.put(
            f"/api/textai/profiles/{compat['id']}/key", json={"api_key": "sk-test-webeingabe-1"}, headers=h
        )
        assert res.status_code == 200, res.text
        assert "sk-test-webeingabe-1" not in res.text
        ov = c.get("/api/textai").text
        assert "sk-test-webeingabe-1" not in ov and TEST_KEY not in ov
        # Pydantic-Fehler geben die Eingabe nicht zurück
        bad = c.put(f"/api/textai/profiles/{compat['id']}/key", json={"api_key": "kurz"}, headers=h)
        assert bad.status_code == 422 and "kurz" not in bad.text
    with session_scope() as db:
        row = db.get(TextAISecret, compat["id"])
        assert row is not None and b"sk-test-webeingabe-1" not in bytes(row.ciphertext)
        p = db.get(TextAIProfile, compat["id"])
        assert p is not None and store.load_key(db, p, store.profile_policy(p)) == "sk-test-webeingabe-1"
    # Verbindungstest: Schlüssel nur im Authentifizierungsfeld
    api.put("/api/textai/mode", {"mode": "local"})
    wire.clear()
    api.post(f"/api/textai/profiles/{compat['id']}/test")
    assert wire.requests and all(
        r.headers.get("authorization") == "Bearer sk-test-webeingabe-1" for r in wire.requests
    )
    assert all("sk-test-webeingabe-1" not in str(r.url) for r in wire.requests)
    # Zieländerung: bisheriger Schlüssel geht nicht an das neue Ziel
    os.environ["HOERWERK_TEXTAI_ALLOWED_TARGETS"] = "127.0.0.2:9999=lokal"
    get_settings.cache_clear()
    try:
        api.patch(f"/api/textai/profiles/{compat['id']}", {"base_url": "http://127.0.0.2:9999/v1"})
        with session_scope() as db:
            assert db.get(TextAISecret, compat["id"]) is None
        st = api.get("/api/textai")
        prof = next(p for p in st["profiles"] if p["id"] == compat["id"])
        assert prof["key"]["state"] in ("keiner", "fehlt")
        # Nicht freigegebenes Ziel wird abgelehnt
        api.patch(
            f"/api/textai/profiles/{compat['id']}", {"base_url": "http://10.9.9.9:1234/v1"}, expect=(400, 409)
        )
    finally:
        os.environ.pop("HOERWERK_TEXTAI_ALLOWED_TARGETS", None)
        get_settings.cache_clear()


def test_wrong_master_key_locks_only_that_connection(
    api: Any, wire: Wire, app: Any, fake_ollama: str
) -> None:
    from fastapi.testclient import TestClient

    api.put("/api/textai/mode", {"mode": "hybrid"})
    ext = api.post(
        "/api/textai/profiles",
        {"name": "Gemini Test", "kind": "gemini", "default_model": "test-cloud-modell"},
    )
    with TestClient(app, base_url="https://testserver") as c:
        c.post(
            "/api/auth/login", json={"username": "admin", "password": os.environ["HOERWERK_ADMIN_PASSWORD"]}
        )
        h = {"X-CSRF-Token": c.cookies.get("hoerwerk_csrf") or ""}
        assert (
            c.put(f"/api/textai/profiles/{ext['id']}/key", json={"api_key": TEST_KEY}, headers=h).status_code
            == 200
        )
    os.environ["HOERWERK_TEXTAI_MASTER_KEY"] = "ein-voellig-anderer-master-schluessel-4711"
    get_settings.cache_clear()
    st = api.get("/api/textai")
    prof = next(p for p in st["profiles"] if p["id"] == ext["id"])
    assert prof["key"]["state"] == "gesperrt"
    wire.clear()
    r = api.post(f"/api/textai/profiles/{ext['id']}/test", expect=(200, 409))
    assert wire.cloud() == []
    assert TEST_KEY not in json.dumps(r)
    # Lokale Funktionen bleiben nutzbar
    api.get("/api/setup")
    # Ohne Master-Schlüssel ist die Webeingabe gesperrt, Secret-Dateien funktionieren weiter
    os.environ.pop("HOERWERK_TEXTAI_MASTER_KEY", None)
    get_settings.cache_clear()
    assert api.get("/api/textai")["key_entry"]["allowed"] is False
    api.put(f"/api/textai/profiles/{ext['id']}/key-slot", {"slot": "testcloud"})
    assert api.post(f"/api/textai/profiles/{ext['id']}/test")["ok"] is True
    assert wire.cloud()[-1].headers["x-goog-api-key"] == TEST_KEY


def test_schema_test_requires_confirmation_and_shows_target(api: Any, wire: Wire, fake_ollama: str) -> None:
    api.put("/api/textai/mode", {"mode": "hybrid"})
    _, ext = profiles(api, fake_ollama)
    prev = api.post(f"/api/textai/profiles/{ext['id']}/schema-test/preview", {"model": "test-cloud-modell"})
    assert prev["target"] and prev["model"] == "test-cloud-modell" and prev["cost"]
    assert wire.cloud() == []
    api.post(
        f"/api/textai/profiles/{ext['id']}/schema-test", {"model": "test-cloud-modell"}, expect=(400, 409)
    )
    assert wire.cloud() == []
    res = api.post(
        f"/api/textai/profiles/{ext['id']}/schema-test", {"model": "test-cloud-modell", "confirm": True}
    )
    assert res["ok"] is True
    assert len(wire.cloud()) == 1 and "Möwenhausen" in wire.cloud()[0].content.decode()


# ---------------------------------------------------------------------------
# Budget, Preise, unklare Ergebnisse
# ---------------------------------------------------------------------------
def _budget_project(api: Any, fake: str, limit: str) -> tuple[str, dict[str, Any]]:
    local, ext = profiles(api, fake)
    pid = seed_project(api)
    hybrid(api, local, ext)
    api.put(
        f"/api/projects/{pid}/textai/policy",
        {"data_scope": "summaries", "budget_limit": limit, "budget_currency": "EUR"},
    )
    api.put(f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"]})
    return pid, ext


def test_unknown_price_with_limit_blocks_before_sending(api: Any, wire: Wire, fake_ollama: str) -> None:
    pid, _ = _budget_project(api, fake_ollama, "5.00")
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    if plan["usable"]:
        api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
        job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
        j = api.get(f"/api/jobs/{job['id']}")
        assert j["status"] == "failed" and j["error_code"] == "budget"
    else:
        by = {st["task"]: st for st in plan["subtasks"]}
        assert by["series_bible"].get("blocked_code") == "budget"
    assert wire.cloud() == []


def test_budget_reservation_is_atomic_and_settled(api: Any, wire: Wire, fake_ollama: str) -> None:
    pid, ext = _budget_project(api, fake_ollama, "0.010")
    api.post(
        "/api/textai/prices",
        {
            "provider_kind": "openai",
            "model": "test-cloud-modell",
            "currency": "EUR",
            "input_per_mtok": "1.00",
            "output_per_mtok": "4.00",
            "source": "Testpreis (erfunden)",
            "as_of": "2026-12-01",
        },
    )
    # Zwei parallele Reservierungen nahe am Limit: nur eine darf durchgehen
    results: list[str] = []

    def reserve(key: str) -> None:
        try:
            with session_scope() as db:
                costs.reserve(
                    db,
                    attempt_key=key,
                    project_id=pid,
                    job_id=None,
                    task="series_bible",
                    profile_id=ext["id"],
                    profile_name=ext["name"],
                    kind="openai",
                    model="test-cloud-modell",
                    est_input=1500,
                    max_output=1500,
                )
            results.append("ok")
        except Exception as exc:
            results.append(getattr(exc, "kind", type(exc).__name__))

    threads = [threading.Thread(target=reserve, args=(f"parallel-{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["budget", "ok"], results
    with session_scope() as db:
        rows = db.scalars(select(TextAIUsage).where(TextAIUsage.project_id == pid)).all()
        assert len(rows) == 1 and rows[0].status == "reserved"
        assert Decimal(rows[0].reserved_amount) > 0
        costs.fail(db, rows[0].attempt_key, unclear=False, note="Test")
        assert costs.budget_used(db, pid, "EUR") == Decimal(0)


def test_timeout_after_send_stays_reserved_and_never_double_books(
    api: Any, wire: Wire, fake_ollama: str
) -> None:
    pid, _ext = _budget_project(api, fake_ollama, "10.00")
    api.post(
        "/api/textai/prices",
        {
            "provider_kind": "openai",
            "model": "test-cloud-modell",
            "currency": "EUR",
            "input_per_mtok": "1.00",
            "output_per_mtok": "4.00",
            "source": "Testpreis (erfunden)",
            "as_of": "2026-12-01",
        },
    )

    def timeout(r: httpx.Request) -> httpx.Response | None:
        if r.url.path == "/v1/responses":
            raise httpx.ReadTimeout("zu langsam", request=r)
        return None

    wire.hook = timeout
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "task"})
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "failed" and j["error_code"] == "timeout_unclear"
    assert j["error_remedy"] == "verbrauch_klaeren"
    assert len(wire.cloud()) == 1  # keine automatische Wiederholung nach unklarem Ausgang
    usage = api.get(f"/api/textai/usage?project_id={pid}")
    unclear = [e for e in usage["entries"] if e["status"] == "unclear"]
    assert len(unclear) == 1 and Decimal(unclear[0]["reserved_amount"]) > 0
    # Erneuter Start desselben Inhalts bucht nicht doppelt, sondern verlangt Klärung
    wire.hook = None
    job2 = api.post(f"/api/projects/{pid}/bible/generate")
    j2 = api.get(f"/api/jobs/{job2['id']}")
    assert j2["status"] == "failed" and j2["error_code"] == "timeout_unclear"
    assert len(wire.cloud()) == 1
    # Nachvollziehbar klären, dann erneut
    api.post(f"/api/textai/usage/{unclear[0]['id']}/resolve", {"decision": "verbraucht"})
    job3 = api.post(f"/api/projects/{pid}/bible/generate")
    assert api.get(f"/api/jobs/{job3['id']}")["status"] == "succeeded"
    usage = api.get(f"/api/textai/usage?project_id={pid}")
    settled = [e for e in usage["entries"] if e["status"] == "settled" and e["locality"] == "external"]
    assert settled and all(e["currency"] == "EUR" for e in settled)
    assert any(e["cost_basis"] == "gemeldet" for e in settled)


def test_rate_limit_retry_after_then_success(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    api.put(f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"]})
    calls = {"n": 0}

    def limited(r: httpx.Request) -> httpx.Response | None:
        if r.url.path == "/v1/responses":
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(
                    429, json={"error": {"type": "rate_limit_error"}}, headers={"retry-after": "0"}
                )
        return None

    wire.hook = limited
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    assert calls["n"] == 2


# ---------------------------------------------------------------------------
# Ausfall und lokaler Ersatz
# ---------------------------------------------------------------------------
def test_outage_with_explicit_local_fallback(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    api.put(
        f"/api/projects/{pid}/textai/tasks/series_bible",
        {
            "profile_id": ext["id"],
            "fallback_enabled": True,
            "fallback_profile_id": local["id"],
            "fallback_model": "qwen3:4b",
        },
    )

    def outage(r: httpx.Request) -> httpx.Response | None:
        if r.url.path == "/v1/responses":
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        return None

    wire.hook = outage
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    by = {st["task"]: st for st in plan["subtasks"]}
    assert by["series_bible"]["fallback"]["profile_id"] == local["id"]
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "succeeded", j
    tasks = {t["task"]: t for t in j["result"]["textai"]}
    assert tasks["series_bible"]["fallback"]["reason"] == "server"
    assert tasks["series_bible"]["used"]["locality"] == "local"
    # Ersatz nie extern → extern
    api.put(
        f"/api/projects/{pid}/textai/tasks/series_bible",
        {"profile_id": ext["id"], "fallback_enabled": True, "fallback_profile_id": ext["id"]},
        expect=(400, 409),
    )


def test_outage_without_fallback_ends_traceably(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    api.put(f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"]})
    wire.hook = lambda r: (
        httpx.Response(401, json={"error": {"message": f"bad key {TEST_KEY}"}})
        if r.url.path == "/v1/responses"
        else None
    )
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "failed" and j["error_code"] == "auth"
    assert j["error_remedy"] == "schluessel_ersetzen"
    assert TEST_KEY not in json.dumps(j)
    # Kapitelnotizen sind gesichert und werden beim nächsten Lauf wiederverwendet
    with session_scope() as db:
        assert len(db.scalars(select(ChapterNote).where(ChapterNote.project_id == pid)).all()) == 3


# ---------------------------------------------------------------------------
# Datenintegrität
# ---------------------------------------------------------------------------
def test_scene_model_change_keeps_chapter_notes(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, _ = profiles(api, fake_ollama)
    all_local(api, local)
    pid = seed_project(api)
    job = api.post(f"/api/projects/{pid}/bible/generate")
    assert api.get(f"/api/jobs/{job['id']}")["result"]["reused_notes"] == 0
    api.put(f"/api/projects/{pid}/textai/tasks/scenes", {"profile_id": local["id"], "model": "anderes:7b"})
    wire.clear()
    job = api.post(f"/api/projects/{pid}/bible/generate?force=true")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "succeeded" and j["result"]["reused_notes"] == 3
    notes_calls = [r for r in wire.ollama() if r.url.path == "/api/chat" and b"KapitelNotizen" in r.content]
    assert notes_calls == []
    # Modellwechsel bei der Kapitelanalyse selbst → neu berechnet
    api.put(
        f"/api/projects/{pid}/textai/tasks/chapter_notes",
        {"profile_id": local["id"], "model": "qwen3:4b", "fallback_enabled": False},
    )
    api.patch(f"/api/textai/profiles/{local['id']}", {"context_tokens": 4096})
    job = api.post(f"/api/projects/{pid}/bible/generate?force=true")
    assert api.get(f"/api/jobs/{job['id']}")["result"]["reused_notes"] == 0


def test_late_result_does_not_overwrite_manual_bible(api: Any, wire: Wire, fake_ollama: str) -> None:
    local, _ = profiles(api, fake_ollama)
    all_local(api, local)
    pid = seed_project(api)
    job = api.post(f"/api/projects/{pid}/bible/generate")
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    edited = {**api.get(f"/api/projects/{pid}/bible")["content"], "premise": "Manuell bearbeitete Prämisse."}

    def edit_during_merge(r: httpx.Request) -> httpx.Response | None:
        if r.url.path == "/api/chat" and b"Serienbibel" in r.content:
            api.put(f"/api/projects/{pid}/bible", {"content": edited})
        return None

    wire.hook = edit_during_merge
    job = api.post(f"/api/projects/{pid}/bible/generate?force=true")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "succeeded" and j["result"].get("conflict") is True, (j["error"], j["error_hint"])
    bible = api.get(f"/api/projects/{pid}/bible")
    assert bible["content"]["premise"] == edited["premise"]
    assert bible["candidate"] and bible["candidate"]["content"]["premise"] != edited["premise"]
    api.post(f"/api/projects/{pid}/bible/candidate", {"action": "discard"})
    assert api.get(f"/api/projects/{pid}/bible")["candidate"] is None


# ---------------------------------------------------------------------------
# Alt-Installation (Upgrade)
# ---------------------------------------------------------------------------
def test_legacy_upgrade_creates_profile_once(api: Any, wire: Wire, fake_ollama: str) -> None:
    from hoerwerk.textai import bootstrap

    with session_scope() as db:
        db.execute(TextAITaskSetting.__table__.delete())
        for p in db.scalars(select(TextAIProfile).where(TextAIProfile.legacy_key.is_not(None))):
            db.delete(p)
        row = db.get(AppSetting, "textai")
        if row is not None:
            db.delete(row)
        llm = db.get(AppSetting, "llm")
        value = {"url": fake_ollama, "model": "qwen3:4b", "num_ctx": 12288}
        if llm is None:
            db.add(AppSetting(key="llm", value=value))
        else:
            llm.value = value
    for _ in range(3):  # wiederholter Start erzeugt keine Duplikate
        with session_scope() as db:
            bootstrap.bootstrap(db)
    with session_scope() as db:
        legacy = db.scalars(
            select(TextAIProfile).where(TextAIProfile.legacy_key == bootstrap.LEGACY_KEY)
        ).all()
        assert len(legacy) == 1
        p = legacy[0]
        # AppSetting „llm“ hat Vorrang vor HOERWERK_OLLAMA_URL/HOERWERK_LLM_MODEL
        assert (
            p.base_url.rstrip("/") == fake_ollama
            and p.default_model == "qwen3:4b"
            and p.context_tokens == 12288
        )
        default = db.scalar(
            select(TextAITaskSetting).where(
                TextAITaskSetting.scope_key == "global", TextAITaskSetting.task == "_default"
            )
        )
        assert default is not None and default.profile_id == p.id
    st = api.get("/api/textai")
    assert st["mode"] == "local"
    # Altes Einrichtungs-API funktioniert weiter (über dieselbe Zielprüfung)
    res = api.post("/api/setup/ollama/test", {"url": fake_ollama, "model": "qwen3:4b"})
    assert res["ok"] is True and res["model_installed"] is True
    api.put("/api/setup/ollama", {"url": "http://10.77.0.1:11434", "model": "qwen3:4b"}, expect=(400, 409))
    # Lokaler Standard nach dem Upgrade: Rollen/Bibel ohne neue Secrets oder Cloud
    pid = seed_project(api)
    job = api.post(f"/api/projects/{pid}/bible/generate")
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    assert wire.cloud() == []


def test_legacy_untrusted_target_needs_confirmation(api: Any, wire: Wire) -> None:
    from hoerwerk.textai import bootstrap

    with session_scope() as db:
        for p in db.scalars(select(TextAIProfile).where(TextAIProfile.legacy_key.is_not(None))):
            db.delete(p)
        db.execute(TextAITaskSetting.__table__.delete())
        row = db.get(AppSetting, "textai")
        if row is not None:
            db.delete(row)
        llm = db.get(AppSetting, "llm")
        value = {"url": "http://192.168.77.5:11434", "model": "qwen3:4b"}
        if llm is None:
            db.add(AppSetting(key="llm", value=value))
        else:
            llm.value = value
    with session_scope() as db:
        bootstrap.bootstrap(db)
    st = api.get("/api/textai")
    legacy = next(p for p in st["profiles"] if p.get("legacy"))
    assert legacy["usable"] is False and legacy["needs_target_confirmation"] is True
    pid = api.post("/api/projects", {"title": "Altziel"})["id"]
    r = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    assert not r["usable"]
    # Bestätigung verlangt das Passwort
    api.post(f"/api/textai/profiles/{legacy['id']}/confirm-target", {"password": "falsch"}, expect=(401, 403))
    api.post(
        f"/api/textai/profiles/{legacy['id']}/confirm-target",
        {"password": os.environ["HOERWERK_ADMIN_PASSWORD"]},
    )
    st = api.get("/api/textai")
    legacy = next(p for p in st["profiles"] if p["id"] == legacy["id"])
    assert legacy["needs_target_confirmation"] is False
    with session_scope() as db:
        db.execute(TextAITaskSetting.__table__.delete())
        for p in db.scalars(select(TextAIProfile).where(TextAIProfile.legacy_key.is_not(None))):
            db.delete(p)
        llm = db.get(AppSetting, "llm")
        if llm is not None:
            db.delete(llm)
    _ = Project  # Modelle importiert für Lesbarkeit


# ---------------------------------------------------------------------------
# Rollen: zusammengeführte Sprecher aus mehreren Quellen
# ---------------------------------------------------------------------------
def test_roles_external_only_from_allowed_sources(api: Any, wire: Wire, fake_ollama: str) -> None:
    from hoerwerk.models import Role, Speaker

    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    with session_scope() as db:
        srcs = {s.sort_order: s for s in db.scalars(select(Source).where(Source.project_id == pid))}
        a = Speaker(project_id=pid, source_id=srcs[0].id, label="A", name="Sprecher A", color="#111111")
        b = Speaker(project_id=pid, source_id=srcs[2].id, label="B", name="Sprecher B", color="#222222")
        d = Speaker(project_id=pid, source_id=srcs[1].id, label="D", name="Sprecher D", color="#333333")
        c = Speaker(project_id=pid, source_id=srcs[3].id, label="C", name="Sprecher C", color="#444444")
        db.add_all([a, b, c, d])
        db.flush()
        b.merged_into_id = a.id  # „nur Stimme“-Sprecher in A zusammengeführt
        d.merged_into_id = a.id  # zweites Buch, ebenfalls A
        for seg in db.scalars(select(Segment).where(Segment.source_id.in_([s.id for s in srcs.values()]))):
            seg.speaker_id = {srcs[0].id: a.id, srcs[1].id: d.id, srcs[2].id: b.id, srcs[3].id: c.id}[
                seg.source_id
            ]
    hybrid(api, local, ext)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "excerpts"})
    api.put(f"/api/projects/{pid}/textai/tasks/suggest_roles", {"profile_id": ext["id"]})
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "suggest_roles"})
    st = plan["subtasks"][0]
    assert st["locality"] == "external" and st["consent_required"]
    cats = {c["id"] for c in st["categories"]}
    assert {"transkriptausschnitte", "kontextsegmente"} <= cats
    # Vorschau zeigt den Text, wie er gesendet würde – ohne gesperrte Inhalte
    preview = st["estimate"]["preview"]
    assert "Wiebke" not in preview and "Hinnerk" not in preview and "Sprecher P1" in preview
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    job = api.post(f"/api/projects/{pid}/roles/suggest?plan_id={plan['plan_id']}")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "succeeded", (j["error"], j["error_hint"])
    sent = wire.cloud()
    assert len(sent) == 1
    body = sent[0].content.decode()
    assert (
        "Laterne" in json.loads(sent[0].content)["input"][0]["content"]
    )  # zweites Buch über Zusammenführung
    assert_clean(sent)
    assert "segment" not in body.lower() or "S1" in body  # nur neutrale Proben-IDs
    with session_scope() as db:
        roles = db.scalars(select(Role).where(Role.project_id == pid, Role.suggested.is_(True))).all()
        assert roles and all(r.evidence for r in roles)
        # Belege verweisen wieder auf echte, lokale Segment-IDs
        seg_ids = {s.id for s in db.scalars(select(Segment))}
        assert all(e["segment_id"] in seg_ids for r in roles for e in r.evidence)


# ---------------------------------------------------------------------------
# Hybrid: Planen, Szenen, Überarbeiten erreichen das gewählte Ziel
# ---------------------------------------------------------------------------
def test_writing_tasks_reach_chosen_target(api: Any, wire: Wire, fake_ollama: str) -> None:
    from hoerwerk.models import Role

    local, ext = profiles(api, fake_ollama)
    all_local(api, local)
    pid = seed_project(api)
    with session_scope() as db:
        db.add(Role(project_id=pid, name="Frieda", kind="character", color="#123456"))
    job = api.post(f"/api/projects/{pid}/bible/generate")
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    hybrid(api, local, ext)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    ver = api.post(
        f"/api/projects/{pid}/script/versions",
        {
            "mode": "template",
            "title": "Das Licht von Möwenhausen",
            "settings": {"plot": "Frieda sucht den Leuchtwärter.", "chapters": 1, "target_minutes": 2},
        },
    )
    vid = ver["id"]
    wire.clear()
    for kind, url in (
        ("outline", f"/api/script-versions/{vid}/outline"),
        ("scenes", f"/api/script-versions/{vid}/scenes"),
    ):
        plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": kind, "params": {"version_id": vid}})
        st = plan["subtasks"][0]
        assert st["locality"] == "external" and st["consent_required"], st
        assert st["estimate"]["requests"] >= 1
        api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
        job = api.post(f"{url}?plan_id={plan['plan_id']}")
        j = api.get(f"/api/jobs/{job['id']}")
        assert j["status"] == "succeeded", (kind, j["error"], j["error_hint"])
    v = api.get(f"/api/script-versions/{vid}")
    scene_id = v["blocks"][0]["scene_id"]
    params = {"version_id": vid, "scene_id": scene_id, "instruction": "Etwas heller."}
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "rewrite_scene", "params": params})
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    job = api.post(
        f"/api/script-versions/{vid}/scenes/{scene_id}/rewrite?plan_id={plan['plan_id']}",
        {"instruction": "Etwas heller."},
    )
    assert api.get(f"/api/jobs/{job['id']}")["status"] == "succeeded"
    sent = wire.cloud()
    names = [json.loads(r.content)["text"]["format"]["name"] for r in sent]
    assert names.count("Handlungsplan") == 1 and names.count("Szene") >= 3
    assert wire.ollama() == []  # nichts lief versehentlich lokal
    assert_clean(sent, RAW_Q1[:60])


# ---------------------------------------------------------------------------
# Betrieb ohne Ollama, doppelte Zustellung
# ---------------------------------------------------------------------------
def test_fully_external_without_ollama(api: Any, wire: Wire, fake_ollama: str) -> None:
    _, ext = profiles(api, fake_ollama)
    api.put("/api/textai/mode", {"mode": "external"})
    api.post("/api/textai/templates/external", {"profile_id": ext["id"], "apply": True})
    pid = seed_project(api)
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "excerpts"})
    setup = api.get("/api/setup")
    assert not any("Ollama" in str(x) for x in setup.get("prerequisites", []) if not x.get("ok", True))
    plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    assert {st["locality"] for st in plan["subtasks"]} == {"external"}
    api.post(f"/api/textai/plans/{plan['plan_id']}/consent", {"scope": "job"})
    job = api.post(f"/api/projects/{pid}/bible/generate?plan_id={plan['plan_id']}")
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == "succeeded", (j["error"], j["error_hint"])
    assert wire.ollama() == [] and len(wire.cloud()) == 4
    assert_clean(wire.cloud())
    # Doppelte Zustellung desselben Auftrags: nichts wird erneut gesendet
    from hoerwerk import jobs

    jobs.run_job(job["id"])
    assert len(wire.cloud()) == 4


def test_master_key_rotation_command(
    api: Any, wire: Wire, app: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from fastapi.testclient import TestClient

    from hoerwerk.__main__ import textai_rotate_key

    api.put("/api/textai/mode", {"mode": "hybrid"})
    ext = api.post(
        "/api/textai/profiles",
        {"name": "Rotation", "kind": "anthropic", "default_model": "test-cloud-modell"},
    )
    with TestClient(app, base_url="https://testserver") as c:
        c.post(
            "/api/auth/login", json={"username": "admin", "password": os.environ["HOERWERK_ADMIN_PASSWORD"]}
        )
        h = {"X-CSRF-Token": c.cookies.get("hoerwerk_csrf") or ""}
        assert (
            c.put(f"/api/textai/profiles/{ext['id']}/key", json={"api_key": TEST_KEY}, headers=h).status_code
            == 200
        )
    with session_scope() as db:
        old_kid = db.get(TextAISecret, ext["id"]).key_id  # type: ignore[union-attr]
    os.environ["HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS"] = MASTER
    os.environ["HOERWERK_TEXTAI_MASTER_KEY"] = "neuer-master-schluessel-fuer-die-rotation-2026"
    get_settings.cache_clear()
    try:
        textai_rotate_key()
        out = capsys.readouterr().out
        assert TEST_KEY not in out and "Neu verschlüsselt" in out
        os.environ.pop("HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS")
        get_settings.cache_clear()
        with session_scope() as db:
            row = db.get(TextAISecret, ext["id"])
            assert row is not None and row.key_id != old_kid
            p = db.get(TextAIProfile, ext["id"])
            assert p is not None and store.load_key(db, p, store.profile_policy(p)) == TEST_KEY
    finally:
        os.environ.pop("HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS", None)
        os.environ["HOERWERK_TEXTAI_MASTER_KEY"] = MASTER
        get_settings.cache_clear()


def test_external_ai_needs_account_permission(api: Any, wire: Wire, app: Any, fake_ollama: str) -> None:
    """Konten ohne „Externe Text-KI“ können extern weder freigeben noch – auch mit gemerkter
    Freigabe eines anderen Kontos – starten. Lokale Aufgaben bleiben möglich."""
    local, ext = profiles(api, fake_ollama)
    pid = seed_project(api)
    hybrid(api, local, ext)
    api.patch(f"/api/projects/{pid}", {"visibility": "shared"})
    api.put(f"/api/projects/{pid}/textai/tasks/series_bible", {"profile_id": ext["id"]})
    api.put(f"/api/projects/{pid}/textai/policy", {"data_scope": "summaries"})
    name = f"ki-{uuid.uuid4().hex[:6]}"
    u = create_user(api.client, api.headers, name)
    uc, uh = user_client(app, name)
    plan = uc.post(f"/api/projects/{pid}/textai/plan", json={"job_kind": "bible"}, headers=uh).json()
    assert plan["consent_required"]
    r = uc.post(f"/api/textai/plans/{plan['plan_id']}/consent", json={"scope": "task"}, headers=uh)
    assert r.status_code == 403 and "externe Text-KI" in r.json()["message"]
    # Administration merkt die Freigabe für die Aufgabe im Projekt …
    admin_plan = api.post(f"/api/projects/{pid}/textai/plan", {"job_kind": "bible"})
    api.post(f"/api/textai/plans/{admin_plan['plan_id']}/consent", {"scope": "task"})
    # … trotzdem darf das Konto ohne Berechtigung nichts extern starten
    r = uc.post(f"/api/projects/{pid}/bible/generate", headers=uh)
    assert r.status_code == 403
    assert wire.cloud() == []
    # Mit Berechtigung klappt es
    api.patch(f"/api/users/{u['id']}", {"allow_external_ai": True})
    r = uc.post(f"/api/projects/{pid}/bible/generate", headers=uh)
    assert r.status_code == 200, r.text


def test_task_inherits_model_from_standard_for_same_connection(
    api: Any, wire: Wire, fake_ollama: str
) -> None:
    """Vorlage „Nur lokal“ setzt je Aufgabe nur die Verbindung – das Modell des Standards muss gelten,
    nicht das Voreinstellungsmodell der Verbindung (Fehlerbild: qwen3:4b trotz qwen3.5:9b)."""
    local, _ = profiles(api, fake_ollama)
    other = api.post(
        "/api/textai/profiles",
        {"name": "Lokal zwei", "kind": "ollama", "base_url": fake_ollama, "default_model": "klein:1b"},
    )
    all_local(api, local)
    api.put("/api/textai/tasks/_default", {"profile_id": local["id"], "model": "qwen3.5:9b"})
    tasks = {t["task"]: t for t in api.get("/api/textai")["tasks"]}
    eff = tasks["sound_design"]["effective"]
    assert eff["model"] == "qwen3.5:9b" and eff["model_origin"] == "standard"
    # Projektebene ohne Modell erbt ebenfalls
    pid = seed_project(api)
    api.put(f"/api/projects/{pid}/textai/tasks/sound_design", {"profile_id": local["id"]})
    with session_scope() as db:
        assert store.effective(db, pid, "sound_design").model == "qwen3.5:9b"
        # Eine andere Verbindung übernimmt nie das Modell einer fremden Verbindung
        store.upsert_task_setting(db, pid, "sound_design", {"profile_id": other["id"], "model": None})
        e = store.effective(db, pid, "sound_design")
        assert e.model == "klein:1b" and e.model_origin == "verbindung"
