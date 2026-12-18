"""Auftrags-Handler des Soundstudios: Vertonung planen, Geräusche suchen/importieren, Szene vorhören."""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select

from .. import events, jobs, storage
from ..config import get_settings
from ..db import session_scope
from ..errors import UserFacingError
from ..jobs import JobContext, handler
from ..models import Project, Role, SoundEvent, SoundLibraryAsset, utcnow
from ..services import production as prod
from ..services import script as script_svc
from ..sound import design, library, licenses, plans
from ..sound import search as sound_search
from ..sound.plans import preview_dir
from ..sound.settings import build_provider, online_state, project_settings
from ..sound.types import SoundHit, SoundProviderError
from .tasks import _check_voices, _target_label, _task_run, _throttled

log = logging.getLogger(__name__)


def _project(db: Any, project_id: str | None) -> Project:
    p = db.get(Project, project_id or "")
    if p is None:
        raise UserFacingError("Projekt nicht gefunden.")
    return p


# ---------------------------------------------------------------------------
# Vertonung planen
# ---------------------------------------------------------------------------
@handler("sound_design")
def sound_design(ctx: JobContext) -> dict[str, Any]:
    vid = ctx.params["version_id"]
    method = ctx.params.get("sound_method", "ai")
    with session_scope() as db:
        project = _project(db, ctx.project_id)
        v = script_svc.get_version(db, vid)
        ss = project_settings(db, project)
        plan = plans.ensure_plan(db, project, v)
        plan.intensity = ss.intensity
        plan.analysis = {**(plan.analysis or {}), "method": method}
        index = plans.script_index(db, v)
        todo = plans.scenes_to_analyze(
            plan,
            index,
            ss,
            only_missing=bool(ctx.params.get("only_missing", True)),
            scene_keys=[str(k) for k in ctx.params.get("scene_keys") or []] or None,
        )
        intensity = ss.intensity
        use_sfx, use_amb, use_music = bool(ss.use_sfx), bool(ss.use_ambience), bool(ss.use_music)
        plan_id = plan.id
    run = _task_run(ctx, "sound_design") if method == "ai" else None
    label = _target_label(run) if run else "Regieanweisungen, ohne KI"
    totals = {"added": 0, "removed": 0, "kept": 0, "dropped": 0, "scenes": 0}
    for i, sc in enumerate(todo):
        ctx.check()
        ctx.progress(
            step=f"Szenen analysieren ({label})",
            chapter=sc["chapter_title"],
            done=i,
            total=len(todo),
            force=True,
        )
        if run is not None:

            def unit(c: Any, sc: dict[str, Any] = sc) -> tuple[design.SoundDesign, dict[str, Any]]:
                return design.design_scene(
                    c,
                    chapter_title=sc["chapter_title"],
                    scene_id=sc["scene_id"],
                    blocks=sc["blocks"],
                    intensity=intensity,
                    use_sfx=use_sfx,
                    use_ambience=use_amb,
                    use_music=use_music,
                )

            res, refs = run.call(unit)
            proposals, dropped = design.postprocess(
                res,
                refs,
                intensity=intensity,
                use_sfx=use_sfx,
                use_ambience=use_amb,
                use_music=use_music,
                chapter_sid=sc["chapter_sid"],
                scene_id=sc["scene_id"],
            )
        else:
            proposals = design.from_directions(
                sc["blocks"],
                chapter_sid=sc["chapter_sid"],
                scene_id=sc["scene_id"],
                use_sfx=use_sfx,
                use_ambience=use_amb,
            )
            dropped = []
        ctx.check()
        with session_scope() as db:
            plan = plans.get_plan(db, plan_id)
            current = {
                s["key"]: s
                for c in plans.script_index(db, script_svc.get_version(db, vid))
                for s in c["scenes"]
            }
            now = current.get(sc["key"])
            if now is None or [b["fp"] for b in now["blocks"]] != [b["fp"] for b in sc["blocks"]]:
                continue  # Szene wurde währenddessen geändert → bleibt zur erneuten Analyse offen
            r = plans.merge_scene(db, plan, sc, proposals, dropped=dropped)
            for k in ("added", "removed", "kept"):
                totals[k] += r[k]
            totals["dropped"] += len(dropped)
            totals["scenes"] += 1
    with session_scope() as db:
        plan = plans.get_plan(db, plan_id)
        plans.renumber(db, plan, plans.script_index(db, script_svc.get_version(db, vid)))
        follow = None
        # „Hörspiel automatisch vertonen“: nach der Planung immer suchen (lokal; online nur, wenn beim
        # Start freigegeben und die automatische Online-Suche eingeschaltet war)
        if ctx.params.get("sound_autopilot"):
            follow = jobs.create_job(
                db,
                "sound_search",
                ctx.project_id,
                {
                    "plan_id": plan_id,
                    "auto": True,
                    "online": bool(ctx.params.get("sound_online")),
                    "requested_by": ctx.params.get("sound_requested_by"),
                },
                dedupe=plan_id,
            )
    events.project_event(ctx.project_id or "", "sound")
    result: dict[str, Any] = {"plan_id": plan_id, **totals}
    if run is not None:
        result["textai"] = [run.summary()]  # wie alle Text-KI-Aufträge: Liste je Teilaufgabe
    if follow is not None:
        result["follow_job_id"] = follow.id
    return result


# ---------------------------------------------------------------------------
# Geräusche suchen (und bei ausreichender Sicherheit automatisch übernehmen)
# ---------------------------------------------------------------------------
@handler("sound_search")
def sound_search_job(ctx: JobContext) -> dict[str, Any]:
    plan_id = ctx.params["plan_id"]
    only = set(ctx.params.get("event_ids") or [])
    with session_scope() as db:
        project = _project(db, ctx.project_id)
        ss = project_settings(db, project)
        plan = plans.get_plan(db, plan_id)
        todo = [
            e.id
            for e in plans.events(db, plan.id)
            if (e.id in only)
            or (
                not only
                and e.event_type != "silence"
                and e.state in ("open", "candidates", "missing")
                and not e.confirmed
                and not e.stale
            )
        ]
        policy = licenses.Policy.of(ss)
        # „accept“: ausdrücklich vom Menschen angefordert (besten zulässigen Treffer übernehmen)
        accept = bool(ctx.params.get("accept"))
        auto = accept or (bool(ctx.params.get("auto")) and (ss.auto_import or ss.automation == "automatic"))
        min_conf = 0.0 if accept else float(ss.min_confidence)
    stats = {"searched": 0, "assigned": 0, "candidates": 0, "missing": 0, "fallbacks": 0, "errors": 0}
    for i, eid in enumerate(todo):
        ctx.check()
        ctx.progress(step="Geräusche suchen", done=i, total=len(todo), force=i % 5 == 0)
        with session_scope() as db:
            project = _project(db, ctx.project_id)
            ev = db.get(SoundEvent, eid)
            if ev is None or ev.plan_id != plan_id:
                continue
            # Online-Freigaben werden bei jedem Schritt neu geprüft (Widerruf greift sofort)
            online = online_state(db, project)
            if not ctx.params.get("online"):
                online = type(online)(False, "Online-Suche nicht angefordert.", (), online.mode)
            outcome = sound_search.search_all(
                db,
                query_en=ev.query_en,
                alternatives=list(ev.alt_queries or []),
                event_type=ev.event_type,
                category=ev.category,
                wanted_duration_s=(ev.duration_ms / 1000.0) if ev.duration_ms else None,
                policy=policy,
                online=online,
                user_id=None,
            )
            stats["searched"] += 1
            if outcome.fallback_reason:
                stats["fallbacks"] += 1
            ev.candidates = [c.to_dict() for c in outcome.candidates]
            summary = {
                "provider": "summary",
                "used": outcome.used_provider,
                "fallback": outcome.fallback_reason,
                "at": utcnow().isoformat(),
            }
            ev.search_log = [*outcome.log, summary]
            ev.updated_at = utcnow()
            best = outcome.best
            if (ev.manual or ev.confirmed) and not accept:
                continue
            if best is None:
                ev.state = "missing"
                stats["missing"] += 1
                continue
            ev.state = "candidates"
            if auto and best.score >= min_conf and licenses.auto_importable(best.hit.license_code, policy):
                try:
                    asset = _resolve_asset(db, best.hit, policy, ctx)
                    # „accept“ = vom Menschen angefordert; sonst automatische Übernahme
                    # (vor der Freigabe ggf. bestätigungspflichtig)
                    plans.assign_asset(db, ev, asset, ss, manual=accept)
                    stats["assigned"] += 1
                    continue
                except (SoundProviderError, UserFacingError) as exc:
                    stats["errors"] += 1
                    ev.search_log = [
                        *ev.search_log,
                        {
                            "provider": best.hit.provider,
                            "status": "import_failed",
                            "detail": exc.message[:200],
                        },
                    ]
            stats["candidates"] += 1
    events.project_event(ctx.project_id or "", "sound")
    return {"plan_id": plan_id, **stats}


def _resolve_asset(db: Any, hit: SoundHit, policy: licenses.Policy, ctx: JobContext) -> SoundLibraryAsset:
    if hit.library_id:
        asset = db.get(SoundLibraryAsset, hit.library_id)
        if asset is None:
            raise UserFacingError("Das Bibliotheksgeräusch wurde inzwischen gelöscht.")
        return asset
    prov = build_provider(db, hit.provider)
    return library.import_hit(
        db, prov, hit, owner_id=ctx.params.get("requested_by"), policy=policy, abort=_throttled(ctx.check)
    )


# ---------------------------------------------------------------------------
# Geräusch importieren (aus einem Anbieter-Treffer)
# ---------------------------------------------------------------------------
@handler("sound_download")
def sound_download(ctx: JobContext) -> dict[str, Any]:
    provider = ctx.params["provider"]
    item_id = ctx.params["item_id"]
    ctx.progress(step="Geräusch laden und prüfen", done=0, total=1, force=True)
    with session_scope() as db:
        project = _project(db, ctx.project_id)
        st = online_state(db, project)
        if not st.allowed or provider not in st.providers:
            raise UserFacingError(st.reason or "Dieser Anbieter ist nicht freigegeben.")
        ss = project_settings(db, project)
        policy = licenses.Policy.of(ss)
        hit = sound_search.recall_hit(db, provider, item_id)
        prov = build_provider(db, provider)
        asset = library.import_hit(
            db, prov, hit, owner_id=ctx.params.get("requested_by"), policy=policy, abort=_throttled(ctx.check)
        )
        assigned = False
        if ctx.params.get("event_id"):
            ev = db.get(SoundEvent, ctx.params["event_id"])
            if ev is not None and ev.project_id == project.id:
                plan = plans.get_plan(db, ev.plan_id)
                plans.ensure_draft(plan)
                plans.assign_asset(db, ev, asset, ss, manual=True)
                plans.touch_edit(plan)
                assigned = True
        asset_id = asset.id
    events.project_event(ctx.project_id or "", "sound")
    return {"asset_id": asset_id, "assigned": assigned}


# ---------------------------------------------------------------------------
# Szene mit Geräuschen vorhören (Synthese + Mischung + Einzelspuren)
# ---------------------------------------------------------------------------
@handler("sound_preview")
def sound_preview(ctx: JobContext) -> dict[str, Any]:
    plan_id = ctx.params["plan_id"]
    scene_key = ctx.params["scene_key"]
    abort = _throttled(ctx.check)
    with session_scope() as db:
        plan = plans.get_plan(db, plan_id)
        v = script_svc.get_version(db, plan.script_version_id)
        index = plans.script_index(db, v)
        scene = next((s for c in index for s in c["scenes"] if s["key"] == scene_key), None)
        if scene is None:
            raise UserFacingError("Szene nicht gefunden (Skript geändert?).")
        sids = {b["sid"] for b in scene["blocks"]}
        block_ids = [b.id for b in script_svc.blocks(db, v.id) if b.stable_id in sids]
        cplans = prod.build_plan(db, v, block_ids=block_ids)
        _check_voices(db, cplans)
        evs = []
        for ev in plans.events(db, plan.id):
            if ev.state in ("discarded", "skipped") or ev.stale:
                continue
            if ev.block_sid not in sids and ev.anchor != "absolute":
                continue
            asset = db.get(SoundLibraryAsset, ev.library_asset_id) if ev.library_asset_id else None
            if ev.event_type != "silence" and (asset is None or library.check_file(asset) != "ok"):
                continue
            evs.append(plans.event_spec(ev, asset))
        narrator = {
            r.id
            for r in db.scalars(
                select(Role).where(Role.project_id == plan.project_id, Role.kind == "narrator")
            )
        }
        project_id = plan.project_id
    units = prod.all_units(cplans)
    for i, u in enumerate(units):
        ctx.check()
        ctx.progress(step="Szene vertonen", done=i, total=len(units) + 1)
        with session_scope() as db:
            prod.render_unit(db, project_id, u)
    ctx.progress(step="Szene mischen", done=len(units), total=len(units) + 1, force=True)
    key = design.fingerprint([scene_key, [b["fp"] for b in scene["blocks"]], evs])[:20]
    out_dir = preview_dir(project_id, plan_id) / key
    merged = prod.ChapterPlan(0, "Szene", [b for c in cplans for b in c.blocks])
    with session_scope() as db:
        wav = out_dir / "mix.wav"
        info = prod.mix_chapter(
            db,
            project_id,
            merged,
            wav,
            loudnorm=True,
            abort=abort,
            sound_events=evs,
            stems_dir=out_dir,
            narrator_roles=narrator,
        )
    tracks: dict[str, str] = {}
    for name in ("mix", "erzaehler", "figuren", "geraeusche", "atmosphaere", "musik"):
        src = out_dir / f"{name}.wav"
        if not src.exists():
            continue
        mp3 = out_dir / f"{name}.mp3"
        with storage.atomic_path(mp3) as tmp:
            prod._ffmpeg(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(src),
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "128k",
                    "-f",
                    "mp3",
                    str(tmp),
                ],
                abort=abort,
            )
        src.unlink(missing_ok=True)
        tracks[name] = mp3.name
    for extra in ("atmosphaere-frei", "musik-frei"):
        (out_dir / f"{extra}.wav").unlink(missing_ok=True)
    meta = {
        "scene_key": scene_key,
        "duration": info["duration"],
        "blocks": info["blocks"],
        "layout": info["sound_layout"],
        "tracks": tracks,
        "created_at": utcnow().isoformat(),
        "test_mode": get_settings().test_mode,
    }
    storage.atomic_write_bytes(out_dir / "timeline.json", json.dumps(meta, ensure_ascii=False).encode())
    with session_scope() as db:
        plan = plans.get_plan(db, plan_id)
        previews = dict((plan.analysis or {}).get("previews", {}))
        previews[scene_key] = key
        plan.analysis = {**(plan.analysis or {}), "previews": previews}
    events.project_event(project_id, "sound")
    return {"plan_id": plan_id, "scene_key": scene_key, "preview": key}
