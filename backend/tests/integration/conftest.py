"""Integrationstests gegen echte PostgreSQL- und Redis-Instanzen (Aufträge laufen im Prozess)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]

if not os.environ.get("HOERWERK_TEST_DATABASE_URL"):
    pytest.skip(
        "HOERWERK_TEST_DATABASE_URL nicht gesetzt – Integrationstests übersprungen", allow_module_level=True
    )


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def fresh_db() -> Iterator[None]:
    """Leere Datenbank, Migrationen wie in Produktion (`python -m hoerwerk migrate`)."""
    from sqlalchemy import text

    from hoerwerk.db import get_engine
    from hoerwerk.redis_client import get_redis

    with get_engine().begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    get_redis().flushdb()
    from hoerwerk.__main__ import migrate

    migrate()
    yield


@pytest.fixture(scope="session")
def inline_jobs(fresh_db: None) -> Iterator[list[str]]:
    """Aufträge synchron im Testprozess ausführen."""
    from hoerwerk import jobs
    from hoerwerk.worker import tasks  # noqa: F401 – registriert Handler

    dispatched: list[str] = []

    def run(job_id: str, queue: str) -> None:
        dispatched.append(job_id)
        jobs.run_job(job_id)

    jobs.set_dispatcher(run)
    yield dispatched


@pytest.fixture(scope="session")
def app(inline_jobs: list[str]) -> Any:
    from hoerwerk.api.app import create_app
    from hoerwerk.db import session_scope
    from hoerwerk.security import bootstrap_admin

    with session_scope() as db:
        bootstrap_admin(db)
    return create_app(run_startup=False)


@pytest.fixture()
def client(app: Any) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    from hoerwerk import security
    from hoerwerk.redis_client import get_redis

    for k in get_redis().scan_iter("hoerwerk:login:*"):
        get_redis().delete(k)
    security._local.clear()
    with TestClient(app, base_url="http://testserver") as c:
        yield c


def login(c: Any, password: str | None = None) -> str:
    r = c.post(
        "/api/auth/login",
        json={"username": "admin", "password": password or os.environ["HOERWERK_ADMIN_PASSWORD"]},
    )
    assert r.status_code == 200, r.text
    return str(c.cookies.get("hoerwerk_csrf"))


@pytest.fixture()
def authed(client: Any) -> tuple[Any, dict[str, str]]:
    token = login(client)
    return client, {"X-CSRF-Token": token}


@pytest.fixture(scope="session")
def fake_ollama() -> Iterator[str]:
    port = _free_port()
    os.environ["FAKE_OLLAMA_PORT"] = str(port)
    spec = importlib.util.spec_from_file_location("fake_ollama", ROOT / "scripts" / "fake_ollama.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fake_ollama"] = mod
    spec.loader.exec_module(mod)
    from http.server import ThreadingHTTPServer

    srv = ThreadingHTTPServer(("127.0.0.1", port), mod.Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}"
    # Testmodus: Cloud-Adapter sprechen mit diesem Test-Server (fachlich weiterhin „extern“),
    # und das Ziel ist als lokaler Testdienst freigegeben.
    from hoerwerk.config import get_settings

    os.environ["HOERWERK_TEXTAI_TEST_CLOUD_BASE"] = url
    get_settings.cache_clear()
    yield url
    srv.shutdown()
    os.environ.pop("HOERWERK_TEXTAI_TEST_CLOUD_BASE", None)
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def _fake_sound_server() -> Iterator[str]:
    """Freesound-/Openverse-Testserver aus scripts/ im Testprozess (nur Standardbibliothek)."""
    port = _free_port()
    spec = importlib.util.spec_from_file_location(
        "fake_sound_providers", ROOT / "scripts" / "fake_sound_providers.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fake_sound_providers"] = mod
    spec.loader.exec_module(mod)
    from http.server import ThreadingHTTPServer

    srv = ThreadingHTTPServer(("127.0.0.1", port), mod.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()


@pytest.fixture()
def fake_sound(_fake_sound_server: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Leitet Geräuschanbieter nur für einen Test auf den Testserver um (Testmodus)."""
    from hoerwerk.config import get_settings

    monkeypatch.setenv("HOERWERK_SOUND_TEST_BASE", _fake_sound_server)
    get_settings.cache_clear()
    yield _fake_sound_server
    monkeypatch.delenv("HOERWERK_SOUND_TEST_BASE", raising=False)
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def test_audio(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if shutil.which("espeak-ng") is None:
        pytest.skip("espeak-ng fehlt – Testaudio kann nicht erzeugt werden")
    d = tmp_path_factory.mktemp("audio")
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "make_test_audio.py"), str(d)],
        check=True,
        capture_output=True,
    )
    return d


USER_PASSWORD = "start-passwort-123"
USER_PASSWORD_NEW = "eigenes-passwort-456"


def create_user(c: Any, headers: dict[str, str], name: str, **kw: Any) -> dict[str, Any]:
    """Legt als Administration ein Konto an (Standard: Passwortwechsel beim ersten Anmelden)."""
    r = c.post("/api/users", json={"username": name, "password": USER_PASSWORD, **kw}, headers=headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


def user_client(app: Any, name: str, *, change_password: bool = True) -> tuple[Any, dict[str, str]]:
    """Eigener Testclient (eigene Cookies) für ein weiteres Konto – angemeldet und einsatzbereit."""
    from fastapi.testclient import TestClient

    c = TestClient(app, base_url="http://testserver")
    r = c.post("/api/auth/login", json={"username": name, "password": USER_PASSWORD})
    assert r.status_code == 200, r.text
    h = {"X-CSRF-Token": str(c.cookies.get("hoerwerk_csrf"))}
    if change_password and r.json()["must_change_password"]:
        r = c.post("/api/auth/password", json={"current": USER_PASSWORD, "new": USER_PASSWORD_NEW}, headers=h)
        assert r.status_code == 200, r.text
        h = {"X-CSRF-Token": r.json()["csrf_token"]}
    return c, h


MASTER = "pytest-master-schluessel-0123456789abcdef"


@pytest.fixture()
def api(authed: tuple[Any, dict[str, str]], monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Kurzschreibweise für angemeldete Anfragen mit Statusprüfung."""
    from sqlalchemy import select

    from hoerwerk.config import get_settings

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
    from hoerwerk.db import session_scope
    from hoerwerk.models import AppSetting, SoundSecret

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
