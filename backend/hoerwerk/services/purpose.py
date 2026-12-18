"""Zweckbindung der Quellen: zentrale Prüfung für Text- und Stimmnutzung.

Eine Quelle darf nur verarbeitet werden, wenn ihre Nutzungsrechte bestätigt sind. Zusätzlich gilt:

* ``text``  – Inhalte (Transkript, Dialoge) dürfen in Schreib- und Rollen-Prompts und ins Skript.
* ``voice`` – aus dem Audio dürfen Hörproben und Referenzstimmen entstehen.
* ``process`` – Transkription und Sprecheranalyse (Voraussetzung für beide Zwecke).

Die Prüfung gilt beim Start eines Schritts, im Worker und bei jeder Wiederverwendung (z. B. vor der
Synthese mit einer Referenzstimme). Ein späterer Widerruf greift damit auch für wartende Aufträge.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy.orm import Session

from ..errors import UserFacingError
from ..models import Source

Purpose = Literal["text", "voice", "process"]

_LABEL = {"text": "Textquelle", "voice": "Stimmquelle", "process": "Verarbeitung"}


def source_allows(src: Source | None, purpose: Purpose) -> bool:
    if src is None or src.rights_confirmed_at is None:
        return False
    if purpose == "text":
        return bool(src.use_text)
    if purpose == "voice":
        return bool(src.use_voice)
    return bool(src.use_text or src.use_voice)


def require_source(src: Source | None, purpose: Purpose) -> Source:
    if src is None:
        raise UserFacingError("Quelle nicht gefunden (evtl. gelöscht).", None, 404)
    if src.rights_confirmed_at is None:
        raise UserFacingError(
            f"Für „{src.display_name}“ sind die Nutzungsrechte nicht (mehr) bestätigt.",
            "Bestätige die Rechte in Schritt 1 oder entferne die Quelle aus diesem Schritt.",
            403,
        )
    if not source_allows(src, purpose):
        raise UserFacingError(
            f"„{src.display_name}“ ist nicht als {_LABEL[purpose]} freigegeben.",
            "Ändere die Verwendung der Quelle in Schritt 1 (Text, Stimme oder beides).",
            403,
        )
    return src


def allowed_source_ids(db: Session, project_id: str, purpose: Purpose) -> set[str]:
    from sqlalchemy import select

    return {
        s.id
        for s in db.scalars(select(Source).where(Source.project_id == project_id)).all()
        if source_allows(s, purpose)
    }
