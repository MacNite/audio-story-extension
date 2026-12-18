"""Übernahme der bisherigen Ollama-Einstellung beim Start (idempotent).

Priorität wie bisher: in der Einrichtung gespeicherte Werte (AppSetting „llm“) vor ``HOERWERK_OLLAMA_URL``,
``HOERWERK_LLM_MODEL``, ``HOERWERK_LLM_NUM_CTX`` und den Voreinstellungen. Es entsteht höchstens ein Profil
(``legacy_key`` ist eindeutig). Ein früher im Browser eingetragenes Ziel außerhalb der Freigabeliste
wird nicht automatisch vertraut: Das Profil bleibt gesperrt, bis die Administration das Ziel in der
Einrichtung bestätigt.
Ist ``HOERWERK_OLLAMA_URL`` leer und nichts gespeichert, entsteht kein Profil (Start ohne Ollama-Dienst).
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AppSetting, TextAIProfile, TextAITaskSetting
from .catalog import DEFAULT_TASK
from .errors import ProviderError
from .netguard import find_allowed, normalize_url
from .store import global_settings, set_global

log = logging.getLogger(__name__)
LEGACY_KEY = "ollama-llm"


def bootstrap(db: Session) -> TextAIProfile | None:
    if db.scalar(select(TextAIProfile).where(TextAIProfile.legacy_key == LEGACY_KEY)) is not None:
        return None
    if global_settings(db).get("bootstrapped"):
        return None  # Altprofil wurde bewusst gelöscht – nicht erneut anlegen
    s = get_settings()
    conf = {"url": s.ollama_url, "model": s.llm_model, "num_ctx": s.llm_num_ctx}
    stored = db.get(AppSetting, "llm")
    from_db = False
    if stored and isinstance(stored.value, dict):
        for k in conf:
            if stored.value.get(k):
                conf[k] = stored.value[k]
                from_db = from_db or k == "url"
    url = str(conf["url"] or "").strip()
    if not url:
        set_global(db, bootstrapped=True)
        db.commit()
        return None
    try:
        target = normalize_url(url)
    except ProviderError:
        target = None
    allowed = find_allowed(target) if target else None
    p = TextAIProfile(
        name="Ollama (bisher)",
        kind="ollama",
        base_url=target.base_url if target else url[:300],
        default_model=str(conf["model"] or ""),
        context_tokens=int(str(conf["num_ctx"] or 8192)),
        options={"migrated_from": "llm-setting" if from_db else "env"},
        legacy_key=LEGACY_KEY,
    )
    if allowed is None:
        log.warning("Bisheriges Ollama-Ziel ist nicht freigegeben – Bestätigung in der Einrichtung nötig")
    db.add(p)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return None
    # Bisheriges Verhalten: alle Text-Aufgaben nutzen dieses (lokale) Profil
    if (
        db.scalar(
            select(TextAITaskSetting).where(
                TextAITaskSetting.scope_key == "global", TextAITaskSetting.task == DEFAULT_TASK
            )
        )
        is None
    ):
        db.add(TextAITaskSetting(scope_key="global", task=DEFAULT_TASK, profile_id=p.id))
    set_global(db, bootstrapped=True)
    db.commit()
    return p


def run_bootstrap() -> None:
    from ..db import session_scope

    try:
        with session_scope() as db:
            bootstrap(db)
    except Exception as exc:  # Start der API nie wegen der Übernahme blockieren
        log.warning("Text-KI-Übernahme übersprungen: %s", type(exc).__name__)
