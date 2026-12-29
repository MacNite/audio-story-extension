"""Zuordnung von Sprechern und Rollen lesen und prüfen: Stand, Fortschritt, 1:1-Regel, Abschluss.

Hier wird nichts zugeordnet – Änderungen laufen über ``identities`` und ``speaker_editor``. Begriffe:

* **Wirksame Rolle** eines Abschnitts: seine eigene Rolle; fehlt sie, die einzige mit dem Sprecher
  verknüpfte Rolle. Hat ein Sprecher mehrere Rollen, bleibt der Abschnitt offen – geraten wird nie.
* **Revision** einer Quelle: Prüfsumme über Abschnitte, Texte und Zuordnungen. Sie deckt damit jeden
  Schreibweg ab, auch reine Rollenänderungen, die ``transcript_rev`` nicht erhöhen.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import func, literal, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from ..errors import Conflict
from ..models import ACTIVE_JOB_STATES, Job, Project, Role, Segment, Source
from .purpose import source_allows

ONE_TO_ONE = "one_to_one"
SEPARATE = "separate"
TRANSCRIBED = ("ready", "approved")
# Aufträge, die Abschnitte oder Zuordnungen einer Quelle ersetzen
BLOCKING_JOBS = {"transcribe": "Transkription", "diarize": "Sprechererkennung"}


class ModeConflict(Conflict):
    kind = "speaker_mode_conflict"


def mode_of(project: Project | None) -> str:
    """Gültiger Modus; ohne ausdrückliche Wahl gilt die bisherige, flexible Arbeitsweise."""
    return (project.speaker_mode if project else None) or SEPARATE


# ---------------------------------------------------------------------------
# Stand und Sperren
# ---------------------------------------------------------------------------
def _checksum(*columns: Any) -> Any:
    row = func.concat_ws("|", *columns)
    return func.md5(func.coalesce(func.string_agg(row, aggregate_order_by(literal(","), Segment.id)), ""))


def revision(db: Session, source_id: str) -> str:
    db.flush()
    value = db.scalar(
        select(
            _checksum(
                Segment.id,
                Segment.start_s,
                Segment.end_s,
                func.coalesce(Segment.speaker_id, ""),
                func.coalesce(Segment.role_id, ""),
                Segment.speaker_manual,
                Segment.role_manual,
                func.md5(Segment.text),
            )
        ).where(Segment.source_id == source_id)
    )
    return str(value)[:16]


def fingerprint(db: Session, project_id: str, source_ids: Iterable[str]) -> str:
    """Stand der Zuordnung über mehrere Quellen einschließlich der Verknüpfungen Sprecher ↔ Rolle."""
    db.flush()
    parts = [
        [sid, value]
        for sid, value in db.execute(
            select(
                Segment.source_id,
                _checksum(
                    Segment.id,
                    func.coalesce(Segment.speaker_id, ""),
                    func.coalesce(Segment.role_id, ""),
                    Segment.role_manual,
                ),
            )
            .where(Segment.source_id.in_(list(source_ids) or [""]))
            .group_by(Segment.source_id)
            .order_by(Segment.source_id)
        )
    ]
    links = [
        [r.id, sorted(r.speaker_ids or []), r.confirmed]
        for r in db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.id))
        if r.speaker_ids
    ]
    return hashlib.sha256(json.dumps([parts, links]).encode()).hexdigest()


def lock_sources(db: Session, source_ids: Iterable[str]) -> list[Source]:
    """Zeilensperre je Quelle (feste Reihenfolge): Zuordnungen und Auftragsergebnisse nacheinander."""
    db.flush()
    return list(
        db.scalars(
            select(Source)
            .where(Source.id.in_(sorted(set(source_ids)) or [""]))
            .order_by(Source.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )


def busy_sources(db: Session, project_id: str) -> dict[str, dict[str, str]]:
    """Quellen, deren Abschnitte gerade ein Auftrag neu berechnet."""
    out: dict[str, dict[str, str]] = {}
    rows = db.scalars(
        select(Job).where(
            Job.project_id == project_id,
            Job.kind.in_(BLOCKING_JOBS),
            Job.status.in_(ACTIVE_JOB_STATES),
        )
    ).all()
    for j in rows:
        params = j.params or {}
        if j.kind == "transcribe":
            hit = [str(params.get("source_id"))]
        else:
            q = select(Source.id).where(Source.project_id == project_id)
            if params.get("source_ids"):
                q = q.where(Source.id.in_(params["source_ids"]))
            if not params.get("force"):  # fertige Quellen fasst der Auftrag nicht an
                q = q.where(Source.diarization_status != "done")
            hit = list(db.scalars(q))
        for sid in hit:
            out[sid] = {"kind": j.kind, "label": BLOCKING_JOBS[j.kind], "job_id": j.id, "status": j.status}
    return out


def ensure_idle(db: Session, project_id: str, source_ids: Iterable[str]) -> list[Source]:
    """Sperrt die Quellen und lehnt Änderungen ab, solange ein Auftrag dieselben Abschnitte ersetzt."""
    rows = lock_sources(db, source_ids)
    busy = busy_sources(db, project_id)
    for s in rows:
        if s.id in busy:
            state = "ist pausiert" if busy[s.id]["status"] == "paused" else "läuft"
            raise Conflict(
                f"Für „{s.display_name}“ {state} gerade: {busy[s.id]['label']}. Die Zuordnung ist so lange "
                "gesperrt.",
                "Warte auf den Auftrag oder brich ihn ab. Andere Folgen kannst du weiter bearbeiten.",
            )
    return rows


# ---------------------------------------------------------------------------
# Wirksame Rollen und Fortschritt
# ---------------------------------------------------------------------------
class RoleMap:
    """Welche Rollen je Sprecher in Frage kommen (bestätigte vor vorgeschlagenen)."""

    def __init__(self, db: Session, project_id: str) -> None:
        from .identities import roots

        self.root = roots(db, project_id)
        firm: dict[str, list[str]] = defaultdict(list)
        maybe: dict[str, list[str]] = defaultdict(list)
        for r in db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.created_at)):
            for sid in {self.root.get(x) for x in r.speaker_ids or []} - {None}:
                (firm if r.confirmed else maybe)[str(sid)].append(r.id)
        self.candidates = {**maybe, **firm}

    def of(self, speaker_id: str | None, role_id: str | None, role_manual: bool) -> str | None:
        if role_id or role_manual:
            return role_id
        found = self.candidates.get(self.root.get(speaker_id or "") or "", [])
        return found[0] if len(found) == 1 else None

    def unclear(self, speaker_id: str | None, role_id: str | None, role_manual: bool) -> bool:
        """Ohne eigene Rolle, und die Verknüpfungen lassen keine eindeutige Antwort zu."""
        if role_id:
            return False
        return role_manual or len(self.candidates.get(self.root.get(speaker_id or "") or "", [])) > 1


COUNTERS = ("total", "done", "no_speaker", "no_role", "unclear_role", "manual", "automatic", "unsure")


def progress(db: Session, project_id: str, source_ids: Iterable[str]) -> dict[str, dict[str, int]]:
    """Abschnitte je Quelle: vollständig (Sprecher und Rolle), offen, Herkunft, unsicher."""
    db.flush()
    roles = RoleMap(db, project_id)
    ids = list(source_ids)
    out = {i: dict.fromkeys(COUNTERS, 0) for i in ids}
    unsure = or_(Segment.speaker_ambiguous, Segment.speaker_overlap)
    keys = (
        Segment.source_id,
        Segment.speaker_id,
        Segment.role_id,
        Segment.speaker_manual,
        Segment.role_manual,
        unsure,
    )
    for sid, spk, role, s_man, r_man, doubt, n in db.execute(
        select(*keys, func.count()).where(Segment.source_id.in_(ids or [""])).group_by(*keys)
    ):
        c = out[sid]
        has_role = roles.of(spk, role, r_man) is not None
        c["total"] += n
        c["no_speaker"] += n * (spk is None)
        c["no_role"] += n * (not has_role)
        c["unclear_role"] += n * roles.unclear(spk, role, r_man)
        c["done"] += n * (spk is not None and has_role)
        c["manual"] += n * bool(s_man or r_man)
        c["automatic"] += n * (spk is not None and not s_man)
        c["unsure"] += n * bool(doubt and not s_man)
    return out


# ---------------------------------------------------------------------------
# Modus „Sprecher = Rollen (1:1)“
# ---------------------------------------------------------------------------
def one_to_one_conflicts(db: Session, project_id: str) -> list[dict[str, Any]]:
    """Sprecher mit mehreren Rollen und Rollen mit mehreren Sprechern – aus Verknüpfungen und Passagen."""
    from ..models import Speaker
    from .identities import roots

    db.flush()
    root = roots(db, project_id)
    roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == project_id))}
    names = {
        i: n for i, n in db.execute(select(Speaker.id, Speaker.name).where(Speaker.project_id == project_id))
    }
    pairs: dict[tuple[str, str], dict[str, Any]] = {}

    def pair(speaker_id: str, role_id: str) -> dict[str, Any]:
        return pairs.setdefault((speaker_id, role_id), {"linked": False, "segments": 0, "example": None})

    for r in roles.values():
        for x in r.speaker_ids or []:
            if x in root:
                pair(root[x], r.id)["linked"] = True
    for spk, role, sid, n, first in db.execute(
        select(
            Segment.speaker_id, Segment.role_id, Segment.source_id, func.count(), func.min(Segment.start_s)
        )
        .join(Source, Source.id == Segment.source_id)
        .where(Source.project_id == project_id, Segment.speaker_id.is_not(None), Segment.role_id.is_not(None))
        .group_by(Segment.speaker_id, Segment.role_id, Segment.source_id)
        .order_by(Segment.source_id)
    ):
        if spk in root and role in roles:
            p = pair(root[spk], role)
            p["segments"] += n
            p["example"] = p["example"] or {"source_id": sid, "start": float(first)}
    of_speaker: dict[str, list[str]] = defaultdict(list)
    of_role: dict[str, list[str]] = defaultdict(list)
    for s, rid in pairs:
        of_speaker[s].append(rid)
        of_role[rid].append(s)
    out: list[dict[str, Any]] = []
    for s, rids in of_speaker.items():
        if len(rids) > 1:
            partners = [{"id": x, "name": roles[x].name, **pairs[(s, x)]} for x in rids]
            out.append({"kind": "speaker", "id": s, "name": names[s], "partners": partners})
    for rid, sids in of_role.items():
        if len(sids) > 1:
            partners = [{"id": x, "name": names[x], **pairs[(x, rid)]} for x in sids]
            out.append({"kind": "role", "id": rid, "name": roles[rid].name, "partners": partners})
    return sorted(out, key=lambda c: (c["kind"] != "speaker", c["name"].lower(), c["id"]))


def describe_conflict(c: dict[str, Any]) -> str:
    names = ", ".join(f"„{p['name']}“" for p in c["partners"])
    if c["kind"] == "speaker":
        return f"Sprecher „{c['name']}“ hat mehrere Rollen: {names}."
    return f"Rolle „{c['name']}“ hat mehrere Sprecher: {names}."


@contextmanager
def mode_guard(db: Session, project_id: str) -> Iterator[None]:
    """Im 1:1-Modus darf keine Änderung eine neue Mehrfachbeziehung erzeugen (egal über welchen Weg).

    Verglichen wird mit dem Stand davor, damit sich vorhandene Widersprüche schrittweise auflösen lassen.
    """
    if mode_of(db.get(Project, project_id)) != ONE_TO_ONE:
        yield
        return

    def keys() -> dict[tuple[str, str, str], dict[str, Any]]:
        return {
            (c["kind"], c["id"], p["id"]): c
            for c in one_to_one_conflicts(db, project_id)
            for p in c["partners"]
        }

    before = keys()
    yield
    new = [c for k, c in keys().items() if k not in before]
    if new:
        raise ModeConflict(
            "Im Modus „Sprecher = Rollen (1:1)“ gehört zu jedem Sprecher genau eine Rolle. "
            + describe_conflict(new[0]),
            "Wähle die passende Kombination oder schalte im Editor auf „Sprecher und Rollen getrennt“ um.",
        )


# ---------------------------------------------------------------------------
# Abschluss von Schritt 3
# ---------------------------------------------------------------------------
def relevant_sources(db: Session, project_id: str) -> list[Source]:
    """Transkribierte Quellen mit bestätigten Rechten und Nutzungszweck, in Folgenreihenfolge."""
    rows = db.scalars(select(Source).where(Source.project_id == project_id).order_by(Source.sort_order)).all()
    return [s for s in rows if s.transcript_status in TRANSCRIBED and source_allows(s, "process")]


def confirmation_check(db: Session, project: Project) -> dict[str, Any]:
    """Was dem Abschluss im Weg steht (``blockers``) und was bewusst offen bleiben darf (``open``)."""
    sources = relevant_sources(db, project.id)
    counts = progress(db, project.id, [s.id for s in sources])
    roles = db.scalars(select(Role).where(Role.project_id == project.id)).all()
    blockers = []
    if sum(c["total"] - c["no_speaker"] for c in counts.values()) == 0:
        blockers.append("Es ist noch kein Sprecher zugeordnet.")
    if not roles:
        blockers.append("Es gibt noch keine Rolle (z. B. „Erzähler“).")
    unconfirmed = [r.name for r in roles if not r.confirmed]
    if unconfirmed:
        blockers.append("Offene Rollenvorschläge: " + ", ".join(unconfirmed) + ".")
    if mode_of(project) == ONE_TO_ONE:
        blockers += [describe_conflict(c) for c in one_to_one_conflicts(db, project.id)[:5]]
    open_ = {k: sum(c[k] for c in counts.values()) for k in ("no_speaker", "no_role", "unclear_role")}
    open_["segments"] = sum(c["total"] - c["done"] for c in counts.values())
    return {
        "blockers": blockers,
        "open": open_,
        "sources": [
            {"id": s.id, "name": s.display_name, "open": counts[s.id]["total"] - counts[s.id]["done"]}
            for s in sources
            if counts[s.id]["total"] > counts[s.id]["done"]
        ],
    }


def confirmation_stamp(db: Session, project: Project, check: dict[str, Any]) -> dict[str, Any]:
    ids = [s.id for s in relevant_sources(db, project.id)]
    return {"fingerprint": fingerprint(db, project.id, ids), "open": check["open"]}


def confirmation_stale(db: Session, project: Project) -> bool:
    """Wurde seit der Bestätigung etwas geändert?

    Bestätigungen aus älteren Fassungen haben ihre Prüfsumme mit Migration 0010 erhalten.
    """
    known = (project.speakers_confirmation or {}).get("fingerprint")
    if not known or project.speakers_confirmed_at is None:
        return False
    return known != fingerprint(db, project.id, [s.id for s in relevant_sources(db, project.id)])
