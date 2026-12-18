"""Zugangsdaten der Geräuschanbieter.

Quellen (in dieser Reihenfolge):
1. Server-Secret-Datei ``<HOERWERK_TEXTAI_SECRETS_DIR>/hoerwerk_sound_key_<name>`` bzw. Umgebungsvariable
   ``HOERWERK_SOUND_KEY_<NAME>`` (nur in ``api`` und ``worker``).
2. In der Einrichtung eingegebener Wert, verschlüsselt mit dem vorhandenen Master-Schlüssel
   (Fernet, an Namen und Ziel gebunden).

Werte verlassen nie den Server: keine Ausgabe an den Browser, in Logs, SSE, Auftragsparametern oder
Fehlermeldungen. Nach außen gibt es nur „hinterlegt ja/nein“ und die Quelle.
"""

from __future__ import annotations

import json
import os
from typing import Any

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import SoundSecret, utcnow
from ..textai.secrets import SecretLocked, decrypt_key, encrypt_key
from .net import api_policy

_FILE_PREFIX = "hoerwerk_sound_key_"
_ENV_PREFIX = "HOERWERK_SOUND_KEY_"

# Name → Anbieter (für die Zielbindung)
NAMES = {
    "freesound": "freesound",  # Freesound API-Schlüssel (Token-Authentifizierung)
    "freesound_client_secret": "freesound",  # optional für OAuth2 (Originaldateien)
    "freesound_oauth": "freesound",  # JSON: access_token, refresh_token, expires_at
    "openverse_client": "openverse",  # JSON: client_id, client_secret (optional)
}


def _slot_value(name: str) -> str | None:
    p = get_settings().textai_secrets_dir / f"{_FILE_PREFIX}{name}"
    try:
        if p.is_file():
            v = p.read_text(encoding="utf-8").strip()
            if v:
                return v
    except OSError:
        return None
    v = os.environ.get(f"{_ENV_PREFIX}{name.upper()}", "").strip()
    return v or None


def _target_fp(name: str) -> str:
    return api_policy(NAMES[name]).target.fingerprint


def get_secret(db: Session, name: str) -> str | None:
    if name not in NAMES:
        return None
    v = _slot_value(name)
    if v:
        return v
    row = db.get(SoundSecret, name)
    if row is None:
        return None
    try:
        return decrypt_key(row.ciphertext, row.key_id, profile_id=f"sound:{name}", target_fp=_target_fp(name))
    except SecretLocked:
        return None


def source_of(db: Session, name: str) -> str | None:
    """ "datei"/"umgebung"/"verschluesselt"/"gesperrt" oder ``None`` – nie der Wert."""
    p = get_settings().textai_secrets_dir / f"{_FILE_PREFIX}{name}"
    try:
        if p.is_file() and p.read_text(encoding="utf-8").strip():
            return "datei"
    except OSError:
        pass
    if os.environ.get(f"{_ENV_PREFIX}{name.upper()}", "").strip():
        return "umgebung"
    row = db.get(SoundSecret, name)
    if row is None:
        return None
    return "verschluesselt" if get_secret(db, name) is not None else "gesperrt"


def set_secret(db: Session, name: str, value: str, meta: dict[str, Any] | None = None) -> None:
    if name not in NAMES:
        raise ValueError(name)
    token, kid = encrypt_key(value, profile_id=f"sound:{name}", target_fp=_target_fp(name))
    row = db.get(SoundSecret, name)
    if row is None:
        row = SoundSecret(
            name=name, ciphertext=token, key_id=kid, target_fp=_target_fp(name), meta=meta or {}
        )
        db.add(row)
    else:
        row.ciphertext, row.key_id, row.target_fp = token, kid, _target_fp(name)
        row.meta = meta or {}
        row.updated_at = utcnow()
    db.flush()


def delete_secret(db: Session, name: str) -> None:
    row = db.get(SoundSecret, name)
    if row is not None:
        db.delete(row)
        db.flush()


def get_json(db: Session, name: str) -> dict[str, Any] | None:
    raw = get_secret(db, name)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def set_json(db: Session, name: str, data: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
    set_secret(db, name, json.dumps(data), meta)


def secret_values(db: Session) -> list[str]:
    """Alle bekannten Geheimnisse (zum Entfernen aus Diagnosetexten)."""
    out: list[str] = []
    for name in NAMES:
        v = get_secret(db, name)
        if not v:
            continue
        out.append(v)
        try:
            data = json.loads(v)
        except ValueError:
            continue
        if isinstance(data, dict):
            out.extend(str(x) for x in data.values() if isinstance(x, str) and len(x) >= 6)
    return out
