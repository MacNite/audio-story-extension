"""Zielschutz, Schlüsselverwaltung und Datenschutzprüfung der Text-KI (ohne Netzwerk, nur Testschlüssel)."""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from hoerwerk.config import get_settings
from hoerwerk.textai import netguard, secrets
from hoerwerk.textai.errors import ProviderError, sanitize
from hoerwerk.textai.netguard import GuardedTransport, Policy, check_ip, normalize_url, resolve_policy
from hoerwerk.textai.privacy import PayloadGuard

MASTER = "pytest-master-schluessel-0123456789abcdef"
OTHER_MASTER = "pytest-anderer-master-schluessel-9876543210"


@pytest.fixture(autouse=True)
def _no_test_cloud_redirect(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Unit-Tests prüfen die echten Cloud-Ziele (ohne Umleitung auf den Test-Server)."""
    from hoerwerk.config import get_settings

    monkeypatch.delenv("HOERWERK_TEXTAI_TEST_CLOUD_BASE", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def settings_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[pytest.MonkeyPatch]:
    monkeypatch.setenv("HOERWERK_TEXTAI_MASTER_KEY_FILE", str(tmp_path / "fehlt"))
    monkeypatch.setenv("HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS_FILE", str(tmp_path / "fehlt-auch"))
    monkeypatch.setenv("HOERWERK_TEXTAI_SECRETS_DIR", str(tmp_path / "secrets"))
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def _reload() -> None:
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Zieladressen
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://user:pass@ollama:11434",
        "http://ollama:11434/?x=1",
        "http://ollama:11434/#frag",
        "ftp://ollama:21",
        "ollama:11434",
        "",
    ],
)
def test_normalize_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(ProviderError) as e:
        normalize_url(url)
    assert e.value.kind == "target_forbidden"


def test_normalize_default_ports_and_case() -> None:
    t = normalize_url("HTTPS://Example.ORG/v1/")
    assert (t.scheme, t.host, t.port, t.path) == ("https", "example.org", 443, "/v1")
    assert normalize_url("https://example.org:443/v1").fingerprint == t.fingerprint
    assert normalize_url("https://example.org:8443/v1").fingerprint != t.fingerprint


def test_cloud_targets_are_fixed_https() -> None:
    p = resolve_policy("openai", "http://evil.example:80")  # Browserangabe wird ignoriert
    assert (p.target.scheme, p.target.host, p.target.port, p.target.path) == (
        "https",
        "api.openai.com",
        443,
        "/v1",
    )
    assert p.cloud and p.locality == "external"
    assert resolve_policy("anthropic", None).target.host == "api.anthropic.com"
    assert resolve_policy("gemini", None).target.host == "generativelanguage.googleapis.com"


def test_self_hosted_needs_allowlist(settings_env: pytest.MonkeyPatch) -> None:
    settings_env.setenv("HOERWERK_OLLAMA_URL", "http://ollama:11434")
    settings_env.setenv("HOERWERK_TEXTAI_ALLOWED_TARGETS", "ki.intern:8080=lokal, llm.example.org:443=extern")
    _reload()
    assert resolve_policy("ollama", "http://ollama:11434").locality == "local"
    assert resolve_policy("openai_compat", "http://ki.intern:8080/v1").locality == "local"
    assert resolve_policy("openai_compat", "https://llm.example.org/v1").locality == "external"
    for bad in ("http://ki.intern:8081/v1", "http://andere:8080/v1", "http://ollama:11435"):
        with pytest.raises(ProviderError) as e:
            resolve_policy("openai_compat", bad)
        assert e.value.kind == "target_forbidden"
    # HTTP nur für ausdrücklich lokale Ziele
    settings_env.setenv("HOERWERK_TEXTAI_ALLOWED_TARGETS", "llm.example.org:80=extern")
    _reload()
    with pytest.raises(ProviderError):
        resolve_policy("openai_compat", "http://llm.example.org/v1")


@pytest.mark.parametrize("entry", ["ki.intern=lokal", "http://ki.intern=lokal", "http://ki.intern/v1=lokal"])
def test_allowlist_requires_port(settings_env: pytest.MonkeyPatch, entry: str) -> None:
    settings_env.setenv("HOERWERK_TEXTAI_ALLOWED_TARGETS", entry)
    settings_env.setenv("HOERWERK_OLLAMA_URL", "")
    _reload()
    with pytest.raises(ProviderError):
        resolve_policy("openai_compat", "http://ki.intern:80/v1")


def test_allowlist_accepts_entry_with_scheme_and_port(settings_env: pytest.MonkeyPatch) -> None:
    settings_env.setenv("HOERWERK_TEXTAI_ALLOWED_TARGETS", "http://ki.intern:8000=lokal")
    settings_env.setenv("HOERWERK_OLLAMA_URL", "")
    _reload()
    pol = resolve_policy("openai_compat", "http://ki.intern:8000/v1")
    assert pol.target.port == 8000


@pytest.mark.parametrize(
    ("ip", "locality", "ok"),
    [
        ("10.0.0.5", "local", True),
        ("127.0.0.1", "local", True),
        ("8.8.8.8", "local", False),  # lokal freigegeben, zeigt aber nach außen (DNS-Änderung)
        ("8.8.8.8", "external", True),
        ("10.0.0.5", "external", False),  # extern darf nicht intern landen (SSRF)
        ("169.254.169.254", "local", False),  # Metadatendienst immer gesperrt
        ("0.0.0.0", "local", False),  # noqa: S104
        ("::ffff:169.254.169.254", "local", False),
        ("fd00:ec2::254", "local", False),
    ],
)
def test_check_ip(ip: str, locality: str, ok: bool) -> None:
    pol = Policy(normalize_url("http://ziel:8080"), locality, cloud=False)  # type: ignore[arg-type]
    if ok:
        check_ip(ip, pol)
    else:
        with pytest.raises(ProviderError):
            check_ip(ip, pol)


def test_dns_rebinding_cloud_host_to_internal_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: int, *a: Any, **k: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", port))]

    monkeypatch.setattr(netguard.socket, "getaddrinfo", fake_getaddrinfo)
    pol = resolve_policy("openai", None)
    with pytest.raises(ProviderError) as e:
        netguard.resolve_checked("api.openai.com", 443, pol)
    assert e.value.kind == "target_forbidden"


def test_guarded_transport_rejects_other_host_and_plain_http() -> None:
    pol = resolve_policy("anthropic", None)
    tr = GuardedTransport(pol)
    with pytest.raises(ProviderError):
        tr.handle_request(httpx.Request("GET", "https://evil.example/v1/models"))
    with pytest.raises(ProviderError):
        tr.handle_request(httpx.Request("GET", "http://api.anthropic.com:443/v1/models"))


def test_client_ignores_proxy_env_and_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    c = netguard.build_client(resolve_policy("openai", None), timeout=5)
    assert c.follow_redirects is False
    assert c._trust_env is False  # keine Proxy-Variablen, keine fremden Header


# ---------------------------------------------------------------------------
# Schlüssel: Secret-Slots und verschlüsselte Ablage
# ---------------------------------------------------------------------------
def test_slots_from_file_and_env(settings_env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    d = tmp_path / "secrets"
    d.mkdir()
    (d / "hoerwerk_textai_key_openai").write_text("datei-testschluessel-123\n")
    settings_env.setenv("HOERWERK_TEXTAI_KEY_ANTHROPIC", "env-testschluessel-456")
    _reload()
    names = {s.name: s.origin for s in secrets.available_slots()}
    assert names["openai"] == "datei" and names["anthropic"] == "umgebung"
    assert secrets.read_slot("openai") == "datei-testschluessel-123"
    assert secrets.read_slot("anthropic") == "env-testschluessel-456"
    # Keine freien Pfade oder Variablennamen
    for bad in ("../etc/passwd", "OPENAI", "a/b", "x" * 40):
        assert secrets.read_slot(bad) is None


def test_encrypted_key_is_bound_to_profile_and_target(settings_env: pytest.MonkeyPatch) -> None:
    with pytest.raises(secrets.SecretLocked):
        secrets.encrypt_key("sk-test-abcdefgh", profile_id="p1", target_fp="t1")  # ohne Master-Schlüssel
    settings_env.setenv("HOERWERK_TEXTAI_MASTER_KEY", MASTER)
    _reload()
    token, kid = secrets.encrypt_key("sk-test-abcdefgh", profile_id="p1", target_fp="t1")
    assert b"sk-test-abcdefgh" not in token
    assert secrets.decrypt_key(token, kid, profile_id="p1", target_fp="t1") == "sk-test-abcdefgh"
    with pytest.raises(secrets.SecretLocked):
        secrets.decrypt_key(token, kid, profile_id="p1", target_fp="anderes-ziel")
    with pytest.raises(secrets.SecretLocked):
        secrets.decrypt_key(token, kid, profile_id="p2", target_fp="t1")
    # Falscher Master-Schlüssel → gesperrt, keine Ausnahme mit Inhalt
    settings_env.setenv("HOERWERK_TEXTAI_MASTER_KEY", OTHER_MASTER)
    _reload()
    with pytest.raises(secrets.SecretLocked) as e:
        secrets.decrypt_key(token, kid, profile_id="p1", target_fp="t1")
    assert "sk-test" not in str(e.value)


def test_master_key_rotation(settings_env: pytest.MonkeyPatch) -> None:
    settings_env.setenv("HOERWERK_TEXTAI_MASTER_KEY", MASTER)
    _reload()
    token, kid = secrets.encrypt_key("sk-test-rotation", profile_id="p", target_fp="t")
    settings_env.setenv("HOERWERK_TEXTAI_MASTER_KEY", OTHER_MASTER)
    settings_env.setenv("HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS", MASTER)
    _reload()
    assert secrets.decrypt_key(token, kid, profile_id="p", target_fp="t") == "sk-test-rotation"
    res = secrets.reencrypt(token, kid)
    assert res is not None
    new_token, new_kid = res
    assert new_kid != kid
    settings_env.delenv("HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS")
    _reload()
    assert secrets.decrypt_key(new_token, new_kid, profile_id="p", target_fp="t") == "sk-test-rotation"


def test_short_master_key_is_rejected(settings_env: pytest.MonkeyPatch) -> None:
    settings_env.setenv("HOERWERK_TEXTAI_MASTER_KEY", "zu-kurz")
    _reload()
    mk = secrets.master_keys()
    assert not mk.available and mk.problem


def test_sanitize_removes_keys() -> None:
    assert "sk-test-geheim-123456" not in sanitize("Fehler: Bearer sk-test-geheim-123456 abgelehnt")
    assert "AIzaTestTestTestTestTestTest" not in sanitize("url?key=AIzaTestTestTestTestTestTest")
    assert "bekannt-geheim" not in sanitize("x bekannt-geheim y", ["bekannt-geheim"])


# ---------------------------------------------------------------------------
# Datenschutzprüfung der fertig serialisierten Anfrage
# ---------------------------------------------------------------------------
NUR_STIMME = (
    "Der alte Leuchtturmwärter Okke zählte jeden Abend die Möwen auf dem Geländer und sprach mit ihnen."
)


def _request(body: dict[str, Any], url: str = "https://api.example.test/v1/responses", **headers: str) -> Any:
    return httpx.Request("POST", url, content=json.dumps(body).encode(), headers=headers)


def test_guard_detects_blocked_text_filename_and_secret() -> None:
    g = PayloadGuard(auth_key="sk-test-auth-123456", secrets=["sk-test-anderer-654321"])
    g.add_text(NUR_STIMME, "nur_stimme")
    g.add_term("geheime_aufnahme_2024.m4b", "dateiname")
    ok = _request(
        {"input": "Eine Figur zählt Vögel am Leuchtturm."}, authorization="Bearer sk-test-auth-123456"
    )
    assert g.violation(ok) is None  # Schlüssel im Authentifizierungsfeld ist erlaubt
    assert g.violation(_request({"input": f"Zitat: {NUR_STIMME[5:80]}"})) == "nur_stimme"
    assert g.violation(_request({"x": "Quelle geheime_aufnahme_2024.m4b"})) == "dateiname"
    assert (
        g.violation(_request({}, url="https://api.example.test/v1/geheime_aufnahme_2024.m4b")) == "dateiname"
    )
    assert g.violation(_request({}, **{"x-info": "geheime_aufnahme_2024.m4b"})) == "dateiname"
    assert g.violation(_request({"x": "sk-test-anderer-654321"})) == "schluessel"
    assert g.violation(_request({"x": "sk-test-auth-123456"})) == "schluessel"  # Schlüssel im Body
    with pytest.raises(ProviderError) as e:
        g.check(_request({"input": NUR_STIMME}))
    assert e.value.kind == "not_allowed" and NUR_STIMME[:20] not in e.value.message


def test_guard_handles_json_escaping_and_case() -> None:
    g = PayloadGuard()
    g.add_text(NUR_STIMME, "nur_stimme")
    # \\u-Escapes und andere Groß-/Kleinschreibung umgehen die Prüfung nicht
    raw = json.dumps({"input": NUR_STIMME.upper()}, ensure_ascii=True).encode()
    assert g.violation(httpx.Request("POST", "https://x.test/", content=raw)) == "nur_stimme"
