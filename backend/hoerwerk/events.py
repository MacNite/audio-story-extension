"""Live-Ereignisse über einen Redis-Stream.

Der Stream ist nur ein Zustellweg: Die verbindliche Wahrheit steht in PostgreSQL.
Mit `Last-Event-ID` können Browser nach Verbindungsabbruch nahtlos fortsetzen.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

from .redis_client import get_redis

STREAM = "hoerwerk:events"
MAXLEN = 20000
CHANGES = "hoerwerk:changes:"  # je Projekt: Kennung des letzten Projektereignisses (für Abfragen ohne SSE)
CHANGES_TTL_S = 7 * 86_400
log = logging.getLogger(__name__)


def publish(event_type: str, project_id: str | None, payload: dict[str, Any]) -> None:
    try:
        r = get_redis()
        eid = r.xadd(
            STREAM,
            {"type": event_type, "project_id": project_id or "", "data": json.dumps(payload, default=str)},
            maxlen=MAXLEN,
            approximate=True,
        )
        if event_type == "project" and project_id:
            r.set(CHANGES + project_id, eid, ex=CHANGES_TTL_S)
    except Exception as exc:  # Ereignisse sind best effort; Status liegt in der DB
        log.warning("Ereignis konnte nicht veröffentlicht werden: %s", type(exc).__name__)


def job_event(job: Any) -> None:
    from .serializers import job_to_dict

    publish("job", job.project_id, job_to_dict(job))


def project_event(project_id: str, what: str, extra: dict[str, Any] | None = None) -> None:
    publish("project", project_id, {"what": what, **(extra or {})})


def last_change(project_id: str) -> str:
    """Kennung des letzten Projektereignisses; ändert sie sich, lädt die Oberfläche neu (Abfragebetrieb)."""
    try:
        return str(get_redis().get(CHANGES + project_id) or "")
    except Exception as exc:
        log.warning("Änderungsstand nicht lesbar: %s", type(exc).__name__)
        return ""


def project_changed(db: Session, project_id: str, what: str) -> None:
    """Meldet eine Änderung erst nach dem Speichern – sonst laden andere Ansichten noch den alten Stand.

    ``origin`` ist die Kennung des auslösenden Browser-Tabs: Er kennt die Änderung schon und lädt nicht neu.
    """
    origin = db.info.get("client_id")

    def send(_: Session) -> None:
        project_event(project_id, what, {"origin": origin} if origin else None)

    event.listen(db, "after_commit", send, once=True)
