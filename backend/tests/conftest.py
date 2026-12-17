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
