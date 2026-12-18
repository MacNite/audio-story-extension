"""Geräuschsuche: Suchbegriffe, Bewertung, Anbieterreihenfolge mit Ausweichen, Zwischenspeicher.

Reihenfolge: lokale Bibliothek → Freesound → Openverse → manuelle Auswahl. Ein Anbieterausfall
(Ratenlimit, Störung, fehlender Schlüssel) führt zum nächsten Anbieter; der Grund wird protokolliert
und angezeigt. Bewertet wird metadatenbasiert (keine großen Modelle): inhaltliche Übereinstimmung,
Schlagworte, Dauer, Ereignistyp, Lizenz, Qualität, Kanäle, Loop-Eignung, bereits lokal vorhanden.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import SoundEvent, SoundSearchCache, utcnow
from ..redis_client import get_redis
from . import library, licenses
from .settings import OnlineState, build_provider
from .types import FALLBACK_REASON, PROVIDER_LABEL, SearchQuery, SoundHit, SoundProviderError

_WORD_RE = re.compile(r"[a-z0-9]+")
STOP = {"a", "an", "the", "of", "in", "on", "and", "with", "sound", "sounds", "effect", "sfx", "audio"}

# Bevorzugte Dauerbereiche je Ereignistyp (Sekunden)
DURATION_RANGE: dict[str, tuple[float, float]] = {
    "effect": (0.2, 8.0),
    "foley": (0.2, 10.0),
    "transition": (0.5, 10.0),
    "ambience": (15.0, 600.0),
    "music": (20.0, 900.0),
    "silence": (0.0, 0.0),
}
# Suchgrenzen je Ereignistyp (großzügiger als die Vorlieben)
SEARCH_RANGE: dict[str, tuple[float | None, float | None]] = {
    "effect": (None, 30.0),
    "foley": (None, 30.0),
    "transition": (None, 30.0),
    "ambience": (5.0, 1200.0),
    "music": (10.0, 1200.0),
}

LOOP_TAGS = {"loop", "loopable", "seamless", "loops"}
LOCAL_GOOD_ENOUGH = 0.72
ONLINE_GOOD_ENOUGH = 0.6


def words(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall((text or "").lower()) if w not in STOP and len(w) > 1]


def build_queries(query_en: str, alternatives: list[str] | None, category: str = "") -> list[str]:
    """Mehrstufige Suchbegriffe: Hauptbegriff, Alternativen, vereinfachte Fassung, Kategorie."""
    out: list[str] = []

    def add(q: str) -> None:
        q = " ".join(words(q))[:100]
        if q and q not in out:
            out.append(q)

    add(query_en)
    for alt in alternatives or []:
        add(alt)
    w = words(query_en)
    if len(w) > 2:
        add(" ".join(w[:2]))
    if len(w) > 1:
        add(w[-1])
    if category:
        add(category)
    return out[:5]


@dataclass
class Scored:
    hit: SoundHit
    score: float
    reasons: list[str] = field(default_factory=list)
    license_ok: bool = True
    license_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.hit.public(),
            "score": round(self.score, 3),
            "reasons": self.reasons,
            "license_ok": self.license_ok,
            "license_reason": self.license_reason,
            "license_label": licenses.license_label(self.hit.license_code, self.hit.license_version),
        }


def _duration_fit(event_type: str, wanted_s: float | None, dur: float, loop: bool) -> float:
    if dur <= 0:
        return 0.4
    if wanted_s and event_type in ("effect", "foley", "transition"):
        ratio = dur / max(wanted_s, 0.1)
        if 0.6 <= ratio <= 1.8:
            return 1.0
        return max(0.0, 1.0 - abs(math.log(ratio)) / 3.0)
    lo, hi = DURATION_RANGE.get(event_type, (0.2, 30.0))
    if lo <= dur <= hi:
        return 1.0
    if dur < lo:
        # Kurze Atmosphäre ist mit Schleife brauchbar, aber schlechter
        base = dur / lo if lo else 0.0
        return min(1.0, base + (0.3 if loop and event_type == "ambience" else 0.0))
    return max(0.0, 1.0 - math.log(dur / hi) / 3.0)


def score_hit(
    hit: SoundHit,
    *,
    terms: list[str],
    event_type: str,
    wanted_duration_s: float | None,
    policy: licenses.Policy,
) -> Scored:
    reasons: list[str] = []
    tset = set(terms)
    title_w = set(words(hit.title))
    tag_w = set(words(" ".join(hit.tags)))
    desc_w = set(words(hit.description))
    if tset:
        content = (
            0.5 * len(tset & tag_w) / len(tset)
            + 0.35 * len(tset & title_w) / len(tset)
            + 0.15 * len(tset & desc_w) / len(tset)
        )
        # Volltreffer im Titel oder in den Schlagworten stärker gewichten
        content = min(1.0, content * 1.4)
    else:
        content = 0.0
    if content >= 0.5:
        reasons.append("passende Schlagworte/Titel")
    loop = bool(set(hit.tags) & LOOP_TAGS)
    dur = _duration_fit(event_type, wanted_duration_s, hit.duration_s, loop)
    if dur >= 0.9:
        reasons.append("passende Dauer")
    lic_ok, lic_reason = policy.check(hit.license_code)
    lic = licenses.license_rank(hit.license_code) if lic_ok else 0.0
    if hit.license_code in ("cc0", "pdm", "own"):
        reasons.append("freie Lizenz")
    quality = 0.5
    if hit.sample_rate >= 44100:
        quality += 0.2
    if event_type == "ambience" and hit.channels >= 2:
        quality += 0.15
    if hit.rating is not None:
        quality += 0.15 * min(max(hit.rating, 0.0), 5.0) / 5.0
    if hit.downloads:
        quality += min(0.1, math.log10(hit.downloads + 1) / 40)
    if hit.provider == "freesound" and not hit.library_id:
        quality -= 0.05  # Vorschauqualität ohne OAuth
    quality = max(0.0, min(1.0, quality))
    bonus = 0.0
    if hit.library_id:
        bonus += 0.6
        reasons.append("bereits lokal vorhanden")
    if loop and event_type in ("ambience", "music"):
        bonus += 0.4
        reasons.append("loopfähig")
    score = 0.5 * content + 0.2 * dur + 0.12 * lic + 0.1 * quality + 0.08 * min(bonus, 1.0)
    if not lic_ok:
        score *= 0.5
    return Scored(hit, max(0.0, min(1.0, score)), reasons, lic_ok, "" if lic_ok else lic_reason)


# ---------------------------------------------------------------------------
# Zwischenspeicher und Trefferregister
# ---------------------------------------------------------------------------
def _cache_key(provider: str, q: SearchQuery) -> str:
    raw = json.dumps(
        [provider, q.text, q.event_type, q.min_duration, q.max_duration, sorted(q.licenses), q.limit],
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def remember_hits(hits: list[SoundHit]) -> None:
    """Merkt Treffer serverseitig (Vorschau/Import beziehen URLs nur von hier oder vom Anbieter)."""
    # Das Register ist nur ein Beschleuniger; ohne Redis wird beim Anbieter nachgefragt
    with contextlib.suppress(Exception):
        r = get_redis()
        pipe = r.pipeline()
        for h in hits:
            if h.provider != "local":
                pipe.set(f"sound:hit:{h.provider}:{h.item_id}", json.dumps(h.to_dict()), ex=3 * 86400)
        pipe.execute()


def recall_hit(db: Session, provider: str, item_id: str) -> SoundHit:
    raw: Any = None
    with contextlib.suppress(Exception):
        raw = get_redis().get(f"sound:hit:{provider}:{item_id}")
    if raw:
        with contextlib.suppress(ValueError, TypeError):
            return SoundHit.from_dict(json.loads(raw))
    hit = build_provider(db, provider).get(item_id)
    remember_hits([hit])
    return hit


def cached_search(db: Session, provider_obj: Any, q: SearchQuery) -> list[SoundHit]:
    key = _cache_key(provider_obj.name, q)
    row = db.get(SoundSearchCache, key)
    now = utcnow()
    if row is not None and row.expires_at > now:
        return [SoundHit.from_dict(d) for d in row.results]
    hits = provider_obj.search(q)
    data = [h.to_dict() for h in hits]
    exp = now + timedelta(hours=get_settings().sound_cache_hours)
    if row is None:
        db.add(SoundSearchCache(key=key, provider=provider_obj.name, results=data, expires_at=exp))
    else:
        row.results, row.created_at, row.expires_at = data, now, exp
    remember_hits(hits)
    return hits


def purge_cache(db: Session) -> int:
    res = db.execute(delete(SoundSearchCache).where(SoundSearchCache.expires_at < utcnow()))
    return int(getattr(res, "rowcount", 0) or 0)


# ---------------------------------------------------------------------------
# Suche über alle Anbieter
# ---------------------------------------------------------------------------
@dataclass
class Outcome:
    candidates: list[Scored]
    log: list[dict[str, Any]]
    used_provider: str | None
    fallback_reason: str | None

    @property
    def best(self) -> Scored | None:
        return self.candidates[0] if self.candidates else None


def _log(log: list[dict[str, Any]], provider: str, status: str, detail: str = "", count: int = 0) -> None:
    log.append(
        {
            "provider": provider,
            "label": PROVIDER_LABEL.get(provider, provider),
            "status": status,
            "detail": detail[:200],
            "count": count,
            "at": utcnow().isoformat(),
        }
    )


def search_all(
    db: Session,
    *,
    query_en: str,
    alternatives: list[str] | None,
    event_type: str,
    category: str = "",
    wanted_duration_s: float | None,
    policy: licenses.Policy,
    online: OnlineState,
    user_id: str | None,
    providers: list[str] | None = None,
    limit: int = 8,
    transport: Any = None,
) -> Outcome:
    queries = build_queries(query_en, alternatives, category)
    terms = words(" ".join(queries[:1] or [query_en]))
    lo, hi = SEARCH_RANGE.get(event_type, (None, 60.0))
    codes = policy.provider_codes()
    log: list[dict[str, Any]] = []
    scored: dict[str, Scored] = {}
    excluded_license = 0
    wanted = providers or ["local", *online.providers]

    def consider(hits: list[SoundHit]) -> None:
        nonlocal excluded_license
        for h in hits:
            s = score_hit(
                h, terms=terms, event_type=event_type, wanted_duration_s=wanted_duration_s, policy=policy
            )
            if not s.license_ok:
                excluded_license += 1
                continue
            key = h.dedupe_key or f"{h.provider}:{h.item_id}"
            prev = scored.get(key)
            # Duplikate (z. B. Freesound-Eintrag auch über Openverse): lokal > Freesound > Openverse
            if (
                prev is None
                or _rank(h) > _rank(prev.hit)
                or (_rank(h) == _rank(prev.hit) and s.score > prev.score)
            ):
                scored[key] = s

    def best_score() -> float:
        return max((s.score for s in scored.values()), default=0.0)

    used: str | None = None
    fallback_reason: str | None = None
    if not queries:
        _log(log, "local", "skipped", "kein Suchbegriff")
        return Outcome([], log, None, None)

    if "local" in wanted:
        n = 0
        for q in queries:
            hits = library.search_local(
                db,
                SearchQuery(q, event_type, lo, hi, [*codes, "own", "other"], limit=limit),
                user_id=user_id,
            )
            n += len(hits)
            consider(hits)
        _log(log, "local", "ok" if n else "no_results", "", n)
        if best_score() >= LOCAL_GOOD_ENOUGH:
            used = "local"

    online_wanted = [p for p in wanted if p in online.providers]
    if online_wanted and not online.allowed:
        _log(log, "online", "blocked", online.reason)
    run_online = online.allowed and online_wanted and (used is None or online.mode == "online")
    previous_failure: str | None = None
    if run_online:
        for name in online_wanted:
            try:
                prov = build_provider(db, name, transport)
                n = 0
                for q in queries[:3]:
                    hits = cached_search(db, prov, SearchQuery(q, event_type, lo, hi, codes, limit=15))
                    n += len(hits)
                    consider(hits)
                    if best_score() >= ONLINE_GOOD_ENOUGH:
                        break
                if n == 0:
                    _log(log, name, "no_results", FALLBACK_REASON["no_results"])
                    previous_failure = FALLBACK_REASON["no_results"]
                    continue
                _log(log, name, "ok", "", n)
                if previous_failure and used is None:
                    fallback_reason = f"{PROVIDER_LABEL[online_wanted[0]]}: {previous_failure}"
                if best_score() >= ONLINE_GOOD_ENOUGH:
                    used = used or name
                    previous_failure = None
                    break
                previous_failure = "keine ausreichend passenden Treffer"
            except SoundProviderError as exc:
                reason = FALLBACK_REASON.get(exc.kind, exc.message)
                _log(log, name, exc.kind, exc.message)
                previous_failure = reason
                if not exc.fallback:
                    break
        if previous_failure and used is None and scored:
            fallback_reason = fallback_reason or previous_failure
    if excluded_license:
        _log(
            log,
            "policy",
            "license_filtered",
            f"{excluded_license} Treffer wegen Lizenz ausgeschlossen",
            excluded_license,
        )
    cands = sorted(scored.values(), key=lambda s: s.score, reverse=True)[:limit]
    if used is None and cands:
        used = cands[0].hit.provider
    return Outcome(cands, log, used, fallback_reason)


def _rank(h: SoundHit) -> int:
    if h.library_id:
        return 3
    return {"freesound": 2, "openverse": 1}.get(h.provider, 0)


def event_terms(ev: SoundEvent) -> tuple[str, list[str]]:
    return ev.query_en, [str(a) for a in (ev.alt_queries or [])]
