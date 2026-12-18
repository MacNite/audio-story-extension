"""Openverse API (https://api.openverse.org/v1/) – Ausweichanbieter.

Dokumentierte Funktionen, die genutzt werden:
* ``GET /v1/audio/`` mit ``q``, ``license`` (kommagetrennt: cc0, pdm, by, by-sa, by-nc, by-nc-sa …),
  ``category`` (``sound_effect``, ``music``), ``page_size`` (anonym höchstens 20, angemeldet 50),
  ``filter_dead``, ``mature``.
* ``GET /v1/audio/<id>/`` – Metadaten.
* Optionale Anmeldung: ``POST /v1/auth_tokens/register/`` (einmalig, außerhalb der App) liefert
  ``client_id``/``client_secret``; ``POST /v1/auth_tokens/token/`` mit ``grant_type=client_credentials``
  liefert ein Bearer-Token mit Ablaufzeit.

Openverse ist ein Katalog: die Datei liegt beim ursprünglichen Anbieter (``source``, z. B. Freesound,
Wikimedia, Jamendo, ccMixter). Herkunft, Originallizenz und Download-Verfügbarkeit werden je Eintrag
geprüft; Einträge aus Freesound werden mit Freesound-Treffern dedupliziert.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from ...config import get_settings
from .. import licenses, net, ratelimit
from ..types import SearchQuery, SoundHit, SoundProviderError, clean_tags, clean_text

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_FREESOUND_LANDING = re.compile(r"^https?://(?:www\.)?freesound\.org/people/[^/]+/sounds/(\d{1,12})/?")

_token_lock = threading.Lock()
_token_cache: dict[str, tuple[str, float]] = {}


class OpenverseProvider:
    name = "openverse"
    label = "Openverse"

    def __init__(
        self,
        client: dict[str, Any] | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.client = client or {}
        self.transport = transport

    # ------------------------------------------------------------------
    def _token(self) -> str | None:
        cid = str(self.client.get("client_id") or "")
        secret = str(self.client.get("client_secret") or "")
        if not cid or not secret:
            return None
        with _token_lock:
            cached = _token_cache.get(cid)
            if cached and cached[1] > time.time():
                return cached[0]
        res = net.call_api(
            self.name,
            "POST",
            "/auth_tokens/token/",
            data={"client_id": cid, "client_secret": secret, "grant_type": "client_credentials"},
            transport=self.transport,
        )
        tok = res.get("access_token") if isinstance(res, dict) else None
        if not isinstance(tok, str) or not tok:
            raise SoundProviderError(
                "auth", "Openverse hat kein Zugriffstoken ausgestellt.", provider=self.name
            )
        exp = res.get("expires_in")
        ttl = float(exp) if isinstance(exp, int | float) else 3600.0
        with _token_lock:
            _token_cache[cid] = (tok, time.time() + max(60.0, ttl - 120))
        return tok

    def _call(self, path: str, params: dict[str, Any]) -> Any:
        wait = ratelimit.take(self.name, get_settings().sound_openverse_per_minute)
        if wait:
            raise SoundProviderError(
                "rate_limited", "Openverse: Ratenlimit erreicht.", provider=self.name, retry_after=wait
            )
        headers: dict[str, str] = {}
        try:
            tok = self._token()
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
            return net.call_api(
                self.name, "GET", path, params=params, headers=headers, transport=self.transport
            )
        except SoundProviderError as exc:
            if exc.kind == "rate_limited":
                ratelimit.cool_down(self.name, exc.retry_after or 60.0)
            raise

    # ------------------------------------------------------------------
    def to_hit(self, raw: Any) -> SoundHit | None:
        if not isinstance(raw, dict):
            return None
        oid = str(raw.get("id", "")).lower()
        if not _UUID_RE.match(oid):
            return None
        if raw.get("mature") is True:
            return None
        lic = licenses.normalize_openverse(
            str(raw.get("license") or ""),
            str(raw.get("license_version") or ""),
            str(raw.get("license_url") or ""),
        )
        landing = str(raw.get("foreign_landing_url") or "")
        source = clean_text(raw.get("source") or raw.get("provider"), 60).lower()
        m = _FREESOUND_LANDING.match(landing)
        dedupe = f"freesound:{m.group(1)}" if m and source == "freesound" else f"openverse:{oid}"
        try:
            duration = float(raw.get("duration") or 0) / 1000.0  # Millisekunden
        except (TypeError, ValueError):
            duration = 0.0

        def _int(v: Any) -> int:
            try:
                return int(v or 0)
            except (TypeError, ValueError):
                return 0

        url = str(raw.get("url") or "")
        return SoundHit(
            provider=self.name,
            item_id=oid,
            title=clean_text(raw.get("title"), 300) or "Ohne Titel",
            author=clean_text(raw.get("creator"), 200),
            author_url=str(raw.get("creator_url") or "")[:500]
            if str(raw.get("creator_url") or "").startswith("https://")
            else "",
            source_url=landing[:500] if landing.startswith(("https://", "http://")) else "",
            description="",
            license_code=lic.code,
            license_version=lic.version,
            license_url=lic.url,
            tags=clean_tags(raw.get("tags")),
            category=clean_text(raw.get("category"), 40),
            duration_s=max(0.0, duration),
            channels=0,
            sample_rate=_int(raw.get("sample_rate")),
            format=clean_text(raw.get("filetype"), 10).lower(),
            filesize=_int(raw.get("filesize")),
            preview_url=url,
            download_url=url,
            upstream_source=source,
            dedupe_key=dedupe,
        )

    def search(self, query: SearchQuery) -> list[SoundHit]:
        limit = 50 if self._has_auth() else 20
        params: dict[str, Any] = {
            "q": query.text[:120],
            "page_size": max(1, min(query.limit, limit)),
            "filter_dead": "true",
            "mature": "false",
            "category": "music" if query.event_type == "music" else "sound_effect",
        }
        if query.licenses:
            params["license"] = ",".join(c for c in query.licenses if c in licenses.LICENSES)
        data = self._call("/audio/", params)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise SoundProviderError(
                "invalid_response", "Openverse hat keine gültige Trefferliste geliefert.", provider=self.name
            )
        hits = [h for h in (self.to_hit(r) for r in data["results"]) if h is not None]
        if query.licenses:
            hits = [h for h in hits if h.license_code in query.licenses]
        out: list[SoundHit] = []
        for h in hits:
            if query.min_duration is not None and h.duration_s and h.duration_s < query.min_duration:
                continue
            if query.max_duration is not None and h.duration_s and h.duration_s > query.max_duration:
                continue
            if not net_allowed(h.download_url):
                continue  # Datei liegt auf einem nicht freigegebenen Host → nicht importierbar
            out.append(h)
        return out

    def _has_auth(self) -> bool:
        return bool(self.client.get("client_id") and self.client.get("client_secret"))

    def get(self, item_id: str) -> SoundHit:
        if not _UUID_RE.match(item_id or ""):
            raise SoundProviderError("invalid_response", "Ungültige Openverse-ID.", provider=self.name)
        hit = self.to_hit(self._call(f"/audio/{item_id}/", {}))
        if hit is None:
            raise SoundProviderError(
                "invalid_response", "Openverse hat keine gültigen Metadaten geliefert.", provider=self.name
            )
        return hit

    def fetch(
        self, hit: SoundHit, *, prefer_original: bool, max_bytes: int, abort: Any = None
    ) -> tuple[Path, str]:
        if not hit.download_url:
            raise SoundProviderError("download_failed", "Für diesen Eintrag ist kein Download verfügbar.")
        return net.fetch_to_file(
            hit.download_url, max_bytes=max_bytes, transport=self.transport, abort=abort
        ), ("original")

    def fetch_preview(self, hit: SoundHit, *, max_bytes: int, abort: Any = None) -> Path:
        return net.fetch_to_file(hit.preview_url, max_bytes=max_bytes, transport=self.transport, abort=abort)

    def test(self) -> dict[str, Any]:
        t0 = time.monotonic()
        data = self._call("/audio/", {"q": "test", "page_size": 1})
        return {
            "ok": isinstance(data, dict) and "results" in data,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }


def net_allowed(url: str) -> bool:
    try:
        net.download_policy(url)
        return True
    except SoundProviderError:
        return False
