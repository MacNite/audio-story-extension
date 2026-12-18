"""Abgesicherte Verbindungen zu Geräuschanbietern.

* API-Aufrufe gehen nur an den fest hinterlegten offiziellen Host (HTTPS, Zertifikatsprüfung,
  öffentliche Adressen) – technisch über den Zielschutz der Text-KI (``textai.netguard``): eigene
  Namensauflösung je Verbindung, Verbindung zur geprüften IP (kein DNS-Rebinding), keine Proxys aus der
  Umgebung, keine automatischen Weiterleitungen.
* Downloads: Anbieter-URLs werden nie ungeprüft übernommen. Jede URL (auch jede Weiterleitung, höchstens
  drei) muss HTTPS sein, auf einen freigegebenen Audio-Host zeigen und zu öffentlichen Adressen
  auflösen. Zugangsdaten werden nur an den API-Host gesendet, nie an Weiterleitungsziele.
* Größen- und Zeitgrenzen, Inhaltstyp-Prüfung, Streaming in eine temporäre Datei; danach Prüfung des
  Audioformats (Signatur + ffprobe) und der Dauer.
* Testmodus: alle Anbieter gegen einen lokalen Mock-Server (``HOERWERK_SOUND_TEST_BASE``).
"""

from __future__ import annotations

import contextlib
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from .. import audio, storage
from ..config import get_settings
from ..textai.errors import ProviderError
from ..textai.netguard import GuardedTransport, Policy, Target, build_client, normalize_url
from .types import SoundProviderError

API_BASE = {
    "freesound": "https://freesound.org/apiv2",
    "openverse": "https://api.openverse.org/v1",
}
TEST_SUFFIX = {"freesound": "/freesound/apiv2", "openverse": "/openverse/v1"}

# Hosts, von denen Audiodateien geladen werden dürfen. ".domain" schließt Subdomains ein.
DEFAULT_DOWNLOAD_HOSTS = (
    "freesound.org",
    "cdn.freesound.org",
    "upload.wikimedia.org",
    "ccmixter.org",
    ".storage.jamendo.com",
    "mp3d.jamendo.com",
)
ALLOWED_CONTENT_TYPES = (
    "audio/",
    "application/octet-stream",
    "application/ogg",
    "video/mp4",  # m4a wird gelegentlich so gemeldet
    "binary/octet-stream",
)
SNIFF_TO_EXT = {"mp3": "mp3", "mp4": "m4a", "wav": "wav", "flac": "flac", "ogg": "ogg"}
MAX_REDIRECTS = 3


def test_base() -> str | None:
    s = get_settings()
    if s.test_mode and s.sound_test_base:
        return s.sound_test_base.rstrip("/")
    return None


def api_policy(provider: str) -> Policy:
    base = test_base()
    if base:
        return Policy(
            normalize_url(f"{base}{TEST_SUFFIX[provider]}"), "external", cloud=True, test_double=True
        )
    return Policy(normalize_url(API_BASE[provider]), "external", cloud=True)


def api_client(provider: str, *, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    timeout = float(get_settings().sound_timeout_seconds)
    return build_client(api_policy(provider), timeout=timeout, transport=transport)


def _host_rules() -> list[str]:
    extra = [h.strip().lower() for h in get_settings().sound_download_hosts.split(",") if h.strip()]
    return [*DEFAULT_DOWNLOAD_HOSTS, *extra]


def host_allowed(host: str) -> bool:
    host = host.lower().rstrip(".")
    for rule in _host_rules():
        if rule.startswith("."):
            if host.endswith(rule) and len(host) > len(rule):
                return True
        elif host == rule:
            return True
    return False


def download_policy(url: str) -> tuple[Policy, str]:
    """Prüft eine Download-URL und liefert (Verbindungsrichtlinie, normalisierte URL)."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port
    except ValueError as exc:
        raise _forbidden("Die Download-Adresse ist ungültig.") from exc
    scheme = parts.scheme.lower()
    if parts.username or parts.password or "@" in parts.netloc:
        raise _forbidden("Zugangsdaten in Download-Adressen sind nicht erlaubt.")
    host = (parts.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise _forbidden("Die Download-Adresse enthält keinen Host.")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise _forbidden("Der Hostname ist ungültig.") from exc
    base = test_base()
    if base:
        t = normalize_url(base)
        if scheme != t.scheme or host != t.host or (port or (443 if scheme == "https" else 80)) != t.port:
            raise _forbidden("Im Testmodus sind nur Downloads vom lokalen Test-Server erlaubt.")
        policy = Policy(Target(t.scheme, t.host, t.port, ""), "external", cloud=True, test_double=True)
    else:
        if scheme != "https":
            raise _forbidden("Downloads nur über HTTPS.")
        if not host_allowed(host):
            raise _forbidden(f"Der Host {host} ist nicht als Audio-Quelle freigegeben.")
        policy = Policy(Target("https", host, port or 443, ""), "external", cloud=True)
    path = parts.path or "/"
    full = f"{policy.target.base_url}{path}" + (f"?{parts.query}" if parts.query else "")
    return policy, full


def _forbidden(msg: str) -> SoundProviderError:
    return SoundProviderError(
        "forbidden_target",
        msg,
        "Nur freigegebene Audio-Hosts sind erlaubt (HOERWERK_SOUND_DOWNLOAD_HOSTS).",
        status_code=400,
    )


def _content_type_ok(value: str) -> bool:
    ct = (value or "").split(";", 1)[0].strip().lower()
    return not ct or any(ct.startswith(a) for a in ALLOWED_CONTENT_TYPES)


@contextlib.contextmanager
def _stream(
    url: str, headers: dict[str, str] | None, api_host: str | None, transport: httpx.BaseTransport | None
) -> Iterator[httpx.Response]:
    """Folgt höchstens drei geprüften Weiterleitungen. Kopfzeilen mit Zugangsdaten gehen nur an den
    API-Host (``api_host``), nie an fremde Ziele."""
    current = url
    timeout = float(get_settings().sound_timeout_seconds)
    for _hop in range(MAX_REDIRECTS + 1):
        policy, full = download_policy(current)
        send_headers = dict(headers or {}) if api_host and policy.target.host == api_host else {}
        client = build_client(policy, timeout=timeout, transport=transport or GuardedTransport(policy))
        try:
            req = client.build_request("GET", full, headers=send_headers)
            resp = client.send(req, stream=True)
        except ProviderError as exc:
            client.close()
            raise SoundProviderError("forbidden_target", exc.message, exc.hint, status_code=400) from exc
        except httpx.HTTPError as exc:
            client.close()
            raise SoundProviderError(
                "download_failed", "Die Audiodatei konnte nicht geladen werden (Verbindung).", None
            ) from exc
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location", "")
            resp.close()
            client.close()
            if not location:
                raise SoundProviderError("download_failed", "Ungültige Weiterleitung beim Download.")
            current = urljoin(full, location)
            continue
        try:
            yield resp
        finally:
            resp.close()
            client.close()
        return
    raise SoundProviderError("download_failed", "Zu viele Weiterleitungen beim Download.")


def fetch_to_file(
    url: str,
    *,
    max_bytes: int,
    headers: dict[str, str] | None = None,
    api_host: str | None = None,
    transport: httpx.BaseTransport | None = None,
    abort: Any = None,
) -> Path:
    """Lädt eine Audiodatei gestreamt in eine temporäre Datei (Größe, Zeit, Inhaltstyp geprüft)."""
    settings = get_settings()
    deadline = time.monotonic() + settings.sound_download_timeout_seconds
    tmp = storage.tmp_dir() / f"sound-dl-{uuid.uuid4().hex}.part"
    try:
        with _stream(url, headers, api_host, transport) as resp:
            if resp.status_code == 429:
                raise SoundProviderError(
                    "rate_limited",
                    "Der Anbieter begrenzt gerade die Downloads.",
                    "Später erneut versuchen.",
                    retry_after=_retry_after(resp),
                )
            if resp.status_code in (401, 403):
                raise SoundProviderError(
                    "auth", "Der Download wurde vom Anbieter abgelehnt (fehlende Berechtigung)."
                )
            if resp.status_code != 200:
                raise SoundProviderError(
                    "download_failed", f"Der Download ist fehlgeschlagen (HTTP {resp.status_code})."
                )
            if not _content_type_ok(resp.headers.get("content-type", "")):
                raise SoundProviderError(
                    "invalid_audio", "Der Anbieter hat keine Audiodatei geliefert (falscher Inhaltstyp)."
                )
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise SoundProviderError(
                    "too_large", f"Die Datei ist größer als erlaubt ({max_bytes // 1024**2} MB)."
                )
            storage.require_free_space(int(declared) if declared and declared.isdigit() else max_bytes)
            size = 0
            with open(tmp, "wb") as f:
                for chunk in resp.iter_bytes(64 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise SoundProviderError(
                            "too_large", f"Die Datei ist größer als erlaubt ({max_bytes // 1024**2} MB)."
                        )
                    if time.monotonic() > deadline:
                        raise SoundProviderError("too_large", "Der Download hat zu lange gedauert.")
                    if abort is not None:
                        abort()
                    f.write(chunk)
        if size == 0:
            raise SoundProviderError("invalid_audio", "Die geladene Datei ist leer.")
        return tmp
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def validate_download(path: Path) -> tuple[str, dict[str, Any]]:
    """Signatur → Endung, dann vollständige Audioprüfung (ffprobe) und Dauergrenze."""
    container = audio.sniff_container(path)
    ext = SNIFF_TO_EXT.get(container or "")
    if not ext:
        raise SoundProviderError("invalid_audio", "Die Datei ist keine unterstützte Audiodatei.")
    try:
        info = audio.validate_audio_file(path, ext)
    except audio.AudioError as exc:
        raise SoundProviderError("invalid_audio", exc.message, exc.hint) from exc
    if info["duration"] > get_settings().sound_max_duration_seconds:
        raise SoundProviderError("invalid_audio", "Die Audiodatei ist zu lang für ein Geräusch.")
    return ext, info


def _retry_after(resp: httpx.Response) -> float:
    raw = resp.headers.get("retry-after", "")
    try:
        return max(1.0, min(float(raw), 3600.0))
    except ValueError:
        return 60.0


def raise_for_api(resp: httpx.Response, provider: str) -> None:
    """Übersetzt HTTP-Fehler in feste deutsche Meldungen (Anbietertexte werden nie übernommen)."""
    sc = resp.status_code
    label = {"freesound": "Freesound", "openverse": "Openverse"}.get(provider, provider)
    if sc < 400:
        return
    if sc == 429:
        raise SoundProviderError(
            "rate_limited",
            f"{label} begrenzt gerade die Anfragen (Ratenlimit).",
            "Die Suche weicht auf den nächsten Anbieter aus; später erneut versuchen.",
            provider=provider,
            retry_after=_retry_after(resp),
        )
    if sc in (401, 403):
        raise SoundProviderError(
            "auth",
            f"{label} hat die Zugangsdaten abgelehnt.",
            "API-Schlüssel in der Einrichtung prüfen bzw. neu hinterlegen.",
            provider=provider,
        )
    if sc == 404:
        raise SoundProviderError("invalid_response", f"{label}: Eintrag nicht gefunden.", provider=provider)
    if sc >= 500:
        raise SoundProviderError(
            "unreachable",
            f"{label} ist gerade gestört (Serverfehler).",
            "Später erneut versuchen.",
            provider=provider,
        )
    raise SoundProviderError(
        "invalid_response", f"{label} hat die Anfrage abgelehnt (HTTP {sc}).", provider=provider
    )


def call_api(
    provider: str,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Any:
    """JSON-API-Aufruf beim festen Anbieter-Host mit Fehlerübersetzung."""
    label = {"freesound": "Freesound", "openverse": "Openverse"}.get(provider, provider)
    try:
        with api_client(provider, transport=transport) as client:
            resp = client.request(method, path, params=params, data=data, headers=headers)
    except ProviderError as exc:
        raise SoundProviderError("forbidden_target", exc.message, exc.hint, provider=provider) from exc
    except httpx.TimeoutException as exc:
        raise SoundProviderError(
            "unreachable", f"{label} antwortet nicht (Zeitüberschreitung).", provider=provider
        ) from exc
    except httpx.HTTPError as exc:
        raise SoundProviderError("unreachable", f"{label} ist nicht erreichbar.", provider=provider) from exc
    raise_for_api(resp, provider)
    try:
        return resp.json()
    except ValueError as exc:
        raise SoundProviderError(
            "invalid_response", f"{label} hat keine gültige Antwort geliefert.", provider=provider
        ) from exc
