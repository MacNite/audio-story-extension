"""Stimmidentitäten eines Projekts: Stimmabdrücke, Entscheidungen, Vergleich, Korrekturen, Rückgängig.

Begriffe (bewusst getrennt):

* **Sprecher** (``Speaker`` ohne ``merged_into_id``) = eine Person, die zu hören ist – projektweit.
* **Folgengruppe** (``Speaker`` mit ``merged_into_id``) = Ergebnis der Analyse einer Quelle, das von Hand
  dieser Person zugeordnet wurde.
* **Rolle** (``Role``) = Figur oder Erzähler; beliebig viele Rollen je Sprecher und umgekehrt.
* **Ausgabestimme** (``VoiceProfile``) = womit später gesprochen wird.

„Gleiche Stimme“ steckt in ``merged_into_id``, „verschiedene Stimmen“ in ``SpeakerConstraint``. Alles
bleibt innerhalb eines Projekts; Stimmabdrücke verlassen den Server nie.
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from .. import storage
from ..errors import Conflict, UserFacingError
from ..models import (
    DiarizationTurn,
    Role,
    Segment,
    Source,
    Speaker,
    SpeakerClip,
    SpeakerConstraint,
    SpeakerMatch,
    SpeakerOperation,
    SpeakerSample,
    VoiceConsent,
    utcnow,
)
from . import acoustics as ac
from . import speakers as spk
from .assignments import ensure_idle

OPEN_MATCH = ("pending", "later", "unsure")
KEEP_OPERATIONS = 20  # vollständige Schnappschüsse; Schritte des Editors sind klein (editor_history)
MATCHES_PER_SPEAKER = 4
Range = tuple[float, float]


# ---------------------------------------------------------------------------
# Sprecher und Personen
# ---------------------------------------------------------------------------
def roots(db: Session, project_id: str) -> dict[str, str]:
    """Jeder Sprecher des Projekts → Person, zu der er nach allen Zusammenführungen gehört."""
    parent = {
        sid: into
        for sid, into in db.execute(
            select(Speaker.id, Speaker.merged_into_id).where(Speaker.project_id == project_id)
        )
    }
    out = {}
    for sid in parent:
        cur, seen = sid, {sid}
        while (nxt := parent.get(cur)) and nxt not in seen:
            cur = nxt
            seen.add(cur)
        out[sid] = cur
    return out


def protected(db: Session, project_id: str) -> dict[str, set[str]]:
    """Personen, deren Passagen eine neue Analyse nicht umverteilen darf – mit Begründung."""
    root = roots(db, project_id)
    why: dict[str, set[str]] = defaultdict(set)
    for s in db.scalars(select(Speaker).where(Speaker.project_id == project_id)).all():
        r = root[s.id]
        if s.verified_at:
            why[r].add("verified")
        if s.manual:
            why[r].add("split")
        if r != s.id:
            why[r].add("merged")
    for a, b in different_pairs(db, project_id):
        why[a].add("different")
        why[b].add("different")
    for sid in db.scalars(
        select(VoiceConsent.speaker_id).where(
            VoiceConsent.project_id == project_id, VoiceConsent.revoked_at.is_(None)
        )
    ):
        if sid in root:  # eine Berechtigung gilt für genau diese Stimme
            why[root[sid]].add("consent")
    return why


def used_ids(db: Session, project_id: str) -> set[str]:
    """Sprecher, auf die Rollen, Berechtigungen, Passagen oder Hörproben verweisen – nie löschen."""
    used: set[str | None] = set(
        db.scalars(select(VoiceConsent.speaker_id).where(VoiceConsent.project_id == project_id))
    )
    ids = select(Speaker.id).where(Speaker.project_id == project_id)
    for col in (Segment.speaker_id, SpeakerClip.speaker_id):
        used |= set(db.scalars(select(col).where(col.in_(ids)).distinct()))
    used |= set(db.scalars(select(Speaker.merged_into_id).where(Speaker.project_id == project_id)))
    for ids_ in db.scalars(select(Role.speaker_ids).where(Role.project_id == project_id)):
        used |= set(ids_ or [])
    return {x for x in used if x}


# ---------------------------------------------------------------------------
# Stimmprofile
# ---------------------------------------------------------------------------
@dataclass
class Voice:
    vector: np.ndarray
    seconds: float
    count: int


def add_samples(
    db: Session, project_id: str, source_id: str, speaker_id: str, turns: list[ac.VoiceTurn], model: str
) -> int:
    n = 0
    for t in ac.pick_samples(turns):
        if t.vector is None:
            continue
        db.add(
            SpeakerSample(
                project_id=project_id,
                source_id=source_id,
                speaker_id=speaker_id,
                start_s=round(t.start, 3),
                end_s=round(t.end, 3),
                vector=t.vector.round(5).tolist(),
                model=model,
                quality=ac.quality(t),
                metrics={"clean": round(t.clean, 2), **t.metrics},
            )
        )
        n += 1
    return n


def sample_weight(s: SpeakerSample) -> float:
    return ac.VoiceTurn(0, 0, float((s.metrics or {}).get("clean") or 1.0)).weight


def voices(db: Session, project_id: str) -> dict[str, dict[str, Voice]]:
    """Person → Modell → gemitteltes Stimmprofil. Ungültige Vektoren werden übergangen."""
    root = roots(db, project_id)
    by: dict[tuple[str, str], list[tuple[np.ndarray, SpeakerSample]]] = defaultdict(list)
    for s in db.scalars(select(SpeakerSample).where(SpeakerSample.project_id == project_id)).all():
        v = ac.normalize(s.vector)
        if v is not None and s.speaker_id in root:
            by[(root[s.speaker_id], s.model)].append((v, s))
    out: dict[str, dict[str, Voice]] = defaultdict(dict)
    for (sid, model), items in by.items():
        dim = max({len(v) for v, _ in items}, key=lambda d: sum(len(v) == d for v, _ in items))
        items = [x for x in items if len(x[0]) == dim]
        c = ac.centroid([v for v, _ in items], [sample_weight(s) for _, s in items])
        if c is not None:
            seconds = sum(float((s.metrics or {}).get("clean") or 0) for _, s in items)
            out[sid][model] = Voice(c, seconds, len(items))
    return out


def refresh_profiles(
    db: Session, project_id: str, known: dict[str, dict[str, Voice]], speaker_ids: set[str] | None = None
) -> None:
    """Schreibt das gemittelte Profil an den Sprecher (nach Analyse, Zusammenführen, Aufteilen)."""
    q = select(Speaker).where(Speaker.project_id == project_id, Speaker.merged_into_id.is_(None))
    for s in db.scalars(q).all():
        if speaker_ids is not None and s.id not in speaker_ids:
            continue
        mine = known.get(s.id)
        if not mine:
            # Altbestand: der frühere Vektor bleibt gespeichert, gilt aber ohne Modellangabe als
            # nicht vergleichbar. Verlorene neue Proben dürfen keinen veralteten Mittelwert hinterlassen.
            if s.embedding_model:
                s.embedding, s.embedding_model = [], ""
            continue
        model = max(mine, key=lambda m: (mine[m].seconds, m))
        s.embedding, s.embedding_model = mine[model].vector.round(5).tolist(), model


# ---------------------------------------------------------------------------
# Entscheidungen „verschiedene Stimmen“
# ---------------------------------------------------------------------------
def different_pairs(db: Session, project_id: str) -> set[tuple[str, str]]:
    root = roots(db, project_id)
    out = set()
    for a, b in db.execute(
        select(SpeakerConstraint.speaker_a_id, SpeakerConstraint.speaker_b_id).where(
            SpeakerConstraint.project_id == project_id
        )
    ):
        ra, rb = root.get(a), root.get(b)
        if ra and rb and ra != rb:
            out.add((min(ra, rb), max(ra, rb)))
    return out


def mark_different(db: Session, a: Speaker, b: Speaker, origin: str = "manual") -> None:
    if a.project_id != b.project_id:
        raise UserFacingError("Sprecher verschiedener Projekte werden nicht verglichen.")
    x, y = sorted((a.id, b.id))
    if x == y or db.scalar(
        select(SpeakerConstraint.id).where(
            SpeakerConstraint.speaker_a_id == x, SpeakerConstraint.speaker_b_id == y
        )
    ):
        return
    db.add(SpeakerConstraint(project_id=a.project_id, speaker_a_id=x, speaker_b_id=y, origin=origin))
    db.flush()


def _clear_different(db: Session, project_id: str, group: set[str]) -> None:
    """Hebt Verbote innerhalb einer Personengruppe auf (nach ausdrücklicher Bestätigung)."""
    root = roots(db, project_id)
    for c in db.scalars(select(SpeakerConstraint).where(SpeakerConstraint.project_id == project_id)).all():
        if root.get(c.speaker_a_id) in group and root.get(c.speaker_b_id) in group:
            db.delete(c)
    db.flush()


# ---------------------------------------------------------------------------
# Vorschläge „gleiche Stimme“
# ---------------------------------------------------------------------------
def simultaneous_seconds(db: Session, project_id: str) -> dict[tuple[str, str], float]:
    """Wie lange zwei Personen in derselben Quelle gleichzeitig sprechen (spricht gegen „gleich“)."""
    root = roots(db, project_id)
    by: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
    for t in db.execute(
        select(
            DiarizationTurn.source_id,
            DiarizationTurn.start_s,
            DiarizationTurn.end_s,
            DiarizationTurn.speaker_id,
        )
        .join(Source, Source.id == DiarizationTurn.source_id)
        .where(Source.project_id == project_id)
    ):
        if t[3] in root:
            by[t[0]].append((t[1], t[2], root[t[3]]))
    out: dict[tuple[str, str], float] = defaultdict(float)
    for turns in by.values():
        turns.sort()
        for i, (_a0, a1, x) in enumerate(turns):
            for b0, b1, y in turns[i + 1 :]:
                if b0 >= a1:
                    break
                if x != y:
                    out[(min(x, y), max(x, y))] += min(a1, b1) - b0
    return out


def _tier(va: Voice, vb: Voice, sim: float, both: float, p: ac.Profile) -> str | None:
    if sim < p.review:
        return None
    enough = min(va.seconds, vb.seconds) >= ac.SMALL_GROUP_SECONDS
    return "reliable" if sim >= p.reliable and enough and both < 1.0 else "review"


def compare(a: dict[str, Voice], b: dict[str, Voice]) -> tuple[str, float] | None:
    """Ähnlichkeit zweier Personen – nur über ein gemeinsames Modell mit gleichem Stand."""
    common = [m for m in a if m in b and a[m].vector.shape == b[m].vector.shape]
    if not common:
        return None
    model = max(common, key=lambda m: (min(a[m].seconds, b[m].seconds), m))
    return model, float(a[model].vector @ b[model].vector)


def update_matches(
    db: Session, project_id: str, known: dict[str, dict[str, Voice]] | None = None
) -> dict[str, int]:
    """Berechnet offene Vorschläge neu. Entschiedene Paare und Verbote bleiben unangetastet."""
    db.flush()
    root = roots(db, project_id)
    speakers = {
        s.id: s
        for s in db.scalars(
            select(Speaker).where(Speaker.project_id == project_id, Speaker.merged_into_id.is_(None))
        )
    }
    stats = spk.speaker_stats(db, list(speakers))
    known = voices(db, project_id) if known is None else known
    ids = sorted(x for x in speakers if x in known and stats[x]["segments"])
    both = simultaneous_seconds(db, project_id) if len(ids) > 1 else {}
    never = different_pairs(db, project_id)
    found: list[tuple[int, float, str, str, str, str, float]] = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if (a, b) in never:
                continue
            c = compare(known[a], known[b])
            if c is None:
                continue
            model, sim = c
            overlap = both.get((a, b), 0.0)
            tier = _tier(known[a][model], known[b][model], sim, overlap, _profile_of(model))
            if tier:
                found.append((int(tier == "reliable"), sim, a, b, tier, model, overlap))
    found.sort(reverse=True)
    kept: dict[tuple[str, str], tuple[Any, ...]] = {}
    per: dict[str, int] = defaultdict(int)
    for f in found:  # je Person nur die aussichtsreichsten Vorschläge, sonst wird die Liste unbrauchbar
        a, b = f[2], f[3]
        if f[0] or max(per[a], per[b]) < MATCHES_PER_SPEAKER:
            kept[(a, b)] = f
            per[a] += 1
            per[b] += 1

    rows: dict[tuple[str, str], SpeakerMatch] = {}
    for m in db.scalars(
        select(SpeakerMatch).where(SpeakerMatch.project_id == project_id, SpeakerMatch.status.in_(OPEN_MATCH))
    ).all():
        ra, rb = root.get(m.speaker_a_id), root.get(m.speaker_b_id)
        key = (min(ra or "", rb or ""), max(ra or "", rb or ""))
        stale = not ra or not rb or ra == rb or key in never or key in rows
        if stale or (key not in kept and m.status == "pending"):
            db.delete(m)
        else:
            m.speaker_a_id, m.speaker_b_id = key
            rows[key] = m
    for key, (_r, sim, a, b, tier, model, overlap) in kept.items():
        row = rows.get(key)
        if row is None:
            row = SpeakerMatch(project_id=project_id, speaker_a_id=a, speaker_b_id=b, similarity=0.0)
            db.add(row)
        row.similarity, row.tier = round(sim, 4), tier
        row.evidence = {
            "model": model,
            "samples": [known[a][model].count, known[b][model].count],
            "seconds": [round(known[a][model].seconds, 1), round(known[b][model].seconds, 1)],
            "simultaneous": round(overlap, 1),
        }
    db.flush()
    reliable = sum(f[0] for f in kept.values())
    return {"open": len(kept), "reliable": reliable}


def _profile_of(model: str) -> ac.Profile:
    key = "test" if model.startswith("test-") else model.split("@", 1)[0]
    return ac.profile_for(key) if key in ac.PROFILES else ac.PROFILES["nemo-titanet-small"]


# ---------------------------------------------------------------------------
# Rückgängig
# ---------------------------------------------------------------------------
_SPEAKER_FIELDS = [c.key for c in Speaker.__table__.columns if c.key not in ("embedding",)]


def _plain(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


def _rows(items: Any, fields: list[str]) -> list[dict[str, Any]]:
    return [{f: _plain(getattr(x, f)) for f in fields} for x in items]


_MATCH_FIELDS = ["speaker_a_id", "speaker_b_id", "similarity", "status", "tier", "evidence"]
_RULE_FIELDS = ["speaker_a_id", "speaker_b_id", "kind", "origin"]
_TURN_FIELDS = ["speaker_id", "start_s", "end_s", "manual", "uncertain"]


def _segment_state(db: Session, source_ids: list[str]) -> list[list[Any]]:
    return [
        list(r)
        for r in db.execute(
            select(
                Segment.id,
                Segment.source_id,
                Segment.start_s,
                Segment.end_s,
                Segment.speaker_id,
                Segment.speaker_manual,
                Segment.speaker_ambiguous,
                Segment.speaker_overlap,
            )
            .where(Segment.source_id.in_(source_ids))
            .order_by(Segment.source_id, Segment.start_s)
        )
    ]


class Recorder:
    """Schnappschuss vor einer Korrektur; ``finish`` ergänzt den Stand danach.

    Beim Rückgängigmachen wird nur zurückgesetzt, was seither unverändert ist – spätere Entscheidungen
    des Nutzers gehen nicht verloren.
    """

    def __init__(self, db: Session, project_id: str, kind: str, label: str, source_ids: set[str]) -> None:
        db.flush()
        self.db, self.project_id, self.kind, self.label = db, project_id, kind, label
        self.sources = sorted(source_ids)
        ids = select(Speaker.id).where(Speaker.project_id == project_id)
        self.before: dict[str, Any] = {
            "speakers": _rows(
                db.scalars(select(Speaker).where(Speaker.project_id == project_id)), _SPEAKER_FIELDS
            ),
            "turns": {
                sid: _rows(
                    db.scalars(select(DiarizationTurn).where(DiarizationTurn.source_id == sid)), _TURN_FIELDS
                )
                for sid in self.sources
            },
            "segments": _segment_state(db, self.sources),
            "clips": {
                i: s
                for i, s in db.execute(
                    select(SpeakerClip.id, SpeakerClip.speaker_id).where(SpeakerClip.speaker_id.in_(ids))
                )
            },
            "samples": self._samples(),
            "roles": self._roles(),
            "matches": _rows(
                db.scalars(select(SpeakerMatch).where(SpeakerMatch.project_id == project_id)), _MATCH_FIELDS
            ),
            "constraints": _rows(
                db.scalars(select(SpeakerConstraint).where(SpeakerConstraint.project_id == project_id)),
                _RULE_FIELDS,
            ),
            "status": {
                i: s
                for i, s in db.execute(
                    select(Source.id, Source.diarization_status).where(Source.id.in_(self.sources))
                )
            },
        }

    def _samples(self) -> dict[str, str]:
        return {
            i: s
            for i, s in self.db.execute(
                select(SpeakerSample.id, SpeakerSample.speaker_id).where(
                    SpeakerSample.project_id == self.project_id
                )
            )
        }

    def _roles(self) -> dict[str, list[str]]:
        return {
            i: list(s or [])
            for i, s in self.db.execute(
                select(Role.id, Role.speaker_ids).where(Role.project_id == self.project_id)
            )
        }

    def finish(self) -> SpeakerOperation:
        db = self.db
        db.flush()
        after = {r[0]: r[4:6] for r in _segment_state(db, self.sources)}
        op = SpeakerOperation(
            project_id=self.project_id,
            kind=self.kind,
            label=self.label[:300],
            snapshot={**self.before, "after_segments": after, "after_roles": self._roles()},
        )
        db.add(op)
        db.flush()
        old = db.scalars(
            select(SpeakerOperation.id)
            .where(SpeakerOperation.project_id == self.project_id, SpeakerOperation.kind != "editor")
            .order_by(SpeakerOperation.created_at.desc(), SpeakerOperation.id)
            .offset(KEEP_OPERATIONS)
        ).all()
        if old:
            db.execute(delete(SpeakerOperation).where(SpeakerOperation.id.in_(old)))
        return op


def last_operation(db: Session, project_id: str) -> SpeakerOperation | None:
    return db.scalars(
        select(SpeakerOperation)
        .where(SpeakerOperation.project_id == project_id)
        .order_by(SpeakerOperation.created_at.desc())
        .limit(1)
    ).first()


def undo(db: Session, project_id: str) -> SpeakerOperation:
    """Macht die letzte Korrektur oder Analyse rückgängig."""
    op = last_operation(db, project_id)
    if op is None:
        raise UserFacingError("Es gibt keine Sprecherkorrektur zum Rückgängigmachen.")
    snap = op.snapshot
    if op.kind == "editor":
        from . import editor_history

        return editor_history.undo(db, op)
    before = {r["id"]: r for r in snap["speakers"]}
    present = {s.id: s for s in db.scalars(select(Speaker).where(Speaker.project_id == project_id))}
    alive_sources = set(db.scalars(select(Source.id).where(Source.project_id == project_id)).all())
    gone = set(present) - set(before)
    if gone and db.scalar(
        select(VoiceConsent.id).where(
            VoiceConsent.project_id == project_id,
            VoiceConsent.revoked_at.is_(None),
            VoiceConsent.speaker_id.in_(gone),
        )
    ):
        raise Conflict(
            "Rückgängig ist nicht möglich: Für einen seither entstandenen Sprecher gibt es bereits eine "
            "Stimmberechtigung.",
            "Widerrufe zuerst die Berechtigung in Schritt 4 oder korrigiere die Zuordnung von Hand.",
        )
    # 1. Sprecher: Struktur zurück, inzwischen geänderte Namen/Farben/Bestätigungen bleiben
    for sid, row in before.items():
        cur = present.get(sid)
        if cur is not None:
            cur.merged_into_id = row["merged_into_id"]
            cur.manual = row["manual"]
            continue
        if row["source_id"] not in alive_sources:
            continue
        data = dict(row)
        for k in ("verified_at", "created_at"):
            data[k] = datetime.fromisoformat(data[k]) if data.get(k) else None
        present[sid] = Speaker(**data, embedding=[])
        db.add(present[sid])
    db.flush()
    valid = {s for s in present if s not in gone}

    # 2. Zeitleiste und Abschnitte
    sources = [s for s in snap["turns"] if s in alive_sources]
    after = snap["after_segments"]
    by_id = {r[0]: r for r in snap["segments"]}
    by_source: dict[str, list[list[Any]]] = defaultdict(list)
    for r in snap["segments"]:
        by_source[r[1]].append(r)
    later: dict[tuple[str, str | None], list[Range]] = defaultdict(list)
    for seg in db.scalars(select(Segment).where(Segment.source_id.in_(sources))).all():
        was = by_id.get(seg.id) or _by_time(by_source[seg.source_id], seg.start_s, seg.end_s)
        now = after.get(seg.id)
        changed_later = now is not None and [seg.speaker_id, seg.speaker_manual] != now
        if changed_later and seg.speaker_manual and (seg.speaker_id is None or seg.speaker_id in valid):
            later[(seg.source_id, seg.speaker_id)].append((seg.start_s, seg.end_s))
            continue
        old = was[4] if was and was[4] in valid else None
        seg.speaker_id = old
        seg.speaker_manual = bool(was and was[5] and (old or was[4] is None))
        lost = old is None and not (was and was[4] is None)  # Sprecher von damals gibt es nicht mehr
        seg.speaker_ambiguous = bool(was and was[6]) or lost
        seg.speaker_overlap = bool(was and was[7])
    for sid in sources:
        db.execute(delete(DiarizationTurn).where(DiarizationTurn.source_id == sid))
        db.add_all(
            DiarizationTurn(source_id=sid, **t) for t in snap["turns"][sid] if t["speaker_id"] in valid
        )
        src = db.get(Source, sid)
        if src is not None and snap["status"].get(sid):
            src.diarization_status = snap["status"][sid]
    db.flush()
    for (source_id, speaker_id), ranges in later.items():
        claim_ranges(db, source_id, speaker_id, ranges)

    # 3. Rollen, Hörproben, Stimmabdrücke
    for role in db.scalars(select(Role).where(Role.project_id == project_id)).all():
        cur_ids = list(role.speaker_ids or [])
        if role.id in snap["roles"] and cur_ids == snap["after_roles"].get(role.id):
            cur_ids = snap["roles"][role.id]
        role.speaker_ids = [x for x in cur_ids if x in valid]
    for clip in db.scalars(select(SpeakerClip).where(SpeakerClip.speaker_id.in_(list(present)))).all():
        owner = snap["clips"].get(clip.id, clip.speaker_id)
        if owner in valid:
            clip.speaker_id = owner
        else:
            storage.resolve(clip.path).unlink(missing_ok=True) if clip.path else None
            db.delete(clip)
    for smp in db.scalars(select(SpeakerSample).where(SpeakerSample.project_id == project_id)).all():
        owner = snap["samples"].get(smp.id)
        if owner in valid:
            smp.speaker_id = owner
        elif smp.speaker_id not in valid or smp.source_id in snap["turns"]:
            db.delete(smp)

    # 4. Entscheidungen
    db.execute(delete(SpeakerMatch).where(SpeakerMatch.project_id == project_id))
    db.execute(delete(SpeakerConstraint).where(SpeakerConstraint.project_id == project_id))
    for model, rows in ((SpeakerMatch, snap["matches"]), (SpeakerConstraint, snap["constraints"])):
        db.add_all(
            model(project_id=project_id, **r)
            for r in rows
            if r["speaker_a_id"] in valid and r["speaker_b_id"] in valid
        )
    db.flush()
    if gone:
        db.execute(delete(Speaker).where(Speaker.id.in_(gone)))
    db.delete(op)
    db.expire_all()
    after_change(db, project_id)
    return op


def _by_time(rows: list[list[Any]], a: float, b: float) -> list[Any] | None:
    """Früherer Abschnitt mit der größten zeitlichen Überdeckung (Abschnitte überlappen kaum)."""
    lo = max(0, bisect.bisect_left(rows, a, key=lambda r: r[2]) - 3)
    best, top = None, 0.0
    for r in rows[lo:]:
        if r[2] >= b:
            break
        ov = min(b, r[3]) - max(a, r[2])
        if ov > top:
            best, top = r, ov
    return best


def recount(db: Session, project_id: str) -> None:
    """Sprechzeit je Sprecher aus den Abschnitten."""
    db.flush()
    rows = db.scalars(select(Speaker).where(Speaker.project_id == project_id)).all()
    stats = spk.speaker_stats(db, [s.id for s in rows])
    for s in rows:
        s.speech_seconds = round(stats[s.id]["seconds"], 2)


# ---------------------------------------------------------------------------
# Korrekturen
# ---------------------------------------------------------------------------
def claim_ranges(
    db: Session, source_id: str, speaker_id: str | None, ranges: list[Range], *, manual: bool = True
) -> None:
    """Trägt von Hand bestätigte Zeitbereiche in die Sprecherzeitleiste ein (ersetzt alles darin).

    Ohne Sprecher werden die Bereiche geleert („bewusst nicht zugeordnet“).
    """
    db.flush()
    ranges = sorted((a, b) for a, b in ranges if b > a)
    if not ranges:
        return
    lo, hi = ranges[0][0], max(b for _, b in ranges)
    for t in db.scalars(
        select(DiarizationTurn).where(
            DiarizationTurn.source_id == source_id,
            DiarizationTurn.end_s > lo,
            DiarizationTurn.start_s < hi,
        )
    ).all():
        rest = [(t.start_s, t.end_s)]
        for a, b in ranges:
            rest = [(x, y) for s, e in rest for x, y in ((s, min(e, a)), (max(s, b), e)) if y > x]
        # Restschnipsel unter 0,15 s (Rundung an Wortgrenzen) entfallen
        rest = [(x, y) for x, y in rest if y - x >= 0.15]
        if not rest:
            db.delete(t)
            continue
        t.start_s, t.end_s = rest[0]
        db.add_all(
            DiarizationTurn(
                source_id=source_id,
                speaker_id=t.speaker_id,
                start_s=x,
                end_s=y,
                manual=t.manual,
                uncertain=t.uncertain,
            )
            for x, y in rest[1:]
        )
    if speaker_id is not None:
        db.add_all(
            DiarizationTurn(source_id=source_id, speaker_id=speaker_id, start_s=a, end_s=b, manual=manual)
            for a, b in ranges
        )
    db.flush()


MOVE_WARNING = "Passage einem anderen Sprecher zugeordnet – Stimme und Text prüfen"


def move_segments(db: Session, segs: list[Segment], target: Speaker | None) -> set[str]:
    """Ordnet Abschnitte samt Zeitleiste, Stimmabdrücken und Hörproben einem Sprecher zu.

    ``target=None`` hebt die Zuordnung bewusst auf; auch das gilt als Handentscheidung.
    """
    ranges: dict[str, list[Range]] = defaultdict(list)
    new = target.id if target else None
    touched = {new} if new else set()
    for s in segs:
        if s.speaker_id:
            touched.add(s.speaker_id)
        s.speaker_id, s.speaker_manual, s.speaker_ambiguous = new, True, False
        ranges[s.source_id].append((s.start_s, s.end_s))

    def hit(source_id: str, a: float, b: float) -> float:
        return sum(max(0.0, min(b, y) - max(a, x)) for x, y in ranges[source_id]) / max(0.01, b - a)

    for source_id, items in ranges.items():
        claim_ranges(db, source_id, new, items)
        for smp in db.scalars(select(SpeakerSample).where(SpeakerSample.source_id == source_id)).all():
            share = hit(source_id, smp.start_s, smp.end_s)
            if share >= 0.8 and new:
                smp.speaker_id = new
            elif share > 0.2 and smp.speaker_id != new:
                db.delete(smp)  # Mischung aus altem und neuem Sprecher ist kein gültiger Stimmabdruck
        for clip in db.scalars(select(SpeakerClip).where(SpeakerClip.source_id == source_id)).all():
            share = hit(source_id, clip.start_s, clip.end_s)
            if share <= 0 or clip.speaker_id == new:
                continue
            if share >= 0.8 and new:
                clip.speaker_id = new
            if MOVE_WARNING not in (clip.warnings or []):
                clip.warnings = [*(clip.warnings or []), MOVE_WARNING]
    return touched


def sync_segments(db: Session, source_id: str, segment_ids: list[str]) -> None:
    """Zeitleiste an wiederhergestellte Abschnitte angleichen („Rückgängig“ im Transkript)."""
    db.flush()
    src = db.get(Source, source_id)
    if src is None:
        return
    root = roots(db, src.project_id)
    for seg in db.scalars(select(Segment).where(Segment.id.in_(segment_ids))).all():
        # Der wiederhergestellte Sprecher kann inzwischen zusammengeführt oder entfernt worden sein
        had = seg.speaker_id
        seg.speaker_id = root.get(had or "")
        if seg.speaker_id is None:
            seg.speaker_manual = seg.speaker_manual and had is None
            if seg.speaker_manual:
                claim_ranges(db, source_id, None, [(seg.start_s, seg.end_s)])
            continue
        claim_ranges(db, source_id, seg.speaker_id, [(seg.start_s, seg.end_s)], manual=seg.speaker_manual)
        for smp in db.scalars(
            select(SpeakerSample).where(
                SpeakerSample.source_id == source_id,
                SpeakerSample.start_s >= seg.start_s - 0.1,
                SpeakerSample.end_s <= seg.end_s + 0.1,
            )
        ).all():
            smp.speaker_id = seg.speaker_id
    after_change(db, src.project_id)


def after_change(db: Session, project_id: str, speaker_ids: set[str] | None = None) -> dict[str, int]:
    """Sprechzeiten, Stimmprofile und offene Vorschläge auf den neuen Stand bringen."""
    recount(db, project_id)
    known = voices(db, project_id)
    refresh_profiles(db, project_id, known, speaker_ids)
    return update_matches(db, project_id, known)


def merge_preview(db: Session, target: Speaker, others: list[Speaker]) -> dict[str, Any]:
    """Was ein Zusammenführen bewirkt – samt Einwänden, die eine ausdrückliche Bestätigung brauchen."""
    pid = target.project_id
    group = {target.id, *(o.id for o in others)}
    stats = spk.speaker_stats(db, sorted(group))
    known, both = voices(db, pid), simultaneous_seconds(db, pid)
    name = {s.id: s.name for s in db.scalars(select(Speaker).where(Speaker.id.in_(group)))}
    sims = []
    for o in others:
        c = compare(known.get(target.id, {}), known.get(o.id, {}))
        if c:
            p = _profile_of(c[0])
            level = "reliable" if c[1] >= p.reliable else "review" if c[1] >= p.review else "unlikely"
            sims.append({"id": o.id, "similarity": round(c[1], 3), "level": level})
    conflicts = [
        f"„{name[a]}“ und „{name[b]}“ wurden als verschiedene Stimmen bestätigt."
        for a, b in sorted(different_pairs(db, pid))
        if a in group and b in group
    ]
    warnings = [
        f"„{name[a]}“ und „{name[b]}“ sprechen zusammen {sec:.0f} s gleichzeitig."
        for (a, b), sec in sorted(both.items())
        if a in group and b in group and sec >= 1.0
    ]
    warnings += [
        f"Die Stimmen von „{target.name}“ und „{name[str(x['id'])]}“ klingen deutlich verschieden."
        for x in sims
        if x["level"] == "unlikely"
    ]
    roles = db.scalars(select(Role).where(Role.project_id == pid)).all()
    return {
        "target": target.id,
        "others": [o.id for o in others],
        "segments": sum(stats[i]["segments"] for i in group),
        "moved_segments": sum(stats[o.id]["segments"] for o in others),
        "seconds": round(sum(stats[i]["seconds"] for i in group), 1),
        "sources": sorted({s for i in group for s in stats[i]["sources"]}),
        "roles": [r.name for r in roles if set(r.speaker_ids or []) & group],
        "similarities": sims,
        "conflicts": conflicts,
        "warnings": warnings,
    }


def merge(db: Session, target: Speaker, others: list[Speaker], *, override: bool = False) -> None:
    ensure_idle(db, target.project_id, _sources_of(db, {target.id, *(o.id for o in others)}))
    rec = _merge_recorder(db, target, others)
    _merge(db, target, others, override=override)
    rec.finish()
    after_change(db, target.project_id, {target.id})


def _merge_recorder(db: Session, target: Speaker, others: list[Speaker]) -> Recorder:
    names = ", ".join(o.name for o in others[:3]) + (" …" if len(others) > 3 else "")
    return Recorder(
        db,
        target.project_id,
        "merge",
        f"{names} mit {target.name} zusammengeführt",
        _sources_of(db, {target.id, *(o.id for o in others)}),
    )


def _sources_of(db: Session, speaker_ids: set[str]) -> set[str]:
    out = set()
    for model in (Segment, DiarizationTurn):
        out |= set(
            db.scalars(select(model.source_id).where(model.speaker_id.in_(speaker_ids)).distinct()).all()
        )
    return out


def _merge(db: Session, target: Speaker, others: list[Speaker], *, override: bool) -> None:
    pid = target.project_id
    others = [o for o in others if o.id != target.id]
    if any(o.project_id != pid for o in others):
        raise UserFacingError("Sprecher verschiedener Projekte können nicht zusammengeführt werden.")
    if any(s.merged_into_id for s in [target, *others]) or not others:
        raise Conflict("Der Sprecher wurde bereits zusammengeführt.", "Lade die Ansicht neu.")
    group = {target.id, *(o.id for o in others)}
    blocked = [p for p in different_pairs(db, pid) if p[0] in group and p[1] in group]
    if blocked and not override:
        names = {s.id: s.name for s in [target, *others]}
        a, b = blocked[0]
        raise Conflict(
            f"„{names[a]}“ und „{names[b]}“ wurden als verschiedene Stimmen bestätigt.",
            "Bestätige das Zusammenführen ausdrücklich, um diese Entscheidung aufzuheben.",
        )
    if blocked:
        _clear_different(db, pid, group)
    for o in others:
        for model in (Segment, SpeakerClip, DiarizationTurn, SpeakerSample):
            db.execute(update(model).where(model.speaker_id == o.id).values(speaker_id=target.id))
        o.merged_into_id = target.id
        extra = [o.name, *(o.aliases or [])]
        own = {target.name.lower(), *(x.lower() for x in target.aliases or [])}
        if not is_default_name(o.name):
            target.aliases = [*(target.aliases or []), *(x for x in extra if x.lower() not in own)][:20]
        if is_default_name(target.name) and not is_default_name(o.name):
            target.name = o.name
            target.aliases = [x for x in target.aliases or [] if x != o.name]
        for role in db.scalars(select(Role).where(Role.project_id == pid)).all():
            if o.id in (role.speaker_ids or []):
                role.speaker_ids = sorted({*(x for x in role.speaker_ids if x != o.id), target.id})
            if any(p["speaker_id"] == o.id for p in role.proposals or []):
                role.proposals = [
                    {**p, "speaker_id": target.id if p["speaker_id"] == o.id else p["speaker_id"]}
                    for p in role.proposals
                ]
    for m in db.scalars(
        select(SpeakerMatch).where(SpeakerMatch.project_id == pid, SpeakerMatch.status.in_(OPEN_MATCH))
    ).all():
        if m.speaker_a_id in group and m.speaker_b_id in group:
            m.status = "accepted"
    db.flush()
    db.expire_all()


def is_default_name(name: str) -> bool:
    return name.startswith("Sprecher ") and name[9:].isdigit()


def accept_reliable(db: Session, project_id: str) -> dict[str, int]:
    """Übernimmt alle zuverlässigen Vorschläge als eine rückgängig machbare Korrektur."""
    todo = db.scalars(
        select(SpeakerMatch)
        .where(
            SpeakerMatch.project_id == project_id,
            SpeakerMatch.status == "pending",
            SpeakerMatch.tier == "reliable",
        )
        .order_by(SpeakerMatch.similarity.desc())
    ).all()
    pairs = [(m.speaker_a_id, m.speaker_b_id) for m in todo]
    if not pairs:
        raise UserFacingError("Es gibt keine zuverlässigen Vorschläge.")
    all_ids = {x for p in pairs for x in p}
    ensure_idle(db, project_id, _sources_of(db, all_ids))
    rec = Recorder(
        db, project_id, "merge", f"{len(pairs)} zuverlässige Vorschläge übernommen", _sources_of(db, all_ids)
    )
    known, both = voices(db, project_id), simultaneous_seconds(db, project_id)
    group = {x: {x} for x in all_ids}
    done = skipped = 0
    for a, b in pairs:
        root = roots(db, project_id)
        a, b = root[a], root[b]
        if a == b:
            continue
        # Keine Ketten: jedes Mitglied der einen Gruppe muss zu jedem der anderen passen
        fits = True
        never = different_pairs(db, project_id)
        for x in group[a]:
            for y in group[b]:
                c = compare(known.get(x, {}), known.get(y, {}))
                if c is None or c[1] < _profile_of(c[0]).review or both.get((min(x, y), max(x, y)), 0) >= 1.0:
                    fits = False
        if not fits or (min(a, b), max(a, b)) in never:
            skipped += 1
            continue
        sa, sb = db.get(Speaker, a), db.get(Speaker, b)
        assert sa and sb
        target, other = (sa, sb) if sa.speech_seconds >= sb.speech_seconds else (sb, sa)
        _merge(db, target, [other], override=False)
        group[target.id] = group[a] | group[b]
        done += 1
    rec.finish()
    after_change(db, project_id)
    return {"merged": done, "skipped": skipped}


def split(db: Session, speaker: Speaker, segment_ids: list[str], name: str | None) -> Speaker:
    """Trennt Passagen als eigene Stimme ab und merkt sich „verschiedene Stimmen“."""
    segs = list(
        db.scalars(select(Segment).where(Segment.id.in_(segment_ids), Segment.speaker_id == speaker.id)).all()
    )
    if not segs:
        raise UserFacingError("Wähle Passagen dieses Sprechers aus, die abgetrennt werden sollen.")
    total = spk.speaker_stats(db, [speaker.id])[speaker.id]["segments"]
    if len(segs) >= total:
        raise UserFacingError(
            "Es sind alle Passagen ausgewählt – so bliebe kein Sprecher übrig.",
            "Wähle nur die Passagen der zweiten Stimme oder benenne den Sprecher um.",
        )
    ensure_idle(db, speaker.project_id, {s.source_id for s in segs})
    rec = Recorder(
        db,
        speaker.project_id,
        "split",
        f"{len(segs)} Abschnitt{'' if len(segs) == 1 else 'e'} von {speaker.name} abgetrennt",
        {s.source_id for s in segs},
    )
    new = new_speaker(db, speaker.project_id, segs[0].source_id, name)
    new.manual = True
    db.flush()
    move_segments(db, segs, new)
    mark_different(db, speaker, new, "split")
    rec.finish()
    after_change(db, speaker.project_id, {speaker.id, new.id})
    return new


def new_speaker(db: Session, project_id: str, source_id: str, name: str | None = None) -> Speaker:
    names = db.execute(select(Speaker.name, Speaker.label).where(Speaker.project_id == project_id)).all()
    used = [int(n[9:]) for n, _ in names if is_default_name(n)]
    used += [int(lb[1:]) for _, lb in names if lb[:1] == "S" and lb[1:].isdigit()]
    k = max(used, default=0) + 1
    s = Speaker(
        project_id=project_id,
        source_id=source_id,
        label=f"S{k}",
        name=spk.clean_name(name) if name else f"Sprecher {k}",
        color=spk.color_for(k - 1),
        embedding=[],
    )
    db.add(s)
    db.flush()
    return s


def reject_pair(db: Session, a: Speaker, b: Speaker) -> None:
    """Hält „verschiedene Stimmen“ dauerhaft fest und schließt offene Vorschläge zu diesem Paar."""
    rec = Recorder(db, a.project_id, "reject", f"{a.name} und {b.name}: verschiedene Stimmen", set())
    mark_different(db, a, b)
    pair = {a.id, b.id}
    for m in db.scalars(
        select(SpeakerMatch).where(
            SpeakerMatch.project_id == a.project_id,
            SpeakerMatch.status.in_(OPEN_MATCH),
            SpeakerMatch.speaker_a_id.in_(pair),
            SpeakerMatch.speaker_b_id.in_(pair),
        )
    ).all():
        m.status = "rejected"
    rec.finish()


def reject(db: Session, m: SpeakerMatch) -> None:
    a, b = db.get(Speaker, m.speaker_a_id), db.get(Speaker, m.speaker_b_id)
    if a is None or b is None:
        raise UserFacingError("Einer der Sprecher existiert nicht mehr.", "Lade die Ansicht neu.")
    reject_pair(db, a, b)


def rehome(db: Session, src: Source) -> None:
    """Vor dem Löschen einer Quelle: Personen, die auch in anderen Quellen sprechen, dort weiterführen."""
    root = roots(db, src.project_id)
    elsewhere: dict[str, str] = {}
    for model in (Segment, SpeakerSample, SpeakerClip):
        for sid, source_id in db.execute(
            select(model.speaker_id, model.source_id)
            .where(model.speaker_id.in_(list(root)), model.source_id != src.id)
            .distinct()
        ):
            elsewhere.setdefault(str(sid), source_id)
    for s in db.scalars(select(Speaker).where(Speaker.source_id == src.id)).all():
        if s.id in elsewhere:
            s.source_id = elsewhere[s.id]
    db.flush()


# ---------------------------------------------------------------------------
# Ergebnis einer Analyse übernehmen
# ---------------------------------------------------------------------------
def carry_over(db: Session, src: Source) -> None:
    """Hält bestätigte Zuordnungen in der Zeitleiste fest, bevor Abschnitte ersetzt werden.

    Ältere Projekte kennen Handzuordnungen nur am Abschnitt; ohne diesen Schritt gingen sie beim
    erneuten Transkribieren verloren.
    """
    root = roots(db, src.project_id)
    ranges: dict[str, list[Range]] = defaultdict(list)
    empty: list[Range] = []
    for seg in db.scalars(
        select(Segment).where(Segment.source_id == src.id, Segment.speaker_manual.is_(True))
    ).all():
        if seg.speaker_id in root:
            ranges[root[seg.speaker_id]].append((seg.start_s, seg.end_s))
        elif seg.speaker_id is None:  # bewusst ohne Sprecher
            empty.append((seg.start_s, seg.end_s))
    for sid, items in ranges.items():
        claim_ranges(db, src.id, sid, items)
    claim_ranges(db, src.id, None, empty)


@dataclass
class Decision:
    """Handentscheidung über einen Zeitbereich; ``None`` = in dieser Dimension nichts entschieden."""

    start: float
    end: float
    speaker: tuple[str | None] | None
    role: tuple[str | None] | None


def manual_decisions(db: Session, src: Source) -> list[Decision]:
    """Alle Handentscheidungen einer Quelle (Sprecher, Rollen, bewusst leer), nach Zeit geordnet."""
    root = roots(db, src.project_id)
    out = []
    for s in db.scalars(
        select(Segment)
        .where(Segment.source_id == src.id, or_(Segment.speaker_manual, Segment.role_manual))
        .order_by(Segment.start_s)
    ):
        spoken = s.speaker_manual and (s.speaker_id is None or s.speaker_id in root)
        out.append(
            Decision(
                s.start_s,
                s.end_s,
                (root.get(s.speaker_id or ""),) if spoken else None,
                (s.role_id,) if s.role_manual else None,
            )
        )
    return out


def restore_decisions(db: Session, src: Source, decisions: list[Decision]) -> dict[str, int]:
    """Überträgt Handentscheidungen auf neu transkribierte Abschnitte derselben Audiodatei.

    Maßgeblich ist, in welchem Zeitbereich die Mitte eines neuen Worts liegt. Umfasst ein neuer Abschnitt
    mehrere Entscheidungen, wird er zwischen den Wörtern geteilt. Fehlen Wortzeiten, bleibt er offen und
    wird als unsicher markiert (``open``) – es wird nichts geraten.
    """
    from . import transcript as tr

    db.flush()
    kept = unclear = 0
    if not decisions:
        return {"kept": 0, "open": 0}
    starts = [d.start for d in decisions]

    def at(t: float) -> Decision | None:
        i = bisect.bisect_right(starts, t) - 1
        near = [d for d in decisions[max(0, i - 1) : i + 2] if d.start - 0.2 <= t <= d.end + 0.2]
        return min(near, key=lambda d: max(d.start - t, t - d.end, 0.0), default=None)

    def same(a: Decision | None, b: Decision | None) -> bool:
        return (a and (a.speaker, a.role)) == (b and (b.speaker, b.role))

    for seg in db.scalars(select(Segment).where(Segment.source_id == src.id)).all():
        words = seg.words or []
        spans = tr.reliable_words(seg)
        found = [at((float(w["s"]) + float(w["e"])) / 2) for w in words] or [
            at((seg.start_s + seg.end_s) / 2)
        ]
        pieces = [(seg, found[0])]
        if not all(same(f, found[0]) for f in found):
            if spans is None:
                seg.speaker_ambiguous = True
                unclear += 1
                continue
            # von hinten nach vorn teilen: der vordere Teil behält seine Wort- und Textpositionen
            pieces = []
            for k in range(len(found) - 1, 0, -1):
                if not same(found[k - 1], found[k]):
                    right = tr.cut(
                        db, seg, spans[k][0], tr.cut_time(seg, spans[k][0], None), renumber_after=False
                    )
                    pieces.append((right, found[k]))
            pieces.append((seg, found[0]))
        elif not words:
            hi = bisect.bisect_left(starts, seg.end_s)
            near = decisions[max(0, bisect.bisect_right(starts, seg.start_s) - 2) : hi]
            covered = sum(max(0.0, min(d.end, seg.end_s) - max(d.start, seg.start_s)) for d in near)
            if found[0] and covered < 0.6 * (seg.end_s - seg.start_s):
                seg.speaker_ambiguous = True
                unclear += 1
                continue
        for piece, d in pieces:
            if d is None:
                continue
            if d.speaker is not None:
                piece.speaker_id, piece.speaker_manual, piece.speaker_ambiguous = d.speaker[0], True, False
            if d.role is not None:
                piece.role_id, piece.role_manual = d.role[0], True
            kept += 1
    db.flush()
    for ch in db.scalars(select(Segment.chapter_idx).where(Segment.source_id == src.id).distinct()).all():
        tr.renumber(db, src.id, ch)
    db.flush()
    return {"kept": kept, "open": unclear}


def apply_pins(db: Session, src: Source, turns: list[ac.VoiceTurn]) -> int:
    """Bindet Passagen an feststehende Sprecher.

    Maßgeblich ist die frühere Passage, die zeitlich am besten passt (Schnittmenge/Vereinigung). So wird
    ein kurzer Einwurf über einer bestätigten Stimme nicht dieser Stimme zugeschlagen. Einzelne
    Handzuordnungen an sonst ungeprüfte Sprecher gelten nur für sich: Sie bleiben bestehen, ziehen aber
    keine anderen Passagen mit.
    """
    root = roots(db, src.project_id)
    fixed = protected(db, src.project_id)
    old = [
        (t.start_s, t.end_s, root[t.speaker_id], t.manual, root[t.speaker_id] in fixed)
        for t in db.scalars(select(DiarizationTurn).where(DiarizationTurn.source_id == src.id))
        if t.speaker_id in root
    ]
    index = spk.TurnIndex([(a, b, str(i)) for i, (a, b, *_) in enumerate(old)])
    n = 0
    for t in turns:
        covered: dict[str, float] = defaultdict(float)
        fit: dict[str, float] = defaultdict(float)
        kind: dict[str, tuple[bool, bool]] = {}
        for key, sec in index.overlaps(t.start, t.end).items():
            a, b, sid, manual, firm = old[int(key)]
            covered[sid] += sec
            iou = sec / (max(b, t.end) - min(a, t.start))
            if iou > fit[sid]:
                fit[sid], kind[sid] = iou, (manual, firm)
        ok = [s for s in covered if covered[s] >= 0.6 * (t.end - t.start)]
        if ok:
            best = max(ok, key=lambda s: fit[s])
            manual, firm = kind[best]
            if firm:
                t.pin = best
            elif manual:
                t.passive = True
            n += int(firm or manual)
    return n


def store_grouping(
    db: Session,
    src: Source,
    turns: list[ac.VoiceTurn],
    g: ac.Grouping,
    model: str,
    *,
    reopen_empty: bool = False,
) -> dict[str, Any]:
    """Übernimmt eine Gruppierung: bestätigte Sprecher bleiben, wiedererkannte behalten ihre Identität.

    Bewusst leere Passagen bleiben leer, außer ``reopen_empty`` gibt sie ausdrücklich wieder frei.
    """
    from ..evaluation.metrics import best_assignment

    pid = src.project_id
    root = roots(db, pid)
    fixed = protected(db, pid)
    old = db.scalars(select(DiarizationTurn).where(DiarizationTurn.source_id == src.id)).all()
    manual: dict[str, list[Range]] = defaultdict(list)
    prior: list[tuple[float, float, str]] = []
    for t in old:
        if t.speaker_id not in root:
            continue
        r = root[t.speaker_id]
        if t.manual:
            manual[r].append((t.start_s, t.end_s))
        if r not in fixed:
            prior.append((t.start_s, t.end_s, r))

    # Automatisch erkannte Sprecher über ihre Zeitbereiche wiederfinden (Name, Rolle, Farbe bleiben)
    index = spk.TurnIndex(prior)
    names = sorted({p[2] for p in prior})
    free = [k for k, grp in enumerate(g.groups) if grp.pin is None]
    owner: dict[int, str] = {k: grp.pin for k, grp in enumerate(g.groups) if grp.pin}
    if names and free:
        w = np.zeros((len(free), len(names)))
        col = {n: i for i, n in enumerate(names)}
        for i, k in enumerate(free):
            for ti in g.groups[k].turns:
                for sid, sec in index.overlaps(turns[ti].start, turns[ti].end).items():
                    w[i, col[sid]] += sec
        size = [sum(turns[ti].end - turns[ti].start for ti in g.groups[k].turns) for k in free]
        for i, j in best_assignment(w):
            if w[i, j] >= 1.0 and w[i, j] >= 0.3 * size[i]:
                owner[free[i]] = names[j]

    db.execute(delete(DiarizationTurn).where(DiarizationTurn.source_id == src.id))
    db.execute(delete(SpeakerSample).where(SpeakerSample.source_id == src.id))
    for clip in db.scalars(
        select(SpeakerClip).where(
            SpeakerClip.source_id == src.id,
            SpeakerClip.manual.is_(False),
            SpeakerClip.favorite.is_(False),
        )
    ).all():
        storage.resolve(clip.path).unlink(missing_ok=True) if clip.path else None
        db.delete(clip)
    empty: list[Range] = []
    for seg in db.scalars(select(Segment).where(Segment.source_id == src.id)).all():
        if seg.speaker_manual and seg.speaker_id in root:
            seg.speaker_id = root[seg.speaker_id]
            continue
        if seg.speaker_manual and seg.speaker_id is None and not reopen_empty:
            empty.append((seg.start_s, seg.end_s))
            continue
        seg.speaker_id, seg.speaker_manual = None, False
        seg.speaker_overlap, seg.speaker_ambiguous = False, False
    db.flush()

    created = 0
    for k, grp in enumerate(g.groups):
        if k not in owner:
            owner[k] = new_speaker(db, pid, src.id).id
            created += 1
        sid = owner[k]
        db.add_all(
            DiarizationTurn(
                source_id=src.id,
                speaker_id=sid,
                start_s=round(turns[i].start, 3),
                end_s=round(turns[i].end, 3),
                uncertain=g.uncertain[i],
            )
            for i in sorted(grp.turns)
        )
        add_samples(db, pid, src.id, sid, [turns[i] for i in grp.turns if not g.uncertain[i]], model)
    db.flush()
    for sid, ranges in manual.items():
        claim_ranges(db, src.id, sid, ranges)
    claim_ranges(db, src.id, None, empty)
    spk.assign_from_turns(db, src)
    db.flush()

    # Nicht mehr vorkommende automatische Sprecher entfernen, sofern nichts auf sie verweist
    keep = used_ids(db, pid) | set(fixed) | set(owner.values())
    stale = [
        s.id
        for s in db.scalars(select(Speaker).where(Speaker.source_id == src.id, Speaker.manual.is_(False)))
        if s.id not in keep and not s.merged_into_id
    ]
    if stale:
        db.execute(
            delete(SpeakerMatch).where(
                or_(SpeakerMatch.speaker_a_id.in_(stale), SpeakerMatch.speaker_b_id.in_(stale))
            )
        )
        db.execute(delete(Speaker).where(Speaker.id.in_(stale)))
    db.flush()
    voices_found = len({owner[k] for k in range(len(g.groups))} | set(manual))
    return {
        "speakers": voices_found,
        "new": created,
        "removed": len(stale),
        "kept": len(set(owner.values()) & set(names)),
        "pinned": len({grp.pin for grp in g.groups if grp.pin}),
    }


def set_verified(s: Speaker, value: bool) -> None:
    s.verified_at = utcnow() if value else None
