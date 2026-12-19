"""Vertonungspläne: Index des Skripts, Pläne je Skriptfassung, Zusammenführen von Analysen,
Veraltet-Erkennung, Prüf-/Freigabestatus, eingefrorene Schnappschüsse für die Produktion.

Regeln
------
* Bestätigte (``confirmed``) und von Hand bearbeitete (``manual``) Ereignisse überstehen jede neue
  Analyse unverändert; verworfene bleiben als Merker erhalten, damit sie nicht erneut vorgeschlagen werden.
* Ändert sich der Text eines Blocks, werden dort verankerte Ereignisse als „veraltet“ markiert; neu
  analysiert werden nur betroffene Szenen.
* Freigabe friert Ereignisse samt Datei-Prüfsummen ein (reproduzierbare Produktion). Fehlende/
  beschädigte Dateien, veraltete Ereignisse und unzulässige Lizenzen verhindern die Freigabe;
  ungelöste optionale Ereignisse nur nach ausdrücklicher Bestätigung.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import storage
from ..errors import Conflict, NotFound, UserFacingError
from ..models import (
    Project,
    Role,
    ScriptVersion,
    SoundEvent,
    SoundLibraryAsset,
    SoundPlan,
    SoundSettings,
    new_id,
    utcnow,
)
from ..services import script as script_svc
from ..services.writing import fingerprint
from . import library, licenses
from .design import scene_fingerprint
from .settings import project_settings

EDITABLE_FIELDS = (
    "description",
    "query_en",
    "alt_queries",
    "event_type",
    "category",
    "occurrence",
    "block_sid",
    "end_block_sid",
    "sentence_index",
    "anchor",
    "offset_ms",
    "absolute_ms",
    "duration_ms",
    "gain_db",
    "pan",
    "fade_in_ms",
    "fade_out_ms",
    "loop",
    "trim_start_ms",
    "trim_end_ms",
    "reverb",
    "duck",
    "muted",
    "priority",
)


# ---------------------------------------------------------------------------
# Skriptindex
# ---------------------------------------------------------------------------
def block_fp(text: str, direction: str, role_id: str | None) -> str:
    return fingerprint([text or "", direction or "", role_id or ""])[:32]


def script_index(db: Session, v: ScriptVersion) -> list[dict[str, Any]]:
    """Kapitel → Szenen → Blöcke (mit stabilen IDs, Rollen, Fingerabdrücken)."""
    roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == v.project_id))}
    chapters = {c.id: c for c in script_svc.chapters(db, v.id)}
    out: dict[str, dict[str, Any]] = {}
    for b in script_svc.blocks(db, v.id):
        ch = chapters[b.chapter_id]
        cd = out.setdefault(
            ch.id, {"chapter_sid": ch.stable_id, "idx": ch.idx, "title": ch.title, "scenes": []}
        )
        scene_id = b.scene_id or ""
        if not cd["scenes"] or cd["scenes"][-1]["scene_id"] != scene_id:
            cd["scenes"].append({"scene_id": scene_id, "blocks": []})
        role = roles.get(b.role_id or "")
        cd["scenes"][-1]["blocks"].append(
            {
                "sid": b.stable_id,
                "role": role.name if role else "",
                "role_kind": role.kind if role else "",
                "text": b.text,
                "direction": b.direction,
                "pause_ms": b.pause_ms,
                "fp": block_fp(b.text, b.direction, b.role_id),
            }
        )
    chapters_out = sorted(out.values(), key=lambda c: c["idx"])
    for c in chapters_out:
        for i, sc in enumerate(c["scenes"]):
            sc["key"] = scene_key(c["chapter_sid"], sc["scene_id"], i)
    return chapters_out


def scene_key(chapter_sid: str, scene_id: str, idx: int) -> str:
    return f"{chapter_sid}:{scene_id or f'#{idx}'}"


def block_lookup(index: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out = {}
    for c in index:
        for sc in c["scenes"]:
            for b in sc["blocks"]:
                out[b["sid"]] = {**b, "chapter_sid": c["chapter_sid"], "scene_key": sc["key"]}
    return out


# ---------------------------------------------------------------------------
# Pläne
# ---------------------------------------------------------------------------
def preview_dir(project_id: str, plan_id: str) -> Path:
    """Szenenvorschauen eines Plans (Mischung, Einzelspuren, Zeitleiste)."""
    return storage.project_dir(project_id) / "previews" / "sound" / plan_id


def latest_plan(db: Session, project_id: str, version_id: str | None = None) -> SoundPlan | None:
    stmt = select(SoundPlan).where(SoundPlan.project_id == project_id, SoundPlan.status != "archived")
    if version_id:
        stmt = stmt.where(SoundPlan.script_version_id == version_id)
    return db.scalar(stmt.order_by(SoundPlan.number.desc()).limit(1))


def get_plan(db: Session, plan_id: str) -> SoundPlan:
    p = db.get(SoundPlan, plan_id)
    if p is None:
        raise NotFound("Vertonungsplan")
    return p


def ensure_plan(db: Session, project: Project, v: ScriptVersion) -> SoundPlan:
    """Aktueller Plan zur Skriptfassung; eine neue Fassung übernimmt die Ereignisse des Vorgängers
    (stabile Block-IDs bleiben über Fassungen erhalten) und markiert geänderte Stellen als veraltet."""
    plan = latest_plan(db, project.id, v.id)
    if plan is not None:
        return plan
    # Nach der Skriptfreigabe legt die automatische Planung (Worker) den Plan womöglich gleichzeitig an:
    # Projektzeile sperren und erneut prüfen – sonst doppelte Plannummer (Eindeutigkeitsfehler) oder
    # zwei Pläne für dieselbe Fassung.
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    plan = latest_plan(db, project.id, v.id)
    if plan is not None:
        return plan
    settings = project_settings(db, project)
    prev = latest_plan(db, project.id)  # Vorgänger bestimmen, bevor der neue Plan existiert
    number = (
        int(db.scalar(select(func.max(SoundPlan.number)).where(SoundPlan.project_id == project.id)) or 0) + 1
    )
    plan = SoundPlan(
        project_id=project.id,
        script_version_id=v.id,
        number=number,
        status="draft",
        intensity=settings.intensity,
    )
    db.add(plan)
    db.flush()
    if prev is not None:
        for ev in db.scalars(select(SoundEvent).where(SoundEvent.plan_id == prev.id)).all():
            db.add(_copy_event(ev, plan.id))
        plan.analysis = {"scenes": dict((prev.analysis or {}).get("scenes", {}))}
        db.flush()
    refresh_stale(db, plan, v)
    return plan


def _copy_event(ev: SoundEvent, plan_id: str) -> SoundEvent:
    data = {c.name: getattr(ev, c.name) for c in SoundEvent.__table__.columns}
    data.update(id=new_id(), plan_id=plan_id, created_at=utcnow(), updated_at=utcnow())
    return SoundEvent(**data)


def events(db: Session, plan_id: str) -> list[SoundEvent]:
    return list(
        db.scalars(
            select(SoundEvent)
            .where(SoundEvent.plan_id == plan_id)
            .order_by(SoundEvent.chapter_sid, SoundEvent.position)
        ).all()
    )


def refresh_stale(db: Session, plan: SoundPlan, v: ScriptVersion | None = None) -> int:
    """Markiert Ereignisse, deren Block sich geändert hat oder fehlt. Liefert die Anzahl."""
    v = v or script_svc.get_version(db, plan.script_version_id)
    lookup = block_lookup(script_index(db, v))
    n = 0
    for ev in events(db, plan.id):
        if ev.state == "discarded":
            continue
        b = lookup.get(ev.block_sid or "") if ev.anchor != "absolute" else None
        stale = ev.anchor != "absolute" and (b is None or (ev.block_fp and b["fp"] != ev.block_fp))
        if ev.end_block_sid and ev.end_block_sid not in lookup:
            stale = True
        if stale != ev.stale:
            ev.stale = bool(stale)
            ev.updated_at = utcnow()
        n += int(bool(stale))
    if n and plan.status in ("reviewed", "approved"):
        # Freigaben werden nie still weitergeführt, wenn sich die Grundlage geändert hat
        plan.status = "draft"
        plan.snapshot = {}
        plan.approved_at = None
    return n


def scenes_to_analyze(
    plan: SoundPlan,
    index: list[dict[str, Any]],
    settings: SoundSettings,
    *,
    only_missing: bool,
    scene_keys: list[str] | None = None,
) -> list[dict[str, Any]]:
    done = (plan.analysis or {}).get("scenes", {})
    out = []
    for c in index:
        for sc in c["scenes"]:
            if scene_keys and sc["key"] not in scene_keys:
                continue
            fp = scene_fingerprint(sc["blocks"], settings_key(settings))
            if only_missing and done.get(sc["key"]) == fp:
                continue
            out.append({**sc, "chapter_sid": c["chapter_sid"], "chapter_title": c["title"], "fp": fp})
    return out


def settings_key(s: SoundSettings) -> list[Any]:
    return [s.intensity, s.use_sfx, s.use_ambience, s.use_music]


def merge_scene(
    db: Session,
    plan: SoundPlan,
    scene: dict[str, Any],
    proposals: list[dict[str, Any]],
    *,
    dropped: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Ersetzt unbestätigte KI-Vorschläge einer Szene; bestätigte/manuelle bleiben unangetastet."""
    sids = {b["sid"] for b in scene["blocks"]}
    existing = [
        e
        for e in events(db, plan.id)
        if e.block_sid in sids
        or (e.chapter_sid == scene["chapter_sid"] and e.scene_id == scene["scene_id"] and e.block_sid is None)
    ]
    protected = [e for e in existing if e.confirmed or e.manual or e.origin == "manual"]
    tombstones = {(e.block_sid, e.query_en.lower()) for e in existing if e.state == "discarded"}
    removed = 0
    for e in existing:
        if e in protected or e.state == "discarded":
            continue
        db.delete(e)
        removed += 1
    db.flush()
    taken = {(e.block_sid, e.event_type, e.query_en.lower()) for e in protected}
    pos = int(db.scalar(select(func.max(SoundEvent.position)).where(SoundEvent.plan_id == plan.id)) or 0)
    added = 0
    for p in proposals:
        key = (p["block_sid"], p["event_type"], p["query_en"].lower())
        if key in taken or (p["block_sid"], p["query_en"].lower()) in tombstones:
            continue
        pos += 1
        db.add(SoundEvent(plan_id=plan.id, project_id=plan.project_id, position=pos, state="open", **p))
        added += 1
    analysis = dict(plan.analysis or {})
    scenes = dict(analysis.get("scenes", {}))
    scenes[scene["key"]] = scene["fp"]
    analysis["scenes"] = scenes
    if dropped is not None:
        notes = dict(analysis.get("dropped", {}))
        notes[scene["key"]] = dropped[:20]
        analysis["dropped"] = notes
    plan.analysis = analysis
    plan.updated_at = utcnow()
    if plan.status != "draft":
        plan.status = "draft"
        plan.snapshot = {}
    db.flush()
    return {"added": added, "removed": removed, "kept": len(protected)}


def renumber(db: Session, plan: SoundPlan, index: list[dict[str, Any]]) -> None:
    """Sortiert Ereignisse in Skriptreihenfolge."""
    order = {}
    i = 0
    for c in index:
        for sc in c["scenes"]:
            for b in sc["blocks"]:
                order[b["sid"]] = i
                i += 1
    for n, ev in enumerate(
        sorted(events(db, plan.id), key=lambda e: (order.get(e.block_sid or "", 10**9), e.position))
    ):
        ev.position = n


# ---------------------------------------------------------------------------
# Bearbeitung
# ---------------------------------------------------------------------------
def ensure_draft(plan: SoundPlan) -> None:
    if plan.status == "archived":
        raise Conflict("Dieser Vertonungsplan ist archiviert.", "Den aktuellen Plan öffnen.")


def touch_edit(plan: SoundPlan) -> None:
    """Jede Änderung hebt Prüfung/Freigabe auf (bewusste erneute Freigabe vor der Produktion)."""
    if plan.status in ("reviewed", "approved"):
        plan.status = "draft"
        plan.snapshot = {}
        plan.approved_at = None
        plan.reviewed_at = None
    plan.updated_at = utcnow()


def assign_asset(
    db: Session, ev: SoundEvent, asset: SoundLibraryAsset, settings: SoundSettings, *, manual: bool
) -> None:
    ok, why = licenses.Policy.of(settings).check(
        asset.license_code, confirmed=asset.license_confirmed_at is not None
    )
    if not ok:
        raise UserFacingError(
            f"Lizenz nicht zulässig: {why}",
            "Anderes Geräusch wählen oder die Lizenzrichtlinie des Projekts anpassen.",
            409,
        )
    if library.check_file(asset) != "ok":
        raise UserFacingError("Die Geräuschdatei fehlt oder ist beschädigt.", "Erneut importieren.", 409)
    ev.library_asset_id = asset.id
    ev.asset_sha256 = asset.sha256
    ev.state = "assigned"
    if manual:
        ev.manual = True
    ev.updated_at = utcnow()


# ---------------------------------------------------------------------------
# Prüfung und Freigabe
# ---------------------------------------------------------------------------
def approval_problems(db: Session, plan: SoundPlan, settings: SoundSettings) -> dict[str, Any]:
    v = script_svc.get_version(db, plan.script_version_id)
    refresh_stale(db, plan, v)
    policy = licenses.Policy.of(settings)
    blocking: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for ev in events(db, plan.id):
        if ev.state in ("discarded", "skipped") or ev.muted:
            continue
        label = ev.description or ev.query_en or "Ereignis"
        if ev.stale:
            blocking.append(
                {"event_id": ev.id, "kind": "stale", "message": f"„{label}“ ist veraltet (Skript geändert)."}
            )
            continue
        if ev.event_type == "silence":
            continue
        asset = db.get(SoundLibraryAsset, ev.library_asset_id) if ev.library_asset_id else None
        if asset is None:
            item = {
                "event_id": ev.id,
                "kind": "unresolved",
                "message": f"„{label}“ hat noch kein Geräusch.",
                "priority": ev.priority,
            }
            if ev.priority == "required" or ev.confirmed:
                item["kind"] = "required_missing"
                blocking.append(item)
            else:
                unresolved.append(item)
            continue
        st = library.check_file(asset)
        if st != "ok" or (ev.asset_sha256 and ev.asset_sha256 != asset.sha256):
            blocking.append(
                {
                    "event_id": ev.id,
                    "kind": "file",
                    "message": f"Datei zu „{label}“ fehlt, ist beschädigt oder wurde ersetzt.",
                }
            )
            continue
        ok, why = policy.check(asset.license_code, confirmed=asset.license_confirmed_at is not None)
        if not ok:
            blocking.append({"event_id": ev.id, "kind": "license", "message": f"„{label}“: {why}"})
            continue
        if settings.require_confirmation and not ev.manual and not ev.confirmed:
            # „Geräusche vor Übernahme manuell bestätigen“: automatische Übernahmen prüft ein Mensch
            blocking.append(
                {
                    "event_id": ev.id,
                    "kind": "unconfirmed",
                    "message": f"„{label}“ wurde automatisch übernommen – bitte anhören und bestätigen.",
                }
            )
    return {"blocking": blocking, "unresolved": unresolved}


def review(db: Session, plan: SoundPlan) -> None:
    ensure_draft(plan)
    plan.status = "reviewed"
    plan.reviewed_at = utcnow()


def approve(
    db: Session, plan: SoundPlan, project: Project, user_id: str, *, skip_unresolved: bool
) -> dict[str, Any]:
    ensure_draft(plan)
    settings = project_settings(db, project)
    probs = approval_problems(db, plan, settings)
    if probs["blocking"]:
        raise Conflict(
            f"Der Plan kann nicht freigegeben werden ({len(probs['blocking'])} Problem(e)).",
            probs["blocking"][0]["message"],
        )
    if probs["unresolved"] and not skip_unresolved:
        raise Conflict(
            f"{len(probs['unresolved'])} optionale(s) Ereignis(se) ohne Geräusch.",
            "Geräusche zuweisen oder ausdrücklich bestätigen, dass sie übersprungen werden.",
        )
    snapshot_events = []
    for ev in events(db, plan.id):
        if ev.state in ("discarded", "skipped") or ev.muted:
            continue
        asset = db.get(SoundLibraryAsset, ev.library_asset_id) if ev.library_asset_id else None
        if ev.event_type != "silence" and asset is None:
            continue  # ausdrücklich übersprungen
        if ev.event_type != "silence" and asset is not None and not library.verify_sha(asset):
            raise Conflict(f"Die Datei zu „{ev.description}“ ist beschädigt.", "Geräusch erneut importieren.")
        snapshot_events.append(event_spec(ev, asset))
    plan.snapshot = {
        "version_id": plan.script_version_id,
        "events": snapshot_events,
        "frozen_at": utcnow().isoformat(),
        "settings": settings_key(settings),
    }
    plan.skip_unresolved_at = utcnow() if probs["unresolved"] else None
    plan.status = "approved"
    plan.approved_at = utcnow()
    plan.approved_by = user_id
    for other in db.scalars(
        select(SoundPlan).where(
            SoundPlan.project_id == plan.project_id, SoundPlan.id != plan.id, SoundPlan.status == "approved"
        )
    ).all():
        other.status = "archived"
    return {"events": len(snapshot_events), "skipped_unresolved": len(probs["unresolved"])}


def event_spec(ev: SoundEvent, asset: SoundLibraryAsset | None) -> dict[str, Any]:
    """Ereignis mit Dateiangaben – Grundlage für Mischung, Fingerabdruck und Credits."""
    return {
        "stable_id": ev.stable_id,
        "chapter_sid": ev.chapter_sid,
        "scene_id": ev.scene_id,
        "block_sid": ev.block_sid,
        "end_block_sid": ev.end_block_sid,
        "sentence_index": ev.sentence_index,
        "description": ev.description,
        "event_type": ev.event_type,
        "anchor": ev.anchor,
        "offset_ms": ev.offset_ms,
        "absolute_ms": ev.absolute_ms,
        "duration_ms": ev.duration_ms,
        "gain_db": ev.gain_db,
        "pan": ev.pan,
        "fade_in_ms": ev.fade_in_ms,
        "fade_out_ms": ev.fade_out_ms,
        "loop": ev.loop,
        "trim_start_ms": ev.trim_start_ms,
        "trim_end_ms": ev.trim_end_ms,
        "reverb": ev.reverb,
        "duck": ev.duck,
        "muted": ev.muted,
        "asset_id": asset.id if asset else None,
        "asset_path": asset.path if asset else None,
        "asset_sha256": asset.sha256 if asset else None,
        "asset_duration_s": asset.duration_s if asset else 0.0,
    }


def production_sound(db: Session, project: Project, v: ScriptVersion, *, skip: bool) -> dict[str, Any] | None:
    """Freigegebener Vertonungsplan für die Produktion (oder ``None`` ohne Soundstudio).

    Ist das Soundstudio aktiv, ist ein freigegebener Plan zur Skriptfassung nötig – es sei denn, die
    Produktion wird ausdrücklich ohne Soundstudio gestartet (``skip``)."""
    settings = db.get(SoundSettings, project.id)
    if settings is None or not settings.enabled or skip:
        return None
    plan = db.scalar(
        select(SoundPlan)
        .where(SoundPlan.project_id == project.id, SoundPlan.status == "approved")
        .order_by(SoundPlan.number.desc())
        .limit(1)
    )
    if plan is None or plan.script_version_id != v.id or not plan.snapshot:
        raise Conflict(
            "Für diese Skriptfassung gibt es keinen freigegebenen Vertonungsplan.",
            "Im Soundstudio den Plan prüfen und freigeben – oder die Produktion ausdrücklich ohne "
            "Soundstudio starten.",
        )
    if refresh_stale(db, plan, v):
        raise Conflict(
            "Der Vertonungsplan ist veraltet (Skript geändert).", "Im Soundstudio prüfen und neu freigeben."
        )
    for e in plan.snapshot.get("events", []):
        if e.get("event_type") == "silence":
            continue
        asset = db.get(SoundLibraryAsset, e.get("asset_id") or "")
        if asset is None or asset.sha256 != e.get("asset_sha256") or library.check_file(asset) != "ok":
            raise Conflict(
                "Ein freigegebenes Geräusch fehlt oder wurde verändert "
                f"(„{str(e.get('description'))[:60]}“).",
                "Im Soundstudio ersetzen und den Plan erneut freigeben.",
            )
    return {"plan_id": plan.id, "plan_number": plan.number, "events": plan.snapshot.get("events", [])}


def chapter_events(sound: dict[str, Any] | None, chapter_sid: str) -> list[dict[str, Any]]:
    if not sound:
        return []
    return [e for e in sound.get("events", []) if e.get("chapter_sid") == chapter_sid]


# ---------------------------------------------------------------------------
# Ansicht
# ---------------------------------------------------------------------------
def event_dict(ev: SoundEvent, asset: SoundLibraryAsset | None) -> dict[str, Any]:
    d = {c.name: getattr(ev, c.name) for c in SoundEvent.__table__.columns}
    d["created_at"] = ev.created_at.isoformat()
    d["updated_at"] = ev.updated_at.isoformat()
    d["asset"] = None
    if asset is not None:
        d["asset"] = {
            "id": asset.id,
            "title": asset.title,
            "provider": asset.provider,
            "quality": asset.quality,
            "duration_s": asset.duration_s,
            "license_code": asset.license_code,
            "license_label": licenses.license_label(asset.license_code, asset.license_version),
            "author": asset.author,
            "status": library.check_file(asset),
            "replaced": bool(ev.asset_sha256 and ev.asset_sha256 != asset.sha256),
        }
    return d


def plan_dict(db: Session, plan: SoundPlan, *, with_events: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": plan.id,
        "project_id": plan.project_id,
        "script_version_id": plan.script_version_id,
        "number": plan.number,
        "status": plan.status,
        "intensity": plan.intensity,
        "analysis": {
            "scenes": len((plan.analysis or {}).get("scenes", {})),
            "dropped": (plan.analysis or {}).get("dropped", {}),
            "method": (plan.analysis or {}).get("method"),
        },
        "created_at": plan.created_at.isoformat(),
        "updated_at": plan.updated_at.isoformat(),
        "reviewed_at": plan.reviewed_at.isoformat() if plan.reviewed_at else None,
        "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
        "skip_unresolved": plan.skip_unresolved_at is not None,
    }
    if with_events:
        evs = events(db, plan.id)
        assets = {
            a.id: a
            for a in db.scalars(
                select(SoundLibraryAsset).where(
                    SoundLibraryAsset.id.in_([e.library_asset_id for e in evs if e.library_asset_id])
                )
            ).all()
        }
        out["events"] = [event_dict(e, assets.get(e.library_asset_id or "")) for e in evs]
        counts: dict[str, int] = {}
        for e in evs:
            counts[e.state] = counts.get(e.state, 0) + 1
        out["counts"] = counts
        out["stale"] = sum(1 for e in evs if e.stale and e.state != "discarded")
    return out
