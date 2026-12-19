"""Soundstudio Ende zu Ende im Prozess (PostgreSQL, Redis, Aufträge synchron, lokaler Anbieter-Testserver).

Geprüft werden Projekttypen, Schutz manueller Änderungen, Veraltet-Erkennung, Freigaberegeln,
Lizenzrichtlinie, Kontoberechtigung, Projektfreigabe, globale Offline-Konfiguration, Schlüsselschutz,
Bibliothekssichtbarkeit sowie Suche mit Ausweichen und Import. Nur selbst erzeugte Testdaten.
"""

from __future__ import annotations

import io
import math
import struct
import wave
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import select

from hoerwerk.config import get_settings
from hoerwerk.db import session_scope
from hoerwerk.models import (
    AppSetting,
    Role,
    ScriptBlock,
    ScriptChapter,
    ScriptVersion,
    SoundSecret,
    SoundSettings,
)

from .conftest import create_user, user_client

MASTER = "pytest-master-schluessel-0123456789abcdef"


def _wav(seconds: float = 0.6, freq: float = 330.0) -> bytes:
    rate = 22050
    frames = b"".join(
        struct.pack("<h", int(7000 * math.sin(2 * math.pi * freq * i / rate)))
        for i in range(int(rate * seconds))
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


@pytest.fixture()
def api(authed: tuple[Any, dict[str, str]], monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    c, h = authed
    monkeypatch.setenv("HOERWERK_TEXTAI_MASTER_KEY", MASTER)
    get_settings.cache_clear()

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

    yield A()
    with session_scope() as db:  # globale Sound-Einstellungen zurücksetzen
        row = db.get(AppSetting, "sound")
        if row is not None:
            db.delete(row)
        for s in db.scalars(select(SoundSecret)).all():
            db.delete(s)
    from hoerwerk.redis_client import get_redis

    for k in get_redis().scan_iter("sound:*"):
        get_redis().delete(k)
    get_settings.cache_clear()


BLOCKS = [
    # (Szene, Rolle, Text, Regie)
    ("s1", "Erzähler", "Der Regen trommelte auf das Dach.", ""),
    ("s1", "Frieda", "Hörst du das?", "Tür knarrt"),
    ("s1", "Jonte", "Er erinnerte sich an das Gewitter von damals.", ""),
    ("s2", "Erzähler", "Jemand kam den Flur entlang.", "Schritte"),
    ("s2", "Frieda", "Endlich.", "es klopft"),
]


def _script(
    pid: str, number: int = 1, texts: dict[int, str] | None = None, stable: list[str] | None = None
) -> str:
    """Freigegebene Skriptfassung direkt in der Datenbank (erfundene Texte)."""
    with session_scope() as db:
        roles = {r.name: r for r in db.scalars(select(Role).where(Role.project_id == pid))}
        for name, kind in (("Erzähler", "narrator"), ("Frieda", "character"), ("Jonte", "character")):
            if name not in roles:
                roles[name] = Role(project_id=pid, name=name, kind=kind, color="#335577")
                db.add(roles[name])
        db.flush()
        v = ScriptVersion(project_id=pid, number=number, status="approved", title="Möwenhausen")
        db.add(v)
        db.flush()
        ch = ScriptChapter(version_id=v.id, idx=0, title="Kapitel 1", stable_id="kap1")
        db.add(ch)
        db.flush()
        for i, (scene, role, text, direction) in enumerate(BLOCKS):
            db.add(
                ScriptBlock(
                    version_id=v.id,
                    chapter_id=ch.id,
                    stable_id=(stable or [f"blk{j}" for j in range(len(BLOCKS))])[i],
                    position=i,
                    scene_id=scene,
                    role_id=roles[role].id,
                    text=(texts or {}).get(i, text),
                    direction=direction,
                    pause_ms=400,
                )
            )
        return v.id


def _project(api: Any, kind: str = "radio_play", **extra: Any) -> str:
    return str(api.post("/api/projects", {"title": f"Testhörspiel {kind}", "kind": kind, **extra})["id"])


def _job(api: Any, job: dict[str, Any], status: str = "succeeded") -> dict[str, Any]:
    j = api.get(f"/api/jobs/{job['id']}")
    assert j["status"] == status, j
    return dict(j)


def _upload(
    api: Any, title: str = "Eigenes Klopfen", license_code: str = "own", freq: float = 330.0, **form: Any
) -> dict[str, Any]:
    return dict(
        api.req(
            "POST",
            "/api/sound/library/upload",
            data={"title": title, "license_code": license_code, "rights_confirmed": "true", **form},
            files={"file": ("klopfen.wav", _wav(0.6, freq), "audio/wav")},
        )
    )


# ---------------------------------------------------------------------------
def test_project_kind_defaults_and_options(api: Any) -> None:
    book = _project(api, "audiobook")
    s = api.get(f"/api/projects/{book}/sound")
    assert s["project_kind"] == "audiobook" and s["settings"]["enabled"] is False
    steps = api.get(f"/api/projects/{book}")["steps"]
    assert len(steps) == 7 and steps[5]["status"] == "optional"
    radio = _project(api, "radio_play", sound={"use_music": True})
    s = api.get(f"/api/projects/{radio}/sound")["settings"]
    assert s["enabled"] and s["auto_plan"] and s["auto_search"] and s["use_music"]
    assert s["online_consent_at"] is None, "Online-Zugriff nie automatisch freigegeben"
    api.patch(f"/api/projects/{book}", {"kind": "radio_play"})
    assert api.get(f"/api/projects/{book}/sound")["settings"]["enabled"] is True


def test_analysis_protects_manual_and_discarded_events(api: Any) -> None:
    pid = _project(api)
    vid = _script(pid)
    job = api.post(f"/api/projects/{pid}/sound/analyze", {"version_id": vid, "method": "directions"})
    res = _job(api, job)["result"]
    plan = api.get(f"/api/sound/plans/{res['plan_id']}")
    by_q = {e["query_en"]: e for e in plan["events"]}
    assert {"door creak", "footsteps", "door knock"} <= set(by_q), list(by_q)
    assert all(e["origin"] == "rule" for e in plan["events"])
    api.patch(f"/api/sound/events/{by_q['door creak']['id']}", {"gain_db": -2.5, "pan": 0.5})
    api.req("DELETE", f"/api/sound/events/{by_q['footsteps']['id']}")
    job = api.post(
        f"/api/projects/{pid}/sound/analyze",
        {"version_id": vid, "method": "directions", "only_missing": False},
    )
    _job(api, job)
    plan = api.get(f"/api/sound/plans/{res['plan_id']}")
    door = [e for e in plan["events"] if e["query_en"] == "door creak"]
    assert len(door) == 1 and door[0]["gain_db"] == -2.5 and door[0]["manual"], door
    steps = [e for e in plan["events"] if e["query_en"] == "footsteps"]
    assert [e["state"] for e in steps] == ["discarded"], "Verworfenes wird nicht erneut vorgeschlagen"


def test_approval_stale_and_production_gate(api: Any) -> None:
    pid = _project(api)
    vid = _script(pid, stable=[f"a{i}" for i in range(len(BLOCKS))])
    plan_id = _job(
        api, api.post(f"/api/projects/{pid}/sound/analyze", {"version_id": vid, "method": "directions"})
    )["result"]["plan_id"]
    own = _upload(api)
    plan = api.get(f"/api/sound/plans/{plan_id}")
    knock = next(e for e in plan["events"] if e["query_en"] == "door knock")
    api.post(f"/api/sound/events/{knock['id']}/assign", {"asset_id": own["id"]})
    probs = api.get(f"/api/sound/plans/{plan_id}/problems")
    assert probs["blocking"] == [] and probs["unresolved"]
    r = api.post(f"/api/sound/plans/{plan_id}/approve", {}, expect=409)
    assert "optionale" in r["message"] or "Ereignis" in r["message"]
    assert api.post(f"/api/sound/plans/{plan_id}/approve", {"skip_unresolved": True})["status"] == "approved"
    from hoerwerk.models import Project
    from hoerwerk.sound import plans as sp

    with session_scope() as db:
        project = db.get(Project, pid)
        v = db.get(ScriptVersion, vid)
        assert project is not None and v is not None
        snap = sp.production_sound(db, project, v, skip=False)
        assert snap is not None and any(e["asset_id"] == own["id"] for e in snap["events"])
        assert sp.production_sound(db, project, v, skip=True) is None, "ausdrücklich ohne Soundstudio"
    # Bearbeiten hebt die Freigabe auf
    api.patch(f"/api/sound/events/{knock['id']}", {"gain_db": -4.0})
    assert api.get(f"/api/sound/plans/{plan_id}")["status"] == "draft"
    # Neue Skriptfassung mit geändertem Block → Ereignis veraltet → Freigabe gesperrt
    vid2 = _script(
        pid, number=2, texts={4: "Endlich bist du da."}, stable=[f"a{i}" for i in range(len(BLOCKS))]
    )
    p2 = api.post(f"/api/projects/{pid}/sound/plan", {"version_id": vid2})
    assert p2["id"] != plan_id and p2["stale"] >= 1
    stale = [e for e in p2["events"] if e["stale"]]
    assert {e["query_en"] for e in stale} == {"door knock"}
    api.post(f"/api/sound/plans/{p2['id']}/approve", {"skip_unresolved": True}, expect=409)
    # Neu verankern behebt die Veraltung
    api.patch(f"/api/sound/events/{stale[0]['id']}", {"block_sid": "a4"})
    assert api.post(f"/api/sound/plans/{p2['id']}/approve", {"skip_unresolved": True})["status"] == "approved"


def test_license_policy_and_confirmation(api: Any) -> None:
    pid = _project(api)
    api.put(f"/api/projects/{pid}/sound/settings", {"commercial_use": True, "allow_nc": True})
    s = api.get(f"/api/projects/{pid}/sound")["settings"]
    assert s["commercial_use"] and s["allow_nc"] is False, "NC bei kommerzieller Nutzung nie zulässig"
    vid = _script(pid, stable=[f"l{i}" for i in range(len(BLOCKS))])
    plan_id = _job(
        api, api.post(f"/api/projects/{pid}/sound/analyze", {"version_id": vid, "method": "directions"})
    )["result"]["plan_id"]
    ev = api.get(f"/api/sound/plans/{plan_id}")["events"][0]
    nc = _upload(api, "NC-Geräusch", "by-nc", freq=410.0, author="Testperson")
    r = api.post(f"/api/sound/events/{ev['id']}/assign", {"asset_id": nc["id"]}, expect=409)
    assert "Lizenz" in r["message"]
    other = _upload(api, "Andere Lizenz", "other", freq=520.0)
    assert other["license_confirmed"], "„andere“ wird beim Hochladen ausdrücklich bestätigt"
    api.post(f"/api/sound/events/{ev['id']}/assign", {"asset_id": other["id"]})
    api.patch(f"/api/sound/library/{other['id']}", {"confirm_license": False})
    probs = api.get(f"/api/sound/plans/{plan_id}/problems")
    assert any(p["kind"] == "license" for p in probs["blocking"])
    r = api.req(
        "POST",
        "/api/sound/library/upload",
        expect=(400, 422),
        data={"title": "x", "license_code": "unknown", "rights_confirmed": "true"},
        files={"file": ("x.wav", _wav(), "audio/wav")},
    )


def test_online_requires_global_account_and_project_release(
    api: Any, app: Any, fake_sound: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOERWERK_SOUND_KEY_FREESOUND", "test-freesound-key")
    admin_pid = _project(api)
    st = api.get(f"/api/projects/{admin_pid}/sound")["online"]
    assert not st["allowed"] and "Nur lokal" in st["reason"]
    api.put(
        "/api/sound/config",
        {"mode": "hybrid", "freesound": {"enabled": True}, "openverse": {"enabled": True}},
    )
    st = api.get(f"/api/projects/{admin_pid}/sound")["online"]
    assert not st["allowed"] and "Projekt" in st["reason"]
    api.post(f"/api/projects/{admin_pid}/sound/online-consent", {"confirm": True})
    assert api.get(f"/api/projects/{admin_pid}/sound")["online"]["allowed"]

    u = create_user(api.client, api.headers, "klangnutzer")
    uc, uh = user_client(app, "klangnutzer")
    r = uc.post("/api/projects", json={"title": "Eigenes Hörspiel", "kind": "radio_play"}, headers=uh)
    upid = r.json()["id"]
    r = uc.post(f"/api/projects/{upid}/sound/online-consent", json={"confirm": True}, headers=uh)
    assert r.status_code == 403 and "Berechtigung" in r.json()["hint"]
    r = uc.post(
        "/api/sound/search", json={"project_id": upid, "query_en": "door creak", "online": True}, headers=uh
    )
    assert r.status_code == 200 and not r.json()["online"]["allowed"]
    assert uc.get(f"/api/projects/{admin_pid}/sound").status_code == 404, "privates Projekt anderer Konten"
    api.patch(f"/api/users/{u['id']}", {"allow_online_sound": True})
    r = uc.post(f"/api/projects/{upid}/sound/online-consent", json={"confirm": True}, headers=uh)
    assert r.status_code == 200 and r.json()["allowed"]
    r = uc.post(
        "/api/sound/search", json={"project_id": upid, "query_en": "door creak", "online": True}, headers=uh
    )
    body = r.json()
    assert body["used_provider"] == "freesound" and body["candidates"], body["log"]
    assert all("preview_url" not in c for c in body["candidates"])
    # Widerruf greift sofort
    uc.delete(f"/api/projects/{upid}/sound/online-consent", headers=uh)
    r = uc.get(f"/api/sound/preview/freesound/{body['candidates'][0]['item_id']}?project_id={upid}")
    assert r.status_code == 403

    # Globale Offline-Konfiguration sperrt zuverlässig – auch bei Freigaben
    monkeypatch.setenv("HOERWERK_SOUND_OFFLINE", "true")
    get_settings.cache_clear()
    st = api.get(f"/api/projects/{admin_pid}/sound")["online"]
    assert not st["allowed"] and st["offline"]
    assert api.post("/api/sound/providers/freesound/test", expect=409)
    r = api.post("/api/sound/search", {"project_id": admin_pid, "query_en": "door creak", "online": True})
    assert r["used_provider"] in (None, "local") and all(c["provider"] == "local" for c in r["candidates"])
    api.post(
        "/api/sound/import", {"project_id": admin_pid, "provider": "freesound", "item_id": "123"}, expect=403
    )


def test_secrets_never_leave_server(api: Any, app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    value = "fs-geheimer-testwert-9a7b"
    out = api.put("/api/sound/secrets/freesound", {"value": value})
    assert out["freesound"]["key_source"] == "verschluesselt"
    assert value not in str(out) and value not in api.get("/api/sound/config").__repr__()
    with session_scope() as db:
        row = db.get(SoundSecret, "freesound")
        assert row is not None and value.encode() not in row.ciphertext
    create_user(api.client, api.headers, "keinadmin")
    uc, uh = user_client(app, "keinadmin")
    assert uc.put("/api/sound/secrets/freesound", json={"value": "x" * 20}, headers=uh).status_code == 403
    assert value not in uc.get("/api/sound/config").text
    api.req("DELETE", "/api/sound/secrets/freesound")
    assert api.get("/api/sound/config")["freesound"]["key_source"] is None
    monkeypatch.setenv("HOERWERK_SOUND_KEY_FREESOUND", "aus-der-umgebung-123")
    assert api.get("/api/sound/config")["freesound"]["key_source"] == "umgebung"
    api.put("/api/sound/secrets/freesound", {"value": value}, expect=409)


def test_library_visibility_and_deletion(api: Any, app: Any) -> None:
    create_user(api.client, api.headers, "bibliothek-a")
    create_user(api.client, api.headers, "bibliothek-b")
    ac, ah = user_client(app, "bibliothek-a")
    bc, bh = user_client(app, "bibliothek-b")
    r = ac.post(
        "/api/sound/library/upload",
        data={"title": "Privates Rascheln", "license_code": "own", "rights_confirmed": "true"},
        files={"file": ("r.wav", _wav(0.5, 500.0), "audio/wav")},
        headers=ah,
    )
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    assert bc.get(f"/api/sound/library/{aid}").status_code == 404
    assert aid not in {i["id"] for i in bc.get("/api/sound/library").json()["items"]}
    assert bc.request("DELETE", f"/api/sound/library/{aid}", headers=bh).status_code == 404
    assert ac.patch(f"/api/sound/library/{aid}", json={"visibility": "shared"}, headers=ah).status_code == 200
    assert bc.get(f"/api/sound/library/{aid}").status_code == 200
    assert bc.request("DELETE", f"/api/sound/library/{aid}", headers=bh).status_code == 403, (
        "nur eigene löschen"
    )
    assert bc.get(f"/api/sound/library/{aid}/audio").status_code == 200
    assert ac.request("DELETE", f"/api/sound/library/{aid}", headers=ah).status_code == 200


def test_search_fallback_dedupe_and_import(
    api: Any, fake_sound: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hoerwerk.sound import licenses, ratelimit
    from hoerwerk.sound import search as ss
    from hoerwerk.sound.settings import OnlineState

    monkeypatch.setenv("HOERWERK_SOUND_KEY_FREESOUND", "test-freesound-key")
    online = OnlineState(True, "", ("freesound", "openverse"), "online")
    policy = licenses.Policy(commercial_use=False, allow_nc=False, allow_by_sa=True)

    def run(q: str) -> Any:
        with session_scope() as db:
            return ss.search_all(
                db,
                query_en=q,
                alternatives=[],
                event_type="effect",
                wanted_duration_s=1.5,
                policy=policy,
                online=online,
                user_id=None,
            )

    out = run("seagull call")
    assert out.used_provider == "freesound" and out.fallback_reason is None
    keys = [c.hit.dedupe_key for c in out.candidates]
    assert len(keys) == len(set(keys)), "Freesound-Eintrag über Openverse nicht doppelt"
    assert all(c.hit.license_code != "by-nc" for c in out.candidates)
    out = run("seagull call fsdown")
    assert out.used_provider == "openverse" and "Freesound" in (out.fallback_reason or ""), out.log
    out = run("thunder fsthrottle")
    assert any(e["status"] == "rate_limited" for e in out.log)
    assert ratelimit.cooling("freesound"), "Abkühlphase nach HTTP 429"
    from hoerwerk.redis_client import get_redis

    get_redis().delete("sound:cool:freesound")
    out = run("fsdown ovdown")
    assert all(c.hit.provider == "local" for c in out.candidates)

    # Import über den Auftrag: geprüft, dedupliziert, mit Herkunft
    pid = _project(api)
    api.put(
        "/api/sound/config",
        {"mode": "hybrid", "freesound": {"enabled": True}, "openverse": {"enabled": True}},
    )
    api.post(f"/api/projects/{pid}/sound/online-consent", {"confirm": True})
    hit = api.post("/api/sound/search", {"project_id": pid, "query_en": "door creak", "online": True})[
        "candidates"
    ][0]
    j1 = _job(
        api,
        api.post(
            "/api/sound/import", {"project_id": pid, "provider": hit["provider"], "item_id": hit["item_id"]}
        ),
    )
    j2 = _job(
        api,
        api.post(
            "/api/sound/import", {"project_id": pid, "provider": hit["provider"], "item_id": hit["item_id"]}
        ),
    )
    assert j1["result"]["asset_id"] == j2["result"]["asset_id"]
    asset = api.get(f"/api/sound/library/{j1['result']['asset_id']}")
    assert asset["provider"] == hit["provider"] and asset["license_code"] in ("cc0", "by")
    assert asset["source_url"].startswith("https://") and asset["sha256"]
    assert asset["quality"] in ("preview", "original")


def test_settings_change_resets_approval(api: Any) -> None:
    pid = _project(api)
    vid = _script(pid, stable=[f"r{i}" for i in range(len(BLOCKS))])
    plan_id = _job(
        api, api.post(f"/api/projects/{pid}/sound/analyze", {"version_id": vid, "method": "directions"})
    )["result"]["plan_id"]
    api.post(f"/api/sound/plans/{plan_id}/approve", {"skip_unresolved": True})
    api.put(f"/api/projects/{pid}/sound/settings", {"intensity": "cinematic"})
    assert api.get(f"/api/sound/plans/{plan_id}")["status"] == "approved", "Intensität ändert keine Freigabe"
    api.put(f"/api/projects/{pid}/sound/settings", {"allow_by_sa": False})
    assert api.get(f"/api/sound/plans/{plan_id}")["status"] == "draft", "Lizenzrichtlinie → erneut prüfen"
    with session_scope() as db:
        row = db.get(SoundSettings, pid)
        assert row is not None and row.allow_by_sa is False


def test_autopilot_searches_and_auto_assignments_need_confirmation(api: Any) -> None:
    """„Hörspiel automatisch vertonen“ sucht nach der Planung immer (hier nur lokal); in der Stufe
    „Automatisch“ übernommene Geräusche muss bei „vor Übernahme bestätigen“ ein Mensch bestätigen."""
    pid = _project(api, "audiobook")
    api.put(
        f"/api/projects/{pid}/sound/settings",
        {"enabled": True, "automation": "automatic", "auto_search": False, "require_confirmation": True},
    )
    vid = _script(pid, stable=[f"c{i}" for i in range(len(BLOCKS))])
    own = _upload(api, title="door knock", freq=470.0, tags="door, knock")
    r = api.post(f"/api/projects/{pid}/sound/autopilot", {"version_id": vid, "method": "directions"})
    assert r["stage"] == "analyze"
    plan_id = _job(api, r["job"])["result"]["plan_id"]
    plan = api.get(f"/api/sound/plans/{plan_id}")
    knock = next(e for e in plan["events"] if e["query_en"] == "door knock")
    assert knock["state"] == "assigned" and knock["library_asset_id"] == own["id"], knock
    assert knock["manual"] is False and knock["confirmed"] is False
    # Ohne automatische Online-Suche bleibt die Automatik lokal – auch bei Stufe „Automatisch“ ohne Freigabe
    summary = [x for x in knock["search_log"] if x["provider"] == "summary"][-1]
    assert summary["used"] == "local", knock["search_log"]
    probs = api.get(f"/api/sound/plans/{plan_id}/problems")
    assert [p["kind"] for p in probs["blocking"] if p["event_id"] == knock["id"]] == ["unconfirmed"]
    api.post(f"/api/sound/plans/{plan_id}/approve", {"skip_unresolved": True}, expect=409)
    auto = [e["id"] for e in api.get(f"/api/sound/plans/{plan_id}")["events"] if e["state"] == "assigned"]
    assert {p["event_id"] for p in probs["blocking"] if p["kind"] == "unconfirmed"} == set(auto)
    api.post(f"/api/sound/plans/{plan_id}/bulk", {"event_ids": auto, "action": "confirm"})
    probs = api.get(f"/api/sound/plans/{plan_id}/problems")
    assert not [p for p in probs["blocking"] if p["kind"] == "unconfirmed"], probs
    # Ohne Bestätigungspflicht genügt die automatische Übernahme
    api.post(f"/api/sound/plans/{plan_id}/bulk", {"event_ids": auto, "action": "unconfirm"})
    api.put(f"/api/projects/{pid}/sound/settings", {"require_confirmation": False})
    probs = api.get(f"/api/sound/plans/{plan_id}/problems")
    assert not [p for p in probs["blocking"] if p["kind"] == "unconfirmed"], probs


def test_autopilot_online_rule() -> None:
    from hoerwerk.sound.settings import autopilot_online

    s = SoundSettings(auto_search=False, automation="assisted")
    assert autopilot_online(s, True) is False, "ohne automatische Online-Suche nur lokal"
    s.auto_search = True
    assert autopilot_online(s, True) is True
    assert autopilot_online(s, False) is False, "nie ohne Freigabe"
    s.auto_search, s.automation = False, "automatic"
    assert autopilot_online(s, True) is True


def test_concurrent_plan_creation_yields_one_plan(api: Any) -> None:
    """Skriptfreigabe startet die automatische Planung im Worker, während die Oberfläche den Plan abruft:
    Beide legen gleichzeitig an – ohne Sperre doppelte Plannummer (500) oder zwei Pläne je Fassung."""
    import threading

    from hoerwerk.models import Project, SoundPlan
    from hoerwerk.sound import plans

    pid = _project(api)
    vid = _script(pid)
    result: dict[str, Any] = {}

    def second() -> None:
        try:
            with session_scope() as db2:
                p2 = db2.get(Project, pid)
                v2 = db2.get(ScriptVersion, vid)
                assert p2 is not None and v2 is not None
                result["id"] = plans.ensure_plan(db2, p2, v2).id
        except Exception as exc:  # pragma: no cover – Fehler im Thread sichtbar machen
            result["error"] = exc

    with session_scope() as db1:
        p1 = db1.get(Project, pid)
        v1 = db1.get(ScriptVersion, vid)
        assert p1 is not None and v1 is not None
        first = plans.ensure_plan(db1, p1, v1).id  # noch nicht festgeschrieben, Sperre gehalten
        t = threading.Thread(target=second)
        t.start()
        t.join(0.5)
        assert t.is_alive(), "Zweiter Vorgang muss auf die Sperre warten"
    t.join(10)
    assert "error" not in result, result.get("error")
    assert result["id"] == first
    with session_scope() as db:
        n = db.query(SoundPlan).filter_by(project_id=pid, script_version_id=vid).count()
    assert n == 1
