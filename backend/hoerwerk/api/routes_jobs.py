"""Auftragsliste, Steuerung (Pause/Fortsetzen/Abbruch) und Live-Ereignisse per SSE."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from .. import jobs
from ..access import visible_ids
from ..errors import Conflict, NotFound, UserFacingError
from ..events import STREAM, last_change
from ..models import ACTIVE_JOB_STATES, Job
from ..redis_client import get_async_redis
from ..serializers import job_to_dict
from ..textai.plan import is_text_job, start_text_job
from .deps import DB, Auth, AuthDep, get_project

router = APIRouter(prefix="/api", tags=["Aufträge"])
EVENT_ID_RE = re.compile(r"^\d{1,20}-\d{1,10}$")
ACCESS_REFRESH_S = 15.0


def _require_job_control(auth: Auth, j: Job) -> None:
    """Systemaufträge (Modelle laden usw.) steuert nur die Administration."""
    if j.project_id is None and not auth.user.is_admin:
        raise UserFacingError("Systemaufträge kann nur die Administration steuern.", None, 403)


@router.get("/jobs")
def list_jobs(
    _: AuthDep, db: DB, project_id: str | None = None, active: bool = False, limit: int = 50
) -> list[dict[str, Any]]:
    allowed = visible_ids(db) or set()
    q = (
        select(Job)
        .where(or_(Job.project_id.is_(None), Job.project_id.in_(allowed)))
        .order_by(Job.created_at.desc())
        .limit(max(1, min(limit, 200)))
    )
    if project_id:
        q = q.where(Job.project_id == project_id)
    if active:
        q = q.where(Job.status.in_(ACTIVE_JOB_STATES))
    return [job_to_dict(j) for j in db.scalars(q).all()]


@router.get("/jobs/{job_id}")
def get_job(job_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    j = db.get(Job, job_id)
    if j is None:
        raise NotFound("Auftrag")
    return job_to_dict(j)


class ControlIn(BaseModel):
    action: str = Field(pattern="^(pause|resume|cancel)$")


@router.post("/jobs/{job_id}/control")
def control_job(job_id: str, body: ControlIn, auth: AuthDep, db: DB) -> dict[str, Any]:
    j = db.get(Job, job_id)
    if j is None:
        raise NotFound("Auftrag")
    _require_job_control(auth, j)
    return job_to_dict(jobs.request_control(db, j, body.action))


class RetryIn(BaseModel):
    plan_id: str | None = None


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, auth: AuthDep, db: DB, body: RetryIn | None = None) -> dict[str, Any]:
    """Startet einen fehlgeschlagenen/abgebrochenen Auftrag erneut (Checkpoints bleiben erhalten)."""
    j = db.get(Job, job_id)
    if j is None:
        raise NotFound("Auftrag")
    _require_job_control(auth, j)
    if j.status in ACTIVE_JOB_STATES:
        return job_to_dict(j)
    if j.status not in ("failed", "cancelled"):
        # Ein erfolgreicher Auftrag wird nicht „wiederholt“: z. B. würde eine erneute Transkription
        # Korrekturen und die Freigabe ersetzen. Neu berechnen nur bewusst über den jeweiligen Schritt.
        raise Conflict(
            "Nur fehlgeschlagene oder abgebrochene Aufträge können wiederholt werden.",
            "Starte den Schritt bei Bedarf bewusst neu (z. B. „Neu transkribieren“).",
        )
    if j.kind == "preview" and not (j.params or {}).get("production_id"):
        raise Conflict(
            "Diese Vorschau kann nicht wiederholt werden.", "Starte im Schritt 6 eine neue Vorschau."
        )
    if j.kind in ("production", "preview"):
        # Auftrag und Produktionsdatensatz gemeinsam verknüpfen (Art bleibt erhalten)
        from ..models import Production

        p = db.get(Production, (j.params or {}).get("production_id"))
        if p is None:
            raise NotFound("Produktion")

        def link(job: Job) -> None:
            p.job_id = job.id
            p.status = "queued"

        new = jobs.create_job(
            db,
            j.kind,
            j.project_id,
            jobs.user_params(j),
            dedupe=j.dedupe_key.split(":", 2)[2] or None,
            on_created=link,
        )
        return job_to_dict(new)
    if is_text_job(j.kind) and j.project_id:
        params = jobs.user_params(j)
        # Serverseitige Steuerangaben des Soundstudios gehören nicht zum Freigabeumfang
        extra = {k: params.pop(k) for k in list(params) if k.startswith("sound_")}
        if extra.get("sound_method") == "directions":
            new_job = jobs.create_job(
                db, j.kind, j.project_id, {**params, **extra}, dedupe=j.dedupe_key.split(":", 2)[2] or None
            )
            return job_to_dict(new_job)
        # Gleicher Weg wie der direkte Start: aktuelle Zuordnung, Freigabe- und Budgetprüfung
        return job_to_dict(
            start_text_job(
                db,
                j.project_id,
                j.kind,
                params,
                dedupe=j.dedupe_key.split(":", 2)[2] or None,
                plan_id=body.plan_id if body else None,
                extra=extra or None,
            )
        )
    new = jobs.create_job(
        db, j.kind, j.project_id, jobs.user_params(j), dedupe=j.dedupe_key.split(":", 2)[2] or None
    )
    return job_to_dict(new)


@router.get("/projects/{project_id}/changes")
def project_changes(project_id: str, _: AuthDep, db: DB) -> dict[str, str]:
    """Günstige Abfrage ohne Live-Verbindung: ein neuer Wert heißt „Projektdaten neu laden“."""
    get_project(db, project_id)
    return {"revision": last_change(project_id)}


def _stream_access(user_id: str, session_id: str) -> set[str] | None:
    """Sichtbare Projekte für den Live-Strom; ``None``, wenn die Sitzung nicht mehr gilt."""
    from ..access import visible_project_ids
    from ..db import session_scope
    from ..models import AuthSession, User

    with session_scope() as db:
        sess = db.get(AuthSession, session_id)
        user = db.get(User, user_id)
        if sess is None or user is None or user.disabled or user.must_change_password:
            return None
        return visible_project_ids(db, user_id)


async def _event_stream(
    request: Request, last_id: str, project_id: str | None, user_id: str, session_id: str
) -> AsyncIterator[bytes]:
    r: Any = get_async_redis()
    loop = asyncio.get_running_loop()
    allowed: set[str] | None = None
    checked = 0.0
    try:
        # Rückkanal-Hinweis: Browser verbinden sich nach 3 s automatisch neu
        yield b"retry: 3000\n\n"
        if last_id == "$":
            # aktuelle Position ermitteln, damit IDs stabil sind
            info = await r.xrevrange(STREAM, count=1)
            last_id = info[0][0] if info else "0-0"
            yield f"id: {last_id}\nevent: hello\ndata: {{}}\n\n".encode()
        while not await request.is_disconnected():
            if allowed is None or loop.time() - checked > ACCESS_REFRESH_S:
                # Sichtbarkeit und Sitzung regelmäßig neu prüfen (Projekt privat gestellt, Konto gesperrt)
                allowed = await run_in_threadpool(_stream_access, user_id, session_id)
                checked = loop.time()
                if allowed is None:
                    yield b'event: error\ndata: {"message": "Sitzung beendet"}\n\n'
                    return
            try:
                res = await r.xread({STREAM: last_id}, block=15000, count=100)
            except asyncio.CancelledError:
                raise
            except Exception:
                yield b'event: error\ndata: {"message": "Live-Verbindung gest\\u00f6rt"}\n\n'
                await asyncio.sleep(3)
                continue
            if not res:
                yield b": keepalive\n\n"
                continue
            for _stream, entries in res:
                for eid, fields in entries:
                    last_id = eid
                    pid = fields.get("project_id") or None
                    if project_id and pid and pid != project_id:
                        continue
                    if pid and pid not in allowed:
                        continue
                    payload = json.dumps(
                        {
                            "type": fields.get("type"),
                            "project_id": pid,
                            "data": json.loads(fields.get("data") or "{}"),
                        }
                    )
                    yield f"id: {eid}\nevent: {fields.get('type', 'message')}\ndata: {payload}\n\n".encode()
    finally:
        await r.aclose()


@router.get("/events")
async def events(
    request: Request, auth: AuthDep, project_id: str | None = None, last_event_id: str | None = None
) -> StreamingResponse:
    """Server-Sent Events; `Last-Event-ID` (Header oder Parameter) setzt nach Abbruch fort."""
    lid = request.headers.get("last-event-id") or last_event_id or "$"
    if lid != "$" and not EVENT_ID_RE.match(lid):
        lid = "$"
    headers = {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }
    return StreamingResponse(
        _event_stream(request, lid, project_id, auth.user.id, auth.session.id),
        media_type="text/event-stream",
        headers=headers,
    )
