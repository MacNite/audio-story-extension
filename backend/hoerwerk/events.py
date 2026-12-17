"""Live-Ereignisse über einen Redis-Stream.

Der Stream ist nur ein Zustellweg: Die verbindliche Wahrheit steht in PostgreSQL.
Mit `Last-Event-ID` können Browser nach Verbindungsabbruch nahtlos fortsetzen.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from .redis_client import get_redis

STREAM = "hoerwerk:events"
MAXLEN = 20000
log = logging.getLogger(__name__)


def publish(event_type: str, project_id: str | None, payload: dict[str, Any]) -> None:
    try:
        get_redis().xadd(
            STREAM,
            {"type": event_type, "project_id": project_id or "", "data": json.dumps(payload, default=str)},
            maxlen=MAXLEN,
            approximate=True,
        )
    except Exception as exc:  # Ereignisse sind best effort; Status liegt in der DB
        log.warning("Ereignis konnte nicht veröffentlicht werden: %s", type(exc).__name__)


def job_event(job: Any) -> None:
    from .serializers import job_to_dict

    publish("job", job.project_id, job_to_dict(job))


def project_event(project_id: str, what: str, extra: dict[str, Any] | None = None) -> None:
    publish("project", project_id, {"what": what, **(extra or {})})
