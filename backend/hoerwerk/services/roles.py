"""Rollenvorschläge übernehmen: Sprecher und Rollen sind unabhängig, bestätigte Rollen bleiben unberührt."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import NotFound
from ..models import Project, Role
from . import assignments as asg
from . import identities as idn
from . import role_evidence as rev
from . import speakers as spk
from .writing import RoleSuggestion, _norm

if TYPE_CHECKING:
    from ..textai.inputs import RolesInput

WEAK = 0.5


def _evidence(sug: RoleSuggestion, ri: RolesInput, via: str) -> tuple[float, str, list[dict[str, Any]]]:
    """Prüft die Belege der KI am Text und begrenzt die Sicherheit auf das, was sie wirklich hergeben."""
    own: list[dict[str, Any]] = next(
        (p["samples"] for p in ri.payload if p["label"] == sug.speaker_label), []
    )
    lines = {s["segment_id"]: ri.lines[s["segment_id"]] for s in own if s["segment_id"] in ri.lines}
    out: list[dict[str, Any]] = []
    for e in sug.evidence:
        ln = lines.get(e.segment_id)
        if ln is None:
            continue  # Beleg gehört zu einem anderen Sprecher
        out.append(
            {
                "segment_id": ln.id,
                "quote": e.quote,
                "via": via,
                "kind": rev.classify(sug.name, sug.kind, ln),
                "where": rev.where(e.quote, ln, _norm) or "text",
            }
        )
    best, seg_id = rev.assess(sug.name, sug.kind, list(lines.values()))
    if seg_id and not any(x["kind"] == best for x in out):
        ln = next(x for x in lines.values() if x.id == seg_id)
        part = ln.text
        if best == "addressed":
            part = next(
                (
                    t
                    for t in (ln.before, ln.after)
                    if rev.classify(sug.name, sug.kind, rev.Line("", "", t)) == "addressed"
                ),
                ln.text,
            )
        out.append({"segment_id": seg_id, "quote": part[:200], "via": "regel", "kind": best, "where": "text"})
    out.sort(key=lambda x: rev.STRENGTH.index(x["kind"]))
    return round(min(sug.confidence, rev.CAPS[best]), 2), best, out[:5]


def apply_suggestions(
    db: Session, project_id: str, suggestions: Iterable[RoleSuggestion], ri: RolesInput, via: str
) -> dict[str, int]:
    rows = db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.created_at)).all()
    roles: dict[str, Role] = {}
    for r in rows:
        roles.setdefault(r.name.lower(), r)
    settled = {sid for r in rows if r.confirmed for sid in r.speaker_ids or []}
    alive = idn.roots(db, project_id)
    # 1:1-Modus: keine Vorschläge, die einem Sprecher oder einer Rolle einen zweiten Partner gäben
    single = asg.mode_of(db.get(Project, project_id)) == asg.ONE_TO_ONE
    cast = {alive[x] for r in rows for x in r.speaker_ids or [] if x in alive}
    created = proposed = 0
    for sug in suggestions:
        sid = alive.get(ri.label_map.get(sug.speaker_label, ""))
        if sid is None:
            continue
        name = spk.clean_name(sug.name)
        confidence, best, ev = _evidence(sug, ri, via)
        role = roles.get(name.lower())
        if single and (role is None or sid not in (role.speaker_ids or [])):
            if sid in cast or (role is not None and role.speaker_ids):
                continue
            cast.add(sid)
        if role is None:
            if sid in settled and confidence < WEAK:
                continue  # bereits bestätigt besetzt, neue Vermutung ohne tragfähigen Beleg
            role = Role(
                project_id=project_id,
                name=name,
                kind=sug.kind,
                color=spk.color_for(len(roles)),
                speaker_ids=[sid],
                suggested=True,
                confirmed=False,
                confidence=confidence,
                evidence=ev,
                description=sug.reason,
                origin="speaker",
            )
            db.add(role)
            roles[name.lower()] = role
            created += 1
        elif sid in (role.speaker_ids or []):
            if not role.confirmed:
                role.evidence, role.confidence = ev or role.evidence, confidence
        elif role.confirmed:
            # Bestätigte Zuordnungen ändert nur der Nutzer – hier entsteht höchstens ein Vorschlag
            known = {p["speaker_id"]: p for p in role.proposals or []}
            if known.get(sid, {}).get("status") == "rejected":
                continue
            known[sid] = {
                "speaker_id": sid,
                "status": "open",
                "confidence": confidence,
                "support": best,
                "evidence": ev,
                "reason": sug.reason,
            }
            role.proposals = list(known.values())
            proposed += 1
        else:
            role.speaker_ids = sorted({*(role.speaker_ids or []), sid})
            role.evidence = [*(role.evidence or []), *ev][:8]
            role.confidence = min(role.confidence or confidence, confidence)
    db.flush()
    return {"created": created, "proposed": proposed}


def decide(db: Session, role: Role, speaker_id: str, *, accept: bool) -> None:
    known = {p["speaker_id"]: dict(p) for p in role.proposals or []}
    if speaker_id not in known:
        raise NotFound("Vorschlag")
    if accept:
        sid = idn.roots(db, role.project_id).get(speaker_id)
        if sid is None:
            raise NotFound("Sprecher")
        role.speaker_ids = sorted({*(role.speaker_ids or []), sid})
        known.pop(speaker_id)
    else:
        known[speaker_id]["status"] = "rejected"
    role.proposals = list(known.values())
