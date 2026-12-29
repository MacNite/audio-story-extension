"""Quellenart eines Projekts als Textkontext: eigene Werke oder aufeinanderfolgende Kapitel eines Werks.

Es werden keine Dateien zusammengeführt und keine Zeitmarken geändert. Die Angabe ist nur Kontext für die
Text-KI (Werkgrenzen, fortlaufende Kapitel) – sie ist kein Beleg dafür, dass zwei Stimmen gleich sind.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Project, SeriesBible, Source
from .purpose import source_allows
from .writing import fingerprint

SEPARATE = "separate_books"
SAME_BOOK = "same_book_chapters"


def source_mode(db: Session, project_id: str) -> str:
    return db.scalar(select(Project.source_mode).where(Project.id == project_id)) or SEPARATE


def bible_sources(db: Session, project_id: str) -> list[Source]:
    """Freigegebene Textquellen in Erzählreihenfolge."""
    rows = db.scalars(
        select(Source).where(Source.project_id == project_id).order_by(Source.sort_order, Source.created_at)
    ).all()
    return [s for s in rows if source_allows(s, "text") and s.transcript_status == "approved"]


def context_fingerprint(mode: str, sources: Sequence[Source]) -> str:
    """Stand der Bibelgrundlage: Transkripte, Reihenfolge und Quellenart.

    Ohne Kapitelmodus bleibt der Wert wie vor Einführung der Quellenart – vorhandene Bibeln bleiben gültig.
    """
    items = [(s.id, s.transcript_rev) for s in sources]
    return fingerprint(items if mode == SEPARATE else [mode, items])


def bible_fingerprint(db: Session, project_id: str) -> str:
    return context_fingerprint(source_mode(db, project_id), bible_sources(db, project_id))


def context_stamp(db: Session, project_id: str) -> dict[str, Any]:
    """Für die Herkunft der Serienbibel: benennt später, was sich geändert hat."""
    return {
        "mode": source_mode(db, project_id),
        "order": [s.id for s in bible_sources(db, project_id)],
    }


def bible_stale_reasons(db: Session, project_id: str, bible: SeriesBible | None) -> list[str]:
    """Warum die Serienbibel nicht mehr zum Stand der Quellen passt (leer = aktuell)."""
    if bible is None or not bible.content or bible.input_fingerprint == bible_fingerprint(db, project_id):
        return []
    then = (bible.provenance or {}).get("sources")
    if not isinstance(then, dict):
        return ["Transkripte, Quellenart oder Reihenfolge wurden seit der Erstellung geändert"]
    now = context_stamp(db, project_id)
    out = []
    if then.get("mode") != now["mode"]:
        out.append("Quellenart in Schritt 1 seit der Erstellung geändert")
    if then.get("order") != now["order"]:
        same = sorted(then.get("order") or []) == sorted(now["order"])
        out.append(
            "Reihenfolge der Quellen seit der Erstellung geändert"
            if same
            else "Freigegebene Textquellen seit der Erstellung geändert"
        )
    return out or ["Transkripte wurden seit der Erstellung geändert"]
