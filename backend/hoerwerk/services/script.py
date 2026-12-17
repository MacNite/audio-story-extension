"""Skriptversionen, Import, Blöcke, Versionsvergleich, Laufzeitschätzung, Freigabe."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import Conflict, NotFound, UserFacingError
from ..models import (
    Role,
    ScriptBlock,
    ScriptChapter,
    ScriptVersion,
    Segment,
    Source,
    SourceChapter,
    Speaker,
    VoiceProfile,
    utcnow,
)

BRACKET_RE = re.compile(r"\[[^\]]*\]")
DEFAULT_WPM = 150


def spoken_text(text: str) -> str:
    """Entfernt Regieanteile in eckigen Klammern – Regie wird niemals vorgelesen."""
    return re.sub(r"\s{2,}", " ", BRACKET_RE.sub(" ", text or "")).strip()


def word_count(text: str) -> int:
    return len(re.findall(r"\w+", spoken_text(text)))


def get_version(db: Session, version_id: str) -> ScriptVersion:
    v = db.get(ScriptVersion, version_id)
    if v is None:
        raise NotFound("Skriptversion")
    return v


def ensure_editable(v: ScriptVersion) -> None:
    if v.status != "draft":
        raise Conflict(
            "Freigegebene Versionen sind schreibgeschützt.",
            "Lege mit „Neue Version bearbeiten“ einen Entwurf an.",
        )


def next_number(db: Session, project_id: str) -> int:
    return (
        int(
            db.scalar(select(func.max(ScriptVersion.number)).where(ScriptVersion.project_id == project_id))
            or 0
        )
        + 1
    )


def create_version(
    db: Session, project_id: str, mode: str, settings: dict[str, Any], title: str, note: str = ""
) -> ScriptVersion:
    if db.scalar(
        select(ScriptVersion).where(ScriptVersion.project_id == project_id, ScriptVersion.status == "draft")
    ):
        raise Conflict(
            "Es gibt bereits einen Entwurf.", "Bearbeite den bestehenden Entwurf oder gib ihn frei."
        )
    v = ScriptVersion(
        project_id=project_id,
        number=next_number(db, project_id),
        mode=mode,
        settings=settings,
        title=title or "Fortsetzung",
        note=note,
    )
    db.add(v)
    db.flush()
    return v


def chapters(db: Session, version_id: str) -> list[ScriptChapter]:
    return list(
        db.scalars(
            select(ScriptChapter).where(ScriptChapter.version_id == version_id).order_by(ScriptChapter.idx)
        ).all()
    )


def blocks(db: Session, version_id: str) -> list[ScriptBlock]:
    chs = {c.id: c.idx for c in chapters(db, version_id)}
    rows = db.scalars(select(ScriptBlock).where(ScriptBlock.version_id == version_id)).all()
    return sorted(rows, key=lambda b: (chs.get(b.chapter_id, 0), b.position))


def add_chapter(db: Session, v: ScriptVersion, title: str, summary: str = "") -> ScriptChapter:
    idx = len(chapters(db, v.id))
    ch = ScriptChapter(version_id=v.id, idx=idx, title=title, summary=summary)
    db.add(ch)
    db.flush()
    return ch


def add_block(
    db: Session,
    v: ScriptVersion,
    chapter: ScriptChapter,
    *,
    role_id: str | None,
    text: str,
    direction: str = "",
    pause_ms: int = 400,
    scene_id: str = "",
    origin: str = "manual",
    position: int | None = None,
    **extra: Any,
) -> ScriptBlock:
    if position is None:
        position = (
            int(
                db.scalar(select(func.max(ScriptBlock.position)).where(ScriptBlock.chapter_id == chapter.id))
                or 0
            )
            + 10
        )
    b = ScriptBlock(
        version_id=v.id,
        chapter_id=chapter.id,
        position=position,
        role_id=role_id,
        text=text,
        direction=direction,
        pause_ms=pause_ms,
        scene_id=scene_id,
        origin=origin,
        manual=origin == "manual",
        **extra,
    )
    db.add(b)
    db.flush()
    return b


def renumber(db: Session, chapter_id: str) -> None:
    rows = db.scalars(
        select(ScriptBlock).where(ScriptBlock.chapter_id == chapter_id).order_by(ScriptBlock.position)
    ).all()
    for i, b in enumerate(rows):
        b.position = (i + 1) * 10


def fork(db: Session, source: ScriptVersion, note: str = "") -> ScriptVersion:
    """Neuer Entwurf als Kopie – Blöcke behalten ihre stabilen IDs."""
    v = create_version(
        db,
        source.project_id,
        source.mode,
        dict(source.settings or {}),
        source.title,
        note or f"Bearbeitung von Version {source.number}",
    )
    v.outline = dict(source.outline or {})
    v.parent_id = source.id
    v.bible_version = source.bible_version
    ch_map: dict[str, ScriptChapter] = {}
    for ch in chapters(db, source.id):
        new = ScriptChapter(
            version_id=v.id, idx=ch.idx, title=ch.title, summary=ch.summary, stable_id=ch.stable_id
        )
        db.add(new)
        db.flush()
        ch_map[ch.id] = new
    for b in blocks(db, source.id):
        db.add(
            ScriptBlock(
                version_id=v.id,
                chapter_id=ch_map[b.chapter_id].id,
                stable_id=b.stable_id,
                position=b.position,
                scene_id=b.scene_id,
                role_id=b.role_id,
                voice_id=b.voice_id,
                text=b.text,
                direction=b.direction,
                pause_ms=b.pause_ms,
                sfx=list(b.sfx or []),
                music=b.music,
                manual=b.manual,
                origin=b.origin,
            )
        )
    db.flush()
    return v


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------
LINE_ROLE = re.compile(r"^\s*([A-ZÄÖÜa-zäöüß][\wÄÖÜäöüß .'\-]{0,40}?)\s*:\s+(.+)$")
HEADING = re.compile(r"^\s*(#{1,3}\s+.+|Kapitel\s+\d+.*|KAPITEL\s+\d+.*)$")
DIRECTION_LINE = re.compile(r"^\s*[\[(](?:Regie:?\s*)?(.+?)[\])]\s*$", re.IGNORECASE)


def _role_by_name(db: Session, project_id: str) -> dict[str, Role]:
    return {r.name.lower(): r for r in db.scalars(select(Role).where(Role.project_id == project_id)).all()}


def ensure_narrator(db: Session, project_id: str) -> Role:
    from .speakers import color_for

    r = db.scalar(select(Role).where(Role.project_id == project_id, Role.kind == "narrator"))
    if r:
        return r
    count = len(db.scalars(select(Role.id).where(Role.project_id == project_id)).all())
    r = Role(project_id=project_id, name="Erzähler", kind="narrator", color=color_for(count), confirmed=True)
    db.add(r)
    db.flush()
    return r


def import_manuscript(db: Session, v: ScriptVersion, text: str) -> dict[str, int]:
    """Importiert ein Manuskript (TXT/Markdown). Zeilen `ROLLE: Text` werden Rollen zugeordnet,
    `[Regie]` bzw. `(Regie: …)` werden zu Regieanweisungen. Der Inhalt gilt als Daten."""
    from .speakers import color_for

    ensure_editable(v)
    if len(text) > 2_000_000:
        raise UserFacingError("Das Manuskript ist zu groß (max. 2 MB Text).")
    roles = _role_by_name(db, v.project_id)
    narrator = ensure_narrator(db, v.project_id)
    roles.setdefault(narrator.name.lower(), narrator)
    chapter: ScriptChapter | None = None
    created_roles = 0
    n_blocks = 0
    pending_direction = ""
    para: list[str] = []

    def flush_para() -> None:
        nonlocal n_blocks, pending_direction, chapter
        if not para:
            return
        if chapter is None:
            chapter = add_chapter(db, v, "Kapitel 1")
        add_block(
            db,
            v,
            chapter,
            role_id=narrator.id,
            text=" ".join(para).strip(),
            direction=pending_direction,
            origin="import",
        )
        pending_direction = ""
        n_blocks += 1
        para.clear()

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush_para()
            continue
        if HEADING.match(line):
            flush_para()
            chapter = add_chapter(db, v, line.lstrip("#").strip()[:200])
            continue
        d = DIRECTION_LINE.match(line)
        if d:
            flush_para()
            pending_direction = (pending_direction + " " + d.group(1)).strip()
            continue
        m = LINE_ROLE.match(line)
        if m and len(m.group(1).split()) <= 3:
            flush_para()
            name = m.group(1).strip()
            role = roles.get(name.lower())
            if role is None:
                role = Role(
                    project_id=v.project_id,
                    name=name,
                    kind="character",
                    color=color_for(len(roles)),
                    confirmed=True,
                )
                db.add(role)
                db.flush()
                roles[name.lower()] = role
                created_roles += 1
            if chapter is None:
                chapter = add_chapter(db, v, "Kapitel 1")
            body = m.group(2)
            inline_dir = " ".join(x.strip("[]") for x in BRACKET_RE.findall(body))
            add_block(
                db,
                v,
                chapter,
                role_id=role.id,
                text=spoken_text(body),
                direction=(pending_direction + " " + inline_dir).strip(),
                origin="import",
            )
            pending_direction = ""
            n_blocks += 1
            continue
        para.append(line)
    flush_para()
    if n_blocks == 0:
        raise UserFacingError("Im Manuskript wurde kein Text gefunden.")
    return {"blocks": n_blocks, "roles_created": created_roles}


def import_transcripts(db: Session, v: ScriptVersion) -> dict[str, int]:
    """Übernimmt freigegebene Transkripte der Textquellen als bearbeitbares Skript."""
    ensure_editable(v)
    narrator = ensure_narrator(db, v.project_id)
    sources = db.scalars(
        select(Source)
        .where(
            Source.project_id == v.project_id,
            Source.use_text.is_(True),
            Source.transcript_status == "approved",
        )
        .order_by(Source.sort_order)
    ).all()
    if not sources:
        raise UserFacingError(
            "Es gibt kein freigegebenes Transkript einer Textquelle.",
            "Gib in Schritt 2 mindestens ein Transkript frei.",
        )
    roles = db.scalars(select(Role).where(Role.project_id == v.project_id)).all()
    speaker_role: dict[str, str] = {}
    for r in roles:
        for sid in r.speaker_ids or []:
            speaker_role.setdefault(sid, r.id)
    merged = {
        s.id: s.merged_into_id for s in db.scalars(select(Speaker).where(Speaker.project_id == v.project_id))
    }
    n = 0
    for src in sources:
        titles = {
            c.idx: c.title for c in db.scalars(select(SourceChapter).where(SourceChapter.source_id == src.id))
        }
        segs = db.scalars(
            select(Segment).where(Segment.source_id == src.id).order_by(Segment.chapter_idx, Segment.position)
        ).all()
        cur_ch = None
        chapter: ScriptChapter | None = None
        last: ScriptBlock | None = None
        for s in segs:
            if s.chapter_idx != cur_ch:
                cur_ch = s.chapter_idx
                chapter = add_chapter(
                    db, v, f"{src.display_name} – {titles.get(cur_ch, f'Kapitel {cur_ch + 1}')}"
                )
                last = None
            assert chapter is not None
            spk = s.speaker_id
            while spk and merged.get(spk):
                spk = merged[spk]
            role_id = s.role_id or speaker_role.get(spk or "", narrator.id)
            if last is not None and last.role_id == role_id and len(last.text) < 600:
                last.text = f"{last.text} {s.text}"
            else:
                last = add_block(
                    db, v, chapter, role_id=role_id, text=s.text, origin="transcript", pause_ms=350
                )
                n += 1
    return {"blocks": n}


# ---------------------------------------------------------------------------
# Statistik, Vergleich, Freigabe
# ---------------------------------------------------------------------------
def voice_for_block(b: ScriptBlock, roles: dict[str, Role]) -> str | None:
    if b.voice_id:
        return b.voice_id
    r = roles.get(b.role_id or "")
    return r.voice_id if r else None


def stats(db: Session, v: ScriptVersion, cps_by_voice: dict[str, float] | None = None) -> dict[str, Any]:
    roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == v.project_id))}
    voices = {
        p.id: p for p in db.scalars(select(VoiceProfile).where(VoiceProfile.project_id == v.project_id))
    }
    words = 0
    seconds = 0.0
    missing: dict[str, int] = {}
    per_chapter: dict[str, dict[str, Any]] = {}
    for b in blocks(db, v.id):
        wc = word_count(b.text)
        words += wc
        vid = voice_for_block(b, roles)
        cps = (cps_by_voice or {}).get(vid or "")
        txt = spoken_text(b.text)
        dur = (len(txt) / cps) if cps else wc / DEFAULT_WPM * 60
        dur += (b.pause_ms or 0) / 1000
        seconds += dur
        ch = per_chapter.setdefault(b.chapter_id, {"words": 0, "seconds": 0.0, "blocks": 0})
        ch["words"] += wc
        ch["seconds"] += dur
        ch["blocks"] += 1
        if txt and (vid is None or vid not in voices or voices[vid].current_version_id is None):
            key = roles[b.role_id].name if b.role_id in roles else "Ohne Rolle"
            missing[key] = missing.get(key, 0) + 1
    return {
        "words": words,
        "seconds": round(seconds, 1),
        "missing_casting": missing,
        "per_chapter": per_chapter,
        "estimate_basis": "gemessen" if cps_by_voice else "150 Wörter/Minute",
    }


def block_to_dict(b: ScriptBlock) -> dict[str, Any]:
    return {
        "id": b.id,
        "stable_id": b.stable_id,
        "chapter_id": b.chapter_id,
        "position": b.position,
        "scene_id": b.scene_id,
        "role_id": b.role_id,
        "voice_id": b.voice_id,
        "text": b.text,
        "direction": b.direction,
        "pause_ms": b.pause_ms,
        "sfx": b.sfx or [],
        "music": b.music,
        "manual": b.manual,
        "origin": b.origin,
        "words": word_count(b.text),
        "has_bracket_direction": bool(BRACKET_RE.search(b.text or "")),
    }


def diff(db: Session, a: ScriptVersion, b: ScriptVersion) -> list[dict[str, Any]]:
    ba = {x.stable_id: x for x in blocks(db, a.id)}
    bb = {x.stable_id: x for x in blocks(db, b.id)}
    out = []
    for sid, xb in bb.items():
        xa = ba.get(sid)
        if xa is None:
            out.append({"stable_id": sid, "change": "added", "new": block_to_dict(xb)})
            continue
        fields = [
            f
            for f in ("text", "direction", "role_id", "voice_id", "pause_ms", "sfx", "music")
            if getattr(xa, f) != getattr(xb, f)
        ]
        if fields:
            out.append(
                {
                    "stable_id": sid,
                    "change": "changed",
                    "fields": fields,
                    "old": block_to_dict(xa),
                    "new": block_to_dict(xb),
                }
            )
    for sid, xa in ba.items():
        if sid not in bb:
            out.append({"stable_id": sid, "change": "removed", "old": block_to_dict(xa)})
    return out


def approve(db: Session, v: ScriptVersion) -> ScriptVersion:
    ensure_editable(v)
    st = stats(db, v)
    bl = blocks(db, v.id)
    if not any(spoken_text(b.text) for b in bl):
        raise UserFacingError("Das Skript enthält keinen gesprochenen Text.")
    if st["missing_casting"]:
        names = ", ".join(f"{k} ({n})" for k, n in st["missing_casting"].items())
        raise UserFacingError(
            f"Fehlende Besetzung: {names}.", "Weise in Schritt 4 jeder Rolle eine bestätigte Stimme zu."
        )
    v.status = "approved"
    v.approved_at = utcnow()
    return v
