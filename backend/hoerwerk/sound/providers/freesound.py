"""Freesound APIv2 (https://freesound.org/docs/api/).

Dokumentierte Funktionen, die genutzt werden:
* ``GET /apiv2/search/`` mit ``query``, ``filter`` (Solr-Syntax, z. B. ``duration:[0 TO 30]``),
  ``fields``, ``page_size``, ``sort`` – Token-Authentifizierung (``Authorization: Token <Schlüssel>``).
* ``GET /apiv2/sounds/<id>/`` – Metadaten.
* Vorschauen (``previews.preview-hq-mp3``) sind öffentlich abrufbar; Standard-Import in Vorschauqualität.
* ``GET /apiv2/sounds/<id>/download/`` – Original, nur mit OAuth2 (``Authorization: Bearer``).
* OAuth2: ``/apiv2/oauth2/authorize/`` und ``/apiv2/oauth2/access_token/`` (Code 10 Minuten gültig,
  Access-Token 24 Stunden, Erneuerung per Refresh-Token).
* Ratenlimits: 60 Anfragen/Minute, 2000/Tag (Downloads im Original: 30/Minute, 500/Tag); HTTP 429.

Hinweis: Die kostenlose Freesound-API ist nur für nicht-kommerzielle Zwecke vorgesehen (Nutzungs-
bedingungen der API, unabhängig von der Lizenz der einzelnen Datei).
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets as pysecrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from ...config import get_settings
from .. import licenses, net, ratelimit
from ..types import SearchQuery, SoundHit, SoundProviderError, clean_tags, clean_text

FIELDS = (
    "id,name,tags,description,username,license,duration,channels,samplerate,type,filesize,"
    "previews,url,avg_rating,num_ratings,num_downloads,is_explicit"
)
ORIGINAL_TYPES = {"wav", "flac", "mp3", "ogg", "m4a"}
_ID_RE = re.compile(r"^\d{1,12}$")


def _host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


class FreesoundProvider:
    name = "freesound"
    label = "Freesound"

    def __init__(
        self,
        api_key: str | None,
        oauth_token: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.oauth_token = oauth_token
        self.transport = transport

    # ------------------------------------------------------------------
    def _auth(self) -> dict[str, str]:
        if not self.api_key and not self.oauth_token:
            raise SoundProviderError(
                "not_configured",
                "Für Freesound ist kein API-Schlüssel eingerichtet.",
                "Schlüssel unter Einrichtung → Soundstudio hinterlegen oder Openverse nutzen.",
                provider=self.name,
            )
        if self.api_key:
            return {"Authorization": f"Token {self.api_key}"}
        return {"Authorization": f"Bearer {self.oauth_token}"}

    def _limit(self) -> None:
        wait = ratelimit.take(self.name, get_settings().sound_freesound_per_minute)
        if wait:
            raise SoundProviderError(
                "rate_limited",
                "Freesound: Ratenlimit erreicht.",
                "Die Suche weicht auf den nächsten Anbieter aus.",
                provider=self.name,
                retry_after=wait,
            )

    def _call(self, path: str, params: dict[str, Any]) -> Any:
        self._limit()
        try:
            return net.call_api(
                self.name, "GET", path, params=params, headers=self._auth(), transport=self.transport
            )
        except SoundProviderError as exc:
            if exc.kind == "rate_limited":
                ratelimit.cool_down(self.name, exc.retry_after or 60.0)
            raise

    # ------------------------------------------------------------------
    def to_hit(self, raw: Any) -> SoundHit | None:
        if not isinstance(raw, dict):
            return None
        sid = str(raw.get("id", ""))
        if not _ID_RE.match(sid):
            return None
        if raw.get("is_explicit") is True:
            return None
        lic = licenses.normalize_freesound(str(raw.get("license") or ""))
        previews_raw = raw.get("previews")
        previews: dict[str, Any] = previews_raw if isinstance(previews_raw, dict) else {}
        preview = str(previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3") or "")
        username = clean_text(raw.get("username"), 120)
        url = str(raw.get("url") or "")
        source_url = url if url.startswith("https://freesound.org/") else f"https://freesound.org/s/{sid}/"
        fmt = clean_text(raw.get("type"), 10).lower()
        try:
            duration = float(raw.get("duration") or 0.0)
        except (TypeError, ValueError):
            duration = 0.0

        def _int(v: Any) -> int:
            try:
                return int(v or 0)
            except (TypeError, ValueError):
                return 0

        rating = raw.get("avg_rating")
        return SoundHit(
            provider=self.name,
            item_id=sid,
            title=clean_text(raw.get("name"), 300) or f"Freesound {sid}",
            author=username,
            author_url=f"https://freesound.org/people/{username}/" if username else "",
            source_url=source_url,
            description=clean_text(raw.get("description"), 500),
            license_code=lic.code,
            license_version=lic.version,
            license_url=lic.url,
            tags=clean_tags(raw.get("tags")),
            duration_s=max(0.0, duration),
            channels=_int(raw.get("channels")),
            sample_rate=_int(raw.get("samplerate")),
            format=fmt,
            filesize=_int(raw.get("filesize")),
            preview_url=preview,
            download_url="",
            original_needs_oauth=True,
            rating=float(rating) if isinstance(rating, int | float) else None,
            downloads=_int(raw.get("num_downloads")),
            dedupe_key=f"freesound:{sid}",
        )

    def search(self, query: SearchQuery) -> list[SoundHit]:
        params: dict[str, Any] = {
            "query": query.text[:120],
            "fields": FIELDS,
            "page_size": max(1, min(query.limit, 50)),
            "sort": "score",
        }
        lo = query.min_duration if query.min_duration is not None else 0
        hi = query.max_duration
        if hi is not None:
            params["filter"] = f"duration:[{lo:g} TO {hi:g}]"
        elif lo:
            params["filter"] = f"duration:[{lo:g} TO *]"
        data = self._call("/search/", params)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise SoundProviderError(
                "invalid_response", "Freesound hat keine gültige Trefferliste geliefert.", provider=self.name
            )
        hits = [h for h in (self.to_hit(r) for r in data["results"]) if h is not None]
        if query.licenses:
            hits = [h for h in hits if h.license_code in query.licenses]
        return hits

    def get(self, item_id: str) -> SoundHit:
        if not _ID_RE.match(item_id or ""):
            raise SoundProviderError("invalid_response", "Ungültige Freesound-ID.", provider=self.name)
        data = self._call(f"/sounds/{item_id}/", {"fields": FIELDS})
        hit = self.to_hit(data)
        if hit is None:
            raise SoundProviderError(
                "invalid_response", "Freesound hat keine gültigen Metadaten geliefert.", provider=self.name
            )
        return hit

    def fetch(
        self, hit: SoundHit, *, prefer_original: bool, max_bytes: int, abort: Any = None
    ) -> tuple[Path, str]:
        if prefer_original and self.oauth_token and hit.format in ORIGINAL_TYPES:
            self._limit()
            api = net.api_policy(self.name).target
            url = f"{api.base_url}/sounds/{hit.item_id}/download/"
            try:
                path = net.fetch_to_file(
                    url,
                    max_bytes=max_bytes,
                    headers={"Authorization": f"Bearer {self.oauth_token}"},
                    api_host=api.host,
                    transport=self.transport,
                    abort=abort,
                )
                return path, "original"
            except SoundProviderError as exc:
                if exc.kind == "rate_limited":
                    ratelimit.cool_down(self.name, exc.retry_after or 60.0)
                if exc.kind not in ("auth", "rate_limited", "download_failed"):
                    raise
                # Original nicht verfügbar → Vorschauqualität (wird so gekennzeichnet)
        if not hit.preview_url:
            raise SoundProviderError("download_failed", "Für diesen Eintrag gibt es keine Vorschau.")
        return self.fetch_preview(hit, max_bytes=max_bytes, abort=abort), "preview"

    def fetch_preview(self, hit: SoundHit, *, max_bytes: int, abort: Any = None) -> Path:
        # Vorschauen sind öffentlich; der Schlüssel wird nicht mitgesendet
        return net.fetch_to_file(hit.preview_url, max_bytes=max_bytes, transport=self.transport, abort=abort)

    def test(self) -> dict[str, Any]:
        t0 = time.monotonic()
        data = self._call("/search/", {"query": "test", "page_size": 1, "fields": "id"})
        ok = isinstance(data, dict) and "results" in data
        return {"ok": ok, "latency_ms": int((time.monotonic() - t0) * 1000)}


# ---------------------------------------------------------------------------
# OAuth2 (optional, für Originaldateien)
# ---------------------------------------------------------------------------
def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(pysecrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(client_id: str, state: str, challenge: str) -> str:
    t = net.api_policy("freesound").target
    default_port = (t.scheme == "https" and t.port == 443) or (t.scheme == "http" and t.port == 80)
    base = f"{t.scheme}://{t.host}{'' if default_port else f':{t.port}'}{t.path}"
    q = urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{base}/oauth2/authorize/?{q}"


def exchange_code(
    client_id: str,
    client_secret: str | None,
    *,
    code: str | None = None,
    verifier: str | None = None,
    refresh_token: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {"client_id": client_id}
    if client_secret:
        data["client_secret"] = client_secret
    if refresh_token:
        data.update(grant_type="refresh_token", refresh_token=refresh_token)
    else:
        data.update(grant_type="authorization_code", code=code or "")
        if verifier:
            data["code_verifier"] = verifier
    res = net.call_api("freesound", "POST", "/oauth2/access_token/", data=data, transport=transport)
    if not isinstance(res, dict) or not isinstance(res.get("access_token"), str):
        raise SoundProviderError(
            "auth",
            "Freesound hat kein Zugriffstoken ausgestellt.",
            "Anmeldung erneut durchführen.",
            provider="freesound",
        )
    expires = res.get("expires_in")
    return {
        "access_token": res["access_token"],
        "refresh_token": str(res.get("refresh_token") or refresh_token or ""),
        "expires_at": time.time() + (float(expires) if isinstance(expires, int | float) else 86000.0) - 300,
    }


def host_is_freesound(url: str) -> bool:
    return _host_of(url) in ("freesound.org", "cdn.freesound.org")
