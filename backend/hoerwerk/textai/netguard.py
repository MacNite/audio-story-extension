"""Zielschutz für Text-KI-Verbindungen.

* Cloud-Anbieter: nur der fest hinterlegte offizielle Host, nur HTTPS mit Zertifikatsprüfung, die
  aufgelösten Adressen müssen öffentlich sein.
* Eigene Server (Ollama, OpenAI-kompatibel): nur Ziele aus der administrativ gesetzten Freigabeliste
  ``HOERWERK_TEXTAI_ALLOWED_TARGETS`` (genauer Host und Port) sowie der konfigurierte interne Ollama-Dienst.
  HTTP nur für ausdrücklich als lokal markierte Ziele.
* Die Prüfung erfolgt beim tatsächlichen Verbindungsaufbau (eigene Namensauflösung, Verbindung zur geprüften
  IP, Zertifikat weiterhin gegen den Hostnamen) – DNS-Änderungen nach der Freigabe greifen also nicht.
* Keine Weiterleitungen, keine Proxy-Umgebungsvariablen, keine frei wählbaren Header.
"""

from __future__ import annotations

import hashlib
import ipaddress
import socket
import ssl
import typing
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import httpcore
import httpx

from ..config import get_settings
from .errors import ProviderError
from .types import CLOUD_BASE_URL, CLOUD_KINDS

Locality = Literal["local", "external"]

# Cloud-Metadaten- und Link-Local-Dienste sind nie ein zulässiges Ziel
_METADATA_NETS = [
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::/32"),
    ipaddress.ip_network("100.100.100.200/32"),
]


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    path: str  # ohne abschließenden Schrägstrich

    @property
    def hostport(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @property
    def base_url(self) -> str:
        return f"{self.scheme}://{self.hostport}{self.path}"

    @property
    def fingerprint(self) -> str:
        """Bindet Schlüssel an genau dieses Ziel (Schema, Host, Port, Pfad)."""
        return hashlib.sha256(self.base_url.encode()).hexdigest()[:32]


def normalize_url(url: str) -> Target:
    """Normalisiert eine Basisadresse. Benutzer/Passwort, Query und Fragment sind nicht erlaubt."""
    raw = (url or "").strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise _forbidden("Die Adresse ist ungültig.") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise _forbidden("Nur http:// oder https:// sind erlaubt.")
    if parts.username or parts.password or "@" in parts.netloc:
        raise _forbidden("Zugangsdaten in der Adresse sind nicht erlaubt.")
    if parts.query or parts.fragment:
        raise _forbidden("Die Adresse darf keine Parameter enthalten.")
    host = (parts.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise _forbidden("Die Adresse enthält keinen Host.")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise _forbidden("Der Hostname ist ungültig.") from exc
    path = "/".join(p for p in parts.path.split("/") if p not in ("", ".", ".."))
    path = f"/{path}" if path else ""
    return Target(scheme, host, port or (443 if scheme == "https" else 80), path)


def _forbidden(msg: str) -> ProviderError:
    return ProviderError(
        "target_forbidden",
        msg,
        "Eigene Server müssen von der Administration freigegeben sein (HOERWERK_TEXTAI_ALLOWED_TARGETS).",
        status_code=400,
    )


# ---------------------------------------------------------------------------
# Freigabeliste
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AllowedTarget:
    host: str
    port: int
    locality: Locality
    origin: str  # "freigabeliste" | "ollama-dienst" | "testmodus"


def _parse_allowlist(raw: str) -> list[AllowedTarget]:
    out: list[AllowedTarget] = []
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        hp, _, loc = item.partition("=")
        loc = loc.strip().lower() or "lokal"
        if loc not in ("lokal", "extern"):
            continue
        hp = hp.strip()
        try:
            t = normalize_url(hp if "://" in hp else f"http://{hp}")
        except ProviderError:
            continue
        authority = hp.split("://", 1)[-1].split("/", 1)[0]
        if ":" not in authority.rsplit("]", 1)[-1]:
            continue  # Port ist Pflicht – auch bei Angabe mit Schema
        out.append(AllowedTarget(t.host, t.port, "local" if loc == "lokal" else "external", "freigabeliste"))
    return out


def allowed_targets() -> list[AllowedTarget]:
    s = get_settings()
    out = _parse_allowlist(s.textai_allowed_targets)
    if s.ollama_url:
        try:
            t = normalize_url(s.ollama_url)
            out.append(AllowedTarget(t.host, t.port, "local", "ollama-dienst"))
        except ProviderError:
            pass
    if s.test_mode and s.textai_test_cloud_base:
        try:
            t = normalize_url(s.textai_test_cloud_base)
            out.append(AllowedTarget(t.host, t.port, "local", "testmodus"))
        except ProviderError:
            pass
    return out


def find_allowed(target: Target) -> AllowedTarget | None:
    for a in allowed_targets():
        if a.host == target.host and a.port == target.port:
            return a
    return None


@dataclass(frozen=True)
class Policy:
    """Was beim Verbindungsaufbau gelten muss."""

    target: Target
    locality: Locality
    cloud: bool
    # Bestätigtes Altziel (Upgrade): nur exakt dieses Ziel, Lokalität aus der IP-Prüfung
    legacy_confirmed: bool = False
    # Nur Testmodus: Cloud-Adapter gegen den lokalen Test-Server. Fachlich bleibt das Ziel extern
    # (Freigabe, Datenumfang, Kosten gelten), nur die Adressprüfung erlaubt den lokalen Test-Server.
    test_double: bool = False


def test_cloud_override(kind: str) -> str | None:
    """Testmodus: Cloud-Adapter gegen den lokalen Test-Server (sichtbar markiert)."""
    s = get_settings()
    if s.test_mode and s.textai_test_cloud_base and kind in CLOUD_KINDS:
        base = s.textai_test_cloud_base.rstrip("/")
        suffix = urlsplit(CLOUD_BASE_URL[kind]).path
        return f"{base}{suffix}"
    return None


def resolve_policy(kind: str, base_url: str | None, *, legacy_confirmed: bool = False) -> Policy:
    """Prüft das Profilziel gegen die Regeln und liefert die Verbindungsrichtlinie."""
    if kind in CLOUD_KINDS:
        override = test_cloud_override(kind)
        if override:
            t = normalize_url(override)
            return Policy(t, "external", cloud=True, test_double=True)
        t = normalize_url(CLOUD_BASE_URL[kind])
        return Policy(t, "external", cloud=True)
    t = normalize_url(base_url or "")
    allowed = find_allowed(t)
    if allowed is None:
        if legacy_confirmed:
            return Policy(t, "local", cloud=False, legacy_confirmed=True)
        raise _forbidden(f"Das Ziel {t.hostport} ist nicht freigegeben.")
    if t.scheme == "http" and allowed.locality != "local":
        raise _forbidden("Unverschlüsseltes HTTP ist nur für ausdrücklich lokale Ziele erlaubt.")
    return Policy(t, allowed.locality, cloud=False)


def target_locality(kind: str, base_url: str | None, *, legacy_confirmed: bool = False) -> Locality:
    try:
        return resolve_policy(kind, base_url, legacy_confirmed=legacy_confirmed).locality
    except ProviderError:
        return "external"


# ---------------------------------------------------------------------------
# Prüfung der tatsächlichen Verbindungsziele
# ---------------------------------------------------------------------------
def _is_metadata(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip in n for n in _METADATA_NETS)


def check_ip(ip_s: str, policy: Policy) -> None:
    ip = ipaddress.ip_address(ip_s.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_unspecified or ip.is_multicast or _is_metadata(ip):
        raise _forbidden("Die Zieladresse ist nicht erlaubt.")
    private = ip.is_private or ip.is_loopback or ip.is_reserved or ip.is_link_local
    if policy.test_double:
        if not private:
            raise _forbidden("Der Test-Server muss eine interne Adresse haben.")
        return
    if policy.cloud or policy.locality == "external":
        if not ip.is_global:
            raise _forbidden("Ein externes Ziel darf nicht auf eine interne Adresse zeigen.")
    elif policy.legacy_confirmed:
        return  # Lokalität des Altziels wird beim Speichern aus den Adressen bestimmt
    elif not private:
        raise _forbidden(
            "Ein als lokal freigegebenes Ziel zeigt auf eine öffentliche Adresse – Verbindung gesperrt."
        )


def resolve_checked(host: str, port: int, policy: Policy) -> list[str]:
    if host != policy.target.host or port != policy.target.port:
        raise _forbidden("Die Anfrage weicht vom freigegebenen Ziel ab.")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ProviderError(
            "connection", f"Der Host {host} konnte nicht aufgelöst werden.", "Adresse und DNS prüfen."
        ) from exc
    ips: list[str] = []
    for info in infos:
        ip = str(info[4][0])
        check_ip(ip, policy)
        if ip not in ips:
            ips.append(ip)
    if not ips:
        raise ProviderError("connection", f"Der Host {host} hat keine Adresse.", "Adresse und DNS prüfen.")
    return ips


def ips_are_private(host: str, port: int) -> bool | None:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return None
    ips = [ipaddress.ip_address(str(i[4][0]).split("%", 1)[0]) for i in infos]
    return bool(ips) and all((ip.is_private or ip.is_loopback) and not _is_metadata(ip) for ip in ips)


class _GuardedBackend(httpcore.SyncBackend):
    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        last: Exception | None = None
        for ip in resolve_checked(host, port, self.policy):
            try:
                # TLS-SNI und Zertifikatsprüfung verwenden weiterhin den Hostnamen aus der URL
                return super().connect_tcp(ip, port, timeout, local_address, socket_options)
            except httpcore.ConnectError as exc:
                last = exc
        assert last is not None
        raise last

    def connect_unix_socket(self, *args: typing.Any, **kwargs: typing.Any) -> httpcore.NetworkStream:
        raise _forbidden("Unix-Sockets sind nicht erlaubt.")


class GuardedTransport(httpx.HTTPTransport):
    """HTTP-Transport, der nur zum geprüften Ziel verbindet (ohne Proxy, ohne Weiterleitungen)."""

    def __init__(self, policy: Policy) -> None:
        super().__init__(trust_env=False)
        self.policy = policy
        ctx: ssl.SSLContext = httpx.create_ssl_context(verify=True, trust_env=True)
        self._pool = httpcore.ConnectionPool(
            ssl_context=ctx,
            max_connections=4,
            max_keepalive_connections=2,
            keepalive_expiry=5.0,
            network_backend=_GuardedBackend(policy),
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if (url.scheme, url.host, url.port or (443 if url.scheme == "https" else 80)) != (
            self.policy.target.scheme,
            self.policy.target.host,
            self.policy.target.port,
        ):
            raise _forbidden("Die Anfrage weicht vom freigegebenen Ziel ab.")
        if self.policy.cloud and not self.policy.test_double and url.scheme != "https":
            raise _forbidden("Cloud-Ziele nur über HTTPS.")
        return super().handle_request(request)


def build_client(
    policy: Policy, *, timeout: float | None, transport: httpx.BaseTransport | None = None
) -> httpx.Client:
    """httpx-Client für genau ein Ziel. ``transport`` nur für Tests (kontrollierter Transport)."""
    return httpx.Client(
        base_url=policy.target.base_url,
        transport=transport or GuardedTransport(policy),
        timeout=httpx.Timeout(timeout, connect=10.0) if timeout else httpx.Timeout(None, connect=10.0),
        follow_redirects=False,
        trust_env=False,
    )
