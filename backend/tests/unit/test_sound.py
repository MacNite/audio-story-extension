"""Soundstudio ohne Dienste: Lizenzen, KI-Nachbearbeitung (Erinnerungen), Suchbegriffe/Bewertung,
Anbieter-Adapter (kontrollierter Transport), Download-Schutz, Platzierung im Mix, Credits.

Alle Anbieter-Antworten sind erfunden; es gibt keine Netzwerkzugriffe (httpx.MockTransport).
"""

from __future__ import annotations

import io
import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

import httpx
import pytest

from hoerwerk.sound import credits, design, licenses, mix, net, ratelimit
from hoerwerk.sound import search as sound_search
from hoerwerk.sound.providers.freesound import FreesoundProvider, authorize_url, pkce_pair
from hoerwerk.sound.providers.openverse import OpenverseProvider
from hoerwerk.sound.types import SearchQuery, SoundHit, SoundProviderError, clean_tags, clean_text


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float]]:
    """Ratenbegrenzung und Abkühlphasen im Prozess beobachten statt in Redis zu schreiben."""
    cooled: list[tuple[str, float]] = []
    monkeypatch.setattr(ratelimit, "take", lambda provider, per_minute: None)
    monkeypatch.setattr(ratelimit, "cool_down", lambda provider, seconds: cooled.append((provider, seconds)))
    return cooled


def _wav_bytes(seconds: float = 0.5, freq: float = 440.0, rate: int = 22050) -> bytes:
    frames = b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate)))
        for i in range(int(rate * seconds))
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Lizenzen
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("value", "code", "version"),
    [
        ("Creative Commons 0", "cc0", "1.0"),
        ("Attribution", "by", ""),
        ("Attribution NonCommercial", "by-nc", ""),
        ("http://creativecommons.org/publicdomain/zero/1.0/", "cc0", "1.0"),
        ("https://creativecommons.org/licenses/by/4.0/", "by", "4.0"),
        ("http://creativecommons.org/licenses/by-nc/3.0/", "by-nc", "3.0"),
        ("irgendwas Unbekanntes", "unknown", ""),
    ],
)
def test_freesound_license_normalization(value: str, code: str, version: str) -> None:
    info = licenses.normalize_freesound(value)
    assert info.code == code
    if version:
        assert info.version == version


def test_openverse_license_normalization() -> None:
    assert licenses.normalize_openverse("by-sa", "4.0").code == "by-sa"
    assert licenses.normalize_openverse("pdm", "1.0").code == "pdm"
    assert licenses.normalize_openverse("seltsam", "").code == "unknown"


def test_license_policy_rules() -> None:
    nc_ok = licenses.Policy(commercial_use=False, allow_nc=True, allow_by_sa=True)
    commercial = licenses.Policy(commercial_use=True, allow_nc=True, allow_by_sa=True)
    no_sa = licenses.Policy(commercial_use=False, allow_nc=False, allow_by_sa=False)
    assert nc_ok.check("cc0")[0] and nc_ok.check("by")[0]
    assert nc_ok.check("by-nc")[0]
    assert not commercial.check("by-nc")[0], "NC nie bei kommerziellen Projekten"
    assert not no_sa.check("by-nc")[0]
    assert not no_sa.check("by-sa")[0]
    for p in (nc_ok, commercial, no_sa):
        assert not p.check("by-nd")[0], "Keine Bearbeitung erlaubt → im Mix unzulässig"
        assert not p.check("unknown")[0], "Unbekannte Lizenzen nie ungeprüft"
        assert not p.check("other")[0] and p.check("other", confirmed=True)[0]
    assert "by-nc" not in commercial.provider_codes()
    assert "unknown" not in nc_ok.provider_codes()


def test_auto_import_never_for_nc_unknown_or_other() -> None:
    p = licenses.Policy(commercial_use=False, allow_nc=True, allow_by_sa=True)
    assert licenses.auto_importable("cc0", p) and licenses.auto_importable("by", p)
    for code in ("by-nc", "unknown", "other", "by-nd"):
        assert not licenses.auto_importable(code, p), code


def test_attribution_text_contains_tasl() -> None:
    text = licenses.attribution_text(
        title="Tür knarrt",
        author="Testperson",
        code="by",
        version="4.0",
        url=licenses.license_url("by", "4.0"),
        source_url="https://freesound.org/s/1/",
    )
    assert "Tür knarrt" in text and "Testperson" in text and "CC BY" in text
    assert "creativecommons.org/licenses/by/4.0" in text
    assert licenses.needs_attribution("by") and not licenses.needs_attribution("cc0")
    codes = {e["code"] for e in licenses.catalog()}
    assert {"cc0", "pdm", "by", "by-sa", "by-nc", "own", "other"} <= codes


# ---------------------------------------------------------------------------
# KI-Ergebnis: Erinnerungen, Schalter, Intensität, Bereinigung
# ---------------------------------------------------------------------------
BLOCKS = [
    {
        "sid": "s1",
        "role": "Erzähler",
        "text": "Ein Donner erschütterte das Haus.",
        "direction": "",
        "fp": "a",
    },
    {
        "sid": "s2",
        "role": "Lena",
        "text": "Er erinnerte sich an das Gewitter von damals.",
        "direction": "",
        "fp": "b",
    },
    {"sid": "s3", "role": "Johann", "text": "Hörst du den Regen?", "direction": "leise", "fp": "c"},
]


def _ev(**kw: Any) -> dict[str, Any]:
    base = {
        "block": "B1",
        "type": "effect",
        "reality": "actual",
        "description_de": "Donner",
        "query_en": "thunder rumble",
        "confidence": 0.9,
        "anchor": "after_block",
        "quote": "Ein Donner erschütterte das Haus.",
    }
    return {**base, **kw}


def _post(events: list[dict[str, Any]], **kw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    _text, refs = design.scene_lines(BLOCKS)
    res = design.SoundDesign.model_validate({"events": events})
    opts = {"intensity": "balanced", "use_sfx": True, "use_ambience": True, "use_music": False}
    opts.update(kw)
    return design.postprocess(res, refs, chapter_sid="k1", scene_id="sz1", **opts)


def test_scene_lines_use_neutral_refs() -> None:
    text, refs = design.scene_lines(BLOCKS)
    assert text.splitlines()[0] == "B1 | Erzähler | Ein Donner erschütterte das Haus."
    assert "Regie: leise" in text.splitlines()[2]
    assert list(refs) == ["B1", "B2", "B3"]


def test_actual_event_kept_and_remembered_dropped() -> None:
    kept, dropped = _post(
        [
            _ev(),
            _ev(block="B2", reality="remembered", query_en="thunder storm", quote="Gewitter von damals"),
        ]
    )
    assert [e["query_en"] for e in kept] == ["thunder rumble"]
    assert kept[0]["block_sid"] == "s1" and kept[0]["origin"] == "ai"
    assert "library_asset_id" not in kept[0], "Die KI vergibt nie Dateien"
    assert any("erinnert" in d["reason"] for d in dropped)


def test_memory_rule_overrides_wrong_ai_reality() -> None:
    """Auch wenn die KI eine Erinnerung fälschlich als „actual“ meldet, greift die Regel."""
    kept, dropped = _post(
        [
            _ev(
                block="B2",
                reality="actual",
                query_en="thunder storm",
                quote="Er erinnerte sich an das Gewitter von damals.",
            )
        ]
    )
    assert kept == []
    assert dropped and "Erinnerung" in dropped[0]["reason"]
    assert design.is_memory("Er erinnerte sich an das Gewitter.", BLOCKS[1])
    assert not design.is_memory("Ein Donner erschütterte das Haus.", BLOCKS[0])


def test_switches_and_intensity_caps() -> None:
    many = [_ev(query_en=f"thunder rumble {chr(97 + i)}", description_de=f"D{i}") for i in range(6)]
    kept, dropped = _post(many, intensity="minimal")
    assert len(kept) == 2, "Minimalistisch: höchstens zwei Einzelgeräusche je Szene"
    assert sum(1 for d in dropped if "dicht" in d["reason"]) == 4
    kept, _ = _post([_ev()], use_sfx=False)
    assert kept == []
    amb = _ev(block="B3", type="ambience", query_en="rain on roof", quote="Hörst du den Regen?")
    kept, _ = _post([amb], use_ambience=False)
    assert kept == []
    music = _ev(type="music", query_en="soft piano")
    kept, dropped = _post([music], use_music=True, intensity="minimal")
    assert kept == [] and "Musik" in dropped[0]["reason"]


def test_ambience_spans_scene_and_duplicates_dropped() -> None:
    amb = _ev(block="B1", type="ambience", query_en="rain on roof", anchor="after_block", quote="")
    kept, dropped = _post([amb, dict(amb)])
    assert len(kept) == 1
    assert kept[0]["end_block_sid"] == "s3" and kept[0]["anchor"] == "scene_start" and kept[0]["loop"]
    assert any(d["reason"] == "doppelt" for d in dropped)


def test_confidence_reduced_without_evidence() -> None:
    kept, _ = _post([_ev(quote="Ein Wal sang im Hafenbecken lange Lieder")])
    assert kept[0]["confidence"] < 0.9


def test_validation_rejects_unknown_refs_and_urls() -> None:
    _text, refs = design.scene_lines(BLOCKS)
    res = design.SoundDesign.model_validate(
        {"events": [_ev(block="B9"), _ev(query_en="https://freesound.org/s/123")]}
    )
    problems = design.validation_problems(res, refs)
    assert any("B9" in p for p in problems)
    assert any("query_en" in p or "Suchbegriff" in p for p in problems)


def test_rule_based_directions() -> None:
    blocks = [
        {"sid": "a", "role": "Erzähler", "text": "Sie kam herein.", "direction": "Tür knarrt", "fp": "1"},
        {"sid": "b", "role": "Lena", "text": "Hallo.", "direction": "es klopft", "fp": "2"},
    ]
    out = design.from_directions(blocks, chapter_sid="k", scene_id="s", use_sfx=True, use_ambience=True)
    assert {e["query_en"] for e in out} >= {"door creak", "door knock"}
    assert all(e["origin"] == "rule" for e in out)


# ---------------------------------------------------------------------------
# Suchbegriffe und Bewertung
# ---------------------------------------------------------------------------
def test_build_queries_are_staged_and_deduplicated() -> None:
    qs = sound_search.build_queries("heavy wooden door creak sound", ["door creak", "door creak"], "door")
    assert qs[0] == "heavy wooden door creak"
    assert len(qs) == len(set(qs))
    assert any(len(q.split()) <= 2 for q in qs), "kürzere Rückfallbegriffe"


def _hit(**kw: Any) -> SoundHit:
    base: dict[str, Any] = {
        "provider": "freesound",
        "item_id": "1",
        "title": "Door creak",
        "tags": ["door", "creak"],
        "license_code": "cc0",
        "duration_s": 2.0,
        "format": "wav",
    }
    return SoundHit(**{**base, **kw})


def test_score_prefers_matching_terms_duration_and_license() -> None:
    policy = licenses.Policy(commercial_use=False, allow_nc=False, allow_by_sa=True)
    terms = sound_search.words("door creak")
    good = sound_search.score_hit(
        _hit(), terms=terms, event_type="effect", wanted_duration_s=2.0, policy=policy
    )
    off = sound_search.score_hit(
        _hit(title="Bird song", tags=["bird"]),
        terms=terms,
        event_type="effect",
        wanted_duration_s=2.0,
        policy=policy,
    )
    long = sound_search.score_hit(
        _hit(duration_s=300.0), terms=terms, event_type="effect", wanted_duration_s=2.0, policy=policy
    )
    nc = sound_search.score_hit(
        _hit(license_code="by-nc"), terms=terms, event_type="effect", wanted_duration_s=2.0, policy=policy
    )
    assert good.score > off.score and good.score > long.score
    assert not nc.license_ok


def test_hit_public_view_has_no_urls() -> None:
    h = _hit(preview_url="https://cdn.freesound.org/x.mp3", download_url="https://x")
    pub = h.public()
    assert "preview_url" not in pub and "download_url" not in pub
    assert SoundHit.from_dict({**h.to_dict(), "unbekannt": 1}).item_id == "1"


def test_external_metadata_is_cleaned() -> None:
    assert clean_text("<b>Tür</b>\x00 knarrt\n\n  laut", 50) == "Tür knarrt laut"
    tags = clean_tags(["Door", "<script>x</script>", "door", 5, "creak"])
    assert tags[0] == "door" and tags.count("door") == 1 and "creak" in tags
    assert all("<" not in t for t in tags)


# ---------------------------------------------------------------------------
# Anbieter-Adapter (kontrollierter Transport)
# ---------------------------------------------------------------------------
def _fs_result(sid: int, **kw: Any) -> dict[str, Any]:
    base = {
        "id": sid,
        "name": "Door creak",
        "tags": ["door", "creak"],
        "description": "<i>alte Tür</i>",
        "username": "tester",
        "license": "http://creativecommons.org/publicdomain/zero/1.0/",
        "duration": 2.5,
        "channels": 2,
        "samplerate": 44100,
        "type": "wav",
        "filesize": 1000,
        "previews": {"preview-hq-mp3": f"https://cdn.freesound.org/previews/{sid}.mp3"},
        "url": f"https://freesound.org/people/tester/sounds/{sid}/",
        "is_explicit": False,
    }
    return {**base, **kw}


class Recorder:
    def __init__(self, handler: Any) -> None:
        self.requests: list[httpx.Request] = []
        self.handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def test_freesound_search_parses_filters_and_sends_only_terms() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "freesound.org" and req.url.path == "/apiv2/search/"
        return httpx.Response(
            200,
            json={
                "count": 3,
                "results": [
                    _fs_result(11),
                    _fs_result(12, is_explicit=True),
                    _fs_result(13, license="http://creativecommons.org/licenses/by-nc/4.0/"),
                    {"id": "kaputt"},
                ],
            },
        )

    rec = Recorder(handler)
    prov = FreesoundProvider("geheimer-test-schluessel", transport=rec.transport)
    hits = prov.search(SearchQuery("door creak", "effect", 0.2, 6.0, ["cc0", "by"]))
    assert [h.item_id for h in hits] == ["11"], "explizite, NC- und ungültige Treffer gefiltert"
    h = hits[0]
    assert (
        h.description == "alte Tür"
        and h.license_code == "cc0"
        and h.source_url.startswith("https://freesound.org/")
    )
    req = rec.requests[0]
    assert req.headers["authorization"] == "Token geheimer-test-schluessel"
    assert set(req.url.params) == {"query", "fields", "page_size", "sort", "filter"}
    assert req.url.params["filter"] == "duration:[0.2 TO 6]"
    assert "token" not in req.url.params, "Schlüssel nie in der URL"


def test_freesound_errors_map_to_kinds(_no_rate_limit: list[tuple[str, float]]) -> None:
    for status, kind in ((429, "rate_limited"), (401, "auth"), (503, "unreachable")):
        rec = Recorder(
            lambda _r, s=status: httpx.Response(s, json={"detail": "x"}, headers={"Retry-After": "12"})
        )
        prov = FreesoundProvider("k", transport=rec.transport)
        with pytest.raises(SoundProviderError) as ei:
            prov.search(SearchQuery("door"))
        assert ei.value.kind == kind
        assert ei.value.message != "k" and "Token" not in ei.value.message
    assert ("freesound", 12.0) in _no_rate_limit, "429 startet eine Abkühlphase"


def test_freesound_without_key_is_not_configured() -> None:
    with pytest.raises(SoundProviderError) as ei:
        FreesoundProvider(None).search(SearchQuery("door"))
    assert ei.value.kind == "not_configured" and ei.value.fallback


def test_freesound_oauth_uses_pkce() -> None:
    verifier, challenge = pkce_pair()
    assert len(verifier) >= 43 and verifier != challenge
    url = authorize_url("client-123", "zustand", challenge)
    assert "code_challenge_method=S256" in url and "client_id=client-123" in url
    assert url.startswith("https://freesound.org/apiv2/oauth2/authorize/")


def _ov_result(oid: str, **kw: Any) -> dict[str, Any]:
    base = {
        "id": oid,
        "title": "Seagull",
        "foreign_landing_url": "https://freesound.org/people/x/sounds/4711/",
        "url": "https://cdn.freesound.org/previews/4711.mp3",
        "creator": "x",
        "license": "by",
        "license_version": "4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "source": "freesound",
        "category": "sound_effect",
        "filetype": "mp3",
        "tags": [{"name": "seagull"}],
        "duration": 3200,
        "mature": False,
    }
    return {**base, **kw}


def test_openverse_search_dedupes_and_filters_hosts() -> None:
    a = "11111111-2222-3333-4444-555555555555"
    b = "11111111-2222-3333-4444-666666666666"
    c = "11111111-2222-3333-4444-777777777777"

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.openverse.org" and req.url.path == "/v1/audio/"
        assert req.url.params["mature"] == "false" and req.url.params["category"] == "sound_effect"
        return httpx.Response(
            200,
            json={
                "results": [
                    _ov_result(a),
                    _ov_result(b, url="http://10.0.0.5/intern.mp3", source="x", foreign_landing_url=""),
                    _ov_result(c, mature=True),
                ]
            },
        )

    rec = Recorder(handler)
    hits = OpenverseProvider(transport=rec.transport).search(
        SearchQuery("seagull", "effect", None, 10.0, ["by"])
    )
    assert [h.item_id for h in hits] == [a]
    assert hits[0].dedupe_key == "freesound:4711", "gleicher Freesound-Eintrag wird erkannt"
    assert hits[0].duration_s == pytest.approx(3.2)
    assert "authorization" not in rec.requests[0].headers, "anonym ohne Zugangsdaten"


def test_openverse_client_credentials_token() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/auth_tokens/token/":
            body = dict(httpx.QueryParams(req.content.decode()))
            assert body["grant_type"] == "client_credentials"
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer tok-1"
        return httpx.Response(200, json={"results": []})

    prov = OpenverseProvider(
        {"client_id": "cid-test-a", "client_secret": "sec"}, transport=httpx.MockTransport(handler)
    )
    assert prov.search(SearchQuery("rain")) == []


# ---------------------------------------------------------------------------
# Download-Schutz
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.freesound.org/a.mp3",  # kein HTTPS
        "https://evil.example/a.mp3",  # nicht freigegebener Host
        "https://user:pw@cdn.freesound.org/a.mp3",  # Zugangsdaten in der Adresse
        "https://127.0.0.1/a.mp3",
        "https://cdn.freesound.org.evil.example/a.mp3",
        "file:///etc/passwd",
        "",
    ],
)
def test_download_policy_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(SoundProviderError) as ei:
        net.download_policy(url)
    assert ei.value.kind == "forbidden_target"


def test_download_policy_allows_known_hosts() -> None:
    _p, full = net.download_policy("https://cdn.freesound.org/previews/1/1.mp3?x=1")
    assert full.startswith("https://cdn.freesound.org") and full.endswith("/previews/1/1.mp3?x=1")
    net.download_policy("https://upload.wikimedia.org/a.ogg")
    assert net.host_allowed("files.storage.jamendo.com") and not net.host_allowed("storage.jamendo.com.x")


def test_fetch_follows_only_checked_redirects_and_strips_credentials() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.host == "freesound.org":
            return httpx.Response(302, headers={"location": "https://cdn.freesound.org/x.wav"})
        return httpx.Response(200, content=_wav_bytes(), headers={"content-type": "audio/wav"})

    path = net.fetch_to_file(
        "https://freesound.org/apiv2/sounds/1/download/",
        max_bytes=1_000_000,
        headers={"Authorization": "Bearer geheim"},
        api_host="freesound.org",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert path.read_bytes()[:4] == b"RIFF"
        assert seen[0].headers.get("authorization") == "Bearer geheim"
        assert "authorization" not in seen[1].headers, "Zugangsdaten nie an fremde Hosts"
    finally:
        path.unlink(missing_ok=True)

    def to_internal(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})

    with pytest.raises(SoundProviderError) as ei:
        net.fetch_to_file(
            "https://cdn.freesound.org/a.mp3", max_bytes=10, transport=httpx.MockTransport(to_internal)
        )
    assert ei.value.kind == "forbidden_target"

    def loop(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://cdn.freesound.org/again.mp3"})

    with pytest.raises(SoundProviderError):
        net.fetch_to_file(
            "https://cdn.freesound.org/a.mp3", max_bytes=10, transport=httpx.MockTransport(loop)
        )


def test_fetch_rejects_wrong_type_and_oversize() -> None:
    html = httpx.MockTransport(
        lambda r: httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})
    )
    with pytest.raises(SoundProviderError) as ei:
        net.fetch_to_file("https://cdn.freesound.org/a.mp3", max_bytes=1000, transport=html)
    assert ei.value.kind == "invalid_audio"
    declared = httpx.MockTransport(
        lambda r: httpx.Response(
            200, content=b"x" * 10, headers={"content-type": "audio/mpeg", "content-length": "99999"}
        )
    )
    with pytest.raises(SoundProviderError) as ei:
        net.fetch_to_file("https://cdn.freesound.org/a.mp3", max_bytes=1000, transport=declared)
    assert ei.value.kind == "too_large"

    def streamed(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, stream=httpx.ByteStream(b"y" * 5000), headers={"content-type": "audio/mpeg"}
        )

    with pytest.raises(SoundProviderError) as ei:
        net.fetch_to_file(
            "https://cdn.freesound.org/a.mp3", max_bytes=1000, transport=httpx.MockTransport(streamed)
        )
    assert ei.value.kind == "too_large"


def test_validate_download_checks_real_audio(tmp_path: Path) -> None:
    fake = tmp_path / "x.part"
    fake.write_bytes(b"<html>keine Audiodatei</html>" * 20)
    with pytest.raises(SoundProviderError):
        net.validate_download(fake)
    real = tmp_path / "y.part"
    real.write_bytes(_wav_bytes(0.4))
    ext, info = net.validate_download(real)
    assert ext == "wav" and info["duration"] == pytest.approx(0.4, abs=0.05)


def test_api_errors_never_echo_secrets() -> None:
    resp = httpx.Response(
        401, json={"detail": "Token geheim-123 ungültig"}, request=httpx.Request("GET", "https://x")
    )
    with pytest.raises(SoundProviderError) as ei:
        net.raise_for_api(resp, "freesound")
    assert "geheim-123" not in ei.value.message and "geheim-123" not in (ei.value.hint or "")


# ---------------------------------------------------------------------------
# Platzierung im Mix
# ---------------------------------------------------------------------------
TIMES = {
    "s1": {"start": 0.0, "end": 2.0, "sentences": [(0.0, 1.0), (1.2, 2.0)], "scene": "sz"},
    "s2": {"start": 3.0, "end": 5.0, "sentences": [], "scene": "sz"},
    "s3": {"start": 6.0, "end": 8.0, "sentences": [], "scene": "sz"},
}


def _spec(**kw: Any) -> dict[str, Any]:
    base = {
        "stable_id": kw.pop("sid_", "e"),
        "event_type": "effect",
        "anchor": "block_start",
        "block_sid": "s1",
        "scene_id": "sz",
        "asset_duration_s": 1.0,
        "offset_ms": 0,
    }
    return {**base, **kw}


def test_place_anchors() -> None:
    evs = [
        _spec(sid_="a", anchor="after_block"),
        _spec(sid_="b", anchor="before_block", block_sid="s2"),
        _spec(sid_="c", anchor="sentence_start", sentence_index=1),
        _spec(sid_="d", anchor="during_block", block_sid="s3"),
        _spec(sid_="e", anchor="absolute", absolute_ms=4500),
        _spec(sid_="f", event_type="ambience", anchor="scene_start", loop=True),
        _spec(sid_="g", event_type="ambience", block_sid="s2", end_block_sid="s2", duck=False),
        _spec(sid_="h", muted=True),
    ]
    placed, problems = mix.place(evs, TIMES, 8.0)
    by = {p.spec["stable_id"]: p for p in placed}
    assert problems == [] and "h" not in by
    assert by["a"].start > 2.0 and by["a"].bus == "fx"
    assert by["b"].start + by["b"].dur < 3.0, "vor dem Block in der Pause"
    assert by["c"].start == pytest.approx(1.2)
    assert 6.0 < by["d"].start < 8.0
    assert by["e"].start == pytest.approx(4.5)
    assert by["f"].start == 0.0 and by["f"].start + by["f"].dur >= 8.0 and by["f"].bus == "bed"
    assert by["g"].bus == "bed_free" and by["g"].start + by["g"].dur < 6.0


def test_gap_needs_extend_pauses_for_effects() -> None:
    before, after = mix.gap_needs(
        [
            _spec(anchor="before_block", block_sid="s2", asset_duration_s=2.0),
            _spec(anchor="after_block", duration_ms=9000, asset_duration_s=9.0),
        ]
    )
    assert before["s2"] >= 2000
    assert after["s1"] == mix.MAX_GAP_MS, "Pausen werden begrenzt"


def test_place_reports_missing_anchor() -> None:
    _placed, problems = mix.place([_spec(block_sid="weg")], TIMES, 8.0)
    assert problems and "Block" in problems[0]


# ---------------------------------------------------------------------------
# Credits
# ---------------------------------------------------------------------------
class _P:
    title = "Testprojekt <script>"


def test_credits_files_escape_html(tmp_path: Path) -> None:
    items = [
        {
            "asset_id": "a1",
            "title": "Tür <b>knarrt</b>",
            "author": "Testperson",
            "author_url": "",
            "provider": "freesound",
            "provider_label": "Freesound",
            "upstream_source": "",
            "provider_item_id": "1",
            "source_url": "https://freesound.org/s/1/",
            "license_code": "by",
            "license_version": "4.0",
            "license_label": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "attribution": "„Tür knarrt“ von Testperson, CC BY 4.0",
            "attribution_required": True,
            "quality": "preview",
            "sha256": "0" * 64,
            "imported_at": "2026-12-18T00:00:00+00:00",
            "edit_notes": "",
            "modified": True,
            "uses": 2,
        }
    ]
    files = credits.write(_P(), items, tmp_path, test_mode=True)  # type: ignore[arg-type]
    assert {f.name for f in files} == {"credits.txt", "credits.json", "lizenzen.md", "lizenzen.html"}
    html = (tmp_path / "lizenzen.html").read_text(encoding="utf-8")
    assert "<b>knarrt</b>" not in html and "&lt;script&gt;" in html
    assert "http" not in html.split("<body", 1)[0].replace("http-equiv", ""), "keine externen Ressourcen"
    data = json.loads((tmp_path / "credits.json").read_text(encoding="utf-8"))
    assert data["test_mode"] is True and data["sounds"][0]["uses"] == 2
    assert credits.write(_P(), [], tmp_path / "leer", test_mode=False) == []  # type: ignore[arg-type]
