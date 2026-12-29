"""Zusätzliche Audioressourcen: Bibliothek (Schritt 1) und Platzierung (Schritt 5 und 7)."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import jobs
from ..errors import Conflict, UserFacingError
from ..events import project_changed
from ..inserts import library, placement
from ..models import utcnow
from ..services import script as script_svc
from ..sound import licenses
from .deps import DB, AuthDep, get_project

router = APIRouter(prefix="/api", tags=["Audioressourcen"])


# ---------------------------------------------------------------------------
# Bibliothek
# ---------------------------------------------------------------------------
@router.get("/projects/{project_id}/resources")
def list_resources(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    return {
        "resources": [library.to_dict(db, r) for r in library.listing(db, project_id)],
        "types": [{"code": k, "label": label, "placement": p} for k, (label, p) in library.TYPES.items()],
        "placements": [{"code": k, "label": v} for k, v in library.PLACEMENTS.items()],
        "licenses": [
            {"code": x["code"], "label": "Eigene Datei" if x["code"] == "own" else x["label"]}
            for x in licenses.catalog()
        ],
        "rights_statement": library.RIGHTS_STATEMENT,
    }


class ResourcePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    resource_type: str | None = Field(default=None, max_length=20)
    default_placement: str | None = Field(default=None, max_length=20)
    enabled: bool | None = None
    license_code: str | None = Field(default=None, max_length=20)
    license_version: str | None = Field(default=None, max_length=10)
    author: str | None = Field(default=None, max_length=300)
    source_url: str | None = Field(default=None, max_length=500)
    license_note: str | None = Field(default=None, max_length=2000)


@router.patch("/resources/{resource_id}")
def patch_resource(resource_id: str, body: ResourcePatch, _: AuthDep, db: DB) -> dict[str, Any]:
    r = library.get(db, resource_id)
    if body.title is not None:
        if not body.title.strip():
            raise UserFacingError("Der Titel darf nicht leer sein.")
        r.title = body.title.strip()
    if body.resource_type is not None:
        library.set_type(db, r, body.resource_type)
    if body.default_placement is not None:
        if body.default_placement not in library.PLACEMENTS:
            raise UserFacingError("Unbekannte Platzierung.")
        r.default_placement = body.default_placement
    if body.enabled is not None:
        r.enabled = body.enabled
    if body.license_code is not None:
        if body.license_code not in licenses.LICENSES:
            raise UserFacingError("Unbekannte Lizenz.")
        r.license_code = body.license_code
    if (body.source_url or "").strip():
        # Nur als Nachweis gespeichert (nie abgerufen), aber anklickbar – deshalb nur http(s)
        url = urlsplit((body.source_url or "").strip())
        if url.scheme not in ("http", "https") or not url.netloc:
            raise UserFacingError("Bitte eine vollständige Webadresse (https://…) angeben.")
    for name in ("license_version", "author", "source_url", "license_note"):
        value = getattr(body, name)
        if value is not None:
            setattr(r, name, value.strip())
    db.flush()
    project_changed(db, r.project_id, "resources")
    return library.to_dict(db, r)


class RightsIn(BaseModel):
    confirmed: bool


@router.post("/resources/{resource_id}/rights")
def confirm_rights(resource_id: str, body: RightsIn, _: AuthDep, db: DB) -> dict[str, Any]:
    r = library.get(db, resource_id)
    r.rights_confirmed_at = utcnow() if body.confirmed else None
    r.rights_statement = library.RIGHTS_STATEMENT if body.confirmed else None
    db.flush()
    project_changed(db, r.project_id, "resources")
    return library.to_dict(db, r)


@router.post("/resources/{resource_id}/verify")
def verify_resource(resource_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Technische Prüfung (Lesbarkeit, Prüfsumme, Spitzenpegel) erneut starten."""
    r = library.get(db, resource_id)
    r.status = "checking"
    r.error = None
    db.flush()
    jobs.create_job(db, "prepare_resource", r.project_id, {"resource_id": r.id}, dedupe=r.id)
    return library.to_dict(db, r)


@router.delete("/resources/{resource_id}")
def delete_resource(resource_id: str, _: AuthDep, db: DB, force: bool = False) -> dict[str, Any]:
    r = library.get(db, resource_id)
    project_id = r.project_id
    file_removed = library.remove(db, r, force=force)
    project_changed(db, project_id, "resources")
    return {"ok": True, "file_removed": file_removed}


class OrderIn(BaseModel):
    ids: list[str] = Field(max_length=2000)
    # Reihenfolge, von der diese Änderung ausging – weicht sie ab, wurde anderswo sortiert (409)
    base: list[str] | None = Field(default=None, max_length=2000)


@router.post("/projects/{project_id}/resources/order")
def order_resources(project_id: str, body: OrderIn, _: AuthDep, db: DB) -> dict[str, bool]:
    p = get_project(db, project_id)
    db.refresh(p, with_for_update=True)  # gleichzeitige Sortierungen nacheinander prüfen und speichern
    rows = {r.id: r for r in library.listing(db, project_id)}
    if set(body.ids) != set(rows) or len(body.ids) != len(rows):
        raise UserFacingError("Die Liste ist nicht mehr aktuell.", "Seite neu laden und erneut sortieren.")
    if body.base is not None and body.base != list(rows):
        raise Conflict(
            "Die Reihenfolge wurde inzwischen an anderer Stelle geändert.",
            "Prüfe die aktuelle Reihenfolge und sortiere bei Bedarf erneut.",
        )
    library.reorder([rows[i] for i in body.ids])
    project_changed(db, project_id, "resources")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Platzierung je Skriptfassung
# ---------------------------------------------------------------------------
class RuleIn(BaseModel):
    placement: str | None = Field(default=None, max_length=20)
    skip: list[str] | None = Field(default=None, max_length=2000)
    excluded: bool | None = None


class CueIn(BaseModel):
    id: str = Field(max_length=32)
    resource_id: str = Field(max_length=32)
    base_cue_id: str | None = Field(default=None, max_length=32)
    scope: str = Field(max_length=20)
    target_sid: str | None = Field(default=None, max_length=80)
    enabled: bool = True


class LayerIn(BaseModel):
    revision: int = Field(ge=0)
    rules: dict[str, RuleIn] = Field(default_factory=dict, max_length=2000)
    order: dict[str, list[str]] = Field(default_factory=dict, max_length=2000)
    skip_all: bool = False
    cues: list[CueIn] = Field(default_factory=list, max_length=placement.MAX_CUES)


@router.get("/script-versions/{version_id}/cues")
def get_cues(version_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    return placement.overview(db, script_svc.get_version(db, version_id))


@router.put("/script-versions/{version_id}/cues/{layer}")
def put_cues(
    version_id: str, layer: Literal["script", "production"], body: LayerIn, _: AuthDep, db: DB
) -> dict[str, Any]:
    v = script_svc.get_version(db, version_id, lock=True)
    placement.save_layer(db, v, layer, body.model_dump())
    project_changed(db, v.project_id, "resources")
    return placement.overview(db, v)
