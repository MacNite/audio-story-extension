"""Umwandlung von ORM-Objekten in JSON-fähige Dicts für API und Ereignisse."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .models import Job


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _remedy(code: str | None) -> str | None:
    from .textai.errors import REMEDY

    return REMEDY.get(code or "")


def job_to_dict(job: Job) -> dict[str, Any]:
    from .jobs import JOB_KINDS

    spec = JOB_KINDS.get(job.kind)
    return {
        "id": job.id,
        "project_id": job.project_id,
        "kind": job.kind,
        "label": spec.label if spec else job.kind,
        "status": job.status,
        "control": job.control,
        "params": job.params or {},
        "result": job.result or {},
        "progress": job.progress or {},
        "error": job.error,
        "error_hint": job.error_hint,
        "error_code": job.error_code,
        "error_remedy": _remedy(job.error_code),
        "attempts": job.attempts,
        "created_at": iso(job.created_at),
        "started_at": iso(job.started_at),
        "finished_at": iso(job.finished_at),
    }
