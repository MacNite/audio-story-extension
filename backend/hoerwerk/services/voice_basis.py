"""Stimmgrundlage aus Schritt 3: Welche Original-Hörproben gehören zu einer Rolle, und was folgt daraus?

* Hat eine Rolle zugeordnete Hörproben, entsteht ihre Stimme verbindlich aus einer davon (Referenzstimme).
  Das gilt für jede neue Stimmerzeugung – auch Sammelaktionen und direkte API-Aufrufe. Ungültige Proben,
  fehlende Berechtigung oder eine fehlende Engine führen zu einer Meldung, nie zu einer Ersatzstimme.
* Bereits bestätigte Altstimmen bleiben nutzbar; ein Wechsel ist eine bewusste Entscheidung.
* Verglichen wird immer die aktuelle Person (Zusammenführungen aufgelöst), nie der Name.
* Vorauswahl ist deterministisch: gültiger Favorit, dann Qualitätswert, dann ID. Sie ist keine Freigabe.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import storage
from ..errors import Conflict
from ..models import Role, Source, Speaker, SpeakerClip, VoiceProfile, VoiceVersion
from .purpose import source_allows

MIN_CLIP_S, MAX_CLIP_S = 1.0, 30.0
NO_CLIP = "Keine geeignete Hörprobe – bitte in Schritt 3 zuordnen/erstellen"


class ReferenceRequired(Conflict):
    """Für diese Rolle ist eine Referenzstimme aus ihrer Hörprobe verbindlich."""

    kind = "reference_required"


class ReferenceMismatch(Conflict):
    """Die Referenz stammt nicht von einem Sprecher, der der Rolle zugeordnet ist."""

    kind = "reference_mismatch"


def _file_exists(rel: str | None) -> bool:
    if not rel:
        return False
    try:
        return storage.resolve(rel).is_file()
    except Exception:  # Pfad außerhalb des Datenverzeichnisses o. Ä.
        return False


def clip_problem(clip: SpeakerClip, src: Source | None) -> str | None:
    """Warum eine Hörprobe nicht als Referenz taugt (None = geeignet)."""
    if src is None or src.rights_confirmed_at is None:
        return "Nutzungsrechte der Quelle nicht bestätigt"
    if not source_allows(src, "voice"):
        return "Quelle ist nicht für Stimmen freigegeben (Schritt 1)"
    if not _file_exists(clip.path):
        return "Audiodatei der Hörprobe fehlt"
    if not (clip.ref_text or "").strip():
        return "Referenztext fehlt"
    if not MIN_CLIP_S <= clip.end_s - clip.start_s <= MAX_CLIP_S + 0.05:
        return "Dauer außerhalb von 1 bis 30 Sekunden"
    return None


@dataclass
class Index:
    """Sprecher, Quellen und Hörproben eines Projekts – einmal geladen, für viele Rollen genutzt."""

    speakers: dict[str, Speaker]
    sources: dict[str, Source]
    clips: list[SpeakerClip]

    @classmethod
    def load(cls, db: Session, project_id: str) -> Index:
        return cls(
            {s.id: s for s in db.scalars(select(Speaker).where(Speaker.project_id == project_id))},
            {s.id: s for s in db.scalars(select(Source).where(Source.project_id == project_id))},
            list(
                db.scalars(
                    select(SpeakerClip)
                    .join(Source, Source.id == SpeakerClip.source_id)
                    .where(Source.project_id == project_id)
                )
            ),
        )

    def root(self, speaker_id: str | None) -> str | None:
        """Aktuelle Person hinter einer Sprecher-ID; unbekannte (gelöschte, fremde) IDs → None."""
        seen: set[str] = set()
        sid = speaker_id
        while sid in self.speakers and sid not in seen:
            seen.add(sid)
            nxt = self.speakers[sid].merged_into_id
            if not nxt:
                return sid
            sid = nxt
        return None

    def role_roots(self, role: Role) -> set[str]:
        return {r for sid in role.speaker_ids or [] if (r := self.root(sid))}

    def role_clips(self, role: Role) -> list[SpeakerClip]:
        """Zugeordnete Hörproben in Empfehlungsreihenfolge."""
        roots = self.role_roots(role)
        mine = [c for c in self.clips if self.root(c.speaker_id) in roots] if roots else []
        return sorted(mine, key=lambda c: (not c.favorite, -c.score, c.id))

    def suggested(self, role: Role) -> SpeakerClip | None:
        return next(
            (c for c in self.role_clips(role) if clip_problem(c, self.sources.get(c.source_id)) is None), None
        )

    def speaker_name(self, speaker_id: str | None) -> str:
        sp = self.speakers.get(self.root(speaker_id) or "")
        return sp.name if sp else ""


def reference_required(db: Session, role: Role | None, index: Index | None = None) -> bool:
    """Auch ungeeignete Hörproben zählen: Dann wird der Mangel gemeldet, nicht umgangen."""
    if role is None or not role.speaker_ids:
        return False
    return bool((index or Index.load(db, role.project_id)).role_clips(role))


def voice_roles(db: Session, voice: VoiceProfile) -> list[Role]:
    """Rollen, die eine Stimme verwenden – sonst die Rolle, für die sie angelegt wurde."""
    rows = list(db.scalars(select(Role).where(Role.voice_id == voice.id).order_by(Role.created_at)))
    if not rows and voice.role_id:
        r = db.get(Role, voice.role_id)
        rows = [r] if r is not None and r.project_id == voice.project_id else []
    return rows


def _required_error(role: Role) -> ReferenceRequired:
    return ReferenceRequired(
        f"Für „{role.name}“ gibt es Hörproben aus Schritt 3 – die Stimme muss daraus entstehen.",
        "Wähle „Referenzstimme aus Hörprobe (Schritt 3)“. Eine Design- oder Standardstimme ist nur für "
        "Rollen ohne zugeordnete Hörprobe möglich.",
    )


def ensure_kind_allowed(db: Session, role: Role | None, kind: str) -> None:
    if kind != "reference" and role is not None and reference_required(db, role):
        raise _required_error(role)


def ensure_generation_allowed(db: Session, voice: VoiceProfile) -> None:
    """Neue Varianten/Versionen einer Design- oder Standardstimme."""
    if voice.kind == "reference":
        return
    for r in voice_roles(db, voice):
        ensure_kind_allowed(db, r, voice.kind)


def origin_role_problem(
    db: Session, voice: VoiceProfile, origin: dict[str, Any] | None, roles: list[Role] | None = None
) -> str | None:
    """Passt die gespeicherte Herkunft zu jeder Rolle, die diese Stimme verwendet?"""
    if (origin or {}).get("type") != "reference":
        return None
    using = voice_roles(db, voice) if roles is None else roles
    if not using:
        return None
    index = Index.load(db, voice.project_id)
    person = index.root((origin or {}).get("speaker_id"))
    wrong = [r for r in using if person is None or person not in index.role_roots(r)]
    if not wrong:
        return None
    names = ", ".join(f"„{r.name}“" for r in wrong)
    if len(using) > 1:
        return f"Die Referenz gehört nicht zu {names}. Lege dafür eine eigene Stimme an."
    return f"Die Referenz stammt von einem Sprecher, der {names} nicht (mehr) zugeordnet ist."


def ensure_origin_fits(db: Session, voice: VoiceProfile, origin: dict[str, Any] | None) -> None:
    problem = origin_role_problem(db, voice, origin)
    if problem:
        raise ReferenceMismatch(
            problem, "Wähle eine Hörprobe der Rolle oder passe die Zuordnung in Schritt 3 an."
        )


def ensure_new_use(db: Session, voice: VoiceProfile, version: VoiceVersion) -> None:
    """Vor Test und Bestätigung einer noch nicht bestätigten Version. Bestätigte bleiben unangetastet."""
    if version.confirmed_at is None:
        ensure_generation_allowed(db, voice)
        ensure_origin_fits(db, voice, version.origin)


def ensure_role_voice(db: Session, role: Role, voice: VoiceProfile) -> None:
    """Zuweisung einer vorhandenen Stimme an eine Rolle (auch als Ausnahme eines Textblocks)."""
    ensure_kind_allowed(db, role, voice.kind)
    cur = db.get(VoiceVersion, voice.current_version_id) if voice.current_version_id else None
    if voice.kind != "reference" or cur is None:
        return
    problem = origin_role_problem(db, voice, cur.origin, [role])
    if problem:
        raise ReferenceMismatch(problem, "Lege für diese Rolle eine eigene Referenzstimme an.")


# ---------------------------------------------------------------------------
# Anzeige
# ---------------------------------------------------------------------------
def version_basis(db: Session, voice: VoiceProfile, vv: VoiceVersion, index: Index) -> dict[str, Any]:
    """Tatsächliche Grundlage einer Version und ob sie noch dem Stand von Schritt 3 entspricht."""
    o = vv.origin or {}
    if o.get("type") != "reference":
        return {"status": "none", "messages": [], "speaker_name": "", "source_name": ""}
    src = index.sources.get(str(o.get("source_id") or ""))
    clip = next((c for c in index.clips if c.id == o.get("clip_id")), None)
    status, messages = "current", []
    if clip is None:
        status = "clip_deleted"
        messages.append(
            "Die Hörprobe wurde in Schritt 3 gelöscht; die gespeicherte Referenz bleibt erhalten."
        )
    elif abs(clip.start_s - float(o.get("start") or 0)) > 0.005 or (
        abs(clip.end_s - float(o.get("end") or 0)) > 0.005
    ):
        status = "clip_changed"
        messages.append(
            "Die Hörprobe wurde seither neu zugeschnitten; diese Version nutzt den alten Schnitt."
        )
    problem = origin_role_problem(db, voice, o)
    if problem:
        status = "speaker_mismatch"
        messages.insert(0, problem)
    if src is None or not source_allows(src, "voice"):
        status = "source_blocked"
        messages.insert(0, "Die Quelle ist nicht (mehr) als Stimmquelle freigegeben.")
    return {
        "status": status,
        "messages": messages,
        "speaker_name": index.speaker_name(o.get("speaker_id")) or str(o.get("speaker_name") or ""),
        "source_name": src.display_name if src else str(o.get("source_name") or ""),
    }


def role_basis(db: Session, project_id: str) -> dict[str, dict[str, Any]]:
    index = Index.load(db, project_id)
    out: dict[str, dict[str, Any]] = {}
    for r in db.scalars(select(Role).where(Role.project_id == project_id)):
        clips = index.role_clips(r)
        best = index.suggested(r)
        out[r.id] = {
            "required": bool(clips),
            "suggested_clip_id": best.id if best else None,
            "message": NO_CLIP if best is None else None,
            "clips": [
                {
                    "id": c.id,
                    "speaker_id": index.root(c.speaker_id),
                    "speaker_name": index.speaker_name(c.speaker_id),
                    "source_id": c.source_id,
                    "source_name": s.display_name if (s := index.sources.get(c.source_id)) else "",
                    "start": c.start_s,
                    "end": c.end_s,
                    "duration": round(c.end_s - c.start_s, 2),
                    "ref_text": c.ref_text,
                    "score": round(c.score, 3),
                    "favorite": c.favorite,
                    "warnings": c.warnings or [],
                    "problem": clip_problem(c, index.sources.get(c.source_id)),
                }
                for c in clips
            ],
        }
    return out
