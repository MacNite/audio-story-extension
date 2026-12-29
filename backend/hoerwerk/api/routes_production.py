"""Schritt 6: Produktionsplanung, Probesynthese, Vorschau, Produktion, Korrektur einzelner Sätze, Exporte."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import jobs, storage
from ..errors import Conflict, NotFound, UserFacingError
from ..inserts import library, placement
from ..models import (
    ACTIVE_JOB_STATES,
    ExportFile,
    Job,
    Production,
    RenderChoice,
    RenderClip,
    Role,
    ScriptVersion,
    VoiceProfile,
    VoiceVersion,
)
from ..serializers import iso, job_to_dict
from ..services import production as prod
from ..services import role_policy
from ..services import script as ss
from ..services import voices as voice_svc
from ..services.steps import production_stale
from .deps import DB, AuthDep, get_project

router = APIRouter(prefix="/api", tags=["Produktion"])


def _latest_approved(db: Any, project_id: str) -> ScriptVersion | None:
    return db.scalar(
        select(ScriptVersion)
        .where(ScriptVersion.project_id == project_id, ScriptVersion.status == "approved")
        .order_by(ScriptVersion.number.desc())
    )


@router.get("/projects/{project_id}/production/plan")
def plan(project_id: str, _: AuthDep, db: DB, version_id: str | None = None) -> dict[str, Any]:
    """Voraussetzungen, fehlende Freigaben/Stimmen, Speicherbedarf und Laufzeitschätzung."""
    get_project(db, project_id)
    problems: list[dict[str, str]] = []
    v = ss.get_version(db, version_id) if version_id else _latest_approved(db, project_id)
    if v is not None and v.project_id != project_id:
        raise NotFound("Skriptversion")
    draft = db.scalar(
        select(ScriptVersion).where(ScriptVersion.project_id == project_id, ScriptVersion.status == "draft")
    )
    if v is None:
        problems.append(
            {
                "kind": "approval",
                "message": "Keine freigegebene Skriptversion.",
                "hint": "Gib das Skript in Schritt 5 frei.",
            }
        )
    elif v.status != "approved":
        problems.append(
            {
                "kind": "approval",
                "message": f"Version {v.number} ist nicht freigegeben.",
                "hint": "Vollständige Produktion nur mit freigegebener Version möglich.",
            }
        )
    if v is not None and (wrong := _role_conflicts(db, v)):
        problems.append(
            {
                "kind": "roles",
                "message": "Nicht erlaubte Rollen im Skript: " + ", ".join(wrong),
                "hint": "„Nur vorhandene Rollen verwenden“ ist eingeschaltet. Bestätige die Rollen in "
                "Schritt 3 oder überarbeite das Skript in Schritt 5.",
            }
        )
    est: dict[str, Any] | None = None
    voices_used: list[dict[str, Any]] = []
    target = v or draft
    if target is not None:
        roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == project_id))}
        try:
            plans = prod.build_plan(db, target)
            est = prod.estimate(db, plans)
            est["chapters"] = [
                {"idx": c.idx, "title": c.title, "sentences": sum(len(b.sentences) for b in c.blocks)}
                for c in plans
            ]
            for vid in sorted({u.voice_version_id for u in prod.all_units(plans)}):
                vv = db.get(VoiceVersion, vid)
                if vv is None:
                    continue
                vp = db.get(VoiceProfile, vv.voice_id)
                ok, reason = True, ""
                try:
                    voice_svc.ensure_synthesis_allowed(db, vv)
                except UserFacingError as e:
                    ok, reason = False, e.message
                    problems.append(
                        {
                            "kind": "voice",
                            "message": f"{vp.name if vp else 'Stimme'}: {e.message}",
                            "hint": e.hint or "",
                        }
                    )
                voices_used.append(
                    {
                        "voice_id": vv.voice_id,
                        "name": vp.name if vp else "?",
                        "engine": vv.engine,
                        "version": vv.version,
                        "allowed": ok,
                        "reason": reason,
                        "roles": [r.name for r in roles.values() if r.voice_id == vv.voice_id],
                    }
                )
            if est["unknown_engines"]:
                problems.append(
                    {
                        "kind": "benchmark",
                        "message": "Laufzeit unbekannt – noch keine Probesynthese gemessen.",
                        "hint": "Starte „Probesynthese messen“ für eine belastbare Schätzung.",
                    }
                )
        except UserFacingError as e:
            problems.append({"kind": "voice", "message": e.message, "hint": e.hint or ""})
    # Zusätzliche Audioressourcen: Dauer/Speicher und Hindernisse, sofern nicht ausdrücklich abgewählt
    resources: dict[str, Any] | None = None
    if target is not None:
        skip = placement.load_layer(db, target.id, "production").skip_all
        res = placement.resolve(db, target, placement.structure(db, target))
        extra = placement.cost([] if skip else res.items)
        resources = {**extra, "skipped": skip}
        if est is not None:
            est["insert_seconds"] = extra["added_seconds"]
            est["insert_bytes"] = extra["added_bytes"]
            est["bytes_needed"] += extra["added_bytes"]
        if not skip:
            problems += [
                {"kind": "resource", "message": x["message"], "hint": x["hint"]}
                for x in res.problems
                if x["blocking"]
            ]
    disk = storage.disk_status()
    if est and disk["free"] - est["bytes_needed"] < get_settings_min_free():
        problems.append(
            {
                "kind": "storage",
                "message": "Zu wenig freier Speicher für die Produktion.",
                "hint": "Lösche alte Produktionen oder erweitere das Dataset.",
            }
        )
    return {
        "version": {"id": v.id, "number": v.number, "status": v.status, "title": v.title} if v else None,
        "draft_id": draft.id if draft else None,
        "estimate": est,
        "voices": voices_used,
        "resources": resources,
        "disk": disk,
        "problems": problems,
        "ready": v is not None
        and v.status == "approved"
        and not [p for p in problems if p["kind"] != "benchmark"],
    }


def _role_conflicts(db: Any, v: ScriptVersion) -> list[str]:
    """Namen nicht erlaubter Rollen mit Sprechtext (leer ohne „Nur vorhandene Rollen verwenden“)."""
    return sorted({p["role_name"] for p in ss.role_conflicts(db, v, ss.blocks(db, v.id))})


def get_settings_min_free() -> int:
    from ..config import get_settings

    return get_settings().min_free_bytes


@router.post("/projects/{project_id}/production/benchmark")
def run_benchmark(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    return job_to_dict(jobs.create_job(db, "benchmark", project_id, {}))


class PreviewIn(BaseModel):
    version_id: str
    # Hörprobe eines Übergangs: Kennung der Einfügung aus der Abspielfolge („default:…@Anker“)
    insert: str | None = Field(default=None, max_length=200)
    # Stand der Skriptfassung (Schritt 5) statt der Produktion (Schritt 7) anhören
    script_only: bool = False
    # Ohne Angabe gilt die gespeicherte Wahl aus Schritt 7
    without_resources: bool | None = None


@router.post("/projects/{project_id}/production/preview")
def start_preview(project_id: str, body: PreviewIn, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    v = ss.get_version(db, body.version_id, lock=True)
    if v.project_id != project_id:
        raise NotFound("Skriptversion")
    inserts, block_ids, outside = _preview_scope(db, v, body)
    # Gleiche Vorschau (Fassung, Ausschnitt, Einfügungen) läuft höchstens einmal
    dedupe = v.id
    if inserts or body.insert:
        payload = json.dumps([placement.signature({"items": inserts}), block_ids])
        dedupe = f"{v.id}:{hashlib.sha256(payload.encode()).hexdigest()[:24]}"
    # Die Vorschau wird vorab angelegt: Wiederholungen und „Fortsetzen“ nutzen genau diesen Datensatz
    # und bleiben eine Vorschau (nie ein vollständiger Buchlauf, keine verwaisten Datensätze).
    p = Production(
        project_id=project_id,
        script_version_id=v.id,
        kind="preview",
        status="queued",
        plan={
            "preview": {
                "block_ids": block_ids,
                "dedupe": dedupe,
                "outside": outside,
                "boundary": body.insert is not None,
            },
            "inserts": {"version": 1, "skipped": False, "items": inserts},
        },
    )
    db.add(p)
    db.flush()
    job = jobs.create_job(
        db,
        "preview",
        project_id,
        {"version_id": v.id, "production_id": p.id},
        dedupe=dedupe,
        on_created=lambda j: setattr(p, "job_id", j.id),
    )
    if (job.params or {}).get("production_id") != p.id:
        db.delete(p)  # es lief bereits eine Vorschau dieser Fassung
    return job_to_dict(job)


def _preview_scope(db: Any, v: ScriptVersion, body: PreviewIn) -> tuple[list[dict[str, Any]], list[str], int]:
    """(Einfügungen im Ausschnitt, Blöcke, Zahl der Einfügungen außerhalb des Ausschnitts)."""
    skip = body.without_resources
    if skip is None:
        skip = not body.script_only and placement.load_layer(db, v.id, "production").skip_all
    chapters = placement.structure(db, v)
    res = placement.resolve(db, v, chapters, with_production=not body.script_only)
    items = [] if skip and not body.insert else placement.freeze(res.items)
    rows = ss.blocks(db, v.id)
    if body.insert is not None:
        hit = next((i for i in items if i["key"] == body.insert), None)
        if hit is None:
            raise Conflict("Diese Einfügung gibt es nicht mehr.", "Ansicht neu laden.")
        sids = placement.boundary_blocks(chapters, hit)
        block_ids = [b.id for b in rows if b.stable_id in sids]
    else:
        block_ids = prod.preview_blocks(db, v.id)
    chosen = set(block_ids)
    in_range = {b.stable_id for b in rows if b.id in chosen}
    parts = [(c.sid, [b.sid for b in c.blocks if b.sid in in_range]) for c in chapters]
    parts = [(sid, inside) for sid, inside in parts if inside]
    mine = placement.preview_items(items, chapters, parts)
    problems: list[dict[str, Any]] = []
    for rid in dict.fromkeys(i["resource_id"] for i in mine):
        problems += placement.resource_problems(db, library.get(db, rid))
    placement.ensure_playable(problems)
    return mine, block_ids, len(items) - len(mine)


def _queue_production_job(db: Any, p: Production) -> Job:
    """Startet den passenden Auftrag für eine Produktion – Art und Datensatz bleiben erhalten.

    Produktion und Auftrag werden in derselben Transaktion verknüpft, bevor der Auftrag versendet wird.
    """
    kind = "preview" if p.kind == "preview" else "production"
    params: dict[str, Any] = {"production_id": p.id}
    if kind == "preview":
        params["version_id"] = p.script_version_id

    def link(j: Job) -> None:
        p.job_id = j.id
        p.status = "queued"

    return jobs.create_job(
        db,
        kind,
        p.project_id,
        params,
        dedupe=((p.plan or {}).get("preview") or {}).get("dedupe") or p.script_version_id
        if kind == "preview"
        else p.id,
        on_created=link,
    )


class StartIn(BaseModel):
    version_id: str
    confirm: bool = Field(
        default=False, description="Bestätigung nach Anzeige von Schätzung und Speicherbedarf"
    )
    # Soundstudio aktiv, aber ausdrücklich ohne Geräusche produzieren
    without_sound: bool = False
    # Ohne zusätzliche Audioressourcen produzieren (unabhängig vom Soundstudio); ohne Angabe gilt die
    # gespeicherte Wahl aus Schritt 7
    without_resources: bool | None = None


@router.post("/projects/{project_id}/production/start")
def start_production(project_id: str, body: StartIn, _: AuthDep, db: DB) -> dict[str, Any]:
    """„Hörbuch erzeugen“ – der Server prüft die Freigabe unabhängig von der Oberfläche."""
    project = get_project(db, project_id)
    # Zeilensperre: gleichzeitige Startanfragen derselben Fassung laufen nacheinander und sehen die
    # Produktion der jeweils anderen (höchstens ein aktiver Lauf je Fassung)
    v = ss.get_version(db, body.version_id, lock=True)
    if v.project_id != project_id:
        raise NotFound("Skriptversion")
    if v.status != "approved":
        raise UserFacingError(
            "Nur eine freigegebene Skriptversion kann produziert werden.",
            "Gib das Skript in Schritt 5 frei.",
            403,
        )
    if not body.confirm:
        raise UserFacingError("Bitte Schätzung und Speicherbedarf bestätigen.")
    if wrong := _role_conflicts(db, v):
        raise role_policy.RoleLimit(
            "Das Skript verwendet nicht erlaubte Rollen: " + ", ".join(wrong),
            "Bestätige sie in Schritt 3, überarbeite das Skript in Schritt 5 oder schalte „Nur vorhandene "
            "Rollen verwenden“ aus.",
        )
    plans = prod.build_plan(db, v)
    for vid in {u.voice_version_id for u in prod.all_units(plans)}:
        vv = db.get(VoiceVersion, vid)
        if vv is None:
            raise UserFacingError("Eine Stimmversion fehlt.")
        voice_svc.ensure_synthesis_allowed(db, vv)
    inserts = placement.snapshot(db, v, skip=body.without_resources)
    storage.require_free_space(
        prod.estimate(db, plans)["bytes_needed"] + placement.frozen_cost(inserts["items"])["added_bytes"]
    )
    from ..sound import plans as sound_plans

    sound = sound_plans.production_sound(db, project, v, skip=body.without_sound)
    # bestehende Produktion derselben Version wiederverwenden (Fortsetzen, Cache)
    p = db.scalar(
        select(Production)
        .where(Production.script_version_id == v.id, Production.kind == "full")
        .order_by(Production.created_at.desc())
    )
    if p is not None and p.job_id:
        j = db.get(Job, p.job_id)
        if j is not None and j.status in ACTIVE_JOB_STATES:
            raise Conflict(
                "Für diese Version läuft bereits eine Produktion.", "Fortschritt im Auftrag ansehen."
            )
    if p is not None and (p.plan or {}).get("chapters"):
        stored = prod.plan_from_json(p.plan)
        if (
            prod.plan_signature(stored) != prod.plan_signature(plans)
            or _sound_id(p.plan) != _sound_id({"sound": sound})
            or placement.signature(p.plan.get("inserts")) != placement.signature(inserts)
        ):
            # Besetzung, Vertonungsplan oder Audioressourcen geändert: die bisherige Produktion bleibt
            # reproduzierbar. Bereits vertonte Sätze werden wiederverwendet.
            p = None
        else:
            # Klanglich gleich – nur der Verweis auf die Dateien (z. B. nach erneutem Hochladen) wird frisch
            p.plan = {**p.plan, "inserts": inserts}
    if p is None:
        p = Production(
            project_id=project_id,
            script_version_id=v.id,
            kind="full",
            status="planned",
            plan={**prod.plan_to_json(plans), "sound": sound, "inserts": inserts},
        )
        db.add(p)
        db.flush()
    job = _queue_production_job(db, p)
    project.last_step = 7
    return {"production_id": p.id, "job": job_to_dict(job)}


def _sound_id(plan: dict[str, Any] | None) -> Any:
    snd = (plan or {}).get("sound")
    if not snd:
        return None
    return [snd.get("plan_id"), [(e.get("stable_id"), e.get("asset_sha256")) for e in snd.get("events", [])]]


def production_summary(db: Any, p: Production) -> dict[str, Any]:
    v = db.get(ScriptVersion, p.script_version_id)
    job = db.get(Job, p.job_id) if p.job_id else None
    exports = db.scalars(
        select(ExportFile)
        .where(ExportFile.production_id == p.id)
        .order_by(ExportFile.kind, ExportFile.chapter_idx)
    ).all()
    return {
        "id": p.id,
        "kind": p.kind,
        "status": p.status,
        "created_at": iso(p.created_at),
        "finished_at": iso(p.finished_at),
        "version": {"id": v.id, "number": v.number, "title": v.title} if v else None,
        "job": job_to_dict(job) if job else None,
        "stale_reasons": production_stale(db, p) if p.kind == "full" else [],
        "exports": [export_to_dict(e) for e in exports],
        "sound": {
            "plan_number": ((p.plan or {}).get("sound") or {}).get("plan_number"),
            "events": len(((p.plan or {}).get("sound") or {}).get("events", [])),
        }
        if (p.plan or {}).get("sound")
        else None,
        "resources": _resources_summary(p.plan),
    }


def _resources_summary(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    ins = (plan or {}).get("inserts")
    if not ins:
        return None
    items = ins.get("items", [])
    return {
        "skipped": bool(ins.get("skipped")),
        "count": len(items),
        "seconds": round(sum(float(i.get("duration_s") or 0) for i in items), 1),
        "outside": ((plan or {}).get("preview") or {}).get("outside"),
        "boundary": bool(((plan or {}).get("preview") or {}).get("boundary")),
        "titles": list(dict.fromkeys(i["title"] for i in items)),
    }


def export_to_dict(e: ExportFile) -> dict[str, Any]:
    return {
        "id": e.id,
        "kind": e.kind,
        "chapter_idx": e.chapter_idx,
        "title": e.title,
        "size": e.size_bytes,
        "duration": e.duration_s,
        "probe": e.probe,
        "url": f"/api/media/exports/{e.id}",
        "download": f"/api/media/exports/{e.id}?download=1",
    }


@router.get("/projects/{project_id}/productions")
def list_productions(project_id: str, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    get_project(db, project_id)
    rows = db.scalars(
        select(Production).where(Production.project_id == project_id).order_by(Production.created_at.desc())
    ).all()
    return [production_summary(db, p) for p in rows]


def _production(db: Any, pid: str) -> Production:
    p = db.get(Production, pid)
    if p is None:
        raise NotFound("Produktion")
    return p


@router.get("/productions/{production_id}")
def get_production(production_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Details mit Kapiteln, Blöcken und Sätzen inkl. Qualitätsprüfung und Varianten."""
    p = _production(db, production_id)
    out = production_summary(db, p)
    keys = {s["key"] for c in (p.plan or {}).get("chapters", []) for b in c["blocks"] for s in b["sentences"]}
    clips: dict[str, list[RenderClip]] = {}
    if keys:
        for c in db.scalars(
            select(RenderClip).where(RenderClip.cache_key.in_(keys)).order_by(RenderClip.variant)
        ).all():
            clips.setdefault(c.cache_key, []).append(c)
    choices = {
        c.cache_key: c.variant
        for c in db.scalars(select(RenderChoice).where(RenderChoice.cache_key.in_(keys)))
    }
    chapters = []
    for c in (p.plan or {}).get("chapters", []):
        blocks = []
        done = 0
        total = 0
        warn = 0
        for b in c["blocks"]:
            sents = []
            for s in b["sentences"]:
                total += 1
                variants = clips.get(s["key"], [])
                sel = choices.get(s["key"])
                chosen = next((x for x in variants if x.variant == sel), None) or next(
                    (x for x in variants if x.status != "failed"), None
                )
                if chosen is not None:
                    done += 1
                    if chosen.status == "warn":
                        warn += 1
                sents.append(
                    {
                        "key": s["key"],
                        "text": s["text"],
                        "index": s["index"],
                        "selected_variant": chosen.variant if chosen else None,
                        "variants": [
                            {
                                "id": x.id,
                                "variant": x.variant,
                                "status": x.status,
                                "qc": x.qc,
                                "duration": x.duration_s,
                                "url": f"/api/media/renders/{x.id}",
                            }
                            for x in variants
                        ],
                    }
                )
            blocks.append(
                {
                    "block_id": b["block_id"],
                    "stable_id": b["stable_id"],
                    "role_id": b["role_id"],
                    "sentences": sents,
                }
            )
        chapters.append(
            {
                "idx": c["idx"],
                "title": c["title"],
                "blocks": blocks,
                "done": done,
                "total": total,
                "warnings": warn,
            }
        )
    out["chapters"] = chapters
    return out


class ControlIn(BaseModel):
    action: str = Field(pattern="^(pause|resume|cancel)$")


@router.post("/productions/{production_id}/control")
def control(production_id: str, body: ControlIn, _: AuthDep, db: DB) -> dict[str, Any]:
    p = _production(db, production_id)
    if not p.job_id:
        raise UserFacingError("Keine laufende Produktion.")
    job = db.get(Job, p.job_id)
    if job is None:
        raise NotFound("Auftrag")
    if body.action == "resume" and job.status in ("failed", "cancelled"):
        v = db.get(ScriptVersion, p.script_version_id)
        if p.kind == "full" and (v is None or v.status != "approved"):
            raise UserFacingError("Die Version ist nicht mehr freigegeben.", None, 403)
        return job_to_dict(_queue_production_job(db, p))
    return job_to_dict(jobs.request_control(db, job, body.action))


@router.post("/productions/{production_id}/update")
def update_production(production_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    """Nach Satzkorrektur oder Variantenwahl: nur betroffene Kapitel neu mischen und Exporte erneuern."""
    p = _production(db, production_id)
    if p.kind != "full":
        raise Conflict("Vorschauen werden nicht aktualisiert.", "Starte eine neue Vorschau.")
    v = db.get(ScriptVersion, p.script_version_id)
    if v is None or v.status != "approved":
        raise UserFacingError("Nur freigegebene Versionen können aktualisiert werden.", None, 403)
    if (p.plan or {}).get("chapters"):
        changed = prod.casting_changes(db, prod.plan_from_json(p.plan), prod.build_plan(db, v))
        if changed:
            raise Conflict(
                "Die Besetzung hat sich seit dieser Produktion geändert: " + ", ".join(changed) + ".",
                "„Aktualisieren“ behält die bisherige Besetzung nicht bei. Starte mit „Hörbuch erzeugen“ "
                "eine neue Produktion – diese bleibt unverändert erhalten.",
            )
        if placement.changed_since(db, v, p.plan.get("inserts")):
            raise Conflict(
                "Audioressourcen oder Abspielreihenfolge haben sich seit dieser Produktion geändert.",
                "Starte mit „Hörbuch erzeugen“ eine neue Produktion – bereits vertonte Sätze werden "
                "wiederverwendet, diese Produktion bleibt unverändert erhalten.",
            )
    return job_to_dict(_queue_production_job(db, p))


@router.delete("/productions/{production_id}")
def delete_production(production_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    p = _production(db, production_id)
    if p.job_id:
        j = db.get(Job, p.job_id)
        if j is not None and j.status in ACTIVE_JOB_STATES:
            raise Conflict("Produktion läuft noch.", "Erst abbrechen, dann löschen.")
    storage.remove_tree(storage.project_dir(p.project_id) / "exports" / p.id)
    db.delete(p)
    db.flush()
    library.purge_removed(db, p.project_id)  # entfernte Originale, die nur diese Produktion brauchte
    return {"ok": True}


# ---------------------------------------------------------------------------
# Einzelne Sätze
# ---------------------------------------------------------------------------
def _clip_project(db: Any, key: str) -> str:
    c = db.scalar(select(RenderClip).where(RenderClip.cache_key == key))
    if c is None:
        raise NotFound("Satz")
    return c.project_id


@router.post("/renders/{cache_key}/rerender")
def rerender(cache_key: str, _: AuthDep, db: DB) -> dict[str, Any]:
    project_id = _clip_project(db, cache_key)
    base = db.scalar(select(RenderClip).where(RenderClip.cache_key == cache_key))
    assert base is not None
    vv = db.get(VoiceVersion, base.voice_version_id)
    if vv is None:
        raise UserFacingError("Stimmversion existiert nicht mehr.")
    voice_svc.ensure_synthesis_allowed(db, vv)
    return job_to_dict(
        jobs.create_job(db, "rerender", project_id, {"cache_key": cache_key}, dedupe=cache_key)
    )


class ChoiceIn(BaseModel):
    variant: int = Field(ge=0)


@router.put("/renders/{cache_key}/choice")
def choose_variant(cache_key: str, body: ChoiceIn, _: AuthDep, db: DB) -> dict[str, Any]:
    project_id = _clip_project(db, cache_key)
    clip = db.scalar(
        select(RenderClip).where(RenderClip.cache_key == cache_key, RenderClip.variant == body.variant)
    )
    if clip is None or clip.status == "failed":
        raise UserFacingError("Diese Variante ist nicht verfügbar.")
    ch = db.get(RenderChoice, cache_key)
    if ch is None:
        db.add(RenderChoice(cache_key=cache_key, project_id=project_id, variant=body.variant))
    else:
        ch.variant = body.variant
    return {"ok": True, "hint": "Nur betroffene Kapitel werden beim Aktualisieren neu gemischt."}
