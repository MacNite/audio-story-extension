"""Gesamter Datenfluss im Prozess (TestClient + Aufträge synchron) – gleiche Prüfungen wie der Stack-Test."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "e2e"))


def test_full_flow(client: Any, fake_ollama: str, test_audio: Path) -> None:
    import api_flow  # type: ignore[import-not-found]

    r = client.post(
        "/api/auth/login", json={"username": "admin", "password": os.environ["HOERWERK_ADMIN_PASSWORD"]}
    )
    assert r.status_code == 200
    token = client.cookies.get("hoerwerk_csrf")
    r = client.put(
        "/api/setup/ollama", json={"url": fake_ollama, "model": "qwen3:4b"}, headers={"X-CSRF-Token": token}
    )
    assert r.status_code == 200, r.text
    client.post("/api/auth/logout", headers={"X-CSRF-Token": token})
    client.cookies.clear()
    api_flow.PASSWORD = os.environ["HOERWERK_ADMIN_PASSWORD"]
    api_flow.AUDIO = test_audio
    api_flow.run(api_flow.Api(client))
    assert all(c["ok"] for c in api_flow.REPORT["checks"])
