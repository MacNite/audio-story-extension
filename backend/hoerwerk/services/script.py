"""Skriptversionen, Import, Blöcke, Versionsvergleich, Laufzeitschätzung, Freigabe."""

from __future__ import annotations

import hashlib
import json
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
    SeriesBible,
    Source,
    SourceChapter,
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


def get_version(db: Session, version_id: str, lock: bool = False) -> ScriptVersion:
    """Lädt eine Fassung; ``lock`` sperrt die Zeile bis zum Commit (Freigabe vs. späte Schreibvorgänge)."""
    if lock:
        v = db.get(ScriptVersion, version_id, with_for_update=True, populate_existing=True)
    else:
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
    set_order(ordered_blocks(db, chapter_id))


def ordered_blocks(db: Session, chapter_id: str) -> list[ScriptBlock]:
    return list(
        db.scalars(
            select(ScriptBlock)
            .where(ScriptBlock.chapter_id == chapter_id)
            .order_by(ScriptBlock.position, ScriptBlock.id)
        ).all()
    )


def set_order(rows: list[ScriptBlock]) -> None:
    """Schreibt die gewünschte Reihenfolge fest (statt sie über Zwischenpositionen zu erraten)."""
    for i, b in enumerate(rows):
        b.position = (i + 1) * 10


def replace_scene(
    db: Session, chapter_id: str, scene_id: str, new_rows: list[ScriptBlock]
) -> list[ScriptBlock]:
    """Ersetzt eine Szene als zusammenhängenden Abschnitt und liefert die neue Kapitelreihenfolge.

    Die Neufassung steht dort, wo die Szene bisher begann. Manuell geschützte Blöcke der Szene bleiben
    erhalten und behalten ihre relative Lage innerhalb der Szene (proportional zur neuen Länge).
    Nicht geschützte alte Blöcke sind im Ergebnis nicht enthalten – der Aufrufer löscht sie.
    """
    rows = ordered_blocks(db, chapter_id)  # vor dem Hinzufügen der neuen Blöcke abfragen
    for r in new_rows:
        db.add(r)
    old_scene = [b for b in rows if b.scene_id == scene_id]
    first = next((i for i, b in enumerate(rows) if b.scene_id == scene_id), len(rows))
    n_old = max(1, len(old_scene))
    # Zielindex je geschütztem Block innerhalb der Neufassung (relative Lage bleibt erhalten)
    pinned = [(round(rel / n_old * len(new_rows)), b) for rel, b in enumerate(old_scene) if b.manual]
    merged: list[ScriptBlock] = []
    k = 0
    for j, nb in enumerate(new_rows):
        while k < len(pinned) and pinned[k][0] <= j:
            merged.append(pinned[k][1])
            k += 1
        merged.append(nb)
    merged += [b for _, b in pinned[k:]]
    before = [b for b in rows[:first] if b.scene_id != scene_id]
    after = [b for b in rows[first:] if b.scene_id != scene_id]
    return before + merged + after


def scene_signature(bl: list[ScriptBlock]) -> str:
    """Fingerabdruck einer Szene, um Bearbeitungen während einer Neufassung zu erkennen."""
    data = [
        (
            b.id,
            b.chapter_id,
            b.position,
            b.text,
            b.direction,
            b.role_id,
            b.voice_id,
            b.pause_ms,
            b.sfx,
            b.music,
            b.manual,
        )
        for b in sorted(bl, key=lambda x: (x.chapter_id, x.position, x.id))
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def fixed_block_for_prompt(b: ScriptBlock, roles: dict[str, str]) -> dict[str, Any]:
    return {
        "role": roles.get(b.role_id or "", ""),
        "text": b.text,
        "direction": b.direction,
        "pause_ms": b.pause_ms,
        "ton": bool(b.sfx or b.music),
    }


def scene_order(outline: dict[str, Any]) -> list[str]:
    return [sc["id"] for ch in outline.get("chapters", []) for sc in ch.get("scenes", [])]


def summary_before(outline: dict[str, Any], scene_id: str, limit: int = 2500) -> str:
    """Vorgeschichte für eine Szene: Zusammenfassungen aller Szenen davor (in Planreihenfolge).

    Wird bei jeder Verwendung neu gebildet – eine Neufassung von Szene 2 wirkt sich daher sofort auf die
    Vorgeschichte von Szene 3 aus und Szene 2 sieht nie ihre eigene (verworfene) Zusammenfassung.
    """
    order = scene_order(outline)
    if scene_id not in order:
        return ""
    idx = order.index(scene_id)
    per_scene = outline.get("scene_summaries")
    if per_scene is None:
        # Altbestand: fortgeschriebene Zusammenfassung NACH der vorherigen Szene
        legacy = outline.get("running_summary") or {}
        return str(legacy.get(order[idx - 1], "")) if idx > 0 else ""
    parts = [str(per_scene[sid]) for sid in order[:idx] if per_scene.get(sid)]
    return " ".join(parts).strip()[-limit:]


def store_scene_summary(v: ScriptVersion, scene_id: str, summary: str) -> None:
    outline = dict(v.outline or {})
    per_scene = dict(outline.get("scene_summaries") or {})
    per_scene[scene_id] = summary
    outline["scene_summaries"] = per_scene
    v.outline = outline


def dedupe_scene_ids(outline: dict[str, Any], used: set[str]) -> int:
    """Benennt Szenenkennungen um, die schon für vorhandenen Text stehen (sonst würden sie übersprungen)."""
    seen = set(used)
    renamed = 0
    for ch in outline.get("chapters", []):
        for sc in ch.get("scenes", []):
            sid = str(sc.get("id") or "s")
            if sid in seen:
                k = 2
                while f"{sid[:34]}-n{k}" in seen:
                    k += 1
                sc["id"] = f"{sid[:34]}-n{k}"
                renamed += 1
            seen.add(sc["id"])
    return renamed


SERVER_OUTLINE_KEYS = ("running_summary", "scene_summaries", "chapter_ids", "removed_blocks", "provenance")
# Herkunft von Text aus Modellen: lokal/über Anbieter erzeugt bzw. aus einem externen Chat übernommen
GENERATED_ORIGINS = ("llm", "external")


def version_stale_reasons(db: Session, v: ScriptVersion) -> list[str]:
    """Warum eine Fassung auf überholter Grundlage steht. Sie bleibt unverändert: Entwürfe lassen sich neu
    erzeugen, freigegebene Fassungen als Kopie."""
    from . import role_policy
    from .source_context import bible_fingerprint

    outline = v.outline or {}
    if v.status not in ("draft", "approved") or not outline.get("chapters"):
        return []
    out = []
    bible = db.scalar(select(SeriesBible).where(SeriesBible.project_id == v.project_id))
    basis = (outline.get("provenance") or {}).get("source_context")
    if basis is None and bible is not None and v.bible_version == bible.version:
        basis = bible.input_fingerprint  # Altbestand ohne eigenen Stand
    if basis and basis != bible_fingerprint(db, v.project_id):
        out.append("Quellen, Quellenart oder Reihenfolge wurden seit dem Handlungsplan geändert")
    problem = role_policy.outline_problem(db, v)
    if problem:
        out.append(problem)
    return out


def role_ids_by_name(db: Session, project_id: str) -> dict[str, str]:
    return {r.name: r.id for r in db.scalars(select(Role).where(Role.project_id == project_id))}


def apply_outline(
    db: Session,
    v: ScriptVersion,
    outline_d: dict[str, Any],
    bible_version: int | None,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Übernimmt einen geprüften Handlungsplan (Modell oder externer Chat) samt Kapiteln.

    Mit „Nur vorhandene Rollen verwenden“ wird unabhängig vom Aufrufer vor jeder Änderung erneut geprüft;
    es entstehen dann nie Rollen.
    """
    from . import casting, role_policy, writing

    policy = role_policy.resolve(db, v.project_id, dict(v.settings or {}))
    if policy.limit is not None:
        problems = writing.outline_role_problems(outline_d, policy.limit)
        if problems:
            raise role_policy.RoleLimit(
                "Der Handlungsplan wurde nicht übernommen: " + problems[0] + ".",
                "Verwende nur vorhandene Rollen oder ergänze sie bewusst in Schritt 3.",
            )
    vid = v.id
    existing = chapters(db, vid)
    used_scene_ids = set(
        db.scalars(select(ScriptBlock.scene_id).where(ScriptBlock.version_id == vid)).all()
    ) - {""}
    outline_d = dict(outline_d)
    renamed = dedupe_scene_ids(outline_d, used_scene_ids)
    chapter_ids: list[str] = []
    if not used_scene_ids and not db.scalar(select(ScriptBlock.id).where(ScriptBlock.version_id == vid)):
        for ch in existing:
            db.delete(ch)
        db.flush()
        offset = 0
    else:
        # Vorhandener Text bleibt in seinen Kapiteln; leere Kapitel werden ersetzt. Der neue Plan bekommt
        # eigene Kapitel, damit keine Szene in ein Kapitel mit anderem Inhalt geschrieben wird.
        keep = []
        for ch in existing:
            if db.scalar(select(ScriptBlock.id).where(ScriptBlock.chapter_id == ch.id).limit(1)):
                keep.append(ch)
            else:
                db.delete(ch)
        db.flush()
        for i, ch in enumerate(keep):
            ch.idx = i
        offset = len(keep)
    for i, co in enumerate(outline_d.get("chapters") or []):
        ch = ScriptChapter(version_id=vid, idx=offset + i, title=co["title"], summary=co.get("summary", ""))
        db.add(ch)
        db.flush()
        chapter_ids.append(ch.id)
    # Stand der Quellen, auf dem die verwendete Serienbibel beruht
    basis = db.scalar(select(SeriesBible.input_fingerprint).where(SeriesBible.project_id == v.project_id))
    v.outline = {
        **outline_d,
        "chapter_ids": chapter_ids,
        "scene_summaries": {},
        "running_summary": {},
        "provenance": {
            **(provenance or {}),
            **({"source_context": basis} if basis else {}),
            **({role_policy.STAMP: policy.stamp()} if policy.strict else {}),
        },
    }
    v.bible_version = bible_version
    v.title = str(outline_d.get("title") or v.title)[:200]
    v.updated_at = utcnow()
    # Rückkopplung zur Besetzung: neue Figuren werden Rollen (ohne Stimme → Besetzungsabgleich)
    new_roles = (
        []
        if policy.strict
        else casting.ensure_outline_roles(db, v.project_id, outline_d.get("new_characters") or [])
    )
    casting.apply_rule_briefs(db, v.project_id, [r.id for r in new_roles], overwrite=False, only_empty=True)
    return {
        "chapters": len(chapter_ids),
        "kept_chapters": offset,
        "renamed_scene_ids": renamed,
        # nur IDs, keine Namen im Auftragsergebnis
        "new_role_ids": [r.id for r in new_roles],
    }


def _scene_roles(db: Session, v: ScriptVersion, scene: Any) -> dict[str, str]:
    """Rollen-IDs für die Blöcke einer Szene; mit Rollenbegrenzung vor jeder Änderung vollständig geprüft."""
    from . import role_policy, writing

    policy = role_policy.resolve(db, v.project_id, dict(v.settings or {}))
    if policy.limit is not None:
        problems = writing.block_problems(scene.blocks, policy.names, limits=policy.limit)
        if problems:
            raise role_policy.RoleLimit(
                "Die Szene wurde nicht übernommen: " + problems[0] + ".",
                "Verwende nur vorhandene Rollen oder ergänze sie bewusst in Schritt 3.",
            )
        writing.canonical_roles(scene.blocks, policy.names)
    return policy.ids


def new_scene_block(
    v: ScriptVersion,
    chapter: ScriptChapter,
    scene_id: str,
    b: Any,
    role_ids: dict[str, str],
    origin: str = "llm",
) -> ScriptBlock:
    """Block aus einem geprüften ``writing.SceneBlock``."""
    return ScriptBlock(
        version_id=v.id,
        chapter_id=chapter.id,
        position=0,
        scene_id=scene_id,
        role_id=role_ids.get(b.role),
        text=spoken_text(b.text),
        direction=b.direction,
        pause_ms=b.pause_ms,
        origin=origin,
        manual=False,
    )


def outline_chapter(db: Session, v: ScriptVersion, ci: int) -> ScriptChapter:
    """Kapitel zum Planeintrag ``ci`` – fehlt es (gelöscht oder nachträglich geplant), wird es angelegt."""
    outline_c = dict(v.outline or {})
    ids = list(outline_c.get("chapter_ids") or [])
    chapter = db.get(ScriptChapter, ids[ci]) if ci < len(ids) and ids[ci] else None
    if chapter is None and not outline_c.get("chapter_ids"):
        # Altbestand ohne Zuordnung: nach Reihenfolge
        chs = chapters(db, v.id)
        chapter = chs[ci] if ci < len(chs) else None
    if chapter is not None and chapter.version_id == v.id:
        return chapter
    co = outline_c["chapters"][ci]
    n = len(chapters(db, v.id))
    chapter = ScriptChapter(
        version_id=v.id, idx=n, title=co.get("title", f"Kapitel {ci + 1}"), summary=co.get("summary", "")
    )
    db.add(chapter)
    db.flush()
    while len(ids) <= ci:
        ids.append("")
    ids[ci] = chapter.id
    v.outline = {**outline_c, "chapter_ids": ids}
    return chapter


def append_scene(db: Session, v: ScriptVersion, ci: int, scene_id: str, scene: Any, origin: str) -> int:
    """Hängt eine neue Szene (``writing.Scene``) an ihr Kapitel an und speichert die Zusammenfassung."""
    role_ids = _scene_roles(db, v, scene)
    chapter = outline_chapter(db, v, ci)
    rows = ordered_blocks(db, chapter.id)
    rows += [new_scene_block(v, chapter, scene_id, b, role_ids, origin) for b in scene.blocks]
    for r in rows:
        db.add(r)
    set_order(rows)
    store_scene_summary(v, scene_id, scene.scene_summary)
    v.updated_at = utcnow()
    return len(scene.blocks)


def replace_scene_text(db: Session, v: ScriptVersion, scene_id: str, scene: Any, origin: str) -> int:
    """Ersetzt den erzeugten Text einer vorhandenen Szene; manuell bearbeitete Blöcke bleiben erhalten."""
    bl = [b for b in blocks(db, v.id) if b.scene_id == scene_id]
    if not bl:
        raise UserFacingError("Szene nicht gefunden.")
    chapter = db.get(ScriptChapter, bl[0].chapter_id)
    assert chapter is not None
    role_ids = _scene_roles(db, v, scene)
    new_rows = [new_scene_block(v, chapter, scene_id, b, role_ids, origin) for b in scene.blocks]
    for r in new_rows:
        db.add(r)
    rows = replace_scene(db, chapter.id, scene_id, new_rows)
    for b in bl:
        if not b.manual:
            db.delete(b)  # auch Blöcke dieser Szene, die in andere Kapitel verschoben wurden
    db.flush()
    set_order(rows)
    store_scene_summary(v, scene_id, scene.scene_summary)
    v.updated_at = utcnow()
    return len(new_rows)


def note_removed_block(v: ScriptVersion, b: ScriptBlock) -> None:
    """Merkt sich bewusst gelöschten Modelltext, damit eine Neufassung ihn nicht wieder einfügt."""
    if not b.scene_id or not (b.text or "").strip() or b.origin not in GENERATED_ORIGINS:
        return
    outline = dict(v.outline or {})
    removed = dict(outline.get("removed_blocks") or {})
    items = [*removed.get(b.scene_id, []), b.text[:400]][-10:]
    removed[b.scene_id] = items
    outline["removed_blocks"] = removed
    v.outline = outline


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
    v.assignment_fingerprint = source.assignment_fingerprint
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
    from ..inserts.placement import copy_layers

    copy_layers(db, source.id, v)  # Platzierungen zusätzlicher Audioressourcen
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
    """Erzählerrolle des Projekts; fehlt sie, wird sie angelegt – außer mit Rollenbegrenzung."""
    from . import role_policy
    from .speakers import color_for

    if role_policy.is_strict(db, project_id):
        policy = role_policy.resolve(db, project_id, narrator=True)
        found = db.get(Role, policy.narrator_id)
        assert found is not None
        return found
    r = db.scalar(select(Role).where(Role.project_id == project_id, Role.kind == "narrator"))
    if r:
        return r
    count = len(db.scalars(select(Role.id).where(Role.project_id == project_id)).all())
    r = Role(
        project_id=project_id,
        name="Erzähler",
        kind="narrator",
        color=color_for(count),
        confirmed=True,
        origin="manual",
    )
    db.add(r)
    db.flush()
    return r


def _speaker_name(line: str) -> tuple[str, str] | None:
    """(Rollenname, Text) einer Zeile „ROLLE: Text“."""
    m = LINE_ROLE.match(line)
    return (m.group(1).strip(), m.group(2)) if m and len(m.group(1).split()) <= 3 else None


def _import_roles(db: Session, v: ScriptVersion, text: str) -> tuple[Role | None, dict[str, Role]]:
    """Rollen für einen Manuskriptimport. Mit Rollenbegrenzung wird das ganze Manuskript vorab geprüft:
    Unbekannte Namen (auch unbestätigte Rollen) lehnen den Import ab, bevor irgendetwas geändert wird."""
    from . import role_policy, writing

    if not role_policy.is_strict(db, v.project_id):
        roles = _role_by_name(db, v.project_id)
        narrator = ensure_narrator(db, v.project_id)
        roles.setdefault(narrator.name.lower(), narrator)
        return narrator, roles
    names: dict[str, str] = {}
    prose = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or HEADING.match(line) or DIRECTION_LINE.match(line):
            continue
        hit = _speaker_name(line)
        if hit:
            names.setdefault(writing._norm(hit[0]), hit[0])
        else:
            prose = True
    policy = role_policy.resolve(db, v.project_id, dict(v.settings or {}), narrator=prose)
    canon = {writing._norm(n): rid for n, rid in policy.ids.items()}
    unknown = [n for key, n in names.items() if key not in canon]
    if unknown:
        raise role_policy.RoleLimit(
            "Das Manuskript enthält Namen, die keine bestätigte vorhandene Rolle sind: "
            + ", ".join(unknown[:5])
            + (" …" if len(unknown) > 5 else ""),
            "Benenne sie im Manuskript um, lege die Rollen bewusst in Schritt 3 an oder schalte „Nur "
            "vorhandene Rollen verwenden“ aus. Es wurde nichts übernommen.",
        )
    found = {name.lower(): db.get(Role, canon[key]) for key, name in names.items()}
    return (
        db.get(Role, policy.narrator_id) if policy.narrator_id else None,
        {k: r for k, r in found.items() if r is not None},
    )


def import_manuscript(db: Session, v: ScriptVersion, text: str) -> dict[str, int]:
    """Importiert ein Manuskript (TXT/Markdown). Zeilen `ROLLE: Text` werden Rollen zugeordnet,
    `[Regie]` bzw. `(Regie: …)` werden zu Regieanweisungen. Der Inhalt gilt als Daten."""
    from .speakers import color_for

    ensure_editable(v)
    if len(text) > 2_000_000:
        raise UserFacingError("Das Manuskript ist zu groß (max. 2 MB Text).")
    narrator, roles = _import_roles(db, v, text)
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
        assert narrator is not None  # Fließtext verlangt vorab eine Erzählerrolle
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
        hit = _speaker_name(line)
        if hit:
            flush_para()
            name, body = hit
            role = roles.get(name.lower())
            if role is None:
                role = Role(
                    project_id=v.project_id,
                    name=name,
                    kind="character",
                    color=color_for(len(roles)),
                    confirmed=True,
                    origin="import",
                )
                db.add(role)
                db.flush()
                roles[name.lower()] = role
                created_roles += 1
            if chapter is None:
                chapter = add_chapter(db, v, "Kapitel 1")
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


class UnclearRoles(Conflict):
    kind = "unclear_roles"


def import_transcripts(db: Session, v: ScriptVersion, *, unclear_to_narrator: bool = False) -> dict[str, int]:
    """Übernimmt freigegebene Transkripte der Textquellen als bearbeitbares Skript.

    Die Rolle am Abschnitt hat immer Vorrang. Fehlt sie, gilt die Rolle des Sprechers – aber nur, wenn sie
    eindeutig ist. Sonst bricht der Import ab, außer der Nutzer gibt diese Passagen bewusst dem Erzähler.
    """
    from . import role_policy
    from .assignments import RoleMap
    from .steps import import_fingerprint

    ensure_editable(v)
    sources = db.scalars(
        select(Source)
        .where(
            Source.project_id == v.project_id,
            Source.use_text.is_(True),
            Source.transcript_status == "approved",
            Source.rights_confirmed_at.is_not(None),
        )
        .order_by(Source.sort_order)
    ).all()
    if not sources:
        raise UserFacingError(
            "Es gibt kein freigegebenes Transkript einer Textquelle.",
            "Gib in Schritt 2 mindestens ein Transkript frei.",
        )
    roles = RoleMap(db, v.project_id)
    known = set(db.scalars(select(Role.id).where(Role.project_id == v.project_id)))
    unclear = [
        s
        for s in db.scalars(select(Segment).where(Segment.source_id.in_([x.id for x in sources])))
        if roles.unclear(s.speaker_id, s.role_id, s.role_manual)
    ]
    if unclear and not unclear_to_narrator:
        n = len(unclear)
        raise UnclearRoles(
            f"Bei {n} Abschnitt{'' if n == 1 else 'en'} ist nicht eindeutig, welche Rolle spricht (Sprecher "
            "mit mehreren Rollen oder bewusst ohne Rolle).",
            "Ordne die Rollen in Schritt 3 „Zeitleiste & Editor“ zu oder gib diese Passagen bewusst dem "
            "Erzähler.",
        )
    strict = role_policy.is_strict(db, v.project_id)
    if strict:
        # Vor jeder Änderung: nur bestätigte Rollen; ohne Erzähler dürfen keine Passagen auf ihn zurückfallen
        assigned = {
            roles.of(s.speaker_id, s.role_id, s.role_manual)
            for s in db.scalars(select(Segment).where(Segment.source_id.in_([x.id for x in sources])))
        }
        policy = role_policy.resolve(db, v.project_id, narrator=not assigned <= known)
        open_roles = (assigned & known) - set(policy.ids.values())
        if open_roles:
            names = db.scalars(select(Role.name).where(Role.id.in_(open_roles)).order_by(Role.name)).all()
            raise role_policy.RoleLimit(
                "Noch nicht bestätigte Rollen in den Transkripten: " + ", ".join(names[:5]),
                role_policy.STEP3,
            )
        narrator_id = policy.narrator_id
    else:
        narrator_id = ensure_narrator(db, v.project_id).id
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
            role_id = roles.of(s.speaker_id, s.role_id, s.role_manual)
            if role_id not in known:
                role_id = narrator_id
            if last is not None and last.role_id == role_id and len(last.text) < 600:
                last.text = f"{last.text} {s.text}"
            else:
                last = add_block(
                    db, v, chapter, role_id=role_id, text=s.text, origin="transcript", pause_ms=350
                )
                n += 1
    v.assignment_fingerprint = import_fingerprint(db, v.project_id)
    return {"blocks": n, "unclear": len(unclear)}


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
    missing_roles: dict[str, dict[str, Any]] = {}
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
            rid = b.role_id if b.role_id in roles else ""
            entry = missing_roles.setdefault(rid, {"role_id": rid or None, "name": key, "blocks": 0})
            entry["blocks"] += 1
    return {
        "words": words,
        "seconds": round(seconds, 1),
        "missing_casting": missing,
        "missing_casting_roles": list(missing_roles.values()),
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


def _lis_keep(seq: list[int]) -> set[int]:
    """Indizes einer längsten aufsteigenden Teilfolge – alles andere gilt als umsortiert."""
    import bisect

    tails: list[int] = []
    tails_idx: list[int] = []
    prev = [-1] * len(seq)
    for i, x in enumerate(seq):
        k = bisect.bisect_left(tails, x)
        if k == len(tails):
            tails.append(x)
            tails_idx.append(i)
        else:
            tails[k] = x
            tails_idx[k] = i
        prev[i] = tails_idx[k - 1] if k > 0 else -1
    keep: set[int] = set()
    j = tails_idx[-1] if tails_idx else -1
    while j >= 0:
        keep.add(j)
        j = prev[j]
    return keep


def diff(db: Session, a: ScriptVersion, b: ScriptVersion) -> list[dict[str, Any]]:
    """Vergleich zweier Fassungen über stabile IDs.

    Neben Textfeldern werden Kapitelwechsel („chapter“), geänderte Reihenfolge („order“) sowie
    hinzugefügte, entfernte, umbenannte und verschobene Kapitel gemeldet.
    """
    cha = {c.id: c for c in chapters(db, a.id)}
    chb = {c.id: c for c in chapters(db, b.id)}
    ca_by_sid = {c.stable_id: c for c in cha.values()}
    cb_by_sid = {c.stable_id: c for c in chb.values()}
    out: list[dict[str, Any]] = []
    # Kapitel
    common_ch = [sid for sid in sorted(cb_by_sid, key=lambda s: cb_by_sid[s].idx) if sid in ca_by_sid]
    ch_keep = _lis_keep([ca_by_sid[sid].idx for sid in common_ch])
    for i, sid in enumerate(common_ch):
        ca, cb = ca_by_sid[sid], cb_by_sid[sid]
        fields = []
        if ca.title != cb.title:
            fields.append("title")
        if i not in ch_keep:
            fields.append("order")
        if fields:
            out.append(
                {
                    "kind": "chapter",
                    "stable_id": sid,
                    "change": "changed",
                    "fields": fields,
                    "old_title": ca.title,
                    "new_title": cb.title,
                }
            )
    for sid, cb in cb_by_sid.items():
        if sid not in ca_by_sid:
            out.append({"kind": "chapter", "stable_id": sid, "change": "added", "new_title": cb.title})
    for sid, ca in ca_by_sid.items():
        if sid not in cb_by_sid:
            out.append({"kind": "chapter", "stable_id": sid, "change": "removed", "old_title": ca.title})
    # Blöcke
    la, lb = blocks(db, a.id), blocks(db, b.id)
    ba = {x.stable_id: x for x in la}
    bb = {x.stable_id: x for x in lb}
    rank_a = {x.stable_id: i for i, x in enumerate(la)}
    common = [x.stable_id for x in lb if x.stable_id in ba]
    order_keep = _lis_keep([rank_a[sid] for sid in common])
    reordered = {sid for i, sid in enumerate(common) if i not in order_keep}
    for sid, xb in bb.items():
        xa = ba.get(sid)
        if xa is None:
            out.append({"kind": "block", "stable_id": sid, "change": "added", "new": block_to_dict(xb)})
            continue
        fields = [
            f
            for f in ("text", "direction", "role_id", "voice_id", "pause_ms", "sfx", "music")
            if getattr(xa, f) != getattr(xb, f)
        ]
        ch_a, ch_b = cha.get(xa.chapter_id), chb.get(xb.chapter_id)
        if (ch_a.stable_id if ch_a else None) != (ch_b.stable_id if ch_b else None):
            fields.append("chapter")
        elif sid in reordered:
            fields.append("order")
        if fields:
            out.append(
                {
                    "kind": "block",
                    "stable_id": sid,
                    "change": "changed",
                    "fields": fields,
                    "old": block_to_dict(xa),
                    "new": block_to_dict(xb),
                    "old_chapter": ch_a.title if ch_a else "",
                    "new_chapter": ch_b.title if ch_b else "",
                }
            )
    for sid, xa in ba.items():
        if sid not in bb:
            out.append({"kind": "block", "stable_id": sid, "change": "removed", "old": block_to_dict(xa)})
    return out


def role_conflicts(db: Session, v: ScriptVersion, bl: list[ScriptBlock]) -> list[dict[str, Any]]:
    """Gesprochene Blöcke außerhalb der Rollenbegrenzung (leer ohne „Nur vorhandene Rollen verwenden“).

    Für erzeugten Text gilt die Rollenauswahl der Fassung; von Hand gesetzte Blöcke dürfen jede bestätigte
    Rolle verwenden.
    """
    from . import role_policy

    if not role_policy.is_strict(db, v.project_id):
        return []
    roles = {r.id: r for r in db.scalars(select(Role).where(Role.project_id == v.project_id))}
    confirmed = {r.id for r in roles.values() if r.confirmed}
    try:
        chosen = set(role_policy.resolve(db, v.project_id, dict(v.settings or {})).ids.values())
    except role_policy.RoleLimit:
        chosen = confirmed
    out = []
    for b in bl:
        generated = b.origin in GENERATED_ORIGINS and not b.manual
        if not spoken_text(b.text) or b.role_id in (chosen if generated else confirmed):
            continue
        name = roles[b.role_id].name if b.role_id in roles else "Ohne Rolle"
        out.append(
            {
                "reason": "role_conflict",
                "block_id": b.id,
                "role_id": b.role_id if b.role_id in roles else None,
                "role_name": name,
                "message": f"„{name}“ gehört nicht zu den erlaubten vorhandenen Rollen.",
            }
        )
    return out


def approval_problems(db: Session, v: ScriptVersion) -> list[dict[str, Any]]:
    """Gründe gegen eine Freigabe – dieselbe Liste nutzt die Oberfläche (eine Quelle der Wahrheit).

    Jeder Eintrag: ``reason`` (no_text|empty_block|bracket_direction|role_conflict|
    missing_casting), ``message`` und je
    nach Grund ``block_id``, ``role_id``, ``role_name`` und ``blocks`` (Anzahl).
    """
    bl = blocks(db, v.id)
    out: list[dict[str, Any]] = []
    if not any(spoken_text(b.text) for b in bl):
        out.append({"reason": "no_text", "message": "Die Fassung enthält noch keinen gesprochenen Text."})
    for b in bl:
        if BRACKET_RE.search(b.text or ""):
            out.append(
                {
                    "reason": "bracket_direction",
                    "block_id": b.id,
                    "message": "Regie in Klammern im gesprochenen Text – bitte ins Regiefeld verschieben.",
                }
            )
        elif not spoken_text(b.text) and not (b.sfx or b.music or b.pause_ms):
            out.append(
                {"reason": "empty_block", "block_id": b.id, "message": "Block ohne gesprochenen Text."}
            )
    out += role_conflicts(db, v, bl)
    for m in stats(db, v)["missing_casting_roles"]:
        out.append(
            {
                "reason": "missing_casting",
                "role_id": m["role_id"],
                "role_name": m["name"],
                "blocks": m["blocks"],
                "message": f"Ohne bestätigte Stimme: {m['name']} ({m['blocks']})",
            }
        )
    return out


def approve(db: Session, v: ScriptVersion) -> ScriptVersion:
    v = get_version(db, v.id, lock=True)  # serialisiert mit späten Schreibvorgängen der Text-KI
    ensure_editable(v)
    problems = approval_problems(db, v)
    if problems:
        counts: dict[str, int] = {}
        for p in problems:
            counts[p["reason"]] = counts.get(p["reason"], 0) + 1
        parts = []
        if "no_text" in counts:
            parts.append("kein gesprochener Text")
        if counts.get("empty_block"):
            parts.append(f"{counts['empty_block']} leere Blöcke")
        if counts.get("bracket_direction"):
            parts.append(f"{counts['bracket_direction']} Blöcke mit Klammerregie")
        if counts.get("role_conflict"):
            wrong = sorted({p["role_name"] for p in problems if p["reason"] == "role_conflict"})
            parts.append("nicht erlaubte Rollen: " + ", ".join(wrong))
        missing = [p for p in problems if p["reason"] == "missing_casting"]
        if missing:
            parts.append(
                "fehlende Besetzung: " + ", ".join(f"{p['role_name']} ({p['blocks']})" for p in missing)
            )
        raise UserFacingError(
            "Freigabe nicht möglich: " + "; ".join(parts) + ".",
            "Behebe die markierten Punkte im Skript und weise in Schritt 4 jeder Rolle eine "
            "bestätigte Stimme zu.",
        )
    v.status = "approved"
    v.approved_at = utcnow()
    return v
