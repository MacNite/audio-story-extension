"""Systemstatus, Einrichtung (Modelle, Ollama), Einstellungen."""

from __future__ import annotations

import json
import logging
import shutil
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from .. import __version__, jobs, locks, storage
from ..config import get_settings
from ..engines import capabilities, test_mode
from ..engines.catalog import LLM_OPTIONS, PIPER_VOICES, catalog_status, models_dir_bytes
from ..engines.llm_ollama import current_ollama_settings
from ..errors import UserFacingError
from ..models import AppSetting, utcnow
from ..redis_client import get_redis
from ..serializers import job_to_dict
from .deps import DB, AdminDep, AuthDep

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
def _text_ai_readiness(db: Any) -> dict[str, Any]:
    """Bereitschaft der Text-KI je Aufgabe – ohne Netzwerkzugriff (keine Kosten, keine Cloud-Kontakte)."""
    from ..textai import store
    from ..textai.catalog import TASK_IDS

    tasks = [store.effective(db, None, t).to_dict() for t in TASK_IDS]
    return {"mode": store.global_settings(db).get("mode", "local"), "tasks": tasks}


def _local_ollama_health(db: Any) -> dict[str, Any]:
    """Prüft nur lokale Ollama-Verbindungen, die einer Aufgabe zugeordnet sind (lokales Netz)."""
    from ..textai import store
    from ..textai.catalog import TASK_IDS

    used = {
        e.profile_id
        for e in (store.effective(db, None, t) for t in TASK_IDS)
        if e.profile_id and e.kind == "ollama" and e.locality == "local"
    }
    if not used:
        return {"ok": None, "unused": True, "models": []}
    p = store.get_profile(db, sorted(used)[0])
    ok, reason = store.profile_status(db, p)
    model = store.effective(db, None, "chapter_notes").model or p.default_model
    base = {"profile_id": p.id, "profile_name": p.name, "url": p.base_url, "model": model}
    if not ok:
        return {
            **base,
            "ok": False,
            "error": reason,
            "hint": "Einrichtung → KI-Anbieter prüfen.",
            "models": [],
        }
    try:
        adapter = store.adapter_for(db, p)
        res = adapter.check()
        models = [m.id for m in adapter.list_models()] if res.ok else []
    except Exception as exc:
        return {
            **base,
            "ok": False,
            "error": getattr(exc, "message", "Ollama nicht erreichbar."),
            "hint": getattr(exc, "hint", None),
            "models": [],
        }
    if not res.ok:
        return {**base, "ok": False, "error": res.message, "hint": res.hint, "models": []}
    has = any(m in (model, f"{model}:latest") for m in models)
    return {
        **base,
        "ok": True,
        "version": res.version,
        "models": models,
        "model_installed": has,
        "hint": None if has else f"Das Modell {model} fehlt. Lade es in der Einrichtung.",
    }


@router.get("/setup")
def setup_overview(_: AuthDep, db: DB) -> dict[str, Any]:
    s = get_settings()
    workers = _workers()
    tts_caps = (workers.get("worker-tts") or {}).get("tts") or ([] if not s.test_mode else capabilities())
    health = _local_ollama_health(db)
    models = catalog_status()
    missing_required = [m["label"] for m in models if m["required"] and not m["installed"]]
    prereq = []
    warnings = []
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
    # Text-KI blockiert unabhängige Schritte nicht: nur Hinweis, betrifft nur die Text-KI-Aufgaben
    if health.get("ok") is False:
        warnings.append({"what": f"Text-KI (lokal): {health.get('error')}", "fix": health.get("hint") or ""})
    elif health.get("ok") and not health.get("model_installed"):
        warnings.append(
            {
                "what": f"Textmodell {health.get('model')} fehlt in Ollama",
                "fix": "KI-Anbieter → „Modell herunterladen“.",
            }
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
        "text_ai": _text_ai_readiness(db),
        "tts_engines": tts_caps,
        "piper_voices": _piper_voices(),
        "prerequisites": prereq,
        "warnings": warnings,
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
def download_models(body: DownloadIn, _: AdminDep, db: DB) -> list[dict[str, Any]]:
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


def _legacy_profile(db: Any, create: bool = False) -> Any:
    from ..models import TextAIProfile, TextAITaskSetting
    from ..textai.bootstrap import LEGACY_KEY
    from ..textai.catalog import DEFAULT_TASK

    p = db.scalar(select(TextAIProfile).where(TextAIProfile.legacy_key == LEGACY_KEY))
    if p is None and create:
        conf = current_ollama_settings()
        p = TextAIProfile(
            name="Ollama",
            kind="ollama",
            base_url=conf["url"],
            default_model=conf["model"],
            context_tokens=int(conf["num_ctx"]),
            legacy_key=LEGACY_KEY,
        )
        db.add(p)
        db.flush()
        if (
            db.scalar(
                select(TextAITaskSetting).where(
                    TextAITaskSetting.scope_key == "global", TextAITaskSetting.task == DEFAULT_TASK
                )
            )
            is None
        ):
            db.add(TextAITaskSetting(scope_key="global", task=DEFAULT_TASK, profile_id=p.id))
    return p


@router.post("/setup/ollama/test")
def ollama_test(body: OllamaIn, _: AdminDep, db: DB) -> dict[str, Any]:
    """Alter Pfad – nutzt dieselbe Zielprüfung wie die KI-Anbieter (nur freigegebene Ziele)."""
    from ..textai.adapters import Connection, make_adapter
    from ..textai.netguard import resolve_policy

    p = _legacy_profile(db)
    url = body.url or (p.base_url if p else current_ollama_settings()["url"])
    model = body.model or (p.default_model if p else current_ollama_settings()["model"])
    try:
        pol = resolve_policy(
            "ollama", url, legacy_confirmed=bool(p and p.target_confirmed_at and url == p.base_url)
        )
        adapter = make_adapter(Connection(kind="ollama", policy=pol, timeout=10, label="Ollama"))
        res = adapter.check()
        models = [m.id for m in adapter.list_models()] if res.ok else []
    except UserFacingError as exc:
        return {"ok": False, "url": url, "error": exc.message, "hint": exc.hint, "models": []}
    if not res.ok:
        return {"ok": False, "url": url, "error": res.message, "hint": res.hint, "models": []}
    has = any(m in (model, f"{model}:latest") for m in models)
    return {
        "ok": True,
        "url": url,
        "version": res.version,
        "models": models,
        "model": model,
        "model_installed": has,
        "hint": None if has else f"Das Modell {model} fehlt. Lade es in der Einrichtung.",
    }


@router.put("/setup/ollama")
def ollama_save(body: OllamaIn, _: AdminDep, db: DB) -> dict[str, Any]:
    """Alter Pfad – schreibt in das übernommene Ollama-Profil (gleiche Prüfungen wie die neue Einrichtung)."""
    from ..textai.netguard import resolve_policy

    p = _legacy_profile(db, create=True)
    if body.url:
        if not body.url.startswith(("http://", "https://")):
            raise UserFacingError("Die Ollama-URL muss mit http:// oder https:// beginnen.")
        pol = resolve_policy("ollama", body.url)  # nur freigegebene Ziele
        if pol.target.base_url != p.base_url:
            p.base_url = pol.target.base_url
            p.target_confirmed_at = None
            p.revision = (p.revision or 0) + 1
    if body.model:
        p.default_model = body.model
    if body.num_ctx and body.num_ctx != p.context_tokens:
        p.context_tokens = body.num_ctx
        p.revision = (p.revision or 0) + 1
    p.updated_at = utcnow()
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
def ollama_pull(body: OllamaIn, _: AdminDep, db: DB) -> dict[str, Any]:
    p = _legacy_profile(db)
    if p is None:
        raise UserFacingError("Keine Ollama-Verbindung eingerichtet.", "Einrichtung → KI-Anbieter.")
    model = body.model or p.default_model
    return job_to_dict(
        jobs.create_job(
            db, "ollama_pull", None, {"profile_id": p.id, "model": model}, dedupe=f"{p.id}:{model}"
        )
    )


@router.get("/tts/engines")
def tts_engines(_: AuthDep) -> list[dict[str, Any]]:
    s = get_settings()
    if s.test_mode:
        return capabilities()
    return ((_workers().get("worker-tts") or {}).get("tts")) or []
