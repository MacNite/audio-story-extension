"""Systemstatus, Einrichtung (Modelle, Ollama), Einstellungen."""

from __future__ import annotations

import json
import logging
import shutil
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import text

from .. import __version__, jobs, locks, storage
from ..config import get_settings
from ..engines import capabilities, test_mode
from ..engines.catalog import LLM_OPTIONS, PIPER_VOICES, catalog_status, models_dir_bytes
from ..engines.llm_ollama import OllamaClient, current_ollama_settings
from ..errors import UserFacingError
from ..models import AppSetting, utcnow
from ..redis_client import get_redis
from ..serializers import job_to_dict
from .deps import DB, AuthDep

router = APIRouter(prefix="/api", tags=["System"])
log = logging.getLogger(__name__)


@router.get("/health")
def health(db: DB) -> dict[str, Any]:
    """Healthcheck für Docker: Datenbank, Redis, Datenverzeichnis."""
    out: dict[str, Any] = {"status": "ok", "version": __version__}
    try:
        db.execute(text("SELECT 1"))
        out["database"] = "ok"
    except Exception:
        out["database"] = "fehler"
        out["status"] = "fehler"
    try:
        get_redis().ping()
        out["redis"] = "ok"
    except Exception:
        out["redis"] = "fehler"
        out["status"] = "fehler"
    out["data_dir_writable"] = storage.data_root().exists()
    return out


@router.get("/public-status")
def public_status() -> dict[str, Any]:
    """Ohne Anmeldung: nur, ob der Testmodus aktiv ist (für den Warnhinweis auf der Login-Seite)."""
    return {"test_mode": test_mode(), "version": __version__}


def _workers() -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        r = get_redis()
        for role in ("worker", "worker-asr", "worker-tts"):
            raw = r.get(f"hoerwerk:worker:{role}")
            out[role] = json.loads(raw) if raw else None
    except Exception as exc:
        log.warning("Worker-Status nicht lesbar: %s", type(exc).__name__)
    return out


@router.get("/system/status")
def status(_: AuthDep) -> dict[str, Any]:
    s = get_settings()
    workers = _workers()
    mismatch = [k for k, v in workers.items() if v and bool(v.get("test_mode")) != s.test_mode]
    try:
        heavy = locks.slots_in_use()
    except Exception:
        heavy = None
    return {
        "version": __version__,
        "test_mode": s.test_mode,
        "test_mode_mismatch": mismatch,
        "disk": storage.disk_status(),
        "workers": workers,
        "heavy_slots": {"in_use": heavy, "limit": s.max_heavy_jobs},
        "cpu_threads": s.cpu_threads,
        "ffmpeg": shutil.which("ffmpeg") is not None,
    }


# ---------------------------------------------------------------------------
# Einrichtung
# ---------------------------------------------------------------------------
@router.get("/setup")
def setup_overview(_: AuthDep) -> dict[str, Any]:
    s = get_settings()
    workers = _workers()
    tts_caps = (workers.get("worker-tts") or {}).get("tts") or ([] if not s.test_mode else capabilities())
    llm = OllamaClient()
    health = llm.health()
    models = catalog_status()
    missing_required = [m["label"] for m in models if m["required"] and not m["installed"]]
    prereq = []
    if not workers.get("worker-asr"):
        prereq.append(
            {
                "what": "Worker für Transkription/Sprecheranalyse antwortet nicht",
                "fix": "Container „worker-asr“ starten und Logs prüfen.",
            }
        )
    if not workers.get("worker-tts"):
        prereq.append(
            {
                "what": "Worker für Sprachsynthese antwortet nicht",
                "fix": "Container „worker-tts“ starten und Logs prüfen.",
            }
        )
    if not workers.get("worker"):
        prereq.append({"what": "Allgemeiner Worker antwortet nicht", "fix": "Container „worker“ starten."})
    if not health["ok"]:
        prereq.append({"what": health["error"], "fix": health["hint"]})
    elif not health.get("model_installed"):
        prereq.append(
            {"what": f"Textmodell {llm.model} fehlt in Ollama", "fix": "Unten „Ollama-Modell laden“."}
        )
    if missing_required and not s.test_mode:
        prereq.append(
            {
                "what": "Fehlende Modelle: " + ", ".join(missing_required),
                "fix": "Unten „Herunterladen“ wählen. Danach läuft die Verarbeitung offline.",
            }
        )
    return {
        "test_mode": s.test_mode,
        "models": models,
        "models_dir_bytes": models_dir_bytes(),
        "disk_models": storage.disk_status(s.models_dir) if s.models_dir.exists() else None,
        "ollama": {**health, "settings": current_ollama_settings(), "options": LLM_OPTIONS},
        "tts_engines": tts_caps,
        "piper_voices": _piper_voices(),
        "prerequisites": prereq,
        "ready": not prereq or s.test_mode,
    }


def _piper_voices() -> list[dict[str, Any]]:
    """Piper-Stimmen mit eigenem Installationsstatus (Datei und Konfiguration vorhanden)."""
    base = get_settings().piper_dir
    out = []
    for v in PIPER_VOICES:
        files = [base / f"{v['id']}{ext}" for ext in (".onnx", ".onnx.json")]
        out.append({**v, "installed": all(f.is_file() and f.stat().st_size > 0 for f in files)})
    return out


class DownloadIn(BaseModel):
    keys: list[str] = Field(min_length=1)
    piper_voice: str | None = None


@router.post("/setup/models/download")
def download_models(body: DownloadIn, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    specs = {m["key"]: m for m in catalog_status()}
    unknown = [k for k in body.keys if k not in specs]
    if unknown:
        raise UserFacingError("Unbekannte Modelle: " + ", ".join(unknown))
    voice = None
    if "tts-piper" in body.keys:
        voice = body.piper_voice or get_settings().piper_default_voice
        if voice not in {v["id"] for v in PIPER_VOICES}:
            raise UserFacingError("Unbekannte Piper-Stimme.", "Wähle eine Stimme aus der Liste.")
    out = []
    for worker in ("asr", "tts"):
        keys = sorted(k for k in body.keys if specs[k]["worker"] == worker)
        if keys:
            # Die Piper-Stimme gehört zum Auftrag: zwei verschiedene Stimmen sind zwei Aufträge
            dedupe = ",".join(keys) + (f"|piper:{voice}" if voice and "tts-piper" in keys else "")
            job = jobs.create_job(
                db,
                f"model_download_{worker}",
                None,
                {"keys": keys, "piper_voice": voice if "tts-piper" in keys else None},
                dedupe=dedupe,
            )
            out.append(job_to_dict(job))
    return out


class OllamaIn(BaseModel):
    url: str | None = Field(default=None, max_length=300)
    model: str | None = Field(default=None, max_length=120)
    num_ctx: int | None = Field(default=None, ge=2048, le=131072)


@router.post("/setup/ollama/test")
def ollama_test(body: OllamaIn, _: AuthDep) -> dict[str, Any]:
    conf = current_ollama_settings()
    client = OllamaClient(url=body.url or conf["url"], model=body.model or conf["model"])
    return client.health()


@router.put("/setup/ollama")
def ollama_save(body: OllamaIn, _: AuthDep, db: DB) -> dict[str, Any]:
    if body.url and not body.url.startswith(("http://", "https://")):
        raise UserFacingError("Die Ollama-URL muss mit http:// oder https:// beginnen.")
    row = db.get(AppSetting, "llm")
    value = dict(row.value) if row and isinstance(row.value, dict) else {}
    value.update({k: v for k, v in body.model_dump().items() if v})
    if row is None:
        db.add(AppSetting(key="llm", value=value))
    else:
        row.value = value
        row.updated_at = utcnow()
    return value


@router.post("/setup/ollama/pull")
def ollama_pull(body: OllamaIn, _: AuthDep, db: DB) -> dict[str, Any]:
    model = body.model or current_ollama_settings()["model"]
    return job_to_dict(jobs.create_job(db, "ollama_pull", None, {"model": model}, dedupe=model))


@router.get("/tts/engines")
def tts_engines(_: AuthDep) -> list[dict[str, Any]]:
    s = get_settings()
    if s.test_mode:
        return capabilities()
    return ((_workers().get("worker-tts") or {}).get("tts")) or []
