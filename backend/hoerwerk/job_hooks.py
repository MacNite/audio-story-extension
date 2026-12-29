"""Abgleich fachlicher Zustände, wenn ein Auftrag scheitert, abgebrochen oder pausiert wird.

Ohne diesen Abgleich zeigte eine Quelle nach einem Fehler weiter „läuft“ bzw. eine Produktion
„rendert“, obwohl kein Worker mehr arbeitet. Die Funktionen laufen in derselben Transaktion wie die
Statusänderung des Auftrags (API-Prozess oder Worker).
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import AudioResource, Job, Production, Segment, Source

StopHook = Callable[[Session, Job, str], None]

PRODUCTION_ACTIVE = ("planned", "queued", "rendering", "exporting")


def _analyze_source(db: Session, job: Job, status: str) -> None:
    src = db.get(Source, (job.params or {}).get("source_id", ""))
    if src is None or src.status not in ("uploaded", "analyzing"):
        return
    if status == "failed":
        src.status = "error"
        src.error = job.error or "Analyse fehlgeschlagen – Datei prüfen oder erneut versuchen."
    elif status == "cancelled":
        src.status = "error"
        src.error = "Analyse abgebrochen – „Erneut analysieren“ starten."


def _transcribe(db: Session, job: Job, status: str) -> None:
    src = db.get(Source, (job.params or {}).get("source_id", ""))
    if src is None or src.transcript_status not in ("queued", "running"):
        return
    if status == "paused":
        src.transcript_status = "queued"
        return
    has_segments = bool(
        db.scalar(select(func.count()).select_from(Segment).where(Segment.source_id == src.id))
    )
    if status == "failed":
        src.transcript_status = "error"
    else:  # abgebrochen: vorherigen Stand wiederherstellen
        src.transcript_status = "ready" if has_segments else "none"


def _production(db: Session, job: Job, status: str) -> None:
    pid = (job.params or {}).get("production_id")
    p = db.get(Production, pid) if pid else None
    if p is None:
        p = db.scalar(select(Production).where(Production.job_id == job.id))
    if p is None or p.status not in PRODUCTION_ACTIVE:
        return
    p.status = {"failed": "failed", "cancelled": "cancelled", "paused": "paused"}[status]


def _prepare_resource(db: Session, job: Job, status: str) -> None:
    r = db.get(AudioResource, (job.params or {}).get("resource_id", ""))
    if r is None or r.status != "checking" or status == "paused":
        return
    r.status = "error"
    r.error = (
        job.error or "Prüfung fehlgeschlagen."
        if status == "failed"
        else "Prüfung abgebrochen – erneut prüfen."
    )


HOOKS: dict[str, StopHook] = {
    "prepare_resource": _prepare_resource,
    "analyze_source": _analyze_source,
    "transcribe": _transcribe,
    "production": _production,
    "preview": _production,
}


def on_job_stopped(db: Session, job: Job, status: str) -> None:
    hook = HOOKS.get(job.kind)
    if hook is not None:
        hook(db, job, status)
