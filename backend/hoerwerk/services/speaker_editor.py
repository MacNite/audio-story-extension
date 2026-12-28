"""Manueller Editor: Passagen in einem Schritt Sprecher und Rolle zuordnen.

Ein Aufruf = eine Transaktion = ein Rückgängig-Schritt: Teilungen, Neuanlage, Zuordnung und Verknüpfung.
Erst wird die ganze Auswahl geprüft, dann geschrieben; jeder Fehler verwirft alles.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import Conflict, NotFound, UserFacingError
from ..models import Project, Role, Segment, Source, Speaker, SpeakerOperation
from . import assignments as asg
from . import identities as idn
from . import speakers as spk
from . import transcript as tr
from .editor_history import EditorRecord
from .purpose import require_source

Action = Literal["keep", "assign", "create", "clear"]


class StaleRevision(Conflict):
    kind = "stale_revision"


class LinkRequired(Conflict):
    kind = "link_required"


@dataclass
class Change:
    """Was mit einer Dimension (Sprecher oder Rolle) geschieht. ``keep`` lässt sie unverändert."""

    action: Action = "keep"
    id: str | None = None
    name: str | None = None
    kind: str = "character"


@dataclass
class Part:
    """Teil eines Abschnitts. Zeichenpositionen beziehen sich auf den vollständigen Text."""

    segment_id: str
    from_char: int | None = None
    to_char: int | None = None
    from_time: float | None = None
    to_time: float | None = None


@dataclass
class Applied:
    op: SpeakerOperation
    segments: list[Segment]  # die zugeordneten Abschnitte
    changed: list[Segment]  # zusätzlich die Reste geteilter Abschnitte
    created_speaker: Speaker | None = None
    created_role: Role | None = None
    linked: list[tuple[str, str]] = field(default_factory=list)


def _require_ready(src: Source) -> None:
    require_source(src, "process")
    if src.transcript_status not in asg.TRANSCRIBED:
        raise Conflict(
            f"Für „{src.display_name}“ gibt es noch kein fertiges Transkript.",
            "Transkribiere sie in Schritt 2.",
        )


def _load(db: Session, project_id: str, ids: list[str]) -> list[Segment]:
    """Alle gewünschten Abschnitte, in Textreihenfolge – oder keiner."""
    if len(set(ids)) != len(ids):
        raise UserFacingError("Ein Abschnitt ist mehrfach ausgewählt.", "Wähle die Passagen noch einmal aus.")
    rows = db.scalars(
        select(Segment)
        .join(Source, Source.id == Segment.source_id)
        .where(Segment.id.in_(ids), Source.project_id == project_id)
        .order_by(Source.sort_order, Segment.chapter_idx, Segment.position)
        .execution_options(populate_existing=True)
    ).all()
    if len(rows) != len(ids):
        raise UserFacingError("Mindestens ein Abschnitt wurde nicht gefunden.", "Ansicht neu laden.")
    return list(rows)


def _name(kind: type[Speaker] | type[Role], db: Session, project_id: str, name: str | None) -> str:
    label = "einen Sprecher" if kind is Speaker else "eine Rolle"
    clean = spk.clean_name(name or "")
    if not (name or "").strip() or clean == "Unbenannt":
        raise UserFacingError("Bitte einen Namen eingeben.")
    q: Any = select(kind.name).where(kind.project_id == project_id)
    if kind is Speaker:
        q = q.where(Speaker.merged_into_id.is_(None))
    if any(x.lower() == clean.lower() for x in db.scalars(q)):
        raise Conflict(
            f"Es gibt bereits {label} „{clean}“.",
            "Wähle den vorhandenen Eintrag oder nimm einen anderen Namen.",
        )
    return clean


def _partners(db: Session, project_id: str) -> tuple[dict[str, str], dict[str, str]]:
    """1:1-Beziehungen: Sprecher → Rolle und Rolle → Sprecher (nur eindeutige)."""
    root = idn.roots(db, project_id)
    to_role: dict[str, set[str]] = defaultdict(set)
    to_speaker: dict[str, set[str]] = defaultdict(set)
    for r in db.scalars(select(Role).where(Role.project_id == project_id)):
        for x in r.speaker_ids or []:
            if x in root:
                to_role[root[x]].add(r.id)
                to_speaker[r.id].add(root[x])
    one = lambda m: {k: next(iter(v)) for k, v in m.items() if len(v) == 1}  # noqa: E731
    return one(to_role), one(to_speaker)


def _combine(db: Session, project_id: str, speaker: Change, role: Change) -> tuple[Change, Change]:
    """1:1-Modus: Sprecher und Rolle werden immer gemeinsam gesetzt oder gelöscht."""
    if "clear" in (speaker.action, role.action):
        if {speaker.action, role.action} - {"clear", "keep"}:
            raise UserFacingError("Im 1:1-Modus lassen sich Sprecher und Rolle nur gemeinsam entfernen.")
        return Change("clear"), Change("clear")
    to_role, to_speaker = _partners(db, project_id)
    if role.action == "keep" and speaker.action == "assign":
        partner = to_role.get(speaker.id or "")
        # Ohne Partner bleibt die Rolle offen, bis eine Kombination entsteht
        return speaker, Change("assign", partner) if partner else Change("clear")
    if speaker.action == "keep" and role.action == "assign":
        partner = to_speaker.get(role.id or "")
        if partner is None:
            raise Conflict(
                "Zu dieser Rolle gehört noch kein Sprecher.",
                "Wähle einen Sprecher ohne Rolle dazu oder lege einen neuen an.",
            )
        return Change("assign", partner), role
    if speaker.action == "keep" or role.action == "keep":
        raise UserFacingError("Im 1:1-Modus entstehen Sprecher und Rolle gemeinsam.")
    return speaker, role


def _plan_cuts(seg: Segment, p: Part) -> list[tuple[int, float]]:
    """0 bis 2 geprüfte Schnitte (Textposition, Zeit) – aufsteigend, für den ungeteilten Abschnitt."""
    n = len(seg.text)
    a, b = p.from_char or 0, n if p.to_char is None else p.to_char
    if not 0 <= a < b <= n or not seg.text[a:b].strip():
        raise UserFacingError("Die Textauswahl ist ungültig.", "Wähle die Stelle noch einmal aus.")
    cuts = []
    if seg.text[:a].strip():
        cuts.append((a, tr.cut_time(seg, a, p.from_time)))
    if seg.text[b:].strip():
        cuts.append((b, tr.cut_time(seg, b, p.to_time)))
    if len(cuts) == 2 and cuts[1][1] - cuts[0][1] < tr.MIN_PIECE_S:
        raise UserFacingError("Der Anfang der Auswahl muss vor ihrem Ende liegen.")
    return cuts


def assign(
    db: Session,
    project: Project,
    segment_ids: list[str],
    parts: list[Part],
    speaker: Change,
    role: Change,
    *,
    link: bool = False,
    source_id: str | None = None,
    expected_revision: str | None = None,
    strict_links: bool = True,
) -> Applied:
    """Ordnet Abschnitte und Teile von Abschnitten zu.

    ``strict_links``: Eine neue Beziehung Sprecher ↔ Rolle verlangt ``link=True``. Ältere Wege
    (Mehrfachzuordnung in Schritt 2) speichern die Rolle weiterhin nur am Abschnitt.
    """
    pid = project.id
    if speaker.action == role.action == "keep":
        raise UserFacingError("Wähle einen Sprecher oder eine Rolle aus.")
    by_part = {p.segment_id: p for p in parts}
    ids = [*segment_ids, *(p.segment_id for p in parts)]
    if not ids:
        raise UserFacingError("Es ist keine Passage ausgewählt.")

    # --- prüfen -------------------------------------------------------------------------------
    segs = _load(db, pid, ids)
    sources = {s.source_id for s in segs}
    if source_id is not None and sources != {source_id}:
        raise UserFacingError("Die Auswahl gehört nicht vollständig zu dieser Folge.", "Ansicht neu laden.")
    for src in asg.ensure_idle(db, pid, sources):
        _require_ready(src)
    if source_id and expected_revision is not None and asg.revision(db, source_id) != expected_revision:
        raise StaleRevision(
            "Diese Folge wurde inzwischen an anderer Stelle geändert. Es wurde nichts überschrieben.",
            "Die Ansicht wird neu geladen – prüfe die Auswahl und ordne noch einmal zu.",
        )
    segs = _load(db, pid, ids)  # Stand nach der Sperre
    one_to_one = asg.mode_of(project) == asg.ONE_TO_ONE
    root = idn.roots(db, pid)
    if speaker.action == "assign":
        found = db.get(Speaker, speaker.id or "")
        if found is None or found.project_id != pid:
            raise UserFacingError("Sprecher nicht gefunden.", "Ansicht neu laden.")
        speaker = Change("assign", root[found.id])
    if role.action == "assign":
        r = db.get(Role, role.id or "")
        if r is None or r.project_id != pid:
            raise UserFacingError("Rolle nicht gefunden.", "Ansicht neu laden.")
    if one_to_one:
        speaker, role = _combine(db, pid, speaker, role)
    if speaker.action == "create":
        speaker.name = _name(Speaker, db, pid, speaker.name)
    if role.action == "create":
        role.name = _name(Role, db, pid, role.name)
    cuts = {s.id: _plan_cuts(s, by_part[s.id]) for s in segs if s.id in by_part}
    if not one_to_one and strict_links and not link:
        _require_link(db, pid, segs, speaker, role, root)

    # --- schreiben ----------------------------------------------------------------------------
    with asg.mode_guard(db, pid):
        rec = EditorRecord(db, pid, segs, "")
        new_speaker = new_role = None
        if speaker.action == "create":
            new_speaker = idn.new_speaker(db, pid, segs[0].source_id, speaker.name)
            new_speaker.manual = True  # von Hand angelegt: bleibt bei jeder Analyse bestehen
        if role.action == "create":
            count = len(db.scalars(select(Role.id).where(Role.project_id == pid)).all())
            new_role = Role(
                project_id=pid,
                name=role.name or "",
                kind=role.kind,
                speaker_ids=[],
                color=spk.color_for(count),
                confirmed=True,
                origin="manual",
            )
            db.add(new_role)
            db.flush()
        targets, pieces = _cut(db, segs, by_part, cuts)
        target = new_speaker or (db.get(Speaker, speaker.id) if speaker.action == "assign" else None)
        role_id = new_role.id if new_role else role.id if role.action == "assign" else None
        touched: set[str] = set()
        if speaker.action != "keep":
            touched = idn.move_segments(db, targets, target)
        if role.action != "keep":
            # 1:1 ohne Partner: offen lassen statt „bewusst ohne Rolle“
            undecided = one_to_one and role_id is None and speaker.action != "clear"
            for s in targets:
                s.role_id, s.role_manual = role_id, not undecided
        linked = _link(db, pid, targets) if one_to_one or link else []
        if one_to_one and new_role and target:
            new_role.color = target.color  # eine Kombination, eine Farbe
        db.flush()
        rec.label = _label(db, targets, speaker, role, target, role_id)
        op = rec.finish(pieces, new_speaker, new_role)
        idn.after_change(db, pid, touched)
    changed = {s.id: s for s in targets}
    if pieces:
        extra = [x for p in pieces.values() for x in p if x not in changed]
        changed |= {s.id: s for s in db.scalars(select(Segment).where(Segment.id.in_(extra)))}
    return Applied(op, targets, list(changed.values()), new_speaker, new_role, linked)


def _require_link(
    db: Session, project_id: str, segs: list[Segment], speaker: Change, role: Change, root: dict[str, str]
) -> None:
    """Neue Beziehungen Sprecher ↔ Rolle nur nach ausdrücklicher Zustimmung."""
    roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == project_id))}
    missing: list[tuple[str, str]] = []
    for s in segs:
        sid = s.speaker_id if speaker.action == "keep" else speaker.id
        rid = s.role_id if role.action == "keep" else role.id
        if speaker.action == "clear" or role.action == "clear":
            continue
        has_speaker = speaker.action == "create" or sid in root
        has_role = role.action == "create" or rid in roles
        if not has_speaker or not has_role:
            continue
        linked = {root.get(x) for x in roles[rid].speaker_ids or []} if rid in roles else set()
        if sid in root and root[sid] in linked:
            continue
        who = speaker.name if speaker.action == "create" else _speaker_name(db, root[sid or ""])
        what = role.name if role.action == "create" else roles[rid or ""].name
        if (pair := (who or "", what or "")) not in missing:
            missing.append(pair)
    if missing:
        names = ", ".join(f"„{a}“ als „{b}“" for a, b in missing[:4]) + (" …" if len(missing) > 4 else "")
        raise LinkRequired(
            f"Diese Verknüpfung gibt es noch nicht: {names}.",
            "Bestätige „Verknüpfen und zuordnen“, wähle eine andere Rolle oder leere die Rolle.",
        )


def _speaker_name(db: Session, speaker_id: str) -> str:
    s = db.get(Speaker, speaker_id)
    return s.name if s else ""


def _cut(
    db: Session, segs: list[Segment], parts: dict[str, Part], cuts: dict[str, list[tuple[int, float]]]
) -> tuple[list[Segment], dict[str, list[str]]]:
    """Führt geprüfte Schnitte aus und liefert die ausgewählten Stücke sowie alle Teile je Abschnitt."""
    targets: list[Segment] = []
    pieces: dict[str, list[str]] = {}
    for seg in segs:
        todo = cuts.get(seg.id) or []
        if not todo:
            targets.append(seg)
            continue
        # Bleibt vor der Auswahl Text übrig, ist sie das zweite Stück, sonst das erste
        skip = 1 if seg.text[: parts[seg.id].from_char or 0].strip() else 0
        row = [seg]
        # Der hintere Schnitt zuerst: Textpositionen davor bleiben dabei gültig
        for offset, at in reversed(todo):
            row.insert(1, tr.cut(db, seg, offset, at))
        pieces[seg.id] = [x.id for x in row]
        targets.append(row[skip])
    return targets, pieces


def _link(db: Session, project_id: str, segs: list[Segment]) -> list[tuple[str, str]]:
    """Ergänzt fehlende Verknüpfungen der zugeordneten Paare; bestehende bleiben unverändert."""
    root = idn.roots(db, project_id)
    out = []
    for sid, rid in dict.fromkeys((s.speaker_id, s.role_id) for s in segs):
        r = db.get(Role, rid) if rid else None
        if sid is None or r is None:
            continue
        if sid not in {root.get(x) for x in r.speaker_ids or []}:
            r.speaker_ids = [*(r.speaker_ids or []), sid]
            out.append((sid, r.id))
    return out


def _label(
    db: Session,
    segs: list[Segment],
    speaker: Change,
    role: Change,
    target: Speaker | None,
    role_id: str | None,
) -> str:
    n = len(segs)
    what = []
    if speaker.action != "keep":
        what.append(target.name if target else "ohne Sprecher")
    if role.action != "keep":
        r = db.get(Role, role_id) if role_id else None
        what.append(r.name if r else "ohne Rolle")
    return f"{n} Abschnitt{'' if n == 1 else 'e'} → " + " / ".join(dict.fromkeys(what))


# ---------------------------------------------------------------------------
# Modus
# ---------------------------------------------------------------------------
def set_mode(db: Session, project: Project, mode: str) -> None:
    """Schaltet um. Getrennt → 1:1 nur ohne Widersprüche; Zuordnungen ändert der Wechsel nie."""
    if mode == asg.ONE_TO_ONE and asg.mode_of(project) != asg.ONE_TO_ONE:
        found = asg.one_to_one_conflicts(db, project.id)
        if found:
            raise asg.ModeConflict(
                "Der Modus „Sprecher = Rollen (1:1)“ passt noch nicht: "
                + " ".join(asg.describe_conflict(c) for c in found[:3])
                + (f" Dazu {len(found) - 3} weitere." if len(found) > 3 else ""),
                "Löse die Konflikte auf (Liste im Editor) – es wurde nichts geändert.",
            )
    project.speaker_mode = mode


def require_in_project(src: Source, project_id: str) -> Source:
    if src.project_id != project_id:
        raise NotFound("Quelle")
    return src
