"""Anmeldung, CSRF, Uploads, Auftragssteuerung, Wiederaufnahme, fehlendes Ollama."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from .conftest import login


def test_requires_login(client: Any) -> None:
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/public-status").json()["test_mode"] is True


def test_login_csrf_and_origin(client: Any) -> None:
    r = client.post("/api/auth/login", json={"username": "admin", "password": "falsch-falsch"})
    assert r.status_code == 401
    token = login(client)
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/projects", json={"title": "A"}).status_code == 403
    assert (
        client.post("/api/projects", json={"title": "A"}, headers={"X-CSRF-Token": "falsch"}).status_code
        == 403
    )
    bad_origin = {"X-CSRF-Token": token, "Origin": "https://angreifer.example"}
    assert client.post("/api/projects", json={"title": "A"}, headers=bad_origin).status_code == 403
    ok = client.post(
        "/api/projects", json={"title": "A"}, headers={"X-CSRF-Token": token, "Origin": "http://testserver"}
    )
    assert ok.status_code == 200
    # Hinter nginx: Host samt Port (z. B. TrueNAS-Port) muss zur Herkunft des Browsers passen
    proxied = {"X-CSRF-Token": token, "X-Forwarded-Host": "nas.local:30080"}
    with_port = client.post(
        "/api/projects", json={"title": "B"}, headers={**proxied, "Origin": "http://nas.local:30080"}
    )
    assert with_port.status_code == 200
    without_port = client.post(
        "/api/projects", json={"title": "B"}, headers={**proxied, "Origin": "http://nas.local"}
    )
    assert without_port.status_code == 403
    client.post("/api/auth/logout", headers={"X-CSRF-Token": token})
    assert client.get("/api/auth/me").status_code == 401


def test_login_rate_limit(client: Any) -> None:
    codes = [
        client.post("/api/auth/login", json={"username": "admin", "password": f"x{i}-falsch"}).status_code
        for i in range(12)
    ]
    assert codes[-1] == 429


def test_login_rate_limit_ignores_spoofed_forwarded_for(client: Any) -> None:
    """B02: Nur der von nginx angehängte letzte Eintrag zählt, frühere Einträge sind frei wählbar."""
    codes = [
        client.post(
            "/api/auth/login",
            json={"username": "admin", "password": f"x{i}-falsch"},
            headers={"X-Forwarded-For": f"203.0.113.{i}, 192.0.2.7"},
        ).status_code
        for i in range(12)
    ]
    assert codes[-1] == 429
    # Andere Clientadresse (letzter Eintrag) ist nicht betroffen
    other = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "y-falsch"},
        headers={"X-Forwarded-For": "192.0.2.8"},
    )
    assert other.status_code == 401


def test_login_rate_limit_without_valkey(client: Any, monkeypatch: Any) -> None:
    """B02: Fällt Valkey aus, bremst die lokale Zählung weiter."""
    from hoerwerk import security

    def broken() -> Any:
        raise ConnectionError("valkey weg")

    monkeypatch.setattr(security, "get_redis", broken)
    codes = [
        client.post("/api/auth/login", json={"username": "admin", "password": f"x{i}-falsch"}).status_code
        for i in range(12)
    ]
    assert codes[-1] == 429


def test_password_change_ends_other_sessions(app: Any, client: Any) -> None:
    """B01: Passwortwechsel beendet andere Sitzungen und stellt die eigene neu aus."""
    import os

    from fastapi.testclient import TestClient

    old_pw = os.environ["HOERWERK_ADMIN_PASSWORD"]
    new_pw = "ganz-neues-passwort-123"
    token_a = login(client)
    with TestClient(app, base_url="http://testserver") as other:
        login(other)
        assert other.get("/api/projects").status_code == 200
        r = client.post(
            "/api/auth/password", json={"current": old_pw, "new": new_pw}, headers={"X-CSRF-Token": token_a}
        )
        assert r.status_code == 200, r.text
        new_token = r.json()["csrf_token"]
        assert new_token and new_token != token_a
        assert client.cookies.get("hoerwerk_csrf") == new_token
        # Das andere Gerät ist abgemeldet, dieses bleibt angemeldet
        assert other.get("/api/projects").status_code == 401
        assert client.get("/api/projects").status_code == 200
        # Alte CSRF-Kennung gilt nicht mehr
        stale = client.post("/api/projects", json={"title": "X"}, headers={"X-CSRF-Token": token_a})
        assert stale.status_code == 403
    back = client.post(
        "/api/auth/password", json={"current": new_pw, "new": old_pw}, headers={"X-CSRF-Token": new_token}
    )
    assert back.status_code == 200, back.text


def test_security_headers_and_unknown_api(authed: tuple[Any, dict[str, str]]) -> None:
    c, _h = authed
    r = c.get("/api/gibt-es-nicht")
    assert r.status_code == 404 and r.json()["message"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"


def test_upload_protocol(authed: tuple[Any, dict[str, str]], test_audio: Any) -> None:
    c, h = authed
    pid = c.post("/api/projects", json={"title": "Upload"}, headers=h).json()["id"]
    data = (test_audio / "buch-b-nebel.mp3").read_bytes()
    up = c.post(
        f"/api/projects/{pid}/uploads", json={"filename": "../../etc/böse.mp3", "size": len(data)}, headers=h
    ).json()
    ch = {**h, "Content-Type": "application/offset+octet-stream"}
    assert (
        c.patch(f"/api/uploads/{up['id']}", content=data[:1000], headers={**ch, "Upload-Offset": "0"}).json()[
            "offset"
        ]
        == 1000
    )
    assert (
        c.patch(
            f"/api/uploads/{up['id']}", content=data[1000:2000], headers={**ch, "Upload-Offset": "0"}
        ).status_code
        == 409
    )
    assert c.post(f"/api/uploads/{up['id']}/complete", headers=h).status_code == 409  # unvollständig
    assert c.get(f"/api/uploads/{up['id']}").json()["offset"] == 1000
    c.patch(f"/api/uploads/{up['id']}", content=data[1000:], headers={**ch, "Upload-Offset": "1000"})
    src = c.post(f"/api/uploads/{up['id']}/complete", headers=h).json()
    assert src["status"] in ("uploaded", "analyzing", "ready")
    assert "/" not in src["display_name"] and ".." not in src["original_filename"]
    assert src["sha256"] and len(src["sha256"]) == 64
    # zu großer Upload wird vorab abgelehnt
    r = c.post(f"/api/projects/{pid}/uploads", json={"filename": "x.mp3", "size": 10**15}, headers=h)
    assert r.status_code in (400, 413, 422, 507)
    # falscher Dateityp
    r = c.post(f"/api/projects/{pid}/uploads", json={"filename": "x.exe", "size": 10}, headers=h)
    assert r.status_code in (400, 415, 422)


def test_job_dedupe_pause_resume_cancel(authed: tuple[Any, dict[str, str]], inline_jobs: list[str]) -> None:
    from hoerwerk import jobs
    from hoerwerk.db import session_scope

    c, h = authed
    pid = c.post("/api/projects", json={"title": "Jobs"}, headers=h).json()["id"]
    jobs.set_dispatcher(lambda job_id, q: inline_jobs.append(job_id))  # nicht ausführen
    try:
        with session_scope() as db:
            j1 = jobs.create_job(db, "benchmark", pid, {})
            j2 = jobs.create_job(db, "benchmark", pid, {})
            assert j1.id == j2.id  # Doppelstart verhindert
            jid = j1.id
        r = c.post(f"/api/jobs/{jid}/control", json={"action": "pause"}, headers=h).json()
        assert r["status"] == "paused"
        r = c.post(f"/api/jobs/{jid}/control", json={"action": "resume"}, headers=h).json()
        assert r["status"] == "queued" and inline_jobs[-1] == jid
        r = c.post(f"/api/jobs/{jid}/control", json={"action": "cancel"}, headers=h).json()
        assert r["status"] == "cancelled"
        assert c.post(f"/api/jobs/{jid}/control", json={"action": "pause"}, headers=h).status_code == 409
    finally:
        from hoerwerk.worker import tasks  # noqa: F401

        jobs.set_dispatcher(lambda job_id, q: jobs.run_job(job_id))


def test_recover_stale_jobs_requeues_and_limits(authed: tuple[Any, dict[str, str]]) -> None:
    from hoerwerk import jobs
    from hoerwerk.db import session_scope
    from hoerwerk.models import Job, utcnow

    c, h = authed
    pid = c.post("/api/projects", json={"title": "Wiederaufnahme"}, headers=h).json()["id"]
    sent: list[str] = []
    jobs.set_dispatcher(lambda job_id, q: sent.append(job_id))
    try:
        with session_scope() as db:
            j = jobs.create_job(db, "benchmark", pid, {}, dedupe="a")
            j.status, j.attempts, j.heartbeat_at = "running", 1, utcnow() - timedelta(hours=1)
            k = jobs.create_job(db, "benchmark", pid, {}, dedupe="b")
            k.status, k.attempts, k.heartbeat_at = "running", 99, utcnow() - timedelta(hours=1)
            jid, kid = j.id, k.id
        jobs.recover_stale_jobs()
        with session_scope() as db:
            assert db.get(Job, jid).status == "queued"
            assert jid in sent
            failed = db.get(Job, kid)
            assert failed.status == "failed" and failed.error_hint
    finally:
        jobs.set_dispatcher(lambda job_id, q: jobs.run_job(job_id))


def test_missing_ollama_is_reported(authed: tuple[Any, dict[str, str]]) -> None:
    c, h = authed
    r = c.post("/api/setup/ollama/test", json={"url": "http://127.0.0.1:9", "model": "qwen3:4b"}, headers=h)
    body = r.json()
    assert r.status_code in (200, 503)
    text = str(body).lower()
    assert "nicht erreichbar" in text or body.get("ok") is False


def test_setup_reports_models_and_test_mode(authed: tuple[Any, dict[str, str]]) -> None:
    c, _h = authed
    s = c.get("/api/setup").json()
    assert "models" in s and "ollama" in s
