#!/usr/bin/env python3
"""Sicherung und Wiederherstellung gegen den laufenden Compose-Stack prüfen.

Ablauf: Projekt mit Cover anlegen → scripts/backup.sh → Projekt löschen → scripts/restore.sh --ja →
Projekt und Mediendatei sind wieder da.

Aufruf (aus backend/, Stack läuft mit Compose-Projekt „hoerwerk“):
  E2E_BASE_URL=http://127.0.0.1:8080 E2E_PASSWORD=... uv run python tests/e2e/backup_roundtrip.py
Benötigt Zugriff auf den Docker-Daemon (wie die Skripte selbst). Nur synthetische Testdaten.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
BASE = os.environ.get("E2E_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
USER = os.environ.get("E2E_USER", "admin")
PASSWORD = os.environ["E2E_PASSWORD"]
TITLE = "Sicherungstest"
# Kleines, gültiges PNG (1×1 Pixel) als Mediendatei im Datenverzeichnis
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e5273de40000000049454e44ae426082"
)


def check(name: str, cond: bool, detail: object = "") -> None:
    print(("✔ " if cond else "✘ ") + name + ("" if cond else f": {detail}"))
    if not cond:
        sys.exit(1)


def login() -> tuple[httpx.Client, str]:
    c = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
    r = c.post("/api/auth/login", json={"username": USER, "password": PASSWORD})
    r.raise_for_status()
    return c, c.cookies.get("hoerwerk_csrf") or ""


def wait_healthy(timeout: float = 180) -> None:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            r = httpx.get(f"{BASE}/api/health", timeout=5, trust_env=False)
            if r.status_code == 200 and r.json().get("status") == "ok":
                return
        except httpx.HTTPError:
            pass
        time.sleep(2)
    sys.exit("Stack nach der Wiederherstellung nicht gesund.")


def run(*args: str) -> None:
    subprocess.run(list(args), cwd=ROOT, check=True)


def main() -> None:
    c, csrf = login()
    h = {"X-CSRF-Token": csrf}
    p = c.post("/api/projects", json={"title": TITLE, "description": "Sicherung"}, headers=h).json()
    pid = p["id"]
    r = c.post(f"/api/projects/{pid}/cover", files={"file": ("cover.png", PNG, "image/png")}, headers=h)
    check("Cover hochgeladen", r.status_code == 200, r.text)
    check("Cover gespeichert", c.get(f"/api/projects/{pid}").json().get("has_cover") is True)
    cover = f"/api/media/projects/{pid}/cover"
    check("Cover abrufbar", c.get(cover).content == PNG)

    with tempfile.TemporaryDirectory() as tmp:
        run("scripts/backup.sh", tmp)
        dumps = sorted(Path(tmp).glob("hoerwerk-db-*.dump"))
        media = sorted(Path(tmp).glob("hoerwerk-medien-*.tar.gz"))
        sums = sorted(Path(tmp).glob("hoerwerk-*.sha256"))
        check("Sicherung erzeugt (Datenbank, Medien, Prüfsummen)", len(dumps) == len(media) == len(sums) == 1)

        r = c.delete(f"/api/projects/{pid}", headers=h)
        check("Projekt gelöscht", r.status_code == 200, r.text)
        check("Projekt fehlt", c.get(f"/api/projects/{pid}").status_code == 404)
        c.close()

        run("scripts/restore.sh", "--ja", str(dumps[0]), str(media[0]))

    wait_healthy()
    c, _ = login()
    r = c.get(f"/api/projects/{pid}")
    check("Projekt wiederhergestellt", r.status_code == 200 and r.json().get("title") == TITLE, r.text)
    img = c.get(cover)
    check("Mediendatei wiederhergestellt", img.status_code == 200 and img.content == PNG, img.status_code)
    c.close()
    print("Sicherung und Wiederherstellung bestanden.")


if __name__ == "__main__":
    main()
