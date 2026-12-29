"""Eingaben der Text-KI-Aufgaben mit neutralen IDs, Quellenständen, Freigabefassung und Sperrliste.

Für jede Anfrage gilt: keine echten Dateinamen, Anzeigenamen, Segment-IDs oder Pfade – stattdessen neutrale
Bezüge (``S1`` für Textproben, ``Q1-K2`` für Quelle 1, Kapitel 2). Die Zuordnung bleibt lokal.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import UserFacingError
from ..models import (
    Segment,
    SeriesBible,
    Source,
    SourceChapter,
    Speaker,
    SpeakerClip,
    TextAIReleaseText,
    VoiceProfile,
    VoiceVersion,
)
from ..services import role_evidence, source_context, writing
from ..services.purpose import source_allows
from . import secrets as sec
from .privacy import PayloadGuard


def text_sources(db: Session, project_id: str, *, require_approved: bool) -> list[Source]:
    """Quellen, deren Text verwendet werden darf (Projekt, Rechte, Textzweck, ggf. Transkriptfreigabe)."""
    out = []
    for s in db.scalars(
        select(Source).where(Source.project_id == project_id).order_by(Source.sort_order)
    ).all():
        if not source_allows(s, "text"):
            continue
        if require_approved and s.transcript_status != "approved":
            continue
        out.append(s)
    return out


def sources_fp(sources: list[Source], mode: str = source_context.SEPARATE) -> str:
    """Quellenstand für Pläne und Freigaben – mit Quellenart und Reihenfolge (sie prägen den Textkontext)."""
    return writing.fingerprint(
        [
            mode,
            [
                (
                    s.id,
                    s.transcript_rev,
                    bool(s.use_text),
                    s.rights_confirmed_at.isoformat() if s.rights_confirmed_at else "",
                )
                for s in sources
            ],
        ]
    )


def neutral_refs(db: Session, project_id: str) -> dict[str, str]:
    """Quelle → „Q1“, „Q2“ … in stabiler Reihenfolge."""
    srcs = db.scalars(
        select(Source).where(Source.project_id == project_id).order_by(Source.sort_order, Source.created_at)
    ).all()
    return {s.id: f"Q{i + 1}" for i, s in enumerate(srcs)}


# ---------------------------------------------------------------------------
# Rollenvorschläge
# ---------------------------------------------------------------------------
@dataclass
class RolesInput:
    payload: list[dict[str, Any]]
    label_map: dict[str, str]  # Sprecherlabel → Speaker-ID
    seg_map: dict[str, str]  # neutrale Probe-ID → Segment-ID
    sources: list[Source]
    lines: dict[str, role_evidence.Line] = field(default_factory=dict)  # Probe-ID → Textstelle


def _near(order: list[Segment], k: int, ids: list[str], step: int) -> str:
    """Nachbarzeile eines anderen Sprechers im selben Kapitel (sonst leer)."""
    j = k + step
    if not 0 <= j < len(order) or order[j].chapter_idx != order[k].chapter_idx or order[j].speaker_id in ids:
        return ""
    return order[j].text


def roles_input(db: Session, project_id: str, *, external: bool) -> RolesInput:
    speakers = db.scalars(
        select(Speaker).where(Speaker.project_id == project_id, Speaker.merged_into_id.is_(None))
    ).all()
    if not speakers:
        raise UserFacingError(
            "Es sind noch keine Sprecher zugeordnet.",
            "Ordne sie in Schritt 3 zu – von Hand oder automatisch.",
        )
    # Extern nur aus freigegebenen Transkripten (Datenumfang „genehmigte Transkriptausschnitte“)
    srcs = text_sources(db, project_id, require_approved=external)
    text_ids = {s.id for s in srcs}
    merged: dict[str, list[str]] = defaultdict(list)
    for sp in db.scalars(
        select(Speaker).where(Speaker.project_id == project_id, Speaker.merged_into_id.is_not(None))
    ):
        merged[sp.merged_into_id or ""].append(sp.id)
    payload: list[dict[str, Any]] = []
    label_map: dict[str, str] = {}
    seg_map: dict[str, str] = {}
    line_map: dict[str, role_evidence.Line] = {}
    n = 0
    grouped: dict[str, list[Segment]] = defaultdict(list)
    for seg in db.scalars(
        select(Segment)
        .where(Segment.source_id.in_(text_ids or {""}))
        .order_by(Segment.source_id, Segment.chapter_idx, Segment.position)
    ):
        grouped[seg.source_id].append(seg)
    by_source = [grouped[s.id] for s in srcs if s.id in grouped]  # Erzählreihenfolge aus Schritt 1
    for i, sp in enumerate(speakers):
        label = f"P{i + 1}"
        # zusammengeführte Sprecher (auch aus anderen Büchern) gelten mit – aber nur aus erlaubten Quellen
        ids = [sp.id, *merged.get(sp.id, [])]
        lines = [
            role_evidence.Line(order[k].id, order[k].text, _near(order, k, ids, -1), _near(order, k, ids, 1))
            for order in by_source
            for k, seg in enumerate(order)
            if seg.speaker_id in ids
        ]
        if not lines:
            continue
        label_map[label] = sp.id
        samples = []
        for line in role_evidence.select(lines):
            n += 1
            sid = f"S{n}"
            seg_map[sid] = line.id
            line_map[sid] = line
            # Nachbarzeilen stammen aus derselben (erlaubten) Quelle
            samples.append(
                {"segment_id": sid, "text": line.text, "context": line.before, "after": line.after}
            )
        payload.append({"label": label, "name": f"Sprecher {i + 1}", "samples": samples})
    if not payload:
        raise UserFacingError(
            "Keine Textquelle mit erkannten Sprechern vorhanden.",
            "Markiere in Schritt 1 mindestens eine Quelle als Textquelle (mit bestätigten Rechten)"
            + (" und gib ihr Transkript frei." if external else "."),
        )
    return RolesInput(payload, label_map, seg_map, srcs, line_map)


# ---------------------------------------------------------------------------
# Serienbibel
# ---------------------------------------------------------------------------
@dataclass
class BibleInput:
    items: list[dict[str, Any]] = field(default_factory=list)
    fingerprint: str = ""
    sources: list[Source] = field(default_factory=list)
    works: writing.WorkContext = field(default_factory=writing.WorkContext)


def bible_input(db: Session, project_id: str) -> BibleInput:
    """Kapitel der freigegebenen Textquellen in Erzählreihenfolge, mit Werk- und Kapitelkontext.

    ``label`` ordnet die Notiz beim Zusammenführen ein, ``context`` dem Modell das einzelne Kapitel. Beide
    enthalten nur neutrale Angaben (Werk 1, Kapitel 3), nie Datei- oder Anzeigenamen.
    """
    sources = text_sources(db, project_id, require_approved=True)
    refs = neutral_refs(db, project_id)
    mode = source_context.source_mode(db, project_id)
    same_book = mode == source_context.SAME_BOOK
    items: list[dict[str, Any]] = []
    for work, src in enumerate(sources, start=1):
        titles = {
            c.idx: c.title for c in db.scalars(select(SourceChapter).where(SourceChapter.source_id == src.id))
        }
        segs = db.scalars(
            select(Segment).where(Segment.source_id == src.id).order_by(Segment.chapter_idx, Segment.position)
        ).all()
        by: dict[int, list[str]] = defaultdict(list)
        for sg in segs:
            by[sg.chapter_idx].append(sg.text)
        for idx, texts in sorted(by.items()):
            items.append(
                {
                    "source_id": src.id,
                    "source": src.display_name,  # nur für die lokale Fortschrittsanzeige
                    "chapter_idx": idx,
                    "title": titles.get(idx, f"Kapitel {idx + 1}"),
                    "ref": f"{refs[src.id]}-K{idx + 1}",
                    "text": " ".join(texts),
                    "label": "" if len(sources) == 1 else f"Werk {work}, Kapitel {idx + 1}",
                    "context": "",
                }
            )
    if same_book:
        # Ein Werk: Dateien und ihre internen Kapitel zählen gemeinsam fortlaufend
        for n, it in enumerate(items, start=1):
            it["label"] = f"Werk 1, Kapitel {n} von {len(items)}"
            it["context"] = f"fortlaufendes Kapitel {n} von {len(items)} desselben Hörbuchs"
    works = writing.WorkContext(same_book, 1 if same_book else len(sources))
    return BibleInput(items, source_context.context_fingerprint(mode, sources), list(sources), works)


def neutral_notes(content: dict[str, Any], ref: str) -> dict[str, Any]:
    """Explizite Feldauswahl für externe Verarbeitung: Quellenbezüge werden neutralisiert."""
    out = writing.ChapterNotes.model_validate(content).model_dump()
    for key in ("events", "open_threads"):
        for e in out.get(key) or []:
            e["source_ref"] = ref
    return out


# ---------------------------------------------------------------------------
# Freigabefassung der Serienbibel (für Planen/Schreiben)
# ---------------------------------------------------------------------------
BIBLE_FIELDS = ("premise", "setting", "tone", "characters", "relationships", "events", "open_threads")


def derived_release_bible(bible: SeriesBible) -> dict[str, Any]:
    content = {k: v for k, v in dict(bible.content or {}).items() if k in BIBLE_FIELDS}
    valid_refs = {"", "zusammengefasst"}
    for key in ("events", "open_threads"):
        for e in content.get(key) or []:
            ref = str(e.get("source_ref") or "")
            # Nur neutrale Bezüge (Q1-K2) bleiben; Altbestand mit Anzeigenamen wird geleert
            if not (ref in valid_refs or (ref.startswith("Q") and "-K" in ref and len(ref) <= 12)):
                e["source_ref"] = ""
    return content


@dataclass
class ReleaseBible:
    content: dict[str, Any]
    edited: bool
    stale: bool
    needs_review: bool
    basis_version: int


def release_bible(db: Session, project_id: str) -> ReleaseBible | None:
    bible = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    if bible is None or not bible.content:
        return None
    row = db.scalar(
        select(TextAIReleaseText).where(
            TextAIReleaseText.project_id == project_id, TextAIReleaseText.kind == "bible"
        )
    )
    legacy = bool((bible.provenance or {}).get("legacy"))
    if row is not None:
        stale = row.basis_version != bible.version
        return ReleaseBible(dict(row.content), True, stale, stale, row.basis_version)
    # Ohne bearbeitete Fassung: abgeleitet; Altbestand unbekannter Herkunft muss vor externer
    # Nutzung geprüft werden
    return ReleaseBible(derived_release_bible(bible), False, False, legacy, bible.version)


# ---------------------------------------------------------------------------
# Sperrliste für die Prüfung des serialisierten Inhalts
# ---------------------------------------------------------------------------
def build_guard(db: Session, project_id: str, *, level: int, auth_key: str | None) -> PayloadGuard:
    """level 1 = nur Zusammenfassungen/Vorgaben, 2 = auch genehmigte Transkriptausschnitte."""
    g = PayloadGuard(auth_key=auth_key)
    for src in db.scalars(select(Source).where(Source.project_id == project_id)).all():
        g.add_term(src.original_filename, "dateiname")
        g.add_term(src.original_filename.rsplit(".", 1)[0], "dateiname")  # auch ohne Endung
        g.add_term(src.stored_path, "pfad")
        if src.analysis_path:
            g.add_term(src.analysis_path, "pfad")
        if not src.use_text:
            cat = "nur_stimme"
        elif src.rights_confirmed_at is None or (level >= 2 and src.transcript_status != "approved"):
            cat = "ohne_rechte"
        elif level < 2:
            cat = "transkript"
        else:
            continue
        for (text,) in db.execute(select(Segment.text).where(Segment.source_id == src.id)):
            g.add_text(text, cat)
    voice_only = {
        s.id
        for s in db.scalars(select(Source).where(Source.project_id == project_id, Source.use_text.is_(False)))
    }
    for clip in db.scalars(
        select(SpeakerClip)
        .join(Source, Source.id == SpeakerClip.source_id)
        .where(Source.project_id == project_id)
    ):
        if level < 2 or clip.source_id in voice_only:
            g.add_text(clip.ref_text, "referenztext")
    for (ref_text,) in db.execute(
        select(VoiceVersion.ref_text)
        .join(VoiceProfile, VoiceProfile.id == VoiceVersion.voice_id)
        .where(VoiceProfile.project_id == project_id)
    ):
        if level < 2:
            g.add_text(ref_text, "referenztext")
    for slot in sec.available_slots():
        v = sec.read_slot(slot.name)
        if v and v != auth_key:
            g.secrets.append(v)
    return g


def preview_text(system: str, user: str, limit: int = 6000) -> str:
    txt = f"[Anweisung]\n{system}\n\n[Inhalt]\n{user}"
    return txt if len(txt) <= limit else txt[:limit] + f"\n… ({len(txt) - limit} weitere Zeichen)"


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)
