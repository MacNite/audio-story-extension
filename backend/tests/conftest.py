"""Gemeinsame Testkonfiguration.

Unit-Tests laufen ohne Dienste. Integrationstests benötigen PostgreSQL und Redis und werden
übersprungen, wenn HOERWERK_TEST_DATABASE_URL nicht gesetzt ist.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="hoerwerk-test-"))
os.environ.setdefault("HOERWERK_TEST_MODE", "true")
os.environ.setdefault("HOERWERK_SECRET_KEY", "pytest-geheimnis-0123456789abcdefghijklmnop")
os.environ.setdefault("HOERWERK_ADMIN_PASSWORD", "pytest-passwort-123")
os.environ.setdefault("HOERWERK_DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("HOERWERK_MODELS_DIR", str(_TMP / "models"))
os.environ.setdefault(
    "HOERWERK_REDIS_URL", os.environ.get("HOERWERK_TEST_REDIS_URL", "redis://localhost:6379/9")
)
os.environ.setdefault(
    "HOERWERK_DATABASE_URL",
    os.environ.get("HOERWERK_TEST_DATABASE_URL", "postgresql+psycopg://nobody:none@localhost:1/none"),
)
os.environ.setdefault("HOERWERK_OLLAMA_URL", "http://127.0.0.1:9")  # absichtlich nicht erreichbar
os.environ["HOERWERK_WATCHDOG"] = "false"
(_TMP / "data").mkdir(parents=True, exist_ok=True)
(_TMP / "models").mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Kein Internet in Tests: Namensauflösung nur für lokale Adressen. Echte KI-Anbieter sind damit
# unerreichbar, selbst wenn ein Test versehentlich ohne kontrollierten Transport sendet.
# ---------------------------------------------------------------------------
import socket as _socket  # noqa: E402

_real_getaddrinfo = _socket.getaddrinfo
_LOCAL_NAMES = {"localhost", "127.0.0.1", "::1", "testserver", ""}


def _guarded_getaddrinfo(host, *args, **kwargs):  # type: ignore[no-untyped-def]
    h = host.decode() if isinstance(host, bytes) else (host or "")
    if h not in _LOCAL_NAMES and not h.startswith("127.") and not h.startswith("/"):
        raise OSError(f"Testumgebung: Namensauflösung für {h!r} gesperrt (kein Internet in Tests)")
    return _real_getaddrinfo(host, *args, **kwargs)


_socket.getaddrinfo = _guarded_getaddrinfo
