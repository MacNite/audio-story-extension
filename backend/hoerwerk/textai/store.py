"""Profile, Betriebsart, Aufgabenzuordnung und deren Auflösung je Projekt und Aufgabe.

Diese Funktionen greifen nie auf das Netz zu: Seitenaufrufe und Statusabfragen lösen damit keine (womöglich
kostenpflichtigen) Anfragen aus.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..errors import NotFound, UserFacingError
from ..models import (
    AppSetting,
    TextAIProfile,
    TextAIProjectPolicy,
    TextAISecret,
    TextAITaskSetting,
    utcnow,
)
from . import secrets as sec
from .adapters import Connection, make_adapter
from .adapters.base import Adapter
from .catalog import DATA_SCOPES, DEFAULT_TASK, TASKS
from .errors import ProviderError
from .netguard import Policy, resolve_policy, test_cloud_override
from .types import CLOUD_KINDS, KIND_LABEL

log = logging.getLogger(__name__)

SETTINGS_KEY = "textai"
DEFAULT_CONTEXT = {
    "ollama": 8192,
    "openai_compat": 8192,
    "openai": 32000,
    "anthropic": 32000,
    "gemini": 32000,
}
# Reserve für Denk-/Reasoning-Tokens, die bei manchen Cloud-Modellen das Ausgabebudget mitbenutzen
DEFAULT_REASONING_RESERVE = {"openai": 2048, "anthropic": 2048, "gemini": 2048}


# ---------------------------------------------------------------------------
# Betriebsart (globale Cloud-Sperre)
# ---------------------------------------------------------------------------
def global_settings(db: Session) -> dict[str, Any]:
    row = db.get(AppSetting, SETTINGS_KEY)
    val = dict(row.value) if row and isinstance(row.value, dict) else {}
    val.setdefault("mode", "local")
    return val


def set_global(db: Session, **changes: Any) -> dict[str, Any]:
    row = db.get(AppSetting, SETTINGS_KEY)
    val = global_settings(db)
    val.update(changes)
    if row is None:
        db.add(AppSetting(key=SETTINGS_KEY, value=val))
    else:
        row.value = val
        row.updated_at = utcnow()
    db.flush()
    return val


def external_allowed(db: Session) -> bool:
    return global_settings(db).get("mode") in ("hybrid", "external")


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------
def profile_policy(p: TextAIProfile) -> Policy:
    return resolve_policy(p.kind, p.base_url, legacy_confirmed=p.target_confirmed_at is not None)


def profile_locality(p: TextAIProfile) -> str:
    try:
        pol = profile_policy(p)
    except ProviderError:
        return "external"
    if pol.legacy_confirmed:
        return str((p.options or {}).get("locality") or "external")
    return pol.locality


def profile_target(p: TextAIProfile) -> tuple[str, str] | None:
    """(Host:Port, Fingerabdruck) oder None, wenn das Ziel nicht erlaubt ist."""
    try:
        pol = profile_policy(p)
    except ProviderError:
        return None
    return pol.target.hostport, pol.target.fingerprint


def key_status(db: Session, p: TextAIProfile) -> dict[str, Any]:
    """Status und Herkunft des Schlüssels – nie der Schlüssel selbst."""
    needs = p.kind in CLOUD_KINDS
    tgt = profile_target(p)
    if p.key_source == "slot":
        ok = bool(p.secret_slot and sec.read_slot(p.secret_slot))
        bound = (p.options or {}).get("key_target_fp") == (tgt[1] if tgt else None)
        state = "ok" if ok and bound else ("ziel_geaendert" if ok else "fehlt")
        return {"source": "slot", "slot": p.secret_slot, "state": state, "required": needs}
    if p.key_source == "stored":
        row = db.get(TextAISecret, p.id)
        if row is None:
            return {"source": "stored", "state": "fehlt", "required": needs}
        mk = sec.master_keys()
        if mk.by_id(row.key_id) is None:
            return {"source": "stored", "state": "gesperrt", "required": needs}
        if tgt is None or row.target_fp != tgt[1]:
            return {"source": "stored", "state": "ziel_geaendert", "required": needs}
        return {"source": "stored", "state": "ok", "required": needs}
    return {"source": "none", "state": "keiner", "required": needs}


def load_key(db: Session, p: TextAIProfile, policy: Policy) -> str | None:
    if p.key_source == "slot":
        if (p.options or {}).get("key_target_fp") != policy.target.fingerprint:
            raise ProviderError(
                "key_missing",
                "Der Schlüssel gehört zu einem früheren Ziel dieser Verbindung.",
                "Schlüssel für das neue Ziel erneut zuordnen.",
                status_code=409,
            )
        return sec.read_slot(p.secret_slot or "")
    if p.key_source == "stored":
        row = db.get(TextAISecret, p.id)
        if row is None:
            return None
        try:
            return sec.decrypt_key(
                row.ciphertext, row.key_id, profile_id=p.id, target_fp=policy.target.fingerprint
            )
        except sec.SecretLocked as exc:
            raise ProviderError(
                "key_missing",
                f"Der gespeicherte Schlüssel ist gesperrt: {exc.reason}",
                "Master-Schlüssel prüfen (siehe Doku „Text-KI“) oder Schlüssel neu eingeben.",
                status_code=409,
            ) from exc
    return None


def profile_status(db: Session, p: TextAIProfile) -> tuple[bool, str | None]:
    """(nutzbar, Grund) – ohne Netzwerkzugriff."""
    if not p.enabled:
        return False, "Verbindung ist deaktiviert."
    try:
        pol = profile_policy(p)
    except ProviderError as exc:
        return False, exc.message
    if pol.legacy_confirmed and p.target_confirmed_at is None:
        return False, "Ziel muss bestätigt werden."
    ks = key_status(db, p)
    if ks["required"] and ks["state"] != "ok":
        return False, {
            "keiner": "Kein API-Schlüssel hinterlegt.",
            "fehlt": "Schlüssel nicht verfügbar.",
            "gesperrt": "Schlüssel gesperrt (Master-Schlüssel fehlt oder ist falsch).",
            "ziel_geaendert": "Schlüssel gehört zu einem früheren Ziel.",
        }.get(ks["state"], "Schlüssel fehlt.")
    if p.key_source != "none" and ks["state"] != "ok":
        return False, "Schlüssel nicht verfügbar."
    return True, None


def get_profile(db: Session, profile_id: str) -> TextAIProfile:
    p = db.get(TextAIProfile, profile_id)
    if p is None:
        raise NotFound("Verbindung")
    return p


def profile_to_dict(db: Session, p: TextAIProfile) -> dict[str, Any]:
    tgt = profile_target(p)
    ok, reason = profile_status(db, p)
    return {
        "id": p.id,
        "name": p.name,
        "kind": p.kind,
        "kind_label": KIND_LABEL.get(p.kind, p.kind),
        "base_url": p.base_url if p.kind not in CLOUD_KINDS else None,
        "target": tgt[0] if tgt else None,
        "target_allowed": tgt is not None,
        "test_redirect": bool(test_cloud_override(p.kind)),
        "locality": profile_locality(p),
        "default_model": p.default_model,
        "context_tokens": p.context_tokens,
        "options": {k: v for k, v in (p.options or {}).items() if k not in ("key_target_fp",)},
        "enabled": p.enabled,
        "revision": p.revision,
        "key": key_status(db, p),
        "usable": ok,
        "unusable_reason": reason,
        "legacy": bool(p.legacy_key),
        "needs_target_confirmation": bool(p.legacy_key) and tgt is None and p.target_confirmed_at is None,
        "last_check": {
            "at": p.last_check_at.isoformat() if p.last_check_at else None,
            "ok": p.last_check_ok,
            "message": p.last_check_message,
        },
    }


def _transport_for(p: TextAIProfile) -> httpx.BaseTransport | None:
    """Nur für Tests ersetzbar (kontrollierter Transport)."""
    return None


def adapter_for(db: Session, p: TextAIProfile, *, require_key: bool = True) -> Adapter:
    pol = profile_policy(p)
    key = load_key(db, p, pol)
    if require_key and p.kind in CLOUD_KINDS and not key:
        raise ProviderError(
            "key_missing",
            f"{p.name}: Kein API-Schlüssel verfügbar.",
            "Schlüssel hinterlegen.",
            status_code=409,
        )
    s = get_settings()
    conn = Connection(
        kind=p.kind,
        policy=pol,
        api_key=key,
        options=dict(p.options or {}),
        transport=_transport_for(p),
        timeout=float(s.textai_timeout_seconds if p.kind != "ollama" else s.llm_timeout_seconds),
        label=p.name,
    )
    return make_adapter(conn)


def ensure_network_allowed(db: Session, p: TextAIProfile) -> None:
    """Im Modus „Nur lokal“ keine externen Anfragen – auch keine Modelllisten oder Verbindungstests."""
    if profile_locality(p) == "external" and not external_allowed(db):
        raise ProviderError(
            "not_allowed",
            "Betriebsart „Nur lokal“: Externe Anbieter werden nicht kontaktiert.",
            "Betriebsart oben auf „Hybrid“ oder „Text-KI extern“ stellen.",
            status_code=409,
        )


# ---------------------------------------------------------------------------
# Projektrichtlinie
# ---------------------------------------------------------------------------
def project_policy(db: Session, project_id: str) -> TextAIProjectPolicy:
    pol = db.get(TextAIProjectPolicy, project_id)
    if pol is None:
        pol = TextAIProjectPolicy(project_id=project_id, data_scope="local_only")
        db.add(pol)
        db.flush()
    return pol


def data_scope(db: Session, project_id: str) -> str:
    pol = db.get(TextAIProjectPolicy, project_id)
    return pol.data_scope if pol else "local_only"


# ---------------------------------------------------------------------------
# Auflösung
# ---------------------------------------------------------------------------
@dataclass
class Effective:
    task: str
    profile_id: str | None = None
    model: str | None = None
    origin: str = "keine"  # projekt|aufgabe|standard|keine
    model_origin: str = "keine"
    fallback_enabled: bool = False
    fallback_profile_id: str | None = None
    fallback_model: str | None = None
    locality: str | None = None
    kind: str | None = None
    profile_name: str | None = None
    revision: int | None = None
    target: str | None = None
    target_fp: str | None = None
    usable: bool = False
    blocked_reason: str | None = None
    blocked_remedy: str | None = None  # konkrete Abhilfe (siehe errors.REMEDY)
    overrides: dict[str, bool] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["label"] = TASKS[self.task].label if self.task in TASKS else self.task
        d["kind_label"] = KIND_LABEL.get(self.kind or "", self.kind)
        return d


def _rows(db: Session, project_id: str | None, task: str) -> list[tuple[str, TextAITaskSetting | None]]:
    def get(scope: str, t: str) -> TextAITaskSetting | None:
        return db.scalar(
            select(TextAITaskSetting).where(TextAITaskSetting.scope_key == scope, TextAITaskSetting.task == t)
        )

    out: list[tuple[str, TextAITaskSetting | None]] = []
    if project_id:
        out.append(("projekt", get(project_id, task)))
    out.append(("aufgabe", get("global", task)))
    out.append(("standard", get("global", DEFAULT_TASK)))
    return out


def effective(db: Session, project_id: str | None, task: str) -> Effective:
    rows = _rows(db, project_id, task)
    eff = Effective(task=task)
    model_cand: tuple[str, str] | None = None
    for i, (origin, row) in enumerate(rows):
        if row is None:
            continue
        if model_cand is None and row.model:
            model_cand = (row.model, origin)
        if row.profile_id and eff.profile_id is None:
            eff.profile_id, eff.origin = row.profile_id, origin
            if model_cand is None:
                # Modell auch aus allgemeineren Ebenen erben, solange diese dieselbe Verbindung meinen
                # (z. B. Aufgabe → Ollama ohne Modell, Standard → Ollama + qwen3.5:9b). Das Modell einer
                # anderen Verbindung passt nicht und wird nie übernommen.
                for later_origin, later in rows[i + 1 :]:
                    if later is None:
                        continue
                    if later.profile_id not in (None, row.profile_id):
                        break
                    if later.model:
                        model_cand = (later.model, later_origin)
                        break
            break
    fb_set = False
    for _origin, row in rows:
        if row is None:
            continue
        if not fb_set and row.fallback_enabled is not None:
            eff.fallback_enabled = bool(row.fallback_enabled)
            eff.fallback_profile_id = row.fallback_profile_id
            eff.fallback_model = row.fallback_model
            fb_set = True
    if project_id:
        prow = rows[0][1]
        eff.overrides = {
            "profile": bool(prow and prow.profile_id),
            "model": bool(prow and prow.model),
            "fallback": bool(prow and prow.fallback_enabled is not None),
        }
    p = db.get(TextAIProfile, eff.profile_id) if eff.profile_id else None
    if p is None:
        eff.profile_id = None
        eff.origin = "keine"
        eff.blocked_reason = "Keine Text-KI zugeordnet."
        eff.blocked_remedy = "verbindung_pruefen"
        return eff
    eff.model, eff.model_origin = model_cand if model_cand else (p.default_model, "verbindung")
    eff.kind, eff.profile_name, eff.revision = p.kind, p.name, p.revision
    eff.locality = profile_locality(p)
    tgt = profile_target(p)
    if tgt:
        eff.target, eff.target_fp = tgt
    ok, reason = profile_status(db, p)
    remedy: str | None = None
    if not ok:
        ks = key_status(db, p)
        key_problem = ks["state"] != "ok" and (ks["required"] or p.key_source != "none")
        remedy = "schluessel_ersetzen" if key_problem else "verbindung_pruefen"
    if ok and not eff.model:
        ok, reason, remedy = False, "Kein Modell gewählt.", "modell_wechseln"
    if ok and eff.locality == "external":
        if not external_allowed(db):
            ok, reason = False, "Betriebsart „Nur lokal“ – externe Übertragung gesperrt."
            remedy = "lokal_fortsetzen"
        elif project_id and DATA_SCOPES[data_scope(db, project_id)][0] < TASKS[task].level:
            ok, reason = False, "Der Datenumfang des Projekts erlaubt diese Übertragung nicht."
            remedy = "datenumfang_pruefen"
    eff.usable, eff.blocked_reason, eff.blocked_remedy = ok, reason, remedy
    return eff


def fallback_for(db: Session, eff: Effective) -> tuple[TextAIProfile, str] | None:
    """Ausdrücklich gewählter lokaler Ersatz – nie lokal→extern, nie zwischen Clouds."""
    if not eff.fallback_enabled or not eff.fallback_profile_id or eff.locality != "external":
        return None
    p = db.get(TextAIProfile, eff.fallback_profile_id)
    if p is None or profile_locality(p) != "local":
        return None
    ok, _ = profile_status(db, p)
    model = eff.fallback_model or p.default_model
    return (p, model) if ok and model else None


def check_model_name(p: TextAIProfile | None, model: str | None) -> None:
    """Ollama-Cloud-Modelle sind gesperrt (Hörwerk nutzt Ollama nur lokal)."""
    from ..engines.llm_ollama import is_cloud_model_name

    if p is not None and p.kind == "ollama" and model and is_cloud_model_name(model):
        raise UserFacingError(
            "Ollama-Cloud-Modelle sind gesperrt – Hörwerk nutzt Ollama nur lokal.",
            "Ein lokal installiertes Modell wählen.",
            400,
        )


def upsert_task_setting(db: Session, scope_key: str, task: str, values: dict[str, Any]) -> TextAITaskSetting:
    if task != DEFAULT_TASK and task not in TASKS:
        raise UserFacingError("Unbekannte Aufgabe.")
    row = db.scalar(
        select(TextAITaskSetting).where(
            TextAITaskSetting.scope_key == scope_key, TextAITaskSetting.task == task
        )
    )
    if row is None:
        row = TextAITaskSetting(
            scope_key=scope_key, task=task, project_id=None if scope_key == "global" else scope_key
        )
        db.add(row)
    for k in ("profile_id", "model", "fallback_enabled", "fallback_profile_id", "fallback_model"):
        if k in values:
            v = values[k]
            if k == "fallback_enabled":
                setattr(row, k, None if v is None else bool(v))
            else:
                setattr(row, k, v or None)
    for pid_key in ("profile_id", "fallback_profile_id"):
        pid = getattr(row, pid_key)
        if pid and db.get(TextAIProfile, pid) is None:
            raise NotFound("Verbindung")
    chosen = db.get(TextAIProfile, row.profile_id) if row.profile_id else None
    if chosen is not None and profile_locality(chosen) == "external" and not external_allowed(db):
        raise UserFacingError(
            "Betriebsart „Nur lokal“: Externe Verbindungen können keiner Aufgabe zugeordnet werden.",
            "Oben die Betriebsart auf „Hybrid“ oder „Text-KI extern“ stellen.",
            409,
        )
    check_model_name(chosen, row.model)
    if row.fallback_profile_id:
        check_model_name(db.get(TextAIProfile, row.fallback_profile_id), row.fallback_model)
    if row.fallback_enabled and row.fallback_profile_id:
        fp = db.get(TextAIProfile, row.fallback_profile_id)
        if fp is None or profile_locality(fp) != "local":
            raise UserFacingError(
                "Als Ersatz ist nur ein lokales Modell erlaubt.",
                "Eine lokale Verbindung (z. B. Ollama) als Ersatz wählen.",
            )
    row.updated_at = utcnow()
    db.flush()
    return row


def local_profiles(db: Session) -> list[TextAIProfile]:
    return [
        p
        for p in db.scalars(select(TextAIProfile).order_by(TextAIProfile.created_at))
        if profile_locality(p) == "local"
    ]
