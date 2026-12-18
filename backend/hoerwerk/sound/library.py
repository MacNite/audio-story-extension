"""Lokale Geräuschbibliothek: Zugriff, Suche, Import (Download/Upload), Nutzung, Aufräumen.

Dateien liegen inhaltsadressiert unter ``<data>/sound-library/<sha[:2]>/<sha>.<ext>``; gleiche Inhalte
werden nur einmal gespeichert. Externe Dateien werden vor dem Import vollständig geprüft.
"""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path
from typing import Any

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.orm import Session

from .. import access, storage
from ..config import get_settings
from ..errors import Conflict, NotFound, UserFacingError
from ..models import Project, SoundEvent, SoundLibraryAsset, SoundPlan, utcnow
from . import licenses, net
from .types import SearchQuery, SoundHit, SoundProviderError

KINDS = ("effect", "foley", "ambience", "music")
_WORD_RE = re.compile(r"[a-z0-9äöüß]+")


def library_root() -> Path:
    return storage.data_root() / "sound-library"


def visible_clause(user_id: str | None, is_admin: bool = False) -> Any:
    if user_id is None:
        return True
    return or_(SoundLibraryAsset.visibility == "shared", SoundLibraryAsset.owner_id == user_id)


def can_see(db: Session, asset: SoundLibraryAsset) -> bool:
    """Sichtbar: geteilt, eigen, oder in einem für das Konto sichtbaren Projekt verwendet."""
    a = access.actor_of(db)
    if a is None or asset.visibility == "shared" or asset.owner_id == a.user_id:
        return True
    used_in = set(
        db.scalars(select(SoundEvent.project_id).where(SoundEvent.library_asset_id == asset.id)).all()
    )
    return bool(used_in & a.allowed)


def get_asset(db: Session, asset_id: str) -> SoundLibraryAsset:
    asset = db.get(SoundLibraryAsset, asset_id)
    if asset is None or not can_see(db, asset):
        raise NotFound("Geräusch")
    return asset


def can_edit(db: Session, asset: SoundLibraryAsset) -> bool:
    a = access.actor_of(db)
    return a is None or a.is_admin or asset.owner_id == a.user_id


def asset_path(asset: SoundLibraryAsset) -> Path:
    return storage.resolve(asset.path)


def check_file(asset: SoundLibraryAsset) -> str:
    """ "ok" | "missing" | "damaged" (Prüfsumme weicht ab)."""
    try:
        p = asset_path(asset)
    except storage.StorageError:
        return "missing"
    if not p.is_file():
        return "missing"
    if p.stat().st_size != asset.size_bytes:
        return "damaged"
    return "ok"


def verify_sha(asset: SoundLibraryAsset) -> bool:
    try:
        p = asset_path(asset)
        return p.is_file() and storage.sha256_file(p) == asset.sha256
    except (OSError, storage.StorageError):
        return False


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall((text or "").lower()) if len(w) > 1]


def search_local(db: Session, query: SearchQuery, *, user_id: str | None) -> list[SoundHit]:
    """Einfache Textsuche über Titel, Schlagworte, Beschreibung und Kategorie (CPU-leicht)."""
    words = _tokens(query.text)
    stmt = select(SoundLibraryAsset).where(SoundLibraryAsset.status == "ok")
    if user_id is not None:
        stmt = stmt.where(visible_clause(user_id))
    if words:
        conds = []
        for w in words[:6]:
            like = f"%{w}%"
            conds.append(
                or_(
                    func.lower(SoundLibraryAsset.title).like(like),
                    func.lower(SoundLibraryAsset.description).like(like),
                    func.lower(SoundLibraryAsset.category).like(like),
                    cast(SoundLibraryAsset.tags, Text).ilike(like),
                )
            )
        stmt = stmt.where(or_(*conds))
    rows = db.scalars(stmt.order_by(SoundLibraryAsset.imported_at.desc()).limit(200)).all()
    out: list[SoundHit] = []
    for r in rows:
        if query.min_duration is not None and r.duration_s < query.min_duration:
            continue
        if query.max_duration is not None and r.duration_s > query.max_duration:
            continue
        if query.licenses and r.license_code not in (*query.licenses, "own", "other"):
            continue
        out.append(to_hit(r))
    return out[: max(query.limit, 1) * 3]


def to_hit(r: SoundLibraryAsset) -> SoundHit:
    return SoundHit(
        provider="local",
        item_id=r.id,
        title=r.title,
        author=r.author,
        author_url=r.author_url,
        source_url=r.source_url,
        description=r.description,
        license_code=r.license_code,
        license_version=r.license_version,
        license_url=r.license_url,
        tags=list(r.tags or []),
        category=r.category,
        duration_s=r.duration_s,
        channels=r.channels,
        sample_rate=r.sample_rate,
        format=r.format,
        filesize=r.size_bytes,
        upstream_source=r.provider if r.provider != "local" else "",
        dedupe_key=f"{r.provider}:{r.provider_item_id}" if r.provider != "local" else f"local:{r.sha256}",
        library_id=r.id,
    )


def asset_dict(db: Session, r: SoundLibraryAsset, *, usage: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": r.id,
        "provider": r.provider,
        "provider_item_id": r.provider_item_id,
        "quality": r.quality,
        "upstream_source": r.upstream_source,
        "title": r.title,
        "description": r.description,
        "author": r.author,
        "author_url": r.author_url,
        "source_url": r.source_url,
        "license_code": r.license_code,
        "license_version": r.license_version,
        "license_url": r.license_url,
        "license_label": licenses.license_label(r.license_code, r.license_version),
        "license_confirmed": r.license_confirmed_at is not None,
        "attribution": r.attribution,
        "tags": r.tags,
        "category": r.category,
        "kind": r.kind,
        "loopable": r.loopable,
        "duration_s": r.duration_s,
        "sample_rate": r.sample_rate,
        "channels": r.channels,
        "format": r.format,
        "size_bytes": r.size_bytes,
        "sha256": r.sha256,
        "status": r.status,
        "visibility": r.visibility,
        "owner_id": r.owner_id,
        "edit_notes": r.edit_notes,
        "imported_at": r.imported_at.isoformat(),
        "can_edit": can_edit(db, r),
    }
    if usage:
        out["usage"] = usage_of(db, r.id)
    return out


def usage_of(db: Session, asset_id: str) -> list[dict[str, Any]]:
    """Wo das Geräusch verwendet wird (nur sichtbare Projekte werden namentlich genannt)."""
    vis = access.visible_ids(db)
    rows = db.execute(
        select(SoundEvent.project_id, SoundPlan.number, func.count(SoundEvent.id))
        .join(SoundPlan, SoundPlan.id == SoundEvent.plan_id)
        .where(SoundEvent.library_asset_id == asset_id)
        .group_by(SoundEvent.project_id, SoundPlan.number)
    ).all()
    out: list[dict[str, Any]] = []
    hidden = 0
    for pid, number, n in rows:
        if vis is not None and pid not in vis:
            hidden += int(n)
            continue
        with access.unguarded(db):
            title = db.scalar(select(Project.title).where(Project.id == pid)) or ""
        out.append({"project_id": pid, "project_title": title, "plan_number": number, "events": int(n)})
    if hidden:
        out.append(
            {"project_id": None, "project_title": "andere Projekte", "plan_number": None, "events": hidden}
        )
    return out


def is_used(db: Session, asset_id: str) -> bool:
    return bool(db.scalar(select(func.count(SoundEvent.id)).where(SoundEvent.library_asset_id == asset_id)))


def library_bytes(db: Session) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SoundLibraryAsset.size_bytes), 0))) or 0)


def _store_file(tmp: Path, sha: str, ext: str) -> Path:
    target = library_root() / sha[:2] / f"{sha}.{ext}"
    if target.is_file() and storage.sha256_file(target) == sha:
        tmp.unlink(missing_ok=True)
        return target
    storage.ensure_dir(target.parent)
    with storage.atomic_path(target) as t:
        os.replace(tmp, t)
    return target


def import_file(
    db: Session,
    tmp: Path,
    *,
    provider: str,
    provider_item_id: str | None,
    quality: str,
    meta: dict[str, Any],
    owner_id: str | None,
    visibility: str,
) -> SoundLibraryAsset:
    """Prüft eine temporäre Datei und übernimmt sie (idempotent, Dateien dedupliziert)."""
    settings = get_settings()
    try:
        ext, info = net.validate_download(tmp)
        size = tmp.stat().st_size
        if library_bytes(db) + size > settings.sound_library_max_bytes:
            raise UserFacingError(
                "Die Geräuschbibliothek hat ihre Speichergrenze erreicht.",
                "Ungenutzte Geräusche aufräumen oder HOERWERK_SOUND_LIBRARY_MAX_BYTES erhöhen.",
                507,
            )
        sha = storage.sha256_file(tmp)
        # Eigene Uploads je Konto: gleiche Datei zweier Konten teilt die Datei, nicht die Angaben
        item_id = provider_item_id or (f"{owner_id or 'system'}:{sha}" if provider == "upload" else sha)
        existing = db.scalar(
            select(SoundLibraryAsset).where(
                SoundLibraryAsset.provider == provider,
                SoundLibraryAsset.provider_item_id == item_id,
                SoundLibraryAsset.quality == quality,
            )
        )
        target = _store_file(tmp, sha, ext)
    finally:
        tmp.unlink(missing_ok=True)
    code = str(meta.get("license_code") or "unknown")
    version = str(meta.get("license_version") or "")
    lic_url = str(meta.get("license_url") or licenses.license_url(code, version))
    title = str(meta.get("title") or "Ohne Titel")[:300]
    author = str(meta.get("author") or "")[:200]
    source_url = str(meta.get("source_url") or "")[:500]
    values: dict[str, Any] = {
        "title": title,
        "description": str(meta.get("description") or "")[:2000],
        "author": author,
        "author_url": str(meta.get("author_url") or "")[:500],
        "source_url": source_url,
        "license_code": code,
        "license_version": version[:10],
        "license_url": lic_url[:500],
        "attribution": licenses.attribution_text(
            title=title, author=author, code=code, version=version, url=lic_url, source_url=source_url
        ),
        "tags": list(meta.get("tags") or [])[:30],
        "category": str(meta.get("category") or "")[:40],
        "kind": meta.get("kind") if meta.get("kind") in KINDS else "effect",
        "loopable": bool(meta.get("loopable")),
        "upstream_source": str(meta.get("upstream_source") or "")[:60],
        "duration_s": float(info["duration"]),
        "sample_rate": int(info["sample_rate"]),
        "channels": int(info["channels"]),
        "format": ext,
        "size_bytes": target.stat().st_size,
        "sha256": sha,
        "path": storage.rel(target),
        "status": "ok",
        "meta": {"probe_codec": info.get("codec", ""), **(meta.get("extra") or {})},
    }
    if existing is not None:
        for k, v in values.items():
            setattr(existing, k, v)
        return existing
    asset = SoundLibraryAsset(
        provider=provider,
        provider_item_id=item_id,
        quality=quality,
        owner_id=owner_id,
        visibility=visibility,
        imported_by=owner_id,
        imported_at=utcnow(),
        **values,
    )
    db.add(asset)
    db.flush()
    return asset


def import_hit(
    db: Session,
    provider_obj: Any,
    hit: SoundHit,
    *,
    owner_id: str | None,
    policy: licenses.Policy,
    prefer_original: bool = True,
    abort: Any = None,
) -> SoundLibraryAsset:
    """Lädt einen Anbieter-Treffer (Metadaten zuvor serverseitig vom Anbieter bezogen) und importiert ihn."""
    ok, why = policy.check(hit.license_code)
    if not ok:
        raise SoundProviderError(
            "license", why, "Anderes Geräusch wählen oder Lizenzrichtlinie anpassen.", status_code=409
        )
    for quality in ("original", "preview"):
        existing = db.scalar(
            select(SoundLibraryAsset).where(
                SoundLibraryAsset.provider == hit.provider,
                SoundLibraryAsset.provider_item_id == hit.item_id,
                SoundLibraryAsset.quality == quality,
            )
        )
        if existing is not None and check_file(existing) == "ok":
            return existing
    tmp, quality = provider_obj.fetch(
        hit, prefer_original=prefer_original, max_bytes=get_settings().sound_max_download_bytes, abort=abort
    )
    meta = {
        **hit.to_dict(),
        "kind": _kind_of(hit),
        "loopable": any(t in ("loop", "loopable", "seamless") for t in hit.tags),
        "extra": {"dedupe_key": hit.dedupe_key, "rating": hit.rating, "downloads": hit.downloads},
    }
    return import_file(
        db,
        tmp,
        provider=hit.provider,
        provider_item_id=hit.item_id,
        quality=quality,
        meta=meta,
        owner_id=owner_id,
        visibility="shared",
    )


def _kind_of(hit: SoundHit) -> str:
    tags = set(hit.tags)
    if hit.category == "music" or "music" in tags:
        return "music"
    if tags & {"ambience", "ambient", "atmosphere", "background", "field-recording", "soundscape"}:
        return "ambience"
    if tags & {"foley", "footsteps", "footstep"}:
        return "foley"
    return "effect"


def delete_asset(db: Session, asset: SoundLibraryAsset) -> None:
    if not can_edit(db, asset):
        raise UserFacingError(
            "Nur wer das Geräusch importiert hat oder die Administration darf es löschen.", None, 403
        )
    if is_used(db, asset.id):
        raise Conflict(
            "Das Geräusch wird in einem Vertonungsplan verwendet.",
            "Zuerst in den betroffenen Plänen ersetzen oder entfernen (siehe Nutzungsanzeige).",
        )
    _remove_file_if_unshared(db, asset)
    db.delete(asset)


def _remove_file_if_unshared(db: Session, asset: SoundLibraryAsset) -> None:
    others = db.scalar(
        select(func.count(SoundLibraryAsset.id)).where(
            SoundLibraryAsset.sha256 == asset.sha256, SoundLibraryAsset.id != asset.id
        )
    )
    if not others:
        with contextlib.suppress(storage.StorageError):
            asset_path(asset).unlink(missing_ok=True)


def cleanup_unused(db: Session, *, owner_id: str | None, is_admin: bool) -> dict[str, int]:
    """Entfernt nicht verwendete Geräusche (eigene; Administration: alle)."""
    stmt = select(SoundLibraryAsset)
    if not is_admin:
        stmt = stmt.where(SoundLibraryAsset.owner_id == owner_id)
    removed = 0
    freed = 0
    for a in db.scalars(stmt).all():
        if is_used(db, a.id):
            continue
        freed += a.size_bytes
        _remove_file_if_unshared(db, a)
        db.delete(a)
        removed += 1
    return {"removed": removed, "freed_bytes": freed}


def refresh_status(db: Session, asset: SoundLibraryAsset, *, deep: bool = False) -> str:
    st = check_file(asset)
    if st == "ok" and deep and not verify_sha(asset):
        st = "damaged"
    asset.status = st
    return st
