"""Schritt 6: Soundstudio – Einstellungen, Online-Freigaben, Vertonungspläne, Geräuschregie, Zeitleiste,
Vorschau, Geräuschbibliothek, Suche/Import sowie die globale Anbieter-Einrichtung (nur Administration).

Sicherheit
----------
* Zugangsdaten verlassen den Server nie: Antworten nennen nur die Quelle eines Schlüssels.
* Online-Zugriffe prüft der Server bei jeder Anfrage (Offline-Konfiguration, Betriebsart, Anbieter,
  Kontoberechtigung, Projektfreigabe). Übertragen werden nur englische Geräuschsuchbegriffe.
* Externe Vorschauen und Downloads laufen ausschließlich über den Server; der Browser erhält keine
  Anbieter-URLs zum direkten Abruf.
"""

from __future__ import annotations

import json
import re
import secrets as pysecrets
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from .. import jobs, storage
from ..config import get_settings
from ..errors import Conflict, NotFound, UserFacingError
from ..events import project_event
from ..models import (
    Project,
    ScriptVersion,
    SoundEvent,
    SoundLibraryAsset,
    SoundPlan,
    utcnow,
)
from ..redis_client import get_redis
from ..serializers import job_to_dict
from ..sound import library, licenses, plans, ratelimit
from ..sound import search as sound_search
from ..sound import secrets as sound_secrets
from ..sound import settings as sset
from ..sound.design import INTENSITY_LABEL
from ..sound.providers import freesound as fs
from ..sound.types import PROVIDER_LABEL, SoundProviderError
from ..textai.plan import compute_plan, start_text_job
from .deps import DB, AdminDep, AuthDep, get_project
from .routes_media import _send

router = APIRouter(prefix="/api", tags=["Soundstudio"])

ProviderName = Literal["freesound", "openverse"]
EventType = Literal["effect", "foley", "ambience", "transition", "music", "silence"]
Anchor = Literal[
    "before_block",
    "block_start",
    "during_block",
    "after_block",
    "sentence_start",
    "sentence_end",
    "scene_start",
    "scene_end",
    "absolute",
]
ITEM_ID = {
    "freesound": re.compile(r"^\d{1,12}$"),
    "openverse": re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"),
}
PREVIEW_KEY = re.compile(r"^[0-9a-f]{20}$")
PREVIEW_TRACKS = ("mix", "erzaehler", "figuren", "geraeusche", "atmosphaere", "musik")
TRANSFER_NOTICE = (
    "Bei einer Online-Suche überträgt Hörwerk ausschließlich kurze englische Geräuschsuchbegriffe "
    "(z. B. „wooden door creak“), gewünschte Dauer und Lizenzfilter an Freesound bzw. Openverse. "
    "Nicht übertragen werden: Hörbuch- oder Audiodateien, Stimmprofile, Skripttexte, Figurennamen, "
    "Projektnamen. Beim Import lädt der Server die gewählte Datei herunter und prüft sie."
)
FREESOUND_NOTE = (
    "Die kostenlose Freesound-API darf nur nicht-kommerziell genutzt werden. Für kommerzielle Projekte "
    "ist eine Vereinbarung mit Freesound nötig. Ohne OAuth-Anmeldung werden hochwertige Vorschau-MP3s "
    "statt Originaldateien importiert."
)


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------
def _target_version(db: Any, project_id: str, version_id: str | None = None) -> ScriptVersion:
    """Skriptfassung für das Soundstudio: angegebene, sonst die neueste freigegebene."""
    if version_id:
        from ..services import script as script_svc

        v = script_svc.get_version(db, version_id)
        if v.project_id != project_id:
            raise NotFound("Skriptversion")
        return v
    v = db.scalar(
        select(ScriptVersion)
        .where(ScriptVersion.project_id == project_id, ScriptVersion.status == "approved")
        .order_by(ScriptVersion.number.desc())
        .limit(1)
    )
    if v is None:
        raise Conflict(
            "Es gibt noch keine freigegebene Skriptfassung.",
            "Das Skript in Schritt 5 freigeben – danach lässt sich das Hörspiel vertonen.",
        )
    return v


def _plan_project(db: Any, plan_id: str) -> tuple[SoundPlan, Project]:
    plan = plans.get_plan(db, plan_id)  # Zeilenwächter prüft die Projektsichtbarkeit
    return plan, get_project(db, plan.project_id)


def _plan_version(db: Any, plan: SoundPlan) -> ScriptVersion:
    v = db.get(ScriptVersion, plan.script_version_id)
    if v is None:
        raise NotFound("Skriptversion")
    return v


def _event(db: Any, event_id: str) -> tuple[SoundEvent, SoundPlan, Project]:
    ev = db.get(SoundEvent, event_id)
    if ev is None:
        raise NotFound("Ereignis")
    plan, project = _plan_project(db, ev.plan_id)
    return ev, plan, project


def _online_dict(db: Any, project: Project | None, user: Any) -> dict[str, Any]:
    st = sset.online_state(db, project, user)
    return {
        "allowed": st.allowed,
        "reason": st.reason,
        "mode": st.mode,
        "providers": [{"id": p, "label": PROVIDER_LABEL[p]} for p in st.providers],
        "user_allowed": bool(user.is_admin or user.allow_online_sound),
        "offline": sset.offline(),
        "transfer_notice": TRANSFER_NOTICE,
    }


def _check_item(provider: str, item_id: str) -> None:
    rx = ITEM_ID.get(provider)
    if rx is None or not rx.match(item_id):
        raise UserFacingError("Ungültige Geräusch-ID.")


def _status(db: Any) -> dict[str, Any]:
    g = sset.get_global(db)
    oauth = sound_secrets.get_json(db, "freesound_oauth")
    s = get_settings()
    return {
        "mode": g["mode"],
        "modes": [
            {"id": "local", "label": "Nur lokal"},
            {"id": "hybrid", "label": "Hybrid (lokal zuerst)"},
            {"id": "online", "label": "Online (lokal und online gemeinsam)"},
        ],
        "offline": sset.offline(),
        "test_mode": s.test_mode,
        "freesound": {
            "enabled": bool(g["freesound"].get("enabled")),
            "oauth_client_id": str(g["freesound"].get("oauth_client_id") or ""),
            "key_source": sound_secrets.source_of(db, "freesound"),
            "client_secret_source": sound_secrets.source_of(db, "freesound_client_secret"),
            "oauth_connected": bool(oauth and oauth.get("access_token")),
            "oauth_expires_at": float(oauth.get("expires_at") or 0) if oauth else None,
            "cooling_s": ratelimit.cooling("freesound"),
            "note": FREESOUND_NOTE,
        },
        "openverse": {
            "enabled": bool(g["openverse"].get("enabled")),
            "client_source": sound_secrets.source_of(db, "openverse_client"),
            "cooling_s": ratelimit.cooling("openverse"),
            "note": "Openverse ist anonym nutzbar (gedrosselt). Mit registrierten Zugangsdaten gelten "
            "höhere Grenzen.",
        },
        "limits": {
            "max_download_bytes": s.sound_max_download_bytes,
            "max_duration_s": s.sound_max_duration_seconds,
            "library_max_bytes": s.sound_library_max_bytes,
            "cache_hours": s.sound_cache_hours,
        },
        "transfer_notice": TRANSFER_NOTICE,
    }


# ---------------------------------------------------------------------------
# Globale Einrichtung (Administration)
# ---------------------------------------------------------------------------
@router.get("/sound/config")
def get_config(auth: AuthDep, db: DB) -> dict[str, Any]:
    out = _status(db)
    out["user_allowed"] = bool(auth.user.is_admin or auth.user.allow_online_sound)
    return out


class FreesoundCfg(BaseModel):
    enabled: bool | None = None
    oauth_client_id: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9_.\-]*$")


class OpenverseCfg(BaseModel):
    enabled: bool | None = None


class ConfigIn(BaseModel):
    mode: Literal["local", "hybrid", "online"] | None = None
    freesound: FreesoundCfg | None = None
    openverse: OpenverseCfg | None = None


@router.put("/sound/config")
def put_config(body: ConfigIn, _: AdminDep, db: DB) -> dict[str, Any]:
    value: dict[str, Any] = {}
    if body.mode is not None:
        value["mode"] = body.mode
    if body.freesound is not None:
        value["freesound"] = body.freesound.model_dump(exclude_none=True)
    if body.openverse is not None:
        value["openverse"] = body.openverse.model_dump(exclude_none=True)
    sset.set_global(db, value)
    return _status(db)


SecretName = Literal["freesound", "freesound_client_secret", "openverse_client", "freesound_oauth"]


class SecretIn(BaseModel):
    value: str | None = Field(default=None, min_length=8, max_length=400)
    client_id: str | None = Field(default=None, min_length=4, max_length=200)
    client_secret: str | None = Field(default=None, min_length=4, max_length=400)


_TOKEN_RE = re.compile(r"^[\x21-\x7e]+$")


@router.put("/sound/secrets/{name}")
def put_secret(name: SecretName, body: SecretIn, _: AdminDep, db: DB) -> dict[str, Any]:
    """Speichert einen Schlüssel verschlüsselt. Die Antwort enthält nie den Wert."""
    if name == "freesound_oauth":
        raise UserFacingError("Die Freesound-Anmeldung wird über „Mit Freesound verbinden“ eingerichtet.")
    src = sound_secrets.source_of(db, name)
    if src in ("datei", "umgebung"):
        raise Conflict(
            "Dieser Schlüssel wird über eine Datei bzw. Umgebungsvariable bereitgestellt.",
            "Dort ändern oder entfernen – die Oberfläche überschreibt ihn nicht.",
        )
    if name == "openverse_client":
        if not body.client_id or not body.client_secret:
            raise UserFacingError("Client-ID und Client-Secret angeben.")
        for v in (body.client_id, body.client_secret):
            if not _TOKEN_RE.match(v):
                raise UserFacingError("Zugangsdaten enthalten unzulässige Zeichen.")
        sound_secrets.set_json(db, name, {"client_id": body.client_id, "client_secret": body.client_secret})
    else:
        if not body.value or not _TOKEN_RE.match(body.value):
            raise UserFacingError("Bitte einen gültigen Schlüssel ohne Leerzeichen eingeben.")
        sound_secrets.set_secret(db, name, body.value)
    return _status(db)


@router.delete("/sound/secrets/{name}")
def delete_secret(name: SecretName, _: AdminDep, db: DB) -> dict[str, Any]:
    sound_secrets.delete_secret(db, name)
    return _status(db)


@router.post("/sound/providers/{name}/test")
def test_provider(name: ProviderName, _: AdminDep, db: DB) -> dict[str, Any]:
    """Verbindungstest mit einer neutralen Testabfrage. Gilt nicht als Projektfreigabe."""
    if sset.offline():
        raise Conflict("Die Installation ist offline konfiguriert.", "HOERWERK_SOUND_OFFLINE entfernen.")
    if name == "freesound" and not sset.provider_configured(db, "freesound"):
        raise UserFacingError("Für Freesound ist noch kein API-Schlüssel hinterlegt.")
    try:
        res = sset.build_provider(db, name).test()
    except SoundProviderError as exc:
        return {"ok": False, "message": exc.message, "hint": exc.hint, "kind": exc.kind}
    return {"ok": True, **res}


@router.post("/sound/freesound/oauth/start")
def oauth_start(auth: AdminDep, db: DB) -> dict[str, Any]:
    """OAuth2 mit PKCE: Freesound zeigt nach der Anmeldung einen Code an, der hier eingetragen wird."""
    if sset.offline():
        raise Conflict("Die Installation ist offline konfiguriert.")
    cid = str(sset.get_global(db)["freesound"].get("oauth_client_id") or "")
    if not cid:
        raise UserFacingError(
            "Keine OAuth-Client-ID hinterlegt.",
            "In den Freesound-API-Zugangsdaten die Client-ID eintragen und speichern.",
        )
    verifier, challenge = fs.pkce_pair()
    state = pysecrets.token_urlsafe(24)
    try:
        get_redis().set(
            f"sound:oauth:{state}", json.dumps({"verifier": verifier, "user": auth.user.id}), ex=600
        )
    except Exception as exc:
        raise UserFacingError("Anmeldung derzeit nicht möglich (Redis nicht erreichbar).") from exc
    return {"authorize_url": fs.authorize_url(cid, state, challenge), "state": state, "expires_in": 600}


class OAuthFinishIn(BaseModel):
    code: str = Field(min_length=4, max_length=200, pattern=r"^[A-Za-z0-9_\-.~]+$")
    state: str = Field(min_length=10, max_length=100, pattern=r"^[A-Za-z0-9_\-]+$")


@router.post("/sound/freesound/oauth/finish")
def oauth_finish(body: OAuthFinishIn, auth: AdminDep, db: DB) -> dict[str, Any]:
    raw: Any = None
    try:
        r = get_redis()
        raw = r.get(f"sound:oauth:{body.state}")
        r.delete(f"sound:oauth:{body.state}")
    except Exception as exc:
        raise UserFacingError("Anmeldung derzeit nicht möglich (Redis nicht erreichbar).") from exc
    data = json.loads(raw) if raw else None
    if not data or data.get("user") != auth.user.id:
        raise UserFacingError("Die Anmeldung ist abgelaufen oder ungültig.", "Erneut „Verbinden“ wählen.")
    cid = str(sset.get_global(db)["freesound"].get("oauth_client_id") or "")
    tokens = fs.exchange_code(
        cid,
        sound_secrets.get_secret(db, "freesound_client_secret"),
        code=body.code,
        verifier=str(data["verifier"]),
    )
    sound_secrets.set_json(db, "freesound_oauth", tokens, {"expires_at": tokens["expires_at"]})
    return _status(db)


# ---------------------------------------------------------------------------
# Projekt: Übersicht, Einstellungen, Online-Freigabe
# ---------------------------------------------------------------------------
def _scene_overview(db: Any, plan: SoundPlan | None, v: ScriptVersion) -> list[dict[str, Any]]:
    index = plans.script_index(db, v)
    done = (plan.analysis or {}).get("scenes", {}) if plan else {}
    counts: dict[str, int] = {}
    if plan is not None:
        lookup = plans.block_lookup(index)
        for e in plans.events(db, plan.id):
            if e.state == "discarded":
                continue
            key = lookup.get(e.block_sid or "", {}).get("scene_key")
            if key:
                counts[key] = counts.get(key, 0) + 1
    out = []
    for c in index:
        out.append(
            {
                "chapter_sid": c["chapter_sid"],
                "title": c["title"],
                "scenes": [
                    {
                        "key": sc["key"],
                        "scene_id": sc["scene_id"],
                        "blocks": sc["blocks"],
                        "analyzed": sc["key"] in done,
                        "events": counts.get(sc["key"], 0),
                    }
                    for sc in c["scenes"]
                ],
            }
        )
    return out


@router.get("/projects/{project_id}/sound")
def overview(project_id: str, auth: AuthDep, db: DB) -> dict[str, Any]:
    project = get_project(db, project_id)
    ss = sset.project_settings(db, project)
    v = db.scalar(
        select(ScriptVersion)
        .where(ScriptVersion.project_id == project_id, ScriptVersion.status == "approved")
        .order_by(ScriptVersion.number.desc())
        .limit(1)
    )
    plan = plans.latest_plan(db, project_id, v.id) if v else None
    latest_any = plans.latest_plan(db, project_id)
    return {
        "project_kind": project.kind,
        "settings": sset.settings_dict(ss),
        "online": _online_dict(db, project, auth.user),
        "version": {"id": v.id, "number": v.number, "title": v.title} if v else None,
        "plan": plans.plan_dict(db, plan, with_events=True) if plan else None,
        "older_plan": (
            plans.plan_dict(db, latest_any, with_events=False)
            if latest_any is not None and (plan is None or latest_any.id != plan.id)
            else None
        ),
        "intensities": [{"id": k, "label": lbl} for k, lbl in INTENSITY_LABEL.items()],
        "licenses": licenses.catalog(),
        "test_mode": get_settings().test_mode,
    }


class SettingsIn(BaseModel):
    enabled: bool | None = None
    use_sfx: bool | None = None
    use_ambience: bool | None = None
    use_music: bool | None = None
    auto_plan: bool | None = None
    auto_search: bool | None = None
    auto_import: bool | None = None
    require_confirmation: bool | None = None
    intensity: Literal["minimal", "balanced", "atmospheric", "cinematic"] | None = None
    automation: Literal["manual", "assisted", "automatic"] | None = None
    min_confidence: float | None = Field(default=None, ge=0.3, le=0.99)
    commercial_use: bool | None = None
    allow_nc: bool | None = None
    allow_by_sa: bool | None = None


POLICY_FIELDS = ("commercial_use", "allow_nc", "allow_by_sa")


@router.put("/projects/{project_id}/sound/settings")
def put_settings(project_id: str, body: SettingsIn, _: AuthDep, db: DB) -> dict[str, Any]:
    project = get_project(db, project_id)
    ss = sset.project_settings(db, project)
    changes = body.model_dump(exclude_none=True)
    policy_changed = any(k in changes and changes[k] != getattr(ss, k) for k in POLICY_FIELDS)
    for k, v in changes.items():
        setattr(ss, k, v)
    if ss.commercial_use:
        ss.allow_nc = False  # NC-Lizenzen sind bei kommerzieller Nutzung nie zulässig
    ss.updated_at = utcnow()
    if policy_changed:
        # Lizenzrichtlinie geändert → bestehende Freigaben werden bewusst neu geprüft
        for plan in db.scalars(
            select(SoundPlan).where(SoundPlan.project_id == project_id, SoundPlan.status != "archived")
        ):
            plans.touch_edit(plan)
    project_event(project_id, "sound")
    return sset.settings_dict(ss)


class ConsentIn(BaseModel):
    confirm: Literal[True]


@router.post("/projects/{project_id}/sound/online-consent")
def grant_online(project_id: str, body: ConsentIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    """Projektfreigabe für Online-Geräuschsuchen (nach Anzeige der übertragenen Daten)."""
    project = get_project(db, project_id)
    if not (auth.user.is_admin or auth.user.allow_online_sound):
        raise UserFacingError(
            "Dein Konto darf keine Online-Geräuschsuchen freigeben.",
            "Bitte die Administration um die Berechtigung „Online-Geräuschsuche“.",
            403,
        )
    ss = sset.project_settings(db, project)
    ss.online_consent_at = utcnow()
    ss.online_consent_by = auth.user.id
    project_event(project_id, "sound")
    return _online_dict(db, project, auth.user)


@router.delete("/projects/{project_id}/sound/online-consent")
def revoke_online(project_id: str, auth: AuthDep, db: DB) -> dict[str, Any]:
    project = get_project(db, project_id)
    ss = sset.project_settings(db, project)
    ss.online_consent_at = None
    ss.online_consent_by = None
    project_event(project_id, "sound")
    return _online_dict(db, project, auth.user)


# ---------------------------------------------------------------------------
# Analyse und Automatik
# ---------------------------------------------------------------------------
class PlanCreateIn(BaseModel):
    version_id: str | None = None


@router.post("/projects/{project_id}/sound/plan")
def create_plan(project_id: str, body: PlanCreateIn, _: AuthDep, db: DB) -> dict[str, Any]:
    project = get_project(db, project_id)
    v = _target_version(db, project_id, body.version_id)
    plan = plans.ensure_plan(db, project, v)
    return plans.plan_dict(db, plan)


class AnalyzeIn(BaseModel):
    version_id: str | None = None
    method: Literal["ai", "directions"] = "ai"
    only_missing: bool = True
    scene_keys: list[str] | None = Field(default=None, max_length=500)


def _design_params(v: ScriptVersion, body: AnalyzeIn) -> dict[str, Any]:
    """Parameter, die auch die Übertragungsvorschau (Text-KI-Plan) verwendet – müssen identisch sein."""
    params: dict[str, Any] = {"version_id": v.id, "only_missing": body.only_missing}
    if body.scene_keys:
        params["scene_keys"] = [str(k)[:120] for k in body.scene_keys]
    return params


def _start_design(
    db: Any,
    project: Project,
    v: ScriptVersion,
    body: AnalyzeIn,
    user: Any,
    *,
    autopilot: bool,
    plan_id: str | None,
) -> Any:
    ss = sset.project_settings(db, project)
    if not ss.enabled:
        raise Conflict(
            "Das Soundstudio ist für dieses Projekt ausgeschaltet.", "In den Einstellungen einschalten."
        )
    online = autopilot and sset.autopilot_online(ss, sset.online_state(db, project, user).allowed)
    extra = {
        "sound_method": body.method,
        "sound_autopilot": autopilot,
        "sound_online": online,
        "sound_requested_by": user.id,
    }
    params = _design_params(v, body)
    if body.method == "ai":
        return start_text_job(
            db, project.id, "sound_design", params, dedupe=v.id, plan_id=plan_id, extra=extra
        )
    # Regelbasiert aus Regieanweisungen: ausdrücklich gewählt, nie stiller Ersatz für die KI
    plan = plans.latest_plan(db, project.id, v.id)
    if plan is not None:
        todo = plans.scenes_to_analyze(
            plan, plans.script_index(db, v), ss, only_missing=body.only_missing, scene_keys=body.scene_keys
        )
        if not todo:
            raise UserFacingError(
                "Alle Szenen sind bereits analysiert.", "Zum Erneuern „Alle Szenen neu analysieren“ wählen."
            )
    return jobs.create_job(db, "sound_design", project.id, {**params, **extra}, dedupe=v.id)


def start_auto_plan(db: Any, project: Project, v: ScriptVersion, user: Any) -> Any | None:
    """Nach der Skriptfreigabe: automatische Vertonungsplanung, wenn sie im Projekt eingeschaltet ist.

    Startet nur, wenn die Text-KI für „Vertonung planen“ lokal arbeitet – eine Übertragung an externe
    Anbieter braucht immer die Übertragungsvorschau und Freigabe im Soundstudio. Ohne nutzbare Text-KI
    wird nichts ersetzt (kein stiller Wechsel auf Regieanweisungen)."""
    ss = sset.project_settings(db, project)
    if not (ss.enabled and ss.auto_plan):
        return None
    body = AnalyzeIn(version_id=v.id, method="ai", only_missing=True)
    try:
        tp = compute_plan(db, project.id, "sound_design", _design_params(v, body), with_preview=False)
        if not tp["subtasks"] or any(
            st["locality"] == "external" or not st["usable"] for st in tp["subtasks"]
        ):
            return None
        return _start_design(db, project, v, body, user, autopilot=True, plan_id=None)
    except UserFacingError:
        return None


@router.post("/projects/{project_id}/sound/analyze")
def analyze(
    project_id: str, body: AnalyzeIn, auth: AuthDep, db: DB, plan_id: str | None = None
) -> dict[str, Any]:
    project = get_project(db, project_id)
    v = _target_version(db, project_id, body.version_id)
    job = _start_design(db, project, v, body, auth.user, autopilot=False, plan_id=plan_id)
    return job_to_dict(job)


@router.post("/projects/{project_id}/sound/autopilot")
def autopilot(
    project_id: str, body: AnalyzeIn, auth: AuthDep, db: DB, plan_id: str | None = None
) -> dict[str, Any]:
    """„Hörspiel automatisch vertonen“: fehlende Szenen analysieren, danach Geräusche suchen und – je
    nach Automatisierungsstufe – sicher passende übernehmen. Die Freigabe bleibt immer bei Menschen."""
    project = get_project(db, project_id)
    v = _target_version(db, project_id, body.version_id)
    ss = sset.project_settings(db, project)
    if not ss.enabled:
        raise Conflict(
            "Das Soundstudio ist für dieses Projekt ausgeschaltet.", "In den Einstellungen einschalten."
        )
    plan = plans.latest_plan(db, project_id, v.id)
    needs_analysis = plan is None or bool(
        plans.scenes_to_analyze(plan, plans.script_index(db, v), ss, only_missing=True)
    )
    if needs_analysis:
        body = AnalyzeIn(version_id=v.id, method=body.method, only_missing=True)
        job = _start_design(db, project, v, body, auth.user, autopilot=True, plan_id=plan_id)
        return {"stage": "analyze", "job": job_to_dict(job)}
    assert plan is not None
    online = sset.autopilot_online(ss, sset.online_state(db, project, auth.user).allowed)
    job = jobs.create_job(
        db,
        "sound_search",
        project_id,
        {"plan_id": plan.id, "auto": True, "online": online, "requested_by": auth.user.id},
        dedupe=plan.id,
    )
    return {"stage": "search", "job": job_to_dict(job)}


# ---------------------------------------------------------------------------
# Plan, Ereignisse, Prüfung und Freigabe
# ---------------------------------------------------------------------------
@router.get("/sound/plans/{plan_id}")
def get_plan(plan_id: str, auth: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    v = _plan_version(db, plan)
    if plan.status != "archived":
        plans.refresh_stale(db, plan, v)
    out = plans.plan_dict(db, plan)
    out["scenes"] = _scene_overview(db, plan, v)
    out["version"] = {"id": v.id, "number": v.number, "title": v.title, "status": v.status}
    out["previews"] = (plan.analysis or {}).get("previews", {})
    out["online"] = _online_dict(db, project, auth.user)
    return out


@router.get("/sound/plans/{plan_id}/problems")
def problems(plan_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    return plans.approval_problems(db, plan, sset.project_settings(db, project))


class SearchJobIn(BaseModel):
    event_ids: list[str] | None = Field(default=None, max_length=2000)
    online: bool = True
    accept: bool = False  # ausdrücklich: jeweils besten zulässigen Treffer übernehmen


@router.post("/sound/plans/{plan_id}/search")
def search_plan(plan_id: str, body: SearchJobIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    plans.ensure_draft(plan)
    online = body.online and sset.online_state(db, project, auth.user).allowed
    params: dict[str, Any] = {
        "plan_id": plan.id,
        "auto": True,
        "online": online,
        "requested_by": auth.user.id,
    }
    if body.event_ids:
        params["event_ids"] = body.event_ids
    if body.accept:
        params["accept"] = True
    job = jobs.create_job(db, "sound_search", project.id, params, dedupe=plan.id)
    return job_to_dict(job)


class EventBase(BaseModel):
    description: str | None = Field(default=None, max_length=500)
    query_en: str | None = Field(default=None, max_length=200)
    alt_queries: list[str] | None = Field(default=None, max_length=8)
    event_type: EventType | None = None
    category: str | None = Field(default=None, max_length=40)
    occurrence: Literal["once", "recurring", "continuous"] | None = None
    block_sid: str | None = Field(default=None, max_length=32)
    end_block_sid: str | None = Field(default=None, max_length=32)
    sentence_index: int | None = Field(default=None, ge=0, le=500)
    anchor: Anchor | None = None
    offset_ms: int | None = Field(default=None, ge=-60_000, le=600_000)
    absolute_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    duration_ms: int | None = Field(default=None, ge=0, le=1_800_000)
    gain_db: float | None = Field(default=None, ge=-60, le=12)
    pan: float | None = Field(default=None, ge=-1, le=1)
    fade_in_ms: int | None = Field(default=None, ge=0, le=60_000)
    fade_out_ms: int | None = Field(default=None, ge=0, le=60_000)
    loop: bool | None = None
    trim_start_ms: int | None = Field(default=None, ge=0, le=1_800_000)
    trim_end_ms: int | None = Field(default=None, ge=0, le=1_800_000)
    reverb: Literal["none", "room", "hall", "outdoor"] | None = None
    duck: bool | None = None
    muted: bool | None = None
    priority: Literal["required", "normal", "optional"] | None = None


class EventPatch(EventBase):
    confirmed: bool | None = None
    state: Literal["open", "skipped", "discarded"] | None = None
    clear_end_block: bool = False
    clear_duration: bool = False
    clear_trim_end: bool = False


class EventCreate(EventBase):
    chapter_sid: str | None = Field(default=None, max_length=32)
    scene_id: str | None = Field(default=None, max_length=64)


_ASCII_QUERY = re.compile(r"^[A-Za-z0-9 ,.'\-]*$")


def _apply_fields(db: Any, ev: SoundEvent, plan: SoundPlan, data: dict[str, Any]) -> None:
    v = _plan_version(db, plan)
    lookup = plans.block_lookup(plans.script_index(db, v))
    if "query_en" in data and data["query_en"] is not None:
        q = data["query_en"].strip()
        if not _ASCII_QUERY.match(q):
            raise UserFacingError(
                "Suchbegriffe bitte auf Englisch ohne Sonderzeichen.", "Beispiel: „heavy wooden door creak“."
            )
        data["query_en"] = q
    if data.get("alt_queries") is not None:
        data["alt_queries"] = [a.strip()[:200] for a in data["alt_queries"] if _ASCII_QUERY.match(a.strip())]
    for k in ("block_sid", "end_block_sid"):
        sid = data.get(k)
        if sid and sid not in lookup:
            raise UserFacingError("Der gewählte Block gehört nicht zu dieser Skriptfassung.")
    for k, val in data.items():
        if k in plans.EDITABLE_FIELDS and val is not None:
            setattr(ev, k, val)
    if data.get("block_sid"):
        b = lookup[data["block_sid"]]
        ev.chapter_sid = b["chapter_sid"]
        ev.scene_id = b["scene_key"].split(":", 1)[1] if ":" in b["scene_key"] else ""
        ev.block_fp = b["fp"]
        ev.text_ref = b["text"][:200]
        ev.stale = False
    if ev.trim_end_ms is not None and ev.trim_end_ms <= ev.trim_start_ms:
        raise UserFacingError("Das Schnittende muss nach dem Schnittanfang liegen.")
    if ev.anchor == "absolute" and ev.absolute_ms is None:
        raise UserFacingError("Für den Anker „absolut“ bitte eine Startzeit angeben.")


@router.post("/sound/plans/{plan_id}/events")
def create_event(plan_id: str, body: EventCreate, _: AuthDep, db: DB) -> dict[str, Any]:
    plan, _project = _plan_project(db, plan_id)
    plans.ensure_draft(plan)
    if not body.query_en and not body.description:
        raise UserFacingError("Bitte eine Beschreibung oder einen Suchbegriff angeben.")
    if not body.block_sid and body.anchor != "absolute":
        raise UserFacingError("Bitte einen Block als Anker wählen.")
    pos = int(db.scalar(select(func.max(SoundEvent.position)).where(SoundEvent.plan_id == plan.id)) or 0)
    ev = SoundEvent(
        plan_id=plan.id,
        project_id=plan.project_id,
        chapter_sid=body.chapter_sid or "",
        scene_id=body.scene_id or "",
        position=pos + 1,
        origin="manual",
        manual=True,
        state="open",
        confidence=1.0,
    )
    _apply_fields(db, ev, plan, body.model_dump(exclude={"chapter_sid", "scene_id"}))
    if not ev.chapter_sid:
        raise UserFacingError("Bitte ein Kapitel bzw. einen Block wählen.")
    db.add(ev)
    plans.touch_edit(plan)
    db.flush()
    project_event(plan.project_id, "sound")
    return plans.event_dict(ev, None)


def _restored_state(ev: SoundEvent) -> str:
    if ev.library_asset_id:
        return "assigned"
    return "candidates" if ev.candidates else "open"


@router.patch("/sound/events/{event_id}")
def patch_event(event_id: str, body: EventPatch, _: AuthDep, db: DB) -> dict[str, Any]:
    ev, plan, _project = _event(db, event_id)
    plans.ensure_draft(plan)
    data = body.model_dump(
        exclude_none=True,
        exclude={"confirmed", "state", "clear_end_block", "clear_duration", "clear_trim_end"},
    )
    if data:
        _apply_fields(db, ev, plan, data)
        ev.manual = True
    if body.clear_end_block:
        ev.end_block_sid = None
        ev.manual = True
    if body.clear_duration:
        ev.duration_ms = None
        ev.manual = True
    if body.clear_trim_end:
        ev.trim_end_ms = None
        ev.manual = True
    if body.confirmed is not None:
        ev.confirmed = body.confirmed
    if body.state is not None:
        ev.state = _restored_state(ev) if body.state == "open" else body.state
    ev.updated_at = utcnow()
    plans.touch_edit(plan)
    project_event(plan.project_id, "sound")
    asset = db.get(SoundLibraryAsset, ev.library_asset_id) if ev.library_asset_id else None
    return plans.event_dict(ev, asset)


@router.delete("/sound/events/{event_id}")
def delete_event(event_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Eigene Ereignisse werden gelöscht; KI-Vorschläge verworfen (damit sie nicht wiederkommen)."""
    ev, plan, _project = _event(db, event_id)
    plans.ensure_draft(plan)
    deleted = ev.origin == "manual"
    if deleted:
        db.delete(ev)
    else:
        ev.state = "discarded"
        ev.updated_at = utcnow()
    plans.touch_edit(plan)
    project_event(plan.project_id, "sound")
    return {"deleted": deleted, "discarded": not deleted}


class AssignIn(BaseModel):
    asset_id: str | None = Field(default=None, max_length=40)
    provider: ProviderName | None = None
    item_id: str | None = Field(default=None, max_length=64)


@router.post("/sound/events/{event_id}/assign")
def assign(event_id: str, body: AssignIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    ev, plan, project = _event(db, event_id)
    plans.ensure_draft(plan)
    ss = sset.project_settings(db, project)
    if body.asset_id:
        asset = library.get_asset(db, body.asset_id)
        plans.assign_asset(db, ev, asset, ss, manual=True)
        plans.touch_edit(plan)
        project_event(project.id, "sound")
        return {"event": plans.event_dict(ev, asset), "job": None}
    if not body.provider or not body.item_id:
        raise UserFacingError("Bitte ein Geräusch aus der Bibliothek oder einen Suchtreffer wählen.")
    _check_item(body.provider, body.item_id)
    st = sset.require_online(db, project, auth.user)
    if body.provider not in st.providers:
        raise UserFacingError(f"{PROVIDER_LABEL[body.provider]} ist nicht eingeschaltet.", None, 403)
    job = jobs.create_job(
        db,
        "sound_download",
        project.id,
        {
            "provider": body.provider,
            "item_id": body.item_id,
            "event_id": ev.id,
            "requested_by": auth.user.id,
        },
        dedupe=f"{body.provider}:{body.item_id}:{ev.id}",
    )
    return {"event": plans.event_dict(ev, None), "job": job_to_dict(job)}


@router.post("/sound/events/{event_id}/unassign")
def unassign(event_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    ev, plan, project = _event(db, event_id)
    plans.ensure_draft(plan)
    ev.library_asset_id = None
    ev.asset_sha256 = ""
    ev.state = "candidates" if ev.candidates else "open"
    ev.manual = True
    ev.updated_at = utcnow()
    plans.touch_edit(plan)
    project_event(project.id, "sound")
    return plans.event_dict(ev, None)


class BulkIn(BaseModel):
    event_ids: list[str] = Field(min_length=1, max_length=2000)
    action: Literal["confirm", "unconfirm", "skip", "discard", "restore", "mute", "unmute", "accept_best"]


@router.post("/sound/plans/{plan_id}/bulk")
def bulk(plan_id: str, body: BulkIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    plans.ensure_draft(plan)
    ss = sset.project_settings(db, project)
    wanted = set(body.event_ids)
    evs = [e for e in plans.events(db, plan.id) if e.id in wanted]
    changed = 0
    remote: list[str] = []
    errors: list[str] = []
    for ev in evs:
        if body.action == "confirm":
            ev.confirmed = True
        elif body.action == "unconfirm":
            ev.confirmed = False
        elif body.action == "skip":
            ev.state = "skipped"
        elif body.action == "discard":
            ev.state = "discarded"
        elif body.action == "restore":
            ev.state = _restored_state(ev)
        elif body.action in ("mute", "unmute"):
            ev.muted = body.action == "mute"
        elif body.action == "accept_best":
            best = next((c for c in ev.candidates or [] if c.get("license_ok", True)), None)
            if best is None:
                continue
            if best.get("library_id"):
                try:
                    asset = library.get_asset(db, str(best["library_id"]))
                    plans.assign_asset(db, ev, asset, ss, manual=True)
                except (UserFacingError, NotFound) as exc:
                    errors.append(f"{ev.description[:40]}: {exc.message}")
                    continue
            else:
                remote.append(ev.id)
                continue
        ev.updated_at = utcnow()
        changed += 1
    job = None
    if remote:
        online = sset.online_state(db, project, auth.user).allowed
        if not online:
            errors.append(f"{len(remote)} Online-Treffer nicht übernommen: Online-Suche nicht freigegeben.")
        else:
            job = jobs.create_job(
                db,
                "sound_search",
                project.id,
                {
                    "plan_id": plan.id,
                    "auto": True,
                    "accept": True,
                    "online": True,
                    "event_ids": remote,
                    "requested_by": auth.user.id,
                },
                dedupe=plan.id,
            )
    if changed or remote:
        plans.touch_edit(plan)
    project_event(project.id, "sound")
    return {"changed": changed, "errors": errors, "job": job_to_dict(job) if job else None}


@router.post("/sound/plans/{plan_id}/review")
def review(plan_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    plans.review(db, plan)
    project_event(project.id, "sound")
    return plans.plan_dict(db, plan, with_events=False)


class ApproveIn(BaseModel):
    skip_unresolved: bool = False


@router.post("/sound/plans/{plan_id}/approve")
def approve(plan_id: str, body: ApproveIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    res = plans.approve(db, plan, project, auth.user.id, skip_unresolved=body.skip_unresolved)
    project_event(project.id, "sound")
    return {**plans.plan_dict(db, plan, with_events=False), "result": res}


@router.post("/sound/plans/{plan_id}/reopen")
def reopen(plan_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    plans.ensure_draft(plan)
    plans.touch_edit(plan)
    project_event(project.id, "sound")
    return plans.plan_dict(db, plan, with_events=False)


# ---------------------------------------------------------------------------
# Zeitleiste und Vorschau
# ---------------------------------------------------------------------------
EST_CHARS_PER_S = 14.0
EST_PAUSE_MS = 350


def _estimated_times(
    blocks: list[dict[str, Any]], scene_id: str, specs: list[dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], float]:
    from ..sound import mix as smix

    before, after = smix.gap_needs(specs)
    times: dict[str, dict[str, Any]] = {}
    t = 0.0
    for b in blocks:
        t += before.get(b["sid"], 0) / 1000.0
        dur = max(0.6, len(b["text"] or "") / EST_CHARS_PER_S)
        times[b["sid"]] = {"start": t, "end": t + dur, "sentences": [], "scene": scene_id}
        t += dur + max(int(b.get("pause_ms") or EST_PAUSE_MS), after.get(b["sid"], 0)) / 1000.0
    return times, t


@router.get("/sound/plans/{plan_id}/timeline")
def timeline(plan_id: str, scene_key: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Spuren einer Szene: geschätzte Zeiten, nach einer Vorschau die tatsächlichen."""
    from ..sound import mix as smix

    plan, _project = _plan_project(db, plan_id)
    v = _plan_version(db, plan)
    index = plans.script_index(db, v)
    scene = next((s for c in index for s in c["scenes"] if s["key"] == scene_key), None)
    if scene is None:
        raise NotFound("Szene")
    sids = {b["sid"] for b in scene["blocks"]}
    evs = [e for e in plans.events(db, plan.id) if e.block_sid in sids and e.state != "discarded"]
    assets = {
        a.id: a
        for a in db.scalars(
            select(SoundLibraryAsset).where(
                SoundLibraryAsset.id.in_([e.library_asset_id for e in evs if e.library_asset_id])
            )
        ).all()
    }
    specs = [
        plans.event_spec(e, assets.get(e.library_asset_id or ""))
        for e in evs
        if e.state != "skipped" and not e.stale
    ]
    key = (plan.analysis or {}).get("previews", {}).get(scene_key)
    actual = None
    if key and PREVIEW_KEY.match(str(key)):
        f = plans.preview_dir(plan.project_id, plan.id) / str(key) / "timeline.json"
        if f.is_file():
            actual = json.loads(f.read_text(encoding="utf-8"))
    estimated = True
    if actual and actual.get("blocks"):
        estimated = False
        times = {
            b["stable_id"]: {
                "start": b["start"],
                "end": b["end"],
                "sentences": [],
                "scene": scene["scene_id"],
            }
            for b in actual["blocks"]
        }
        total = float(actual.get("duration") or 0)
        placed_d = {p["stable_id"]: p for p in actual.get("layout", [])}
    else:
        times, total = _estimated_times(scene["blocks"], scene["scene_id"], specs)
        placed, _probs = smix.place(specs, times, total, estimated=True)
        placed_d = {p.spec["stable_id"]: p.to_dict() for p in placed}
    lanes: dict[str, list[dict[str, Any]]] = {"narrator": [], "voices": [], "fx": [], "amb": [], "mus": []}
    for b in scene["blocks"]:
        t = times.get(b["sid"])
        if t is None:
            continue
        lane = "narrator" if b["role_kind"] == "narrator" else "voices"
        lanes[lane].append(
            {
                "kind": "block",
                "sid": b["sid"],
                "role": b["role"],
                "text": b["text"][:160],
                "start": round(float(t["start"]), 3),
                "end": round(float(t["end"]), 3),
            }
        )
    lane_of = {"ambience": "amb", "music": "mus", "silence": "amb"}
    for e in evs:
        p = placed_d.get(e.stable_id)
        asset = assets.get(e.library_asset_id or "")
        lanes[lane_of.get(e.event_type, "fx")].append(
            {
                "kind": "event",
                "id": e.id,
                "stable_id": e.stable_id,
                "description": e.description,
                "event_type": e.event_type,
                "state": e.state,
                "muted": e.muted,
                "stale": e.stale,
                "loop": e.loop,
                "gain_db": e.gain_db,
                "pan": e.pan,
                "fade_in_ms": e.fade_in_ms,
                "fade_out_ms": e.fade_out_ms,
                "anchor": e.anchor,
                "offset_ms": e.offset_ms,
                "has_asset": asset is not None,
                "asset_title": asset.title if asset else None,
                "start": p["start"] if p else None,
                "end": p["end"] if p else None,
            }
        )
    return {
        "scene_key": scene_key,
        "estimated": estimated,
        "duration": round(total, 3),
        "lanes": lanes,
        "preview": (
            {"key": key, "tracks": actual.get("tracks", {}), "created_at": actual.get("created_at")}
            if actual
            else None
        ),
    }


class PreviewIn(BaseModel):
    scene_key: str = Field(min_length=1, max_length=120)


@router.post("/sound/plans/{plan_id}/preview")
def start_preview(plan_id: str, body: PreviewIn, _: AuthDep, db: DB) -> dict[str, Any]:
    plan, project = _plan_project(db, plan_id)
    v = _plan_version(db, plan)
    if not any(s["key"] == body.scene_key for c in plans.script_index(db, v) for s in c["scenes"]):
        raise NotFound("Szene")
    job = jobs.create_job(
        db,
        "sound_preview",
        project.id,
        {"plan_id": plan.id, "scene_key": body.scene_key},
        dedupe=f"{plan.id}:{body.scene_key}"[:150],
    )
    return job_to_dict(job)


@router.get("/sound/plans/{plan_id}/preview/{key}/{track}")
def preview_track(
    plan_id: str, key: str, track: str, _: AuthDep, db: DB, download: bool = False
) -> FileResponse:
    plan, _project = _plan_project(db, plan_id)
    if not PREVIEW_KEY.match(key) or track not in PREVIEW_TRACKS:
        raise NotFound("Vorschau")
    path = plans.preview_dir(plan.project_id, plan.id) / key / f"{track}.mp3"
    name = f"Szenenvorschau {track} {key[:8]}.mp3" if download else None
    return _send(storage.rel(path), name)


# ---------------------------------------------------------------------------
# Geräuschbibliothek
# ---------------------------------------------------------------------------
@router.get("/sound/library")
def list_library(
    auth: AuthDep,
    db: DB,
    q: str = "",
    kind: str = "",
    license: str = "",
    provider: str = "",
    status: str = "",
    mine: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    page = max(1, page)
    page_size = max(1, min(200, page_size))
    stmt = select(SoundLibraryAsset)
    if not auth.user.is_admin or mine:
        stmt = stmt.where(library.visible_clause(auth.user.id))
    if mine:
        stmt = stmt.where(SoundLibraryAsset.owner_id == auth.user.id)
    if q.strip():
        like = f"%{q.strip()[:80].replace('%', '').replace('_', '')}%"
        stmt = stmt.where(
            or_(
                SoundLibraryAsset.title.ilike(like),
                SoundLibraryAsset.description.ilike(like),
                SoundLibraryAsset.author.ilike(like),
                SoundLibraryAsset.category.ilike(like),
            )
        )
    if kind:
        stmt = stmt.where(SoundLibraryAsset.kind == kind)
    if license:
        stmt = stmt.where(SoundLibraryAsset.license_code == license)
    if provider:
        stmt = stmt.where(SoundLibraryAsset.provider == provider)
    if status:
        stmt = stmt.where(SoundLibraryAsset.status == status)
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = db.scalars(
        stmt.order_by(SoundLibraryAsset.imported_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "items": [library.asset_dict(db, r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/sound/library-stats")
def library_stats(_: AuthDep, db: DB) -> dict[str, Any]:
    used = int(library.library_bytes(db))
    count = int(db.scalar(select(func.count(SoundLibraryAsset.id))) or 0)
    return {"bytes": used, "count": count, "limit_bytes": get_settings().sound_library_max_bytes}


@router.get("/sound/library/{asset_id}")
def get_library_asset(asset_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    asset = library.get_asset(db, asset_id)
    return {**library.asset_dict(db, asset, usage=True), "can_edit": library.can_edit(db, asset)}


@router.get("/sound/library/{asset_id}/audio")
def library_audio(asset_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    asset = library.get_asset(db, asset_id)
    name = f"{asset.title[:100]}{Path(asset.path).suffix.lower()}" if download and asset.path else None
    return _send(asset.path, name)


class AssetPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=2000)
    tags: list[str] | None = Field(default=None, max_length=30)
    category: str | None = Field(default=None, max_length=40)
    kind: Literal["effect", "foley", "ambience", "music"] | None = None
    loopable: bool | None = None
    visibility: Literal["private", "shared"] | None = None
    edit_notes: str | None = Field(default=None, max_length=2000)
    license_code: str | None = Field(default=None, max_length=20)
    license_version: str | None = Field(default=None, max_length=10)
    author: str | None = Field(default=None, max_length=200)
    source_url: str | None = Field(default=None, max_length=500)
    confirm_license: bool | None = None


@router.patch("/sound/library/{asset_id}")
def patch_library_asset(asset_id: str, body: AssetPatch, auth: AuthDep, db: DB) -> dict[str, Any]:
    asset = library.get_asset(db, asset_id)
    if not library.can_edit(db, asset):
        raise UserFacingError(
            "Nur wer das Geräusch importiert hat oder die Administration darf es ändern.", None, 403
        )
    data = body.model_dump(exclude_none=True)
    lic_fields = {"license_code", "license_version", "author", "source_url"}
    if lic_fields & data.keys() and asset.provider != "upload":
        raise UserFacingError(
            "Lizenzangaben von Anbietern werden nicht geändert.",
            "Bei Zweifeln das Geräusch entfernen und ein anderes wählen.",
            409,
        )
    if "license_code" in data and data["license_code"] not in licenses.LICENSES:
        raise UserFacingError("Unbekannter Lizenzcode.")
    for k in (
        "title",
        "description",
        "category",
        "kind",
        "loopable",
        "visibility",
        "edit_notes",
        *lic_fields,
    ):
        if k in data:
            setattr(asset, k, data[k])
    if "tags" in data:
        asset.tags = [t.strip().lower()[:40] for t in data["tags"] if t.strip()][:30]
    if lic_fields & data.keys():
        asset.license_url = licenses.license_url(asset.license_code, asset.license_version)
        asset.attribution = licenses.attribution_text(
            title=asset.title,
            author=asset.author,
            code=asset.license_code,
            version=asset.license_version,
            url=asset.license_url,
            source_url=asset.source_url,
        )
        asset.license_confirmed_at = None
        asset.license_confirmed_by = None
    if body.confirm_license is True:
        if asset.license_code == "unknown":
            raise UserFacingError(
                "Eine unbekannte Lizenz kann nicht bestätigt werden.", "Lizenz zuerst angeben."
            )
        asset.license_confirmed_at = utcnow()
        asset.license_confirmed_by = auth.user.id
    elif body.confirm_license is False:
        asset.license_confirmed_at = None
        asset.license_confirmed_by = None
    return {**library.asset_dict(db, asset, usage=True), "can_edit": True}


@router.delete("/sound/library/{asset_id}")
def delete_library_asset(asset_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    asset = library.get_asset(db, asset_id)
    library.delete_asset(db, asset)
    return {"deleted": True}


@router.post("/sound/library/{asset_id}/verify")
def verify_library_asset(asset_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    asset = library.get_asset(db, asset_id)
    st = library.refresh_status(db, asset, deep=True)
    return {"status": st}


@router.post("/sound/library/cleanup")
def cleanup_library(auth: AuthDep, db: DB) -> dict[str, int]:
    res = library.cleanup_unused(db, owner_id=auth.user.id, is_admin=bool(auth.user.is_admin))
    res["cache_entries"] = sound_search.purge_cache(db)
    return res


UPLOAD_LICENSES = ("cc0", "pdm", "by", "by-sa", "by-nc", "by-nc-sa", "own", "other")


@router.post("/sound/library/upload")
async def upload(
    file: UploadFile,
    auth: AuthDep,
    db: DB,
    title: str = Form(..., min_length=1, max_length=300),
    license_code: str = Form(...),
    rights_confirmed: bool = Form(False),
    license_version: str = Form("", max_length=10),
    author: str = Form("", max_length=200),
    source_url: str = Form("", max_length=500),
    kind: str = Form("effect"),
    loopable: bool = Form(False),
    tags: str = Form("", max_length=600),
    visibility: str = Form("private"),
) -> dict[str, Any]:
    """Eigene Geräusche hochladen. Die Rechtebestätigung wird serverseitig erzwungen."""
    if not rights_confirmed:
        raise UserFacingError(
            "Bitte bestätigen, dass du die Datei unter der angegebenen Lizenz verwenden darfst.", None, 403
        )
    if license_code not in UPLOAD_LICENSES:
        raise UserFacingError(
            "Bitte eine Lizenz wählen.", "Unbekannte Lizenzen werden nicht ungeprüft übernommen."
        )
    if kind not in library.KINDS or visibility not in ("private", "shared"):
        raise UserFacingError("Ungültige Angaben.")
    ext = Path(file.filename or "").suffix.lower().lstrip(".")
    if ext not in ("mp3", "m4a", "wav", "flac", "ogg", "oga"):
        raise UserFacingError("Nur MP3, M4A, WAV, FLAC oder OGG.")
    limit = get_settings().sound_max_download_bytes
    storage.require_free_space(limit)
    tmp = storage.tmp_dir() / f"sound-upload-{pysecrets.token_hex(8)}.{ext}"
    size = 0
    try:
        with open(tmp, "wb") as f:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise UserFacingError(f"Datei größer als {limit // (1024 * 1024)} MB.")
                f.write(chunk)
        meta = {
            "title": title.strip(),
            "author": author.strip(),
            "source_url": source_url.strip()
            if source_url.strip().startswith(("http://", "https://"))
            else "",
            "license_code": license_code,
            "license_version": license_version.strip(),
            "kind": kind,
            "loopable": loopable,
            "tags": [t.strip().lower()[:40] for t in tags.split(",") if t.strip()][:30],
        }
        asset = library.import_file(
            db,
            tmp,
            provider="upload",
            provider_item_id=None,
            quality="original",
            meta=meta,
            owner_id=auth.user.id,
            visibility=visibility,
        )
    finally:
        tmp.unlink(missing_ok=True)
    if license_code in ("other", "own"):
        asset.license_confirmed_at = utcnow()
        asset.license_confirmed_by = auth.user.id
    return {**library.asset_dict(db, asset, usage=True), "can_edit": True}


# ---------------------------------------------------------------------------
# Interaktive Suche, Vorschau und Import
# ---------------------------------------------------------------------------
class SearchIn(BaseModel):
    project_id: str
    query_en: str = Field(min_length=2, max_length=200)
    alternatives: list[str] = Field(default_factory=list, max_length=6)
    event_type: EventType = "effect"
    duration_s: float | None = Field(default=None, ge=0, le=1800)
    online: bool = False
    providers: list[Literal["local", "freesound", "openverse"]] | None = None
    event_id: str | None = None


@router.post("/sound/search")
def search(body: SearchIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    project = get_project(db, body.project_id)
    if not _ASCII_QUERY.match(body.query_en):
        raise UserFacingError("Suchbegriffe bitte auf Englisch ohne Sonderzeichen.")
    ss = sset.project_settings(db, project)
    st = sset.online_state(db, project, auth.user)
    if not body.online:
        st = sset.OnlineState(False, "Nur lokale Bibliothek angefragt.", (), st.mode)
    outcome = sound_search.search_all(
        db,
        query_en=body.query_en,
        alternatives=[a for a in body.alternatives if _ASCII_QUERY.match(a)],
        event_type=body.event_type,
        wanted_duration_s=body.duration_s,
        policy=licenses.Policy.of(ss),
        online=st,
        user_id=auth.user.id,
        providers=list(body.providers) if body.providers else None,
    )
    cands = [c.to_dict() for c in outcome.candidates]
    if body.event_id:
        ev, _plan, ev_project = _event(db, body.event_id)
        if ev_project.id == project.id:
            ev.candidates = cands
            ev.search_log = [
                *outcome.log,
                {"provider": "summary", "used": outcome.used_provider, "fallback": outcome.fallback_reason},
            ]
            if ev.state in ("open", "missing") and cands:
                ev.state = "candidates"
            ev.updated_at = utcnow()
    return {
        "candidates": cands,
        "log": outcome.log,
        "used_provider": outcome.used_provider,
        "fallback_reason": outcome.fallback_reason,
        "online": _online_dict(db, project, auth.user),
    }


@router.get("/sound/preview/{provider}/{item_id}")
def online_preview(
    provider: ProviderName, item_id: str, project_id: str, auth: AuthDep, db: DB
) -> FileResponse:
    """Vorschau eines Online-Treffers über den Server (geprüft, zwischengespeichert)."""
    _check_item(provider, item_id)
    project = get_project(db, project_id)
    st = sset.require_online(db, project, auth.user)
    if provider not in st.providers:
        raise UserFacingError(f"{PROVIDER_LABEL[provider]} ist nicht eingeschaltet.", None, 403)
    cache = storage.ensure_dir(storage.tmp_dir() / "sound-previews")
    for p in cache.glob(f"{provider}-{item_id}.*"):
        if p.is_file():
            return FileResponse(
                p, media_type="audio/mpeg" if p.suffix == ".mp3" else "audio/ogg", headers=_NOCACHE
            )
    hit = sound_search.recall_hit(db, provider, item_id)
    prov = sset.build_provider(db, provider)
    tmp = prov.fetch_preview(hit, max_bytes=get_settings().sound_max_preview_bytes)
    try:
        from ..sound import net

        ext, _info = net.validate_download(tmp)
        target = cache / f"{provider}-{item_id}.{ext}"
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    mt = {
        "mp3": "audio/mpeg",
        "ogg": "audio/ogg",
        "wav": "audio/wav",
        "flac": "audio/flac",
        "m4a": "audio/mp4",
    }
    return FileResponse(target, media_type=mt.get(ext, "application/octet-stream"), headers=_NOCACHE)


_NOCACHE = {"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"}


class ImportIn(BaseModel):
    project_id: str
    provider: ProviderName
    item_id: str = Field(max_length=64)
    event_id: str | None = None


@router.post("/sound/import")
def import_online(body: ImportIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    _check_item(body.provider, body.item_id)
    project = get_project(db, body.project_id)
    st = sset.require_online(db, project, auth.user)
    if body.provider not in st.providers:
        raise UserFacingError(f"{PROVIDER_LABEL[body.provider]} ist nicht eingeschaltet.", None, 403)
    if body.event_id:
        _ev, plan, ev_project = _event(db, body.event_id)
        if ev_project.id != project.id:
            raise NotFound("Ereignis")
        plans.ensure_draft(plan)
    job = jobs.create_job(
        db,
        "sound_download",
        project.id,
        {
            "provider": body.provider,
            "item_id": body.item_id,
            "event_id": body.event_id,
            "requested_by": auth.user.id,
        },
        dedupe=f"{body.provider}:{body.item_id}:{body.event_id or '-'}",
    )
    return job_to_dict(job)
