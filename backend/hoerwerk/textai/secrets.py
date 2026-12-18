"""API-Schlüssel für Text-KI-Anbieter.

Zwei erlaubte Wege:

1. **Serverseitiges Secret** (empfohlen auf TrueNAS): Datei ``<HOERWERK_TEXTAI_SECRETS_DIR>/
   hoerwerk_textai_key_<name>`` (schreibgeschützt eingebunden) oder Umgebungsvariable
   ``HOERWERK_TEXTAI_KEY_<NAME>``. Der Browser wählt nur einen der vom Server gemeldeten Namen – nie einen
   Pfad oder Variablennamen.
2. **Eingabe in der Weboberfläche**: nur über HTTPS bzw. Loopback und nur, wenn ein separater
   Master-Schlüssel bereitgestellt ist. Ablage verschlüsselt in PostgreSQL mit Fernet (AES-CBC + HMAC,
   Bibliothek ``cryptography``), Schlüsselversion je Datensatz. Der Klartext enthält Profil-ID und
   Ziel-Fingerabdruck: Ein Schlüssel kann so nicht unbemerkt an ein anderes Ziel gehen.

Schlüssel werden nie zurück an den Browser gegeben, nie geloggt und nie in Job-Parametern abgelegt.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..config import get_settings

SLOT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_FILE_PREFIX = "hoerwerk_textai_key_"
_ENV_PREFIX = "HOERWERK_TEXTAI_KEY_"


# ---------------------------------------------------------------------------
# Serverseitige Secrets
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Slot:
    name: str
    origin: str  # "datei" | "umgebung"


def available_slots() -> list[Slot]:
    """Vom Server bereitgestellte Schlüsselnamen (ohne Werte)."""
    out: dict[str, Slot] = {}
    d = get_settings().textai_secrets_dir
    try:
        for p in sorted(d.iterdir()) if d.is_dir() else []:
            if p.name.startswith(_FILE_PREFIX):
                name = p.name[len(_FILE_PREFIX) :].lower()
                if SLOT_RE.match(name) and p.is_file():
                    out[name] = Slot(name, "datei")
    except OSError:
        pass
    for k in os.environ:
        if k.startswith(_ENV_PREFIX):
            name = k[len(_ENV_PREFIX) :].lower()
            if SLOT_RE.match(name) and name not in out and os.environ.get(k):
                out[name] = Slot(name, "umgebung")
    return sorted(out.values(), key=lambda s: s.name)


def read_slot(name: str) -> str | None:
    if not SLOT_RE.match(name or ""):
        return None
    p = get_settings().textai_secrets_dir / f"{_FILE_PREFIX}{name}"
    try:
        if p.is_file():
            value = p.read_text(encoding="utf-8").strip()
            if value:
                return value
    except OSError:
        return None
    value = os.environ.get(f"{_ENV_PREFIX}{name.upper()}", "").strip()
    return value or None


# ---------------------------------------------------------------------------
# Master-Schlüssel und verschlüsselte Ablage
# ---------------------------------------------------------------------------
def _read_key(path: Path, env_value: str) -> str:
    try:
        if path.is_file():
            v = path.read_text(encoding="utf-8").strip()
            if v:
                return v
    except OSError:
        pass
    return (env_value or "").strip()


def _derive(material: str) -> tuple[str, Fernet]:
    """Leitet aus beliebigem, ausreichend langem Material (z. B. ``openssl rand -base64 32``) per HKDF einen
    Fernet-Schlüssel ab. Die Schlüssel-ID ist ein kurzer Hash, kein Geheimnis."""
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"hoerwerk-textai-v1", info=b"fernet").derive(
        material.encode()
    )
    kid = hashlib.sha256(b"hoerwerk-textai-keyid" + raw).hexdigest()[:12]
    return kid, Fernet(base64.urlsafe_b64encode(raw))


class MasterKeys:
    def __init__(self) -> None:
        s = get_settings()
        self.current: tuple[str, Fernet] | None = None
        self.previous: tuple[str, Fernet] | None = None
        self.problem: str | None = None
        cur = _read_key(s.textai_master_key_file, s.textai_master_key)
        prev = _read_key(s.textai_master_key_previous_file, s.textai_master_key_previous)
        if cur:
            if len(cur) < 32:
                self.problem = "Der Master-Schlüssel ist zu kurz (mindestens 32 Zeichen)."
            else:
                self.current = _derive(cur)
        if prev and len(prev) >= 32:
            self.previous = _derive(prev)

    @property
    def available(self) -> bool:
        return self.current is not None

    @property
    def key_id(self) -> str | None:
        return self.current[0] if self.current else None

    def by_id(self, kid: str) -> Fernet | None:
        for k in (self.current, self.previous):
            if k and k[0] == kid:
                return k[1]
        return None


def master_keys() -> MasterKeys:
    return MasterKeys()


class SecretLocked(Exception):
    """Schlüssel nicht verfügbar (Master-Schlüssel fehlt/falsch oder Ziel geändert)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def encrypt_key(api_key: str, *, profile_id: str, target_fp: str) -> tuple[bytes, str]:
    mk = master_keys()
    if not mk.current:
        raise SecretLocked("Kein Master-Schlüssel bereitgestellt.")
    kid, f = mk.current
    payload = json.dumps({"v": 1, "k": api_key, "p": profile_id, "t": target_fp}).encode()
    return f.encrypt(payload), kid


def decrypt_key(token: bytes, key_id: str, *, profile_id: str, target_fp: str) -> str:
    f = master_keys().by_id(key_id)
    if f is None:
        raise SecretLocked("Der passende Master-Schlüssel fehlt.")
    try:
        data = json.loads(f.decrypt(bytes(token)))
    except (InvalidToken, ValueError) as exc:
        raise SecretLocked("Der gespeicherte Schlüssel lässt sich nicht entschlüsseln.") from exc
    if data.get("p") != profile_id or data.get("t") != target_fp:
        raise SecretLocked("Der Schlüssel gehört zu einem anderen Profil oder Ziel.")
    return str(data.get("k") or "")


def reencrypt(token: bytes, key_id: str) -> tuple[bytes, str] | None:
    """Rotation: mit dem aktuellen Master-Schlüssel neu verschlüsseln (Inhalt unverändert)."""
    mk = master_keys()
    if not mk.current:
        raise SecretLocked("Kein aktueller Master-Schlüssel.")
    if key_id == mk.current[0]:
        return None
    f = mk.by_id(key_id)
    if f is None:
        raise SecretLocked("Der bisherige Master-Schlüssel fehlt (HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS).")
    try:
        plain = f.decrypt(bytes(token))
    except InvalidToken as exc:
        raise SecretLocked("Entschlüsselung mit dem bisherigen Master-Schlüssel fehlgeschlagen.") from exc
    return mk.current[1].encrypt(plain), mk.current[0]


def mask_hint(api_key: str) -> str:
    """Kein Teil des Schlüssels – nur dessen Länge als Plausibilitätshinweis."""
    return f"{len(api_key)} Zeichen"
