"""Globale und projektbezogene Soundstudio-Einstellungen, Online-Freigaben und Anbieterauswahl.

Betriebsarten (global, nur Administration):
* ``local`` – Nur lokal (Standard nach Installation und Update): keine Online-Zugriffe.
* ``hybrid`` – zuerst die lokale Bibliothek, online nur wenn lokal nichts Passendes gefunden wird.
* ``online`` – lokale Bibliothek und Online-Anbieter werden immer gemeinsam durchsucht.

Online-Zugriff erfordert zusätzlich: keine globale Offline-Konfiguration (``HOERWERK_SOUND_OFFLINE``),
eingeschalteten Anbieter, Berechtigung des Kontos (beim Auslösen) und die Projektfreigabe. Die
Betriebsart der Text-KI bleibt davon unberührt.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from ..config import get_settings
from ..errors import UserFacingError
from ..models import AppSetting, Project, SoundSettings, User, utcnow
from . import secrets as sound_secrets
from .types import SoundProviderError

MODES = ("local", "hybrid", "online")
DEFAULT_GLOBAL: dict[str, Any] = {
    "mode": "local",
    "freesound": {"enabled": False, "oauth_client_id": ""},
    "openverse": {"enabled": False},
}
KEY = "sound"


def get_global(db: Session) -> dict[str, Any]:
    row = db.get(AppSetting, KEY)
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    out: dict[str, Any] = {
        "mode": value.get("mode") if value.get("mode") in MODES else "local",
        "freesound": {**DEFAULT_GLOBAL["freesound"], **(value.get("freesound") or {})},
        "openverse": {**DEFAULT_GLOBAL["openverse"], **(value.get("openverse") or {})},
    }
    return out


def set_global(db: Session, value: dict[str, Any]) -> dict[str, Any]:
    cur = get_global(db)
    if "mode" in value:
        if value["mode"] not in MODES:
            raise UserFacingError("Unbekannte Betriebsart.")
        cur["mode"] = value["mode"]
    for p in ("freesound", "openverse"):
        if isinstance(value.get(p), dict):
            cur[p] = {**cur[p], **{k: v for k, v in value[p].items() if k in DEFAULT_GLOBAL[p]}}
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=cur))
    else:
        row.value = cur
        row.updated_at = utcnow()
    return cur


def offline() -> bool:
    return bool(get_settings().sound_offline)


def project_settings(db: Session, project: Project) -> SoundSettings:
    """Einstellungen des Projekts (für Altprojekte bei Bedarf angelegt: Hörbuch → Soundstudio aus)."""
    row = db.get(SoundSettings, project.id)
    if row is None:
        row = defaults_for(project.id, project.kind)
        db.add(row)
        db.flush()
    return row


def defaults_for(project_id: str, kind: str) -> SoundSettings:
    radio = kind == "radio_play"
    return SoundSettings(
        project_id=project_id,
        enabled=radio,
        use_sfx=True,
        use_ambience=True,
        use_music=False,
        auto_plan=radio,
        auto_search=radio,
        auto_import=False,
        require_confirmation=True,
        intensity="balanced",
        automation="assisted",
        min_confidence=0.75,
        commercial_use=False,
        allow_nc=False,
        allow_by_sa=True,
    )


def settings_dict(row: SoundSettings) -> dict[str, Any]:
    return {
        "enabled": row.enabled,
        "use_sfx": row.use_sfx,
        "use_ambience": row.use_ambience,
        "use_music": row.use_music,
        "auto_plan": row.auto_plan,
        "auto_search": row.auto_search,
        "auto_import": row.auto_import,
        "require_confirmation": row.require_confirmation,
        "intensity": row.intensity,
        "automation": row.automation,
        "min_confidence": row.min_confidence,
        "commercial_use": row.commercial_use,
        "allow_nc": row.allow_nc,
        "allow_by_sa": row.allow_by_sa,
        "online_consent_at": row.online_consent_at.isoformat() if row.online_consent_at else None,
    }


@dataclass(frozen=True)
class OnlineState:
    allowed: bool
    reason: str
    providers: tuple[str, ...]  # nutzbare Online-Anbieter in Suchreihenfolge
    mode: str


def provider_configured(db: Session, name: str) -> bool:
    if name == "freesound":
        return bool(sound_secrets.get_secret(db, "freesound") or _oauth(db))
    return name == "openverse"  # anonym nutzbar


def _oauth(db: Session) -> dict[str, Any] | None:
    return sound_secrets.get_json(db, "freesound_oauth")


def autopilot_online(ss: SoundSettings, online_allowed: bool) -> bool:
    """Online-Suche im Automatikablauf: nur mit Freigabe und eingeschalteter automatischer Online-Suche
    (bzw. Stufe „Automatisch“). Sonst sucht die Automatik nur in der lokalen Bibliothek."""
    return bool(online_allowed and (ss.auto_search or ss.automation == "automatic"))


def online_state(db: Session, project: Project | None, user: User | None = None) -> OnlineState:
    """Ob Online-Suchen für dieses Projekt (und ggf. dieses Konto) gerade zulässig sind."""
    g = get_global(db)
    providers = tuple(p for p in ("freesound", "openverse") if g[p].get("enabled"))
    if offline():
        return OnlineState(
            False, "Die Installation ist offline konfiguriert (HOERWERK_SOUND_OFFLINE).", (), "local"
        )
    if g["mode"] == "local":
        return OnlineState(False, "Betriebsart „Nur lokal“ – Online-Suchen sind abgeschaltet.", (), "local")
    if not providers:
        return OnlineState(False, "Kein Online-Anbieter eingeschaltet.", (), g["mode"])
    if user is not None and not (user.is_admin or user.allow_online_sound):
        return OnlineState(False, "Dein Konto darf keine Online-Geräuschsuchen auslösen.", (), g["mode"])
    if project is not None:
        row = db.get(SoundSettings, project.id)
        if row is None or row.online_consent_at is None:
            return OnlineState(
                False, "Für dieses Projekt ist die Online-Suche noch nicht freigegeben.", (), g["mode"]
            )
    return OnlineState(True, "", providers, g["mode"])


def require_online(db: Session, project: Project | None, user: User | None) -> OnlineState:
    st = online_state(db, project, user)
    if not st.allowed:
        raise SoundProviderError("not_allowed", st.reason, _hint(st.reason), status_code=403)
    return st


def _hint(reason: str) -> str:
    if "Konto" in reason:
        return "Bitte die Administration um die Berechtigung „Online-Geräuschsuche“."
    if "Projekt" in reason:
        return "Im Soundstudio unter „Einstellungen“ die Online-Suche für dieses Projekt freigeben."
    return "Die Administration kann Online-Anbieter unter Einrichtung → Soundstudio einschalten."


def build_provider(db: Session, name: str, transport: Any = None) -> Any:
    """Erzeugt den Anbieter mit serverseitig aufgelösten Zugangsdaten (nie aus dem Browser)."""
    from .providers.freesound import FreesoundProvider, exchange_code
    from .providers.openverse import OpenverseProvider

    if name == "freesound":
        key = sound_secrets.get_secret(db, "freesound")
        token = None
        oauth = _oauth(db)
        if oauth and oauth.get("access_token"):
            token = str(oauth["access_token"])
            if float(oauth.get("expires_at") or 0) < time.time() and oauth.get("refresh_token"):
                cid = str(get_global(db)["freesound"].get("oauth_client_id") or "")
                if cid:
                    try:
                        fresh = exchange_code(
                            cid,
                            sound_secrets.get_secret(db, "freesound_client_secret"),
                            refresh_token=str(oauth["refresh_token"]),
                            transport=transport,
                        )
                        sound_secrets.set_json(
                            db, "freesound_oauth", fresh, {"expires_at": fresh["expires_at"]}
                        )
                        token = fresh["access_token"]
                    except SoundProviderError:
                        token = None
                else:
                    token = None
        return FreesoundProvider(key, token, transport=transport)
    if name == "openverse":
        return OpenverseProvider(sound_secrets.get_json(db, "openverse_client"), transport=transport)
    raise ValueError(name)
