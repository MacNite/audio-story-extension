#!/usr/bin/env python3
"""Prüft über die laufende Anwendung, ob eine Ollama-Instanz erreichbar ist (ohne Modell-Download).

Aufruf: E2E_BASE_URL=http://127.0.0.1:8080 E2E_PASSWORD=... python tests/e2e/check_ollama.py http://ollama:11434

Erwartet: Verbindung ok. Ob das Modell installiert ist, wird nur ausgegeben (in CI fehlt es absichtlich).
Die gespeicherte Ollama-Einstellung der Anwendung wird dabei nicht verändert. Weicht die Adresse von
HOERWERK_OLLAMA_URL ab, muss sie in HOERWERK_TEXTAI_ALLOWED_TARGETS stehen (Test-Stack:
deploy/compose.test.yaml), sonst lehnt der Zielschutz sie ab.
"""

from __future__ import annotations

import os
import sys
import time

import httpx


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else "http://ollama:11434"
    base = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
    with httpx.Client(base_url=base, timeout=30, trust_env=False) as c:
        r = c.post(
            "/api/auth/login",
            json={"username": os.environ.get("E2E_USER", "admin"), "password": os.environ["E2E_PASSWORD"]},
        )
        r.raise_for_status()
        csrf = c.cookies.get("hoerwerk_csrf") or ""
        res: dict = {}
        for _ in range(20):
            res = c.post("/api/setup/ollama/test", json={"url": url}, headers={"X-CSRF-Token": csrf}).json()
            if res.get("ok"):
                break
            time.sleep(3)
    print(
        f"Ollama {url}: ok={res.get('ok')} version={res.get('version')} modell_installiert={res.get('model_installed')}"
    )
    if not res.get("ok"):
        sys.exit(f"Ollama nicht erreichbar: {res.get('error')} – {res.get('hint')}")
    missing = res.get("model_installed") is False and res.get("hint")
    print("Hinweis bei fehlendem Modell vorhanden:", bool(missing))


if __name__ == "__main__":
    main()
