"""Text-KI: Anbieter, Aufgabenzuordnung, Projekt-Einstellungen, Übertragungsvorschau, Freigaben, Verbrauch.

Keine dieser Leseanfragen kontaktiert einen Anbieter. Netzwerkzugriffe gibt es nur bei ausdrücklichen
Aktionen (Verbindung testen, Modelle abrufen, Schema-Test, Modell herunterladen) – im Modus „Nur lokal“
nie zu externen Zielen.
"""

from __future__ import annotations

import ipaddress
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import jobs
from ..access import require_manage, unguarded, visible_ids
from ..config import get_settings
from ..errors import Conflict, NotFound, UserFacingError
from ..models import (
    Job,
    SeriesBible,
    TextAIConsent,
    TextAIPrice,
    TextAIProfile,
    TextAIReleaseText,
    TextAISecret,
    TextAITaskSetting,
    TextAIUsage,
    utcnow,
)
from ..security import verify_password
from ..serializers import job_to_dict
from ..services import writing
from ..textai import costs, store
from ..textai import plan as ti_plan
from ..textai import secrets as sec
from ..textai.catalog import (
    CATEGORY_LABEL,
    DATA_SCOPES,
    DEFAULT_TASK,
    HYBRID_EXTERNAL_TASKS,
    HYBRID_LOCAL_TASKS,
    JOB_TASKS,
    MODES,
    TASK_IDS,
    TASKS,
    TEMPLATES,
)
from ..textai.errors import ProviderError
from ..textai.inputs import derived_release_bible, neutral_refs, release_bible
from ..textai.netguard import allowed_targets, ips_are_private, normalize_url, resolve_policy
from ..textai.probe import (
    SCHEMA_TEST_INPUT_TOKENS,
    SCHEMA_TEST_OUTPUT_TOKENS,
    SCHEMA_TEST_SYSTEM,
    SCHEMA_TEST_TEXT,
    SchemaProbe,
    validate_probe,
)
from ..textai.structured import TextClient
from ..textai.types import CLOUD_BASE_URL, CLOUD_KINDS, KIND_LABEL
from .deps import DB, AdminDep, AuthDep, get_project

router = APIRouter(prefix="/api", tags=["Text-KI"])

KINDS = ["ollama", "openai", "anthropic", "gemini", "openai_compat"]


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------
def _client_ip(request: Request) -> str:
    """Tatsächliche Gegenstelle. ``X-Forwarded-For`` zählt nur, wenn die direkte Gegenstelle ein interner
    Proxy ist (nginx im Compose-Netz); der letzte Eintrag stammt dann von nginx selbst."""
    peer = request.client.host if request.client else ""
    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if not (peer_ip.is_private or peer_ip.is_loopback):
        return peer
    fwd = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    return fwd[-1] if fwd else peer


def _is_https(request: Request) -> bool:
    proto = [p.strip() for p in request.headers.get("x-forwarded-proto", "").split(",") if p.strip()]
    return (
        request.url.scheme == "https"
        or (bool(proto) and proto[-1] == "https")
        or get_settings().cookie_secure
    )


def _is_loopback(request: Request) -> bool:
    try:
        return ipaddress.ip_address(_client_ip(request)).is_loopback
    except ValueError:
        return False


def key_entry_state(request: Request) -> dict[str, Any]:
    mk = sec.master_keys()
    if not mk.available:
        return {
            "allowed": False,
            "reason": mk.problem
            or "Kein Master-Schlüssel bereitgestellt – die Eingabe im Browser ist gesperrt. Secret-Dateien "
            "funktionieren weiterhin.",
        }
    if not (_is_https(request) or _is_loopback(request)):
        return {
            "allowed": False,
            "reason": "Schlüsseleingabe nur über HTTPS oder direkt am Server (Loopback).",
        }
    return {"allowed": True, "reason": None}


def _kind_info() -> list[dict[str, Any]]:
    from ..textai.adapters import adapter_class

    out = []
    for k in KINDS:
        caps = adapter_class(k).caps
        out.append(
            {
                "kind": k,
                "label": KIND_LABEL[k],
                "cloud": k in CLOUD_KINDS,
                "fixed_host": CLOUD_BASE_URL.get(k, "").split("/")[2] if k in CLOUD_KINDS else None,
                "needs_key": k in CLOUD_KINDS,
                "optional_key": k == "openai_compat",
                "base_url_editable": k not in CLOUD_KINDS,
                "model_download": caps.model_download,
                "capabilities": {
                    "model_list": caps.model_list,
                    "structured_output": caps.structured_output,
                    "json_mode": caps.json_mode,
                    "temperature": caps.temperature,
                    "seed": caps.seed,
                    "context_window_param": caps.context_window_param,
                },
                "notes": list(caps.notes),
            }
        )
    return out


def _global_tasks(db: Session) -> list[dict[str, Any]]:
    rows = {
        r.task: r
        for r in db.scalars(select(TextAITaskSetting).where(TextAITaskSetting.scope_key == "global"))
    }
    out = []
    for t in [DEFAULT_TASK, *TASK_IDS]:
        r = rows.get(t)
        eff = store.effective(db, None, t) if t != DEFAULT_TASK else None
        out.append(
            {
                "task": t,
                "label": TASKS[t].label if t in TASKS else "Standard für alle Aufgaben",
                "level": TASKS[t].level if t in TASKS else None,
                "profile_id": r.profile_id if r else None,
                "model": r.model if r else None,
                "fallback_enabled": r.fallback_enabled if r else None,
                "fallback_profile_id": r.fallback_profile_id if r else None,
                "fallback_model": r.fallback_model if r else None,
                "effective": eff.to_dict() if eff else None,
            }
        )
    return out


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["ollama", "openai", "anthropic", "gemini", "openai_compat"]
    base_url: str | None = Field(default=None, max_length=300)
    default_model: str = Field(default="", max_length=200)
    context_tokens: int = Field(default=0, ge=0, le=2_000_000)
    options: dict[str, Any] = Field(default_factory=dict)


class ProfilePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, max_length=300)
    default_model: str | None = Field(default=None, max_length=200)
    context_tokens: int | None = Field(default=None, ge=512, le=2_000_000)
    options: dict[str, Any] | None = None
    enabled: bool | None = None


ALLOWED_OPTIONS = {
    "send_temperature": bool,
    "send_seed": bool,
    "json_mode": str,
    "reasoning_reserve": int,
}


def _clean_options(opts: dict[str, Any], kind: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (opts or {}).items():
        typ = ALLOWED_OPTIONS.get(k)
        if typ is None or v is None:
            continue
        if typ is bool:
            out[k] = bool(v)
        elif typ is int:
            out[k] = max(0, min(int(v), 64000))
        elif k == "json_mode":
            if v not in ("schema", "json_object") or kind != "openai_compat":
                continue
            out[k] = v
    return out


def _validate_target(kind: str, base_url: str | None) -> str | None:
    if kind in CLOUD_KINDS:
        return None
    if not base_url:
        raise UserFacingError("Bitte die Adresse des Servers angeben.", "z. B. http://ollama:11434")
    pol = resolve_policy(kind, base_url)  # wirft bei nicht freigegebenen Zielen
    return pol.target.base_url


def _bump(p: TextAIProfile) -> None:
    p.revision = (p.revision or 0) + 1
    p.updated_at = utcnow()


# ---------------------------------------------------------------------------
# Übersicht und Betriebsart
# ---------------------------------------------------------------------------
@router.get("/textai")
def overview(request: Request, _: AuthDep, db: DB) -> dict[str, Any]:
    g = store.global_settings(db)
    s = get_settings()
    profiles = db.scalars(select(TextAIProfile).order_by(TextAIProfile.created_at)).all()
    return {
        "mode": g.get("mode", "local"),
        "modes": [{"id": k, "label": v} for k, v in MODES.items()],
        "profiles": [store.profile_to_dict(db, p) for p in profiles],
        "kinds": _kind_info(),
        "allowed_targets": [
            {"host": a.host, "port": a.port, "locality": a.locality, "origin": a.origin}
            for a in allowed_targets()
        ],
        "key_entry": key_entry_state(request),
        "slots": [{"name": x.name, "origin": x.origin} for x in sec.available_slots()],
        "tasks": _global_tasks(db),
        "templates": [{"id": k, "label": v} for k, v in TEMPLATES.items()],
        "data_scopes": [{"id": k, "label": v[1], "level": v[0]} for k, v in DATA_SCOPES.items()],
        "categories": CATEGORY_LABEL,
        "test_mode": s.test_mode,
        "test_cloud_redirect": bool(s.test_mode and s.textai_test_cloud_base),
    }


class ModeIn(BaseModel):
    mode: Literal["local", "hybrid", "external"]


@router.put("/textai/mode")
def set_mode(body: ModeIn, _: AdminDep, db: DB) -> dict[str, Any]:
    store.set_global(db, mode=body.mode)
    return {"mode": body.mode}


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------
@router.post("/textai/profiles")
def create_profile(body: ProfileIn, _: AdminDep, db: DB) -> dict[str, Any]:
    base = _validate_target(body.kind, body.base_url)
    p = TextAIProfile(
        name=body.name.strip(),
        kind=body.kind,
        base_url=base,
        default_model=body.default_model.strip(),
        context_tokens=body.context_tokens or store.DEFAULT_CONTEXT[body.kind],
        options=_clean_options(body.options, body.kind),
    )
    store.check_model_name(p, p.default_model)
    db.add(p)
    db.flush()
    return store.profile_to_dict(db, p)


@router.patch("/textai/profiles/{profile_id}")
def update_profile(profile_id: str, body: ProfilePatch, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    functional = False
    if body.name is not None:
        p.name = body.name.strip()
    if body.base_url is not None and p.kind not in CLOUD_KINDS:
        new_base = _validate_target(p.kind, body.base_url)
        if new_base != p.base_url:
            # Zielschutz: bisheriger Schlüssel geht nie automatisch an ein neues Ziel
            db.execute(delete(TextAISecret).where(TextAISecret.profile_id == p.id))
            if p.key_source != "none":
                p.key_source, p.secret_slot = "none", None
            p.base_url = new_base
            p.target_confirmed_at = None
            p.options = {k: v for k, v in (p.options or {}).items() if k not in ("key_target_fp", "locality")}
            functional = True
    if body.default_model is not None:
        store.check_model_name(p, body.default_model.strip())
        p.default_model = body.default_model.strip()
    if body.context_tokens is not None and body.context_tokens != p.context_tokens:
        p.context_tokens = body.context_tokens
        functional = True
    if body.options is not None:
        keep = {
            k: v for k, v in (p.options or {}).items() if k in ("key_target_fp", "locality", "migrated_from")
        }
        new = {**keep, **_clean_options(body.options, p.kind)}
        if new != p.options:
            p.options = new
            functional = True
    if body.enabled is not None and body.enabled != p.enabled:
        p.enabled = body.enabled
        functional = True
    if functional:
        _bump(p)
    p.updated_at = utcnow()
    db.flush()
    return store.profile_to_dict(db, p)


def _affected(db: Session, profile_id: str) -> dict[str, Any]:
    # Projektübergreifend (nur Administration): fremde private Projekte erscheinen nur als Anzahl
    visible = visible_ids(db)
    with unguarded(db):
        return _affected_all(db, profile_id, visible)


def _affected_all(db: Session, profile_id: str, visible: set[str] | None) -> dict[str, Any]:
    rows = db.scalars(
        select(TextAITaskSetting).where(
            (TextAITaskSetting.profile_id == profile_id)
            | (TextAITaskSetting.fallback_profile_id == profile_id)
        )
    ).all()
    from ..models import Project

    projects = {r.project_id for r in rows if r.project_id}
    active = db.scalars(select(Job).where(Job.status.in_(jobs.ACTIVE_JOB_STATES))).all()
    running = [
        j.id
        for j in active
        if any(
            (sel or {}).get("profile_id") == profile_id
            for sel in ((j.params or {}).get("_textai") or {}).get("selection", {}).values()
        )
    ]
    return {
        "global_tasks": [
            TASKS[r.task].label if r.task in TASKS else "Standard" for r in rows if r.scope_key == "global"
        ],
        "projects": [
            {"id": pid, "title": getattr(db.get(Project, pid), "title", pid)}
            for pid in projects
            if visible is None or pid in visible
        ],
        "hidden_projects": sum(1 for pid in projects if visible is not None and pid not in visible),
        "active_jobs": running,
    }


@router.get("/textai/profiles/{profile_id}/affected")
def affected(profile_id: str, _: AdminDep, db: DB) -> dict[str, Any]:
    store.get_profile(db, profile_id)
    return _affected(db, profile_id)


@router.delete("/textai/profiles/{profile_id}")
def delete_profile(profile_id: str, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    info = _affected(db, profile_id)
    # Keine automatische Umleitung: Zuordnungen werden geleert (Aufgaben zeigen „Keine Text-KI zugeordnet“)
    db.delete(p)
    db.flush()
    return {"ok": True, "affected": info}


@router.post("/textai/profiles/{profile_id}/test")
def test_profile(profile_id: str, _: AdminDep, db: DB) -> dict[str, Any]:
    """Verbindungstest ohne Generierung (Modellliste/Version). Ist keine Freigabe für Projektdaten."""
    p = store.get_profile(db, profile_id)
    store.ensure_network_allowed(db, p)
    try:
        adapter = store.adapter_for(db, p)
        res = adapter.check()
    except ProviderError as exc:
        res_d = {"ok": False, "message": exc.message, "hint": exc.hint, "error_kind": exc.kind}
    else:
        res_d = res.to_dict()
    p.last_check_at = utcnow()
    p.last_check_ok = bool(res_d["ok"])
    p.last_check_message = str(res_d["message"])[:300]
    return {**res_d, "note": "Ein erfolgreicher Verbindungstest bestätigt keine strukturierte Generierung."}


@router.get("/textai/profiles/{profile_id}/models")
def list_models(profile_id: str, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    store.ensure_network_allowed(db, p)
    adapter = store.adapter_for(db, p)
    models = adapter.list_models()
    return {
        "models": [m.to_dict() for m in models if not m.remote],
        "hidden_remote": sum(1 for m in models if m.remote),
    }


class SchemaTestIn(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    confirm: bool = False


def _schema_test_info(db: Session, p: TextAIProfile, model: str) -> dict[str, Any]:
    tgt = store.profile_target(p)
    loc = store.profile_locality(p)
    price = costs.find_price(db, p.kind, model) if loc == "external" else None
    reserve = (p.options or {}).get("reasoning_reserve", store.DEFAULT_REASONING_RESERVE.get(p.kind, 0))
    est_in, max_out = SCHEMA_TEST_INPUT_TOKENS, SCHEMA_TEST_OUTPUT_TOKENS + int(reserve)
    cost: dict[str, Any]
    if loc == "local":
        cost = {"basis": "lokal", "text": "lokal, keine API-Gebühr"}
    elif price:
        cost = {
            "basis": "geschaetzt",
            "currency": price.currency,
            "max": str(costs.upper_bound(price, est_in, max_out)),
            "text": f"höchstens ca. {costs.upper_bound(price, est_in, max_out)} {price.currency} (Schätzung)",
        }
    else:
        cost = {
            "basis": "nicht_verfuegbar",
            "text": "Preis nicht hinterlegt – der Anbieter berechnet die Tokens nach "
            "seiner Preisliste (kurze Anfrage).",
        }
    return {
        "target": tgt[0] if tgt else None,
        "locality": loc,
        "profile_name": p.name,
        "model": model,
        "data": "Erfundener deutscher Beispieltext (keine Projektdaten).",
        "sample": SCHEMA_TEST_TEXT,
        "est_input_tokens": est_in,
        "max_output_tokens": max_out,
        "cost": cost,
    }


@router.post("/textai/profiles/{profile_id}/schema-test/preview")
def schema_test_preview(profile_id: str, body: SchemaTestIn, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    return _schema_test_info(db, p, body.model)


@router.post("/textai/profiles/{profile_id}/schema-test")
def schema_test(profile_id: str, body: SchemaTestIn, _: AdminDep, db: DB) -> dict[str, Any]:
    """Kurze strukturierte Generierung mit erfundenen Daten – nur nach ausdrücklicher Bestätigung."""
    p = store.get_profile(db, profile_id)
    if not body.confirm:
        raise UserFacingError(
            "Bitte den Schema-Test ausdrücklich bestätigen.", "Ziel, Modell und Kosten prüfen."
        )
    store.ensure_network_allowed(db, p)
    adapter = store.adapter_for(db, p)
    info = _schema_test_info(db, p, body.model)
    client = TextClient(
        adapter,
        body.model,
        num_ctx=max(2048, min(p.context_tokens, 8192)),
        send_num_ctx=p.kind == "ollama",
        transient_retries=0,
        reasoning_reserve=info["max_output_tokens"] - SCHEMA_TEST_OUTPUT_TOKENS,
    )
    try:
        res = client.chat_json(
            SCHEMA_TEST_SYSTEM,
            SCHEMA_TEST_TEXT,
            SchemaProbe,
            validate=validate_probe,
            temperature=0.2,
            seed=3,
            max_retries=0,
            output_reserve=SCHEMA_TEST_OUTPUT_TOKENS,
        )
        ok, message, result = True, "Strukturierte Antwort gültig.", res.model_dump()
    except ProviderError as exc:
        ok, message, result = False, exc.message, None
        info["hint"] = exc.hint
        info["error_kind"] = exc.kind
    usage = client.last_usage[-1] if client.last_usage else None
    if info["locality"] == "external" and client.requests:
        price = costs.find_price(db, p.kind, body.model)
        cost = costs.actual_cost(price, usage) if price and usage and usage.reported else None
        db.add(
            TextAIUsage(
                attempt_key=f"schema-test:{p.id}:{utcnow().timestamp()}",
                project_id=None,
                task="schema_test",
                profile_id=p.id,
                profile_name=p.name,
                provider_kind=p.kind,
                model=body.model,
                locality="external",
                status="settled" if usage else "unclear",
                currency=price.currency if price else None,
                cost_amount=cost,
                cost_basis="gemeldet" if cost is not None else "unbekannt",
                input_tokens=usage.input_tokens if usage else None,
                output_tokens=usage.output_tokens if usage else None,
            )
        )
    p.last_check_at = utcnow()
    p.last_check_ok = ok
    p.last_check_message = ("Schema-Test: " + message)[:300]
    return {
        **info,
        "ok": ok,
        "message": message,
        "result": result,
        "usage": usage.to_dict() if usage else None,
    }


class PullIn(BaseModel):
    model: str = Field(min_length=1, max_length=200)


@router.post("/textai/profiles/{profile_id}/pull")
def pull_model(profile_id: str, body: PullIn, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    if p.kind != "ollama" or store.profile_locality(p) != "local":
        raise UserFacingError("Modelle können nur in eine lokale Ollama-Instanz geladen werden.")
    from ..engines.llm_ollama import is_cloud_model_name

    if is_cloud_model_name(body.model):
        raise UserFacingError("Ollama-Cloud-Modelle sind gesperrt.", "Ein lokales Modell wählen.")
    return job_to_dict(
        jobs.create_job(
            db,
            "ollama_pull",
            None,
            {"profile_id": p.id, "model": body.model.strip()},
            dedupe=f"{p.id}:{body.model.strip()}",
        )
    )


class KeyIn(BaseModel):
    api_key: str = Field(min_length=8, max_length=500, repr=False)


@router.put("/textai/profiles/{profile_id}/key")
def store_key(profile_id: str, body: KeyIn, request: Request, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    state = key_entry_state(request)
    if not state["allowed"]:
        raise UserFacingError("Schlüsseleingabe gesperrt.", state["reason"], 403)
    tgt = store.profile_target(p)
    if tgt is None:
        raise UserFacingError("Das Ziel dieser Verbindung ist nicht erlaubt.", "Adresse prüfen.")
    key = body.api_key.strip()
    if any(c.isspace() for c in key):
        raise UserFacingError("Der Schlüssel enthält Leerzeichen oder Zeilenumbrüche.")
    token, kid = sec.encrypt_key(key, profile_id=p.id, target_fp=tgt[1])
    row = db.get(TextAISecret, p.id)
    if row is None:
        db.add(TextAISecret(profile_id=p.id, ciphertext=token, key_id=kid, target_fp=tgt[1]))
    else:
        row.ciphertext, row.key_id, row.target_fp, row.created_at = token, kid, tgt[1], utcnow()
    p.key_source, p.secret_slot = "stored", None
    _bump(p)
    db.flush()
    return {"ok": True, "key": store.key_status(db, p)}


class SlotIn(BaseModel):
    slot: str = Field(min_length=1, max_length=32)


@router.put("/textai/profiles/{profile_id}/key-slot")
def assign_slot(profile_id: str, body: SlotIn, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    names = {x.name for x in sec.available_slots()}
    if body.slot not in names:
        raise UserFacingError(
            "Dieser Schlüsselname wird vom Server nicht bereitgestellt.",
            "Secret-Datei bzw. Umgebungsvariable auf dem Server prüfen (siehe Doku).",
        )
    tgt = store.profile_target(p)
    if tgt is None:
        raise UserFacingError("Das Ziel dieser Verbindung ist nicht erlaubt.")
    db.execute(delete(TextAISecret).where(TextAISecret.profile_id == p.id))
    p.key_source, p.secret_slot = "slot", body.slot
    p.options = {**(p.options or {}), "key_target_fp": tgt[1]}
    _bump(p)
    db.flush()
    return {"ok": True, "key": store.key_status(db, p)}


@router.delete("/textai/profiles/{profile_id}/key")
def remove_key(profile_id: str, _: AdminDep, db: DB) -> dict[str, Any]:
    p = store.get_profile(db, profile_id)
    db.execute(delete(TextAISecret).where(TextAISecret.profile_id == p.id))
    p.key_source, p.secret_slot = "none", None
    p.options = {k: v for k, v in (p.options or {}).items() if k != "key_target_fp"}
    _bump(p)
    return {"ok": True, "key": store.key_status(db, p)}


class ConfirmTargetIn(BaseModel):
    password: str = Field(min_length=1, max_length=200, repr=False)


@router.post("/textai/profiles/{profile_id}/confirm-target")
def confirm_target(profile_id: str, body: ConfirmTargetIn, auth: AdminDep, db: DB) -> dict[str, Any]:
    """Bisheriges (vor dem Update gespeichertes) Ollama-Ziel nach Passwortbestätigung weiter nutzen."""
    p = store.get_profile(db, profile_id)
    if not p.legacy_key:
        raise UserFacingError(
            "Nur das übernommene bisherige Ollama-Ziel kann so bestätigt werden.",
            "Neue Ziele trägt die Administration in HOERWERK_TEXTAI_ALLOWED_TARGETS ein.",
        )
    if not verify_password(auth.user.password_hash, body.password):
        raise UserFacingError("Passwort falsch.", None, 403)
    t = normalize_url(p.base_url or "")
    private = ips_are_private(t.host, t.port)
    p.target_confirmed_at = utcnow()
    p.options = {**(p.options or {}), "locality": "local" if private else "external"}
    _bump(p)
    db.flush()
    return store.profile_to_dict(db, p)


# ---------------------------------------------------------------------------
# Aufgabenzuordnung (global)
# ---------------------------------------------------------------------------
class TaskIn(BaseModel):
    profile_id: str | None = None
    model: str | None = Field(default=None, max_length=200)
    fallback_enabled: bool | None = None
    fallback_profile_id: str | None = None
    fallback_model: str | None = Field(default=None, max_length=200)


@router.put("/textai/tasks/{task}")
def put_global_task(task: str, body: TaskIn, _: AdminDep, db: DB) -> dict[str, Any]:
    store.upsert_task_setting(db, "global", task, body.model_dump())
    return {"tasks": _global_tasks(db)}


@router.post("/textai/tasks/reset")
def reset_global_tasks(_: AdminDep, db: DB, task: str | None = None) -> dict[str, Any]:
    """„Auf Standard zurücksetzen“: Aufgaben erben wieder den globalen Standard."""
    q = delete(TextAITaskSetting).where(
        TextAITaskSetting.scope_key == "global", TextAITaskSetting.task != DEFAULT_TASK
    )
    if task:
        q = q.where(TextAITaskSetting.task == task)
    db.execute(q)
    return {"tasks": _global_tasks(db)}


class ApplyAllIn(BaseModel):
    profile_id: str
    model: str | None = Field(default=None, max_length=200)
    apply: bool = False


def _describe(db: Session, task: str) -> dict[str, Any]:
    e = store.effective(db, None, task)
    return {"profile_name": e.profile_name, "model": e.model, "locality": e.locality}


@router.post("/textai/tasks/apply-all")
def apply_all(body: ApplyAllIn, _: AdminDep, db: DB) -> dict[str, Any]:
    """„Für alle übernehmen“ – mit Vorschau; Speicherung nur mit apply=true. Erteilt nie eine Freigabe."""
    p = store.get_profile(db, body.profile_id)
    after = {
        "profile_name": p.name,
        "model": body.model or p.default_model,
        "locality": store.profile_locality(p),
    }
    changes = [
        {"task": t, "label": TASKS[t].label, "before": _describe(db, t), "after": after} for t in TASK_IDS
    ]
    if body.apply:
        for t in TASK_IDS:
            store.upsert_task_setting(db, "global", t, {"profile_id": p.id, "model": body.model})
    return {"changes": changes, "applied": body.apply, "tasks": _global_tasks(db) if body.apply else None}


class TemplateIn(BaseModel):
    profile_id: str | None = None
    model: str | None = Field(default=None, max_length=200)
    local_profile_id: str | None = None
    apply: bool = False


@router.post("/textai/templates/{name}")
def template(name: str, body: TemplateIn, _: AdminDep, db: DB) -> dict[str, Any]:
    """Vorlagen „Nur lokal“, „Lokal analysieren, extern schreiben“, „Text-KI extern“.

    Erst Vorschau, dann aktives Speichern."""
    if name not in TEMPLATES:
        raise NotFound("Vorlage")
    locals_ = [p for p in store.local_profiles(db) if store.profile_status(db, p)[0] or p.legacy_key]
    local = (
        store.get_profile(db, body.local_profile_id)
        if body.local_profile_id
        else (locals_[0] if locals_ else None)
    )
    ext = store.get_profile(db, body.profile_id) if body.profile_id else None
    plan: dict[str, tuple[TextAIProfile, str | None]] = {}
    if name in ("local", "hybrid") and (local is None or store.profile_locality(local) != "local"):
        raise UserFacingError(
            "Es gibt keine lokale Verbindung.", "Zuerst eine lokale Ollama-Verbindung anlegen."
        )
    if name in ("hybrid", "external") and ext is None:
        raise UserFacingError("Bitte die externe Verbindung für die Vorlage wählen.")
    if name == "local":
        assert local is not None
        plan = {t: (local, None) for t in TASK_IDS}
    elif name == "hybrid":
        assert local is not None and ext is not None
        plan = {t: (local, None) for t in HYBRID_LOCAL_TASKS} | {
            t: (ext, body.model) for t in HYBRID_EXTERNAL_TASKS
        }
    else:
        assert ext is not None
        plan = {t: (ext, body.model) for t in TASK_IDS}
    changes: list[dict[str, Any]] = [
        {
            "task": t,
            "label": TASKS[t].label,
            "before": _describe(db, t),
            "after": {
                "profile_name": p.name,
                "model": m or p.default_model,
                "locality": store.profile_locality(p),
            },
        }
        for t, (p, m) in plan.items()
    ]
    warning = None
    if any(c["after"]["locality"] == "external" for c in changes) and not store.external_allowed(db):
        warning = "Betriebsart ist „Nur lokal“ – externe Zuordnungen bleiben gesperrt, bis du sie umstellst."
    if body.apply:
        for t, (p, m) in plan.items():
            store.upsert_task_setting(db, "global", t, {"profile_id": p.id, "model": m})
    return {
        "template": name,
        "label": TEMPLATES[name],
        "changes": changes,
        "warning": warning,
        "applied": body.apply,
        "note": "Vorlagen erteilen keine Freigabe für Projektdaten.",
    }


# ---------------------------------------------------------------------------
# Projekt
# ---------------------------------------------------------------------------
def _last_used(db: Session, project_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kind in JOB_TASKS:
        j = db.scalar(
            select(Job)
            .where(Job.project_id == project_id, Job.kind == kind, Job.status == "succeeded")
            .order_by(Job.finished_at.desc())
            .limit(1)
        )
        summaries = ((j.result or {}).get("textai") or []) if j else []
        for s in summaries if isinstance(summaries, list) else [summaries]:
            if not isinstance(s, dict):
                continue
            out[str(s.get("task"))] = {
                **s,
                "finished_at": j.finished_at.isoformat() if j and j.finished_at else None,
            }
    return out


def _release_info(db: Session, project_id: str) -> dict[str, Any] | None:
    rb = release_bible(db, project_id)
    if rb is None:
        return None
    return {
        "content": rb.content,
        "edited": rb.edited,
        "stale": rb.stale,
        "needs_review": rb.needs_review,
        "basis_version": rb.basis_version,
    }


@router.get("/projects/{project_id}/textai")
def project_textai(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    pol = db.get(store.TextAIProjectPolicy, project_id)
    rows = {
        r.task: r
        for r in db.scalars(select(TextAITaskSetting).where(TextAITaskSetting.scope_key == project_id))
    }
    tasks = []
    for t in TASK_IDS:
        eff = store.effective(db, project_id, t)
        inherited = store.effective(db, None, t)
        r = rows.get(t)
        tasks.append(
            {
                **eff.to_dict(),
                "project": {
                    "profile_id": r.profile_id if r else None,
                    "model": r.model if r else None,
                    "fallback_enabled": r.fallback_enabled if r else None,
                    "fallback_profile_id": r.fallback_profile_id if r else None,
                    "fallback_model": r.fallback_model if r else None,
                },
                "inherited": {
                    "profile_name": inherited.profile_name,
                    "model": inherited.model,
                    "locality": inherited.locality,
                },
                "level": TASKS[t].level,
            }
        )
    consents = db.scalars(
        select(TextAIConsent)
        .where(TextAIConsent.project_id == project_id)
        .order_by(TextAIConsent.created_at.desc())
    ).all()
    budget_used = None
    if pol and pol.budget_currency:
        budget_used = str(costs.budget_used(db, project_id, pol.budget_currency))
    return {
        "mode": store.global_settings(db).get("mode"),
        "policy": {
            "data_scope": pol.data_scope if pol else "local_only",
            "budget_limit": str(pol.budget_limit) if pol and pol.budget_limit is not None else None,
            "budget_currency": pol.budget_currency if pol else None,
            "budget_used": budget_used,
        },
        "tasks": tasks,
        "consents": [ti_plan.consent_to_dict(db, c) for c in consents[:50]],
        "last_used": _last_used(db, project_id),
        "release_bible": _release_info(db, project_id),
        "refs": {ref: name for ref, name in _ref_names(db, project_id).items()},
    }


def _ref_names(db: Session, project_id: str) -> dict[str, str]:
    from ..models import Source

    refs = neutral_refs(db, project_id)
    names = {s.id: s.display_name for s in db.scalars(select(Source).where(Source.project_id == project_id))}
    return {ref: names.get(sid, "") for sid, ref in refs.items()}


class ProjectTaskIn(TaskIn):
    reset: bool = False


@router.put("/projects/{project_id}/textai/tasks/{task}")
def put_project_task(
    project_id: str, task: str, body: ProjectTaskIn, auth: AuthDep, db: DB
) -> dict[str, Any]:
    require_manage(auth.user, get_project(db, project_id))
    if task not in TASKS:
        raise UserFacingError("Unbekannte Aufgabe.")
    if body.reset:
        db.execute(
            delete(TextAITaskSetting).where(
                TextAITaskSetting.scope_key == project_id, TextAITaskSetting.task == task
            )
        )
    else:
        store.upsert_task_setting(db, project_id, task, body.model_dump(exclude={"reset"}))
    return store.effective(db, project_id, task).to_dict()


class PolicyIn(BaseModel):
    data_scope: Literal["local_only", "summaries", "excerpts"] | None = None
    budget_limit: str | None = Field(default=None, max_length=20)
    budget_currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    clear_budget: bool = False


@router.put("/projects/{project_id}/textai/policy")
def put_policy(project_id: str, body: PolicyIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    require_manage(auth.user, get_project(db, project_id))
    pol = store.project_policy(db, project_id)
    if body.data_scope:
        pol.data_scope = body.data_scope
    if body.clear_budget:
        pol.budget_limit, pol.budget_currency = None, None
    elif body.budget_limit is not None:
        try:
            limit = Decimal(body.budget_limit.replace(",", "."))
        except InvalidOperation as exc:
            raise UserFacingError("Ungültiger Betrag.", "z. B. 5.00") from exc
        if limit < 0 or not body.budget_currency:
            raise UserFacingError("Limit und Währung angeben (z. B. 5.00 und EUR).")
        if pol.budget_currency and pol.budget_currency != body.budget_currency:
            used = db.scalar(
                select(func.count(TextAIUsage.id)).where(
                    TextAIUsage.project_id == project_id, TextAIUsage.currency == pol.budget_currency
                )
            )
            if used:
                raise Conflict(
                    "Die Währung des Limits kann nach ersten Buchungen nicht gewechselt werden.",
                    "Währungen werden nie gemischt.",
                )
        pol.budget_limit, pol.budget_currency = limit, body.budget_currency
    pol.updated_at = utcnow()
    return {
        "data_scope": pol.data_scope,
        "budget_limit": str(pol.budget_limit) if pol.budget_limit is not None else None,
        "budget_currency": pol.budget_currency,
    }


class PlanIn(BaseModel):
    job_kind: Literal[
        "suggest_roles", "voice_briefs", "bible", "outline", "scenes", "rewrite_scene", "sound_design"
    ]
    params: dict[str, Any] = Field(default_factory=dict)


@router.post("/projects/{project_id}/textai/plan")
def make_plan(project_id: str, body: PlanIn, _: AuthDep, db: DB, store_plan: bool = True) -> dict[str, Any]:
    """Übertragungsvorschau: Ziele, Modelle, Datenarten, Umfang, Kosten, erste Anfrage. Kein Netzwerk.

    ``store_plan=false``: nur Ziel- und Kostenzeile vor dem Button (ohne Textvorschau, ohne Plan-ID)."""
    get_project(db, project_id)
    params = {k: v for k, v in body.params.items() if not str(k).startswith("_")}
    if not store_plan:
        preview = ti_plan.compute_plan(db, project_id, body.job_kind, params, with_preview=False)
        return {"plan_id": None, **preview}
    row, plan = ti_plan.store_plan(db, project_id, body.job_kind, params)
    return {"plan_id": row.id, **plan, "expires_at": row.expires_at.isoformat()}


class ConsentIn(BaseModel):
    scope: Literal["job", "task"]


@router.post("/textai/plans/{plan_id}/consent")
def consent(plan_id: str, body: ConsentIn, _: AuthDep, db: DB) -> dict[str, Any]:
    granted = ti_plan.grant(db, plan_id, body.scope)
    return {"plan_id": plan_id, "consents": [ti_plan.consent_to_dict(db, c) for c in granted]}


@router.post("/projects/{project_id}/textai/consents/{consent_id}/revoke")
def revoke_consent(project_id: str, consent_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    n = ti_plan.revoke(db, project_id, consent_id=consent_id)
    if not n:
        raise NotFound("Freigabe")
    return {
        "revoked": n,
        "note": "Weitere Anfragen werden gestoppt; bereits übertragene Inhalte bleiben beim Anbieter.",
    }


@router.post("/projects/{project_id}/textai/consents/revoke-all")
def revoke_all(project_id: str, _: AuthDep, db: DB, task: str | None = None) -> dict[str, Any]:
    get_project(db, project_id)
    return {"revoked": ti_plan.revoke(db, project_id, task=task)}


class ReleaseIn(BaseModel):
    content: dict[str, Any]


@router.put("/projects/{project_id}/textai/release/bible")
def save_release_bible(project_id: str, body: ReleaseIn, _: AuthDep, db: DB) -> dict[str, Any]:
    """Freigabefassung prüfen/bearbeiten und speichern. Das lokale Original bleibt unverändert."""
    get_project(db, project_id)
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    if b is None or not b.content:
        raise UserFacingError("Es gibt noch keine Serienbibel.")
    content = writing.Bible.model_validate(body.content).model_dump()
    row = db.scalar(
        select(TextAIReleaseText).where(
            TextAIReleaseText.project_id == project_id, TextAIReleaseText.kind == "bible"
        )
    )
    if row is None:
        row = TextAIReleaseText(project_id=project_id, kind="bible")
        db.add(row)
    row.content, row.basis_version, row.reviewed_at = content, b.version, utcnow()
    db.flush()
    return {"release_bible": _release_info(db, project_id)}


@router.delete("/projects/{project_id}/textai/release/bible")
def reset_release_bible(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    db.execute(
        delete(TextAIReleaseText).where(
            TextAIReleaseText.project_id == project_id, TextAIReleaseText.kind == "bible"
        )
    )
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    return {
        "derived": derived_release_bible(b) if b and b.content else None,
        "release_bible": _release_info(db, project_id),
    }


# ---------------------------------------------------------------------------
# Verbrauch und Preise
# ---------------------------------------------------------------------------
@router.get("/textai/usage")
def usage(auth: AuthDep, db: DB, project_id: str | None = None) -> dict[str, Any]:
    visible = visible_ids(db) or set()
    q = select(TextAIUsage).order_by(TextAIUsage.created_at.desc()).limit(300)
    if project_id:
        get_project(db, project_id)
        q = q.where(TextAIUsage.project_id == project_id)
    elif not auth.user.is_admin:
        q = q.where(TextAIUsage.project_id.in_(visible))
    if auth.user.is_admin and not project_id:
        # Die Administration sieht alle Kosten; fremde private Projekte bleiben anonym
        with unguarded(db):
            rows = list(db.scalars(q).all())
    else:
        rows = list(db.scalars(q).all())

    def hidden(u: TextAIUsage) -> bool:
        return bool(u.project_id and u.project_id not in visible)

    groups: dict[tuple[Any, ...], dict[str, Any]] = {}
    for u in rows:
        if u.status in ("failed", "released"):
            continue
        pid = None if hidden(u) else u.project_id
        k = (pid, hidden(u), u.task, u.profile_name, u.model, u.locality, u.currency)
        g = groups.setdefault(
            k,
            {
                "project_id": pid,
                # Fremdes privates Projekt: Kosten sichtbar, Projekt bleibt anonym
                "project_hidden": hidden(u),
                "task": u.task,
                "task_label": TASKS[u.task].label if u.task in TASKS else u.task,
                "profile_name": u.profile_name,
                "model": u.model,
                "locality": u.locality,
                "currency": u.currency,
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost": Decimal(0),
                "cost_unknown": 0,
                "unclear": 0,
                "estimated": 0,
            },
        )
        g["requests"] += 1
        g["input_tokens"] += u.input_tokens or 0
        g["output_tokens"] += u.output_tokens or 0
        if u.status == "unclear":
            g["unclear"] += 1
        if u.locality == "external" and u.status == "settled":
            if u.cost_amount is None:
                g["cost_unknown"] += 1
            else:
                g["cost"] += Decimal(u.cost_amount)
                if u.cost_basis == "geschaetzt":
                    g["estimated"] += 1
    summary = []
    for g in groups.values():
        g["cost"] = None if g["locality"] == "local" else str(g["cost"])
        summary.append(g)
    return {
        "summary": summary,
        "entries": [
            {**costs.usage_to_dict(u), "project_id": None, "project_hidden": True}
            if hidden(u)
            else {**costs.usage_to_dict(u), "project_hidden": False}
            for u in rows
        ],
        "note": "API-Schätzung bzw. vom Anbieter gemeldeter Verbrauch – keine verbindliche Rechnung.",
    }


class ResolveIn(BaseModel):
    decision: Literal["verbraucht", "nicht_verbraucht"]


@router.post("/textai/usage/{usage_id}/resolve")
def resolve_usage(usage_id: str, body: ResolveIn, _: AdminDep, db: DB) -> dict[str, Any]:
    # Kostenklärung ist Verwaltung (auch für fremde private Projekte); zurück gehen keine Projektdaten
    with unguarded(db):
        row = costs.resolve_unclear(db, usage_id, body.decision)
    return {**costs.usage_to_dict(row), "project_id": None}


@router.get("/textai/prices")
def prices(_: AuthDep, db: DB) -> dict[str, Any]:
    rows = db.scalars(
        select(TextAIPrice).order_by(TextAIPrice.provider_kind, TextAIPrice.model, TextAIPrice.version.desc())
    ).all()
    return {
        "prices": [costs.price_to_dict(p) for p in rows],
        "note": "Preise werden manuell gepflegt (je Million Tokens). Hörwerk rät keine Preise.",
    }


class PriceIn(BaseModel):
    provider_kind: Literal["openai", "anthropic", "gemini", "openai_compat"]
    model: str = Field(min_length=1, max_length=200)
    currency: str = Field(pattern="^[A-Z]{3}$")
    input_per_mtok: str = Field(max_length=20)
    output_per_mtok: str = Field(max_length=20)
    cached_input_per_mtok: str | None = Field(default=None, max_length=20)
    source: str = Field(min_length=3, max_length=300)
    as_of: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.post("/textai/prices")
def add_price(body: PriceIn, _: AdminDep, db: DB) -> dict[str, Any]:
    def dec(v: str | None) -> Decimal | None:
        if v in (None, ""):
            return None
        try:
            d = Decimal(str(v).replace(",", "."))
        except InvalidOperation as exc:
            raise UserFacingError("Ungültiger Preis.", "Dezimalzahl je Million Tokens, z. B. 2.50") from exc
        if d < 0:
            raise UserFacingError("Preise dürfen nicht negativ sein.")
        return d

    prev = db.scalar(
        select(func.max(TextAIPrice.version)).where(
            TextAIPrice.provider_kind == body.provider_kind, TextAIPrice.model == body.model
        )
    )
    for old in db.scalars(
        select(TextAIPrice).where(
            TextAIPrice.provider_kind == body.provider_kind,
            TextAIPrice.model == body.model,
            TextAIPrice.active.is_(True),
        )
    ):
        old.active = False
    inp, out = dec(body.input_per_mtok), dec(body.output_per_mtok)
    if inp is None or out is None:
        raise UserFacingError("Eingabe- und Ausgabepreis angeben.")
    p = TextAIPrice(
        provider_kind=body.provider_kind,
        model=body.model.strip(),
        currency=body.currency,
        input_per_mtok=inp,
        output_per_mtok=out,
        cached_input_per_mtok=dec(body.cached_input_per_mtok),
        source=body.source.strip(),
        as_of=body.as_of,
        version=(prev or 0) + 1,
    )
    db.add(p)
    db.flush()
    return costs.price_to_dict(p)


@router.delete("/textai/prices/{price_id}")
def deactivate_price(price_id: str, _: AdminDep, db: DB) -> dict[str, Any]:
    p = db.get(TextAIPrice, price_id)
    if p is None:
        raise NotFound("Preis")
    p.active = False
    return {"ok": True}
