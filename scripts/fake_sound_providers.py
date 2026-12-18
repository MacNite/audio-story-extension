#!/usr/bin/env python3
"""Lokaler Ersatz für Freesound und Openverse – NUR für automatisierte Tests (CI, Playwright).

Spricht die dokumentierten Formate der echten APIs, damit Hörwerks Anbieter-Adapter, Download-Schutz,
Lizenzprüfung, Ausweichlogik und Import vollständig getestet werden – ohne echte Schlüssel und ohne
Internet. Alle Audiodateien werden synthetisch erzeugt (Rauschen/Töne, WAV).

Pfade (Basis: ``HOERWERK_SOUND_TEST_BASE``, z. B. http://fake-sound:8099):
  Freesound  /freesound/apiv2/search/, /sounds/<id>/, /sounds/<id>/download/, /oauth2/access_token/
  Openverse  /openverse/v1/audio/, /audio/<uuid>/, /auth_tokens/token/, /rate_limit/
  Dateien    /files/<anbieter>/<name>.wav
  Ausfälle   Suchbegriffe mit „fsdown“/„fsthrottle“ (Freesound 503/429) bzw. „ovdown“ (Openverse 503)
  Steuerung  POST /_control {"freesound": "ok|down|rate_limited|empty|auth", "openverse": …}
             GET /_stats (Zähler je Pfad, empfangene Suchbegriffe und Parameternamen)

Umgebungsvariablen:
  FAKE_SOUND_PORT        (Standard 8099)
  FAKE_FREESOUND_KEY     erwarteter Test-Schlüssel (Standard test-freesound-key)
  FAKE_FREESOUND_MODE    Anfangszustand Freesound (Standard ok)
  FAKE_OPENVERSE_MODE    Anfangszustand Openverse (Standard ok)

Keine Abhängigkeiten außer der Python-Standardbibliothek. Es werden keine Inhalte geloggt.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import random
import re
import struct
import threading
import uuid
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

FREESOUND_KEY = os.environ.get("FAKE_FREESOUND_KEY", "test-freesound-key")
MODES = {
    "freesound": os.environ.get("FAKE_FREESOUND_MODE", "ok"),
    "openverse": os.environ.get("FAKE_OPENVERSE_MODE", "ok"),
}
VALID_MODES = ("ok", "down", "rate_limited", "empty", "auth")
_lock = threading.Lock()
PATHS: dict[str, int] = {}
QUERIES: dict[str, list[str]] = {"freesound": [], "openverse": []}
PARAM_NAMES: dict[str, set[str]] = {"freesound": set(), "openverse": set()}
ITEMS: dict[str, dict[str, Any]] = {}  # id → Grunddaten (für Metadaten-Abrufe)
OAUTH_TOKENS: set[str] = set()
OV_TOKENS: set[str] = set()

RATE = 22050
LONG_WORDS = ("rain", "wind", "waves", "sea", "ambience", "harbor", "room", "forest", "crowd", "music")
LICENSES_FS = [
    ("http://creativecommons.org/publicdomain/zero/1.0/", "cc0"),
    ("https://creativecommons.org/licenses/by/4.0/", "by"),
    ("http://creativecommons.org/licenses/by-nc/4.0/", "by-nc"),
]
LICENSES_OV = [("cc0", "1.0"), ("by", "4.0"), ("by-sa", "4.0")]


# ---------------------------------------------------------------------------
# Synthetisches Audio
# ---------------------------------------------------------------------------
def _seed(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)


def synth_wav(name: str, seconds: float) -> bytes:
    """Deterministisches Testgeräusch: Rauschen (Flächen) oder Tonimpulse (Einzelgeräusche)."""
    rnd = random.Random(_seed(name))
    n = max(1, int(RATE * seconds))
    noisy = any(w in name for w in LONG_WORDS)
    freq = 180 + (_seed(name) % 600)
    frames = bytearray()
    prev = 0.0
    for i in range(n):
        t = i / RATE
        if noisy:
            prev = 0.97 * prev + 0.03 * rnd.uniform(-1, 1)  # gefiltertes Rauschen
            v = prev * 3.0 * (0.8 + 0.2 * math.sin(2 * math.pi * 0.3 * t))
        else:
            env = math.exp(-6.0 * (t % 0.5))
            v = 0.6 * env * math.sin(2 * math.pi * freq * t) + 0.1 * rnd.uniform(-1, 1) * env
        frames += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 12000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    return buf.getvalue()


def _slug(q: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", q.lower()).strip("_")[:60] or "sound"


def _duration_for(query: str, lo: float | None, hi: float | None) -> float:
    d = 8.0 if any(w in query for w in LONG_WORDS) else 1.5
    if lo is not None:
        d = max(d, lo + 0.2)
    if hi is not None:
        d = min(d, max(0.3, hi - 0.1))
    return round(d, 2)


def _range(flt: str) -> tuple[float | None, float | None]:
    m = re.search(r"duration:\[([\d.*]+) TO ([\d.*]+)\]", flt or "")
    if not m:
        return None, None
    lo = None if m.group(1) == "*" else float(m.group(1))
    hi = None if m.group(2) == "*" else float(m.group(2))
    return lo, hi


# ---------------------------------------------------------------------------
# Freesound
# ---------------------------------------------------------------------------
def fs_item(sid: str, base: str) -> dict[str, Any]:
    it = ITEMS.get(f"fs:{sid}") or {"query": "test sound", "duration": 1.5, "lic": 0}
    q = it["query"]
    lic_url = LICENSES_FS[it["lic"]][0]
    return {
        "id": int(sid),
        "name": f"{q.title()} {sid[-3:]}",
        "tags": [*q.split(), "field-recording"] + (["loop"] if it["duration"] > 5 else []),
        "description": f"Synthetisches Testgeräusch: {q}",
        "username": "testaufnahme",
        "license": lic_url,
        "duration": it["duration"],
        "channels": 1,
        "samplerate": RATE,
        "type": "wav",
        "filesize": int(it["duration"] * RATE * 2) + 44,
        "previews": {
            "preview-hq-mp3": f"{base}/files/freesound/{sid}-{_slug(q)}.wav",
            "preview-lq-mp3": f"{base}/files/freesound/{sid}-{_slug(q)}.wav",
        },
        "url": f"https://freesound.org/people/testaufnahme/sounds/{sid}/",
        "avg_rating": 4.2,
        "num_ratings": 12,
        "num_downloads": 345,
        "is_explicit": False,
    }


def fs_search(params: dict[str, str], base: str) -> dict[str, Any]:
    q = (params.get("query") or "").strip().lower()
    lo, hi = _range(params.get("filter", ""))
    size = max(1, min(int(params.get("page_size") or 15), 50))
    results = []
    for i in range(min(3, size)):
        sid = str(100000 + (_seed(f"{q}:{i}") % 800000))
        ITEMS[f"fs:{sid}"] = {"query": q, "duration": _duration_for(q, lo, hi), "lic": i % 3}
        results.append(fs_item(sid, base))
    return {"count": len(results), "next": None, "previous": None, "results": results}


# ---------------------------------------------------------------------------
# Openverse
# ---------------------------------------------------------------------------
def ov_item(oid: str, base: str) -> dict[str, Any]:
    it = ITEMS.get(f"ov:{oid}") or {"query": "test sound", "duration": 1.5, "lic": 0, "fs": None}
    q = it["query"]
    code, ver = LICENSES_OV[it["lic"]]
    via_fs = it.get("fs")
    return {
        "id": oid,
        "title": f"{q.title()} (Openverse)",
        "foreign_landing_url": (
            f"https://freesound.org/people/testaufnahme/sounds/{via_fs}/"
            if via_fs
            else f"https://example.org/audio/{oid}"
        ),
        "url": f"{base}/files/openverse/{oid}-{_slug(q)}.wav",
        "creator": "Testarchiv",
        "creator_url": "https://example.org/testarchiv",
        "license": code,
        "license_version": ver,
        "license_url": f"https://creativecommons.org/licenses/{code}/{ver}/"
        if code != "cc0"
        else "https://creativecommons.org/publicdomain/zero/1.0/",
        "provider": "freesound" if via_fs else "wikimedia_audio",
        "source": "freesound" if via_fs else "wikimedia_audio",
        "category": "sound_effect",
        "filesize": int(it["duration"] * RATE * 2) + 44,
        "filetype": "wav",
        "tags": [{"name": w} for w in q.split()],
        "attribution": f"„{q}“ von Testarchiv",
        "duration": int(it["duration"] * 1000),
        "bit_rate": RATE * 16,
        "sample_rate": RATE,
        "mature": False,
    }


def ov_search(params: dict[str, str], base: str) -> dict[str, Any]:
    q = (params.get("q") or "").strip().lower()
    allowed = set((params.get("license") or "").split(",")) - {""}
    results = []
    for i in range(3):
        oid = str(uuid.UUID(hashlib.md5(f"ov:{q}:{i}".encode()).hexdigest()))  # noqa: S324 – nur Test-IDs
        fs_dup = str(100000 + (_seed(f"{q}:0") % 800000)) if i == 0 else None
        ITEMS[f"ov:{oid}"] = {
            "query": q,
            "duration": _duration_for(q, None, None),
            "lic": i % 3,
            "fs": fs_dup,
        }
        item = ov_item(oid, base)
        if allowed and item["license"] not in allowed:
            continue
        results.append(item)
    return {"result_count": len(results), "page_count": 1, "page_size": 20, "page": 1, "results": results}


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "FakeSound/1.0"

    def log_message(self, *_: Any) -> None:  # keine Inhalte loggen
        pass

    def _send(self, status: int, body: bytes, ctype: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj: Any, status: int = 200, headers: dict[str, str] | None = None) -> None:
        self._send(status, json.dumps(obj).encode(), "application/json", headers)

    def _base(self) -> str:
        return f"http://{self.headers.get('Host', '127.0.0.1')}"

    def _count(self, path: str) -> None:
        key = re.sub(r"/[0-9a-f-]{6,}/", "/<id>/", path)
        with _lock:
            PATHS[key] = PATHS.get(key, 0) + 1

    def _mode_response(self, provider: str) -> bool:
        mode = MODES.get(provider, "ok")
        if mode == "down":
            self._json({"detail": "Service unavailable"}, 503)
            return True
        if mode == "rate_limited":
            self._json({"detail": "Request was throttled."}, 429, {"Retry-After": "30"})
            return True
        if mode == "auth":
            self._json({"detail": "Invalid token."}, 401)
            return True
        return False

    def _fs_auth(self) -> bool:
        auth = self.headers.get("Authorization", "")
        if auth == f"Token {FREESOUND_KEY}":
            return True
        return auth.startswith("Bearer ") and auth[7:] in OAUTH_TOKENS

    def _record(self, provider: str, params: dict[str, str], query_key: str) -> None:
        with _lock:
            PARAM_NAMES[provider] |= set(params)
            if params.get(query_key):
                QUERIES[provider].append(params[query_key][:120])

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        path = parts.path
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self._count(path)
        base = self._base()
        if path == "/_stats":
            with _lock:
                self._json(
                    {
                        "paths": PATHS,
                        "queries": QUERIES,
                        "param_names": {k: sorted(v) for k, v in PARAM_NAMES.items()},
                        "modes": MODES,
                    }
                )
            return
        if path == "/":
            self._json({"ok": True, "service": "fake-sound-providers"})
            return
        if path.startswith("/files/"):
            m = re.match(r"^/files/(freesound|openverse)/([A-Za-z0-9_-]+)\.wav$", path)
            if not m:
                self._json({"detail": "Not found"}, 404)
                return
            name = m.group(2).replace("_", " ")
            secs = 8.0 if any(w in name for w in LONG_WORDS) else 1.5
            self._send(200, synth_wav(name, secs), "audio/wav")
            return
        if path.startswith("/freesound/apiv2/"):
            if self._mode_response("freesound"):
                return
            if not self._fs_auth():
                self._json({"detail": "Authentication credentials were not provided."}, 401)
                return
            sub = path[len("/freesound/apiv2") :]
            if sub == "/search/":
                self._record("freesound", params, "query")
                q = (params.get("query") or "").lower()
                if "fsdown" in q:  # gezielter Ausfall für Ausweichtests
                    self._json({"detail": "Service unavailable"}, 503)
                    return
                if "fsthrottle" in q:
                    self._json({"detail": "Request was throttled."}, 429, {"Retry-After": "5"})
                    return
                if MODES["freesound"] == "empty":
                    self._json({"count": 0, "next": None, "previous": None, "results": []})
                    return
                self._json(fs_search(params, base))
                return
            m = re.match(r"^/sounds/(\d{1,12})/$", sub)
            if m:
                self._json(fs_item(m.group(1), base))
                return
            m = re.match(r"^/sounds/(\d{1,12})/download/$", sub)
            if m:
                if not self.headers.get("Authorization", "").startswith("Bearer "):
                    self._json({"detail": "OAuth2 required"}, 401)
                    return
                it = ITEMS.get(f"fs:{m.group(1)}") or {"query": "test sound", "duration": 1.5}
                self._send(200, synth_wav(it["query"], it["duration"]), "audio/wav")
                return
            self._json({"detail": "Not found"}, 404)
            return
        if path.startswith("/openverse/v1/"):
            if self._mode_response("openverse"):
                return
            sub = path[len("/openverse/v1") :]
            auth = self.headers.get("Authorization", "")
            if auth and not (auth.startswith("Bearer ") and auth[7:] in OV_TOKENS):
                self._json({"detail": "Invalid token."}, 401)
                return
            if sub == "/audio/":
                self._record("openverse", params, "q")
                if "ovdown" in (params.get("q") or "").lower():
                    self._json({"detail": "Service unavailable"}, 503)
                    return
                if MODES["openverse"] == "empty":
                    self._json(
                        {"result_count": 0, "page_count": 0, "page_size": 20, "page": 1, "results": []}
                    )
                    return
                self._json(ov_search(params, base))
                return
            m = re.match(r"^/audio/([0-9a-f-]{36})/$", sub)
            if m:
                self._json(ov_item(m.group(1), base))
                return
            if sub == "/rate_limit/":
                self._json({"requests_this_minute": 0, "requests_today": 0, "rate_limit_model": "standard"})
                return
            self._json({"detail": "Not found"}, 404)
            return
        self._json({"detail": "Not found"}, 404)

    def _form(self) -> dict[str, str]:
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode() if n else ""
        if self.headers.get("Content-Type", "").startswith("application/json"):
            try:
                data = json.loads(raw or "{}")
                return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
            except ValueError:
                return {}
        return {k: v[0] for k, v in parse_qs(raw).items()}

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        self._count(path)
        form = self._form()
        if path == "/_control":
            with _lock:
                for prov in ("freesound", "openverse"):
                    if form.get(prov) in VALID_MODES:
                        MODES[prov] = form[prov]
                if form.get("reset") == "true":
                    PATHS.clear()
                    for v in QUERIES.values():
                        v.clear()
                    for s in PARAM_NAMES.values():
                        s.clear()
            self._json({"modes": MODES})
            return
        if path == "/freesound/apiv2/oauth2/access_token/":
            if self._mode_response("freesound"):
                return
            if form.get("grant_type") not in ("authorization_code", "refresh_token") or not form.get(
                "client_id"
            ):
                self._json({"error": "invalid_request"}, 400)
                return
            tok = uuid.uuid4().hex
            with _lock:
                OAUTH_TOKENS.add(tok)
            self._json({"access_token": tok, "refresh_token": uuid.uuid4().hex, "expires_in": 86399})
            return
        if path == "/openverse/v1/auth_tokens/token/":
            if self._mode_response("openverse"):
                return
            if form.get("grant_type") != "client_credentials" or not form.get("client_id"):
                self._json({"error": "invalid_request"}, 400)
                return
            tok = uuid.uuid4().hex
            with _lock:
                OV_TOKENS.add(tok)
            self._json({"access_token": tok, "token_type": "Bearer", "expires_in": 36000, "scope": "read"})
            return
        self._json({"detail": "Not found"}, 404)


def main() -> None:
    port = int(os.environ.get("FAKE_SOUND_PORT", "8099"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # noqa: S104 – nur im Test-Stack
    print(f"fake-sound-providers lauscht auf :{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
