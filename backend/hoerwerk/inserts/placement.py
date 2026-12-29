"""Platzierung zusätzlicher Audioressourcen: ein einziger, deterministischer Auflöser für alle Ansichten.

Ebenen (spätere gewinnt, je Angabe): Projektvorgabe der Ressource → Skriptfassung (Schritt 5) →
Produktion (Schritt 7). Regeln („vor jedem Kapitel“) und Einzelplatzierungen (Kapitel, Szene, Block) landen
an festen Ankern; eine Einzelplatzierung am selben Anker ersetzt die Regel derselben Ressource.

Reihenfolge an einer Kapitelgrenze: Kapitelende → Zwischen den Kapiteln → [Kapitelpause] → Kapitelanfang.
Nicht auflösbare Ziele werden gemeldet, nie stillschweigend verschoben.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import Conflict, UserFacingError
from ..models import (
    AudioCue,
    AudioCuePlan,
    AudioResource,
    Role,
    ScriptVersion,
    utcnow,
)
from ..services import script as script_svc
from ..sound import licenses
from . import library
from .assembly import FRAME, verify_original

CHAPTER_GAP_S = 1.5  # Pause zwischen Kapiteln im Export
LEAD_S = 0.3
END_S = 0.7
CHARS_PER_SECOND = 15.0  # grobe Schätzung vor der Vertonung

# Anker → (Lage im Kapitel, Rang innerhalb der Lage)
SCOPES: dict[str, tuple[str, int]] = {
    "book_start": ("pre", 0),
    "chapter_start": ("pre", 1),
    "block_after": ("after", 0),
    "scene_end": ("after", 1),
    "scene_start": ("before", 2),
    "block_before": ("before", 3),
    "chapter_end": ("post", 0),
    "between": ("post", 1),
    "book_end": ("post", 2),
}
SCOPE_LABEL = {
    "book_start": "Buchanfang",
    "book_end": "Buchende",
    "chapter_start": "Kapitelanfang",
    "chapter_end": "Kapitelende",
    "between": "Zwischen den Kapiteln",
    "scene_start": "Szenenanfang",
    "scene_end": "Szenenende",
    "block_before": "Vor Textabschnitt",
    "block_after": "Nach Textabschnitt",
}
CHAPTER_SCOPES = ("chapter_start", "chapter_end", "between")
NEEDS_TARGET = ("scene_start", "scene_end", "block_before", "block_after")
LAYERS = ("script", "production")
MAX_CUES = 500
ID_RE = re.compile(r"[a-z0-9]{8,32}")


# ---------------------------------------------------------------------------
# Aufbau der Skriptfassung
# ---------------------------------------------------------------------------
@dataclass
class Block:
    sid: str
    scene_id: str
    label: str
    seconds: float
    pause_s: float


@dataclass
class Chapter:
    sid: str
    idx: int
    title: str
    blocks: list[Block] = field(default_factory=list)
    planned_scenes: list[tuple[str, str]] = field(default_factory=list)

    def scenes(self) -> list[tuple[str, int, int]]:
        """(Szenen-ID, erster, letzter Block) in Leserichtung."""
        out: dict[str, list[int]] = {}
        for i, b in enumerate(self.blocks):
            if b.scene_id:
                out.setdefault(b.scene_id, [i, i])[1] = i
        return [(k, a, z) for k, (a, z) in out.items()]


def structure(db: Session, v: ScriptVersion) -> list[Chapter]:
    """Kapitel, Szenen und Blöcke der Fassung – Kapitel ohne Text werden nicht produziert."""
    roles = {r.id: r.name for r in db.scalars(select(Role).where(Role.project_id == v.project_id))}
    planned = (v.outline or {}).get("chapters") or []
    chapters: dict[str, Chapter] = {}
    for ch in script_svc.chapters(db, v.id):
        scenes = planned[ch.idx].get("scenes") or [] if ch.idx < len(planned) else []
        chapters[ch.id] = Chapter(
            ch.stable_id,
            ch.idx,
            ch.title,
            planned_scenes=[(str(s.get("id")), str(s.get("summary") or "")) for s in scenes if s.get("id")],
        )
    for b in script_svc.blocks(db, v.id):
        spoken = script_svc.spoken_text(b.text)
        who = roles.get(b.role_id or "", "Ohne Rolle")
        chapters[b.chapter_id].blocks.append(
            Block(
                b.stable_id,
                b.scene_id or "",
                f"{who}: {spoken[:60]}{'…' if len(spoken) > 60 else ''}",
                len(spoken) / CHARS_PER_SECOND,
                (b.pause_ms or 0) / 1000,
            )
        )
    return list(chapters.values())


def structure_dict(chapters: list[Chapter]) -> list[dict[str, Any]]:
    out = []
    for c in chapters:
        summaries = dict(c.planned_scenes)
        written = [s for s, _a, _z in c.scenes()]
        ids = written + [s for s, _ in c.planned_scenes if s not in written]
        out.append(
            {
                "sid": c.sid,
                "idx": c.idx,
                "title": c.title,
                "empty": not c.blocks,
                "scenes": [
                    {
                        "id": s,
                        "label": f"Szene {i + 1}" + (f": {summaries[s][:80]}" if summaries.get(s) else ""),
                        "empty": s not in written,
                    }
                    for i, s in enumerate(ids)
                ],
                "blocks": [{"sid": b.sid, "label": b.label, "scene_id": b.scene_id} for b in c.blocks],
            }
        )
    return out


# ---------------------------------------------------------------------------
# Ebenen
# ---------------------------------------------------------------------------
@dataclass
class Layer:
    rules: dict[str, Any] = field(default_factory=dict)
    order: dict[str, Any] = field(default_factory=dict)
    cues: list[AudioCue] = field(default_factory=list)
    skip_all: bool = False
    revision: int = 0


def load_layer(db: Session, version_id: str, layer: str) -> Layer:
    p = db.scalar(
        select(AudioCuePlan).where(AudioCuePlan.version_id == version_id, AudioCuePlan.layer == layer)
    )
    if p is None:
        return Layer()
    cues = db.scalars(
        select(AudioCue).where(AudioCue.plan_id == p.id).order_by(AudioCue.sort_order, AudioCue.id)
    )
    return Layer(dict(p.rules or {}), dict(p.anchor_order or {}), list(cues), p.skip_all, p.revision)


def layer_dict(x: Layer) -> dict[str, Any]:
    return {
        "revision": x.revision,
        "rules": x.rules,
        "order": x.order,
        "skip_all": x.skip_all,
        "cues": [
            {
                "id": c.id,
                "resource_id": c.resource_id,
                "base_cue_id": c.base_cue_id,
                "scope": c.scope,
                "target_sid": c.target_sid,
                "target_label": c.target_label,
                "enabled": c.enabled,
            }
            for c in x.cues
        ],
    }


def _targets(chapters: list[Chapter]) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    ch = {c.sid: c.title for c in chapters}
    scenes: dict[str, str] = {}
    blocks: dict[str, str] = {}
    for c in structure_dict(chapters):
        for s in c["scenes"]:
            scenes[s["id"]] = f"{c['title']} · {s['label']}"
        for b in c["blocks"]:
            blocks[b["sid"]] = f"{c['title']} · {b['label']}"
    return ch, scenes, blocks


def save_layer(db: Session, v: ScriptVersion, layer: str, body: dict[str, Any]) -> None:
    """Ersetzt eine Ebene vollständig (geprüft, mit Schutz vor gleichzeitigen Änderungen)."""
    if layer not in LAYERS:
        raise UserFacingError("Unbekannte Platzierungsebene.")
    if layer == "script":
        script_svc.ensure_editable(v)
    p = db.scalar(
        select(AudioCuePlan)
        .where(AudioCuePlan.version_id == v.id, AudioCuePlan.layer == layer)
        .with_for_update()
    )
    if p is None:
        p = AudioCuePlan(project_id=v.project_id, version_id=v.id, layer=layer, revision=0)
        db.add(p)
        db.flush()
    if int(body.get("revision", -1)) != p.revision:
        raise Conflict(
            "Die Platzierungen wurden inzwischen an anderer Stelle geändert.",
            "Ansicht neu laden und die Änderung wiederholen.",
        )
    chapters = structure(db, v)
    resources = {r.id for r in library.listing(db, v.project_id)}
    ch_labels, scene_labels, block_labels = _targets(chapters)
    old = {c.id: c for c in db.scalars(select(AudioCue).where(AudioCue.plan_id == p.id))}
    script_ids = {c.id for c in load_layer(db, v.id, "script").cues} if layer == "production" else set()

    rules: dict[str, Any] = {}
    for rid, rule in (body.get("rules") or {}).items():
        if rid not in resources:
            raise UserFacingError("Diese Audioressource gehört nicht zum Projekt.", "Ansicht neu laden.")
        placement = rule.get("placement")
        if placement is not None and placement not in library.PLACEMENTS:
            raise UserFacingError("Unbekannte Platzierung.")
        entry = {
            "placement": placement,
            "skip": sorted({str(s)[:64] for s in rule["skip"]}) if rule.get("skip") is not None else None,
            "excluded": rule.get("excluded"),
        }
        if any(x is not None for x in entry.values()):
            rules[rid] = entry

    cues = body.get("cues") or []
    if len(cues) > MAX_CUES:
        raise UserFacingError(f"Höchstens {MAX_CUES} Einzelplatzierungen je Fassung.")
    seen: set[str] = set()
    for i, c in enumerate(cues):
        cid, scope, target = str(c["id"]), c["scope"], c.get("target_sid")
        if not ID_RE.fullmatch(cid) or cid in seen:
            raise UserFacingError("Ungültige Kennung einer Platzierung.", "Ansicht neu laden.")
        seen.add(cid)
        if c["resource_id"] not in resources:
            raise UserFacingError("Diese Audioressource gehört nicht zum Projekt.", "Ansicht neu laden.")
        if scope not in SCOPES:
            raise UserFacingError("Unbekannte Platzierung.")
        if scope in ("book_start", "book_end"):
            target = None
        elif scope in NEEDS_TARGET and not target:
            raise UserFacingError("Bitte ein Ziel für die Platzierung wählen.")
        labels = (
            ch_labels
            if scope in CHAPTER_SCOPES
            else scene_labels
            if scope.startswith("scene")
            else block_labels
        )
        base = c.get("base_cue_id") or None
        row = old.pop(cid, None)
        unchanged = row is not None and (row.scope, row.target_sid) == (scope, target)
        # Veraltete Ziele dürfen (gekennzeichnet) stehen bleiben, neue Ziele müssen existieren. Die
        # Produktion darf außerdem ein veraltetes Ziel des Skripts unverändert übernehmen (abschalten).
        if target and target not in labels and not unchanged and not (base and base in script_ids):
            raise UserFacingError("Das gewählte Ziel gibt es in dieser Fassung nicht.", "Ziel neu wählen.")
        if base and (layer != "production" or base not in script_ids) and not unchanged:
            raise UserFacingError("Die übersteuerte Platzierung gibt es nicht mehr.", "Ansicht neu laden.")
        if row is None:
            if db.get(AudioCue, cid) is not None:
                raise UserFacingError("Ungültige Kennung einer Platzierung.", "Ansicht neu laden.")
            row = AudioCue(id=cid, plan_id=p.id, project_id=v.project_id)
            db.add(row)
        row.resource_id = c["resource_id"]
        row.base_cue_id = base
        row.scope = scope
        row.target_sid = target
        row.target_label = (labels.get(target) or row.target_label or "")[:300] if target else ""
        row.sort_order = i
        row.enabled = bool(c.get("enabled", True))
    for gone in old.values():
        db.delete(gone)

    order: dict[str, Any] = {}
    for anchor, keys in (body.get("order") or {}).items():
        if str(anchor).split(":", 1)[0] not in SCOPES or len(str(anchor)) > 120:
            raise UserFacingError("Ungültige Reihenfolge.")
        order[str(anchor)] = [str(k)[:50] for k in keys][:200]
    p.rules = rules
    p.anchor_order = order
    p.skip_all = bool(body.get("skip_all")) if layer == "production" else False
    p.revision += 1
    p.updated_at = utcnow()
    db.flush()


def copy_layers(db: Session, source_id: str, target: ScriptVersion) -> None:
    """Neue Fassung: beide Ebenen übernehmen. Ziele behalten ihre stabilen Kennungen."""
    from ..models import new_id

    ids: dict[str, str] = {}
    for name in LAYERS:
        src = db.scalar(
            select(AudioCuePlan).where(AudioCuePlan.version_id == source_id, AudioCuePlan.layer == name)
        )
        if src is None:
            continue
        cues = db.scalars(select(AudioCue).where(AudioCue.plan_id == src.id)).all()
        ids.update({c.id: new_id() for c in cues})

        def key(k: str) -> str:
            kind, _, cid = k.partition(":")
            return f"cue:{ids.get(cid, cid)}" if kind == "cue" else k

        p = AudioCuePlan(
            project_id=src.project_id,
            version_id=target.id,
            layer=name,
            revision=1,
            rules=dict(src.rules or {}),
            anchor_order={a: [key(k) for k in keys] for a, keys in (src.anchor_order or {}).items()},
            skip_all=src.skip_all,
        )
        db.add(p)
        db.flush()
        for c in cues:
            db.add(
                AudioCue(
                    id=ids[c.id],
                    plan_id=p.id,
                    project_id=c.project_id,
                    resource_id=c.resource_id,
                    base_cue_id=ids.get(c.base_cue_id, c.base_cue_id) if c.base_cue_id else None,
                    scope=c.scope,
                    target_sid=c.target_sid,
                    target_label=c.target_label,
                    sort_order=c.sort_order,
                    enabled=c.enabled,
                )
            )
    db.flush()


# ---------------------------------------------------------------------------
# Auflösen
# ---------------------------------------------------------------------------
@dataclass
class Item:
    """Ein Vorkommen in der Abspielfolge."""

    key: str  # „default:<ressource>“ oder „cue:<id>“
    resource: AudioResource
    scope: str
    origin: str  # default | script | production
    chapter_sid: str
    pos: str  # pre | before | after | post
    block_sid: str | None
    target_sid: str | None  # Ziel des Ankers (Kapitel, Szene, Block), None = Buch
    cue_id: str | None = None

    @property
    def anchor(self) -> str:
        return self.scope if self.target_sid is None else f"{self.scope}:{self.target_sid}"


@dataclass
class Resolved:
    items: list[Item]
    problems: list[dict[str, Any]]
    uses: list[dict[str, Any]]  # je Regel/Einzelplatzierung: Herkunft, Anzahl, Grund der Inaktivität


def _pick(rid: str, name: str, production: Layer, script: Layer) -> tuple[Any, str]:
    for layer, origin in ((production, "production"), (script, "script")):
        value = (layer.rules.get(rid) or {}).get(name)
        if value is not None:
            return value, origin
    return None, "default"


def resource_problems(db: Session, r: AudioResource) -> list[dict[str, Any]]:
    out: list[tuple[str, str, str]] = []
    if not library.file_ok(r):
        out.append(("missing", "Die Originaldatei fehlt oder wurde verändert.", "Datei erneut hochladen."))
    elif r.status == "checking":
        out.append(("checking", "Die technische Prüfung läuft noch.", "Kurz warten."))
    elif r.status != "ready":
        out.append(
            ("error", r.error or "Die Datei ist nicht lesbar.", "Datei ersetzen oder erneut prüfen lassen.")
        )
    if r.rights_confirmed_at is None:
        out.append(
            ("rights", "Die Nutzungsrechte sind nicht bestätigt.", "In Schritt 1 die Rechte bestätigen.")
        )
    lic = library.license_problem(db, r)
    if lic:
        out.append(("license", lic[0], lic[1]))
    return [
        {
            "code": code,
            "message": f"„{r.title}“: {msg}",
            "hint": hint,
            "resource_id": r.id,
            "cue_id": None,
            "blocking": True,
        }
        for code, msg, hint in out
    ]


def resolve(
    db: Session,
    v: ScriptVersion,
    chapters: list[Chapter],
    *,
    with_production: bool = True,
) -> Resolved:
    script = load_layer(db, v.id, "script")
    production = load_layer(db, v.id, "production") if with_production else Layer()
    resources = library.listing(db, v.project_id)
    by_id = {r.id: r for r in resources}
    rank = {r.id: i for i, r in enumerate(resources)}
    live = [c for c in chapters if c.blocks]
    items: list[Item] = []
    problems: list[dict[str, Any]] = []
    uses: list[dict[str, Any]] = []
    if not live:
        return Resolved([], [], [])
    n = len(live)
    first, last = live[0].sid, live[-1].sid
    index = {c.sid: i for i, c in enumerate(live)}
    scene_at: dict[str, tuple[str, str, str]] = {}
    block_at: dict[str, str] = {}
    for c in live:
        for sid, a, z in c.scenes():
            scene_at.setdefault(sid, (c.sid, c.blocks[a].sid, c.blocks[z].sid))
        for b in c.blocks:
            block_at[b.sid] = c.sid

    def occurrences(scope: str, target: str | None) -> list[tuple[str, str | None, str | None]] | None:
        """(Kapitel, Block, Ankerziel) – ``None``, wenn das Ziel nicht (mehr) auflösbar ist."""
        if scope == "book_start":
            return [(first, None, None)]
        if scope == "book_end":
            return [(last, None, None)]
        if scope in CHAPTER_SCOPES:
            allowed = [c.sid for c in (live[:-1] if scope == "between" else live)]
            if target is None:
                return [(s, None, s) for s in allowed]
            return [(target, None, target)] if target in allowed else None
        if scope in ("scene_start", "scene_end"):
            hit = scene_at.get(target or "")
            return [(hit[0], hit[1] if scope == "scene_start" else hit[2], target)] if hit else None
        chap = block_at.get(target or "")
        return [(chap, target, target)] if chap else None

    def excluded(r: AudioResource) -> str | None:
        if not r.enabled:
            return "In der Projektbibliothek abgeschaltet"
        value, origin = _pick(r.id, "excluded", production, script)
        if value:
            where = "in Schritt 7" if origin == "production" else "in Schritt 5"
            return f"Für diese Fassung {where} ausgeschlossen"
        return None

    # 1) Einzelplatzierungen: die Produktion ersetzt Platzierungen des Skripts über deren Kennung
    replaced = {c.base_cue_id: c for c in production.cues if c.base_cue_id}
    effective: list[tuple[AudioCue, str, str]] = []
    for sc in script.cues:
        o = replaced.get(sc.id)
        effective.append((o, "production", sc.id) if o is not None else (sc, "script", sc.id))
    known = {x.id for x in script.cues}
    effective += [
        (pc, "production", pc.base_cue_id or pc.id)
        for pc in production.cues
        if not pc.base_cue_id or pc.base_cue_id not in known
    ]
    explicit: set[tuple[str, str]] = set()
    for cue, origin, cid in effective:
        r = by_id.get(cue.resource_id)
        if r is None:
            continue
        reason = None if cue.enabled else "Abgeschaltet"
        reason = reason or excluded(r)
        occ = occurrences(cue.scope, cue.target_sid)
        if occ is None:
            label = cue.target_label or "unbekanntes Ziel"
            empty_scene = any(s == cue.target_sid for ch in chapters for s, _ in ch.planned_scenes)
            empty_chapter = any(ch.sid == cue.target_sid and not ch.blocks for ch in chapters)
            if empty_scene or empty_chapter:
                msg, hint = "Das Ziel hat noch keinen Text", "Text ergänzen oder ein anderes Ziel wählen."
            elif cue.scope == "between" and cue.target_sid in index:
                msg = "Nach diesem Kapitel folgt kein weiteres"
                hint = "Ziel neu wählen oder die Platzierung entfernen."
            else:
                msg, hint = "Das Ziel gibt es nicht mehr", "Ziel neu wählen oder die Platzierung entfernen."
            if reason is None:
                problems.append(
                    {
                        "code": "stale",
                        "message": f"„{r.title}“ – {SCOPE_LABEL[cue.scope]} ({label}): {msg}.",
                        "hint": hint,
                        "resource_id": r.id,
                        "cue_id": cid,
                        "blocking": True,
                    }
                )
        found = occ if occ is not None and reason is None else []
        for chap, block, target in found:
            it = Item(
                f"cue:{cid}", r, cue.scope, origin, chap, SCOPES[cue.scope][0], block, target, cue_id=cid
            )
            items.append(it)
            explicit.add((r.id, it.anchor))
        uses.append(
            {
                "key": f"cue:{cid}",
                "resource_id": r.id,
                "scope": cue.scope,
                "target_sid": cue.target_sid,
                "target_label": cue.target_label,
                "origin": origin,
                "count": len(found),
                "stale": occ is None,
                "inactive_reason": reason,
            }
        )

    # 2) Regeln der Ressourcen
    for r in resources:
        placement, origin = _pick(r.id, "placement", production, script)
        placement = placement or r.default_placement
        if placement == "manual":
            continue
        skip, _o = _pick(r.id, "skip", production, script)
        skip_set = set(skip or [])
        reason = excluded(r)
        count = superseded = 0
        for chap, block, target in occurrences(placement, None) or [] if reason is None else []:
            it = Item(f"default:{r.id}", r, placement, origin, chap, SCOPES[placement][0], block, target)
            if target in skip_set:
                continue
            if (r.id, it.anchor) in explicit:
                superseded += 1
                continue
            items.append(it)
            count += 1
        if reason is None and placement == "between" and n == 1:
            reason = "Nur ein Kapitel – kein Übergang nötig"
        elif reason is None and count == 0 and superseded:
            reason = "Durch eine Einzelplatzierung ersetzt"
        uses.append(
            {
                "key": f"default:{r.id}",
                "resource_id": r.id,
                "scope": placement,
                "target_sid": None,
                "target_label": "",
                "origin": origin,
                "count": count,
                "stale": False,
                "inactive_reason": reason,
            }
        )

    # 3) Reihenfolge: Kapitel → Lage → Block → Ankerrang → gewählte Reihenfolge → Bibliotheksreihenfolge
    block_pos = {b.sid: i for c in live for i, b in enumerate(c.blocks)}
    cue_rank = {f"cue:{cid}": i for i, (_c, _o, cid) in enumerate(effective)}
    lage = {"pre": 0, "before": 1, "after": 1, "post": 2}

    def manual_order(it: Item) -> int:
        for layer in (production, script):
            for anchor in (it.anchor, it.scope):
                keys = layer.order.get(anchor)
                if keys and it.key in keys:
                    return int(keys.index(it.key))
        return 10_000

    def sort_key(it: Item) -> tuple[Any, ...]:
        gap = 0
        if it.block_sid is not None:
            gap = block_pos[it.block_sid] + (1 if it.pos == "after" else 0)
        return (
            index[it.chapter_sid],
            lage[it.pos],
            gap,
            SCOPES[it.scope][1],
            manual_order(it),
            rank[it.resource.id],
            0 if it.cue_id is None else 1,
            cue_rank.get(it.key, 0),
        )

    items.sort(key=sort_key)
    used = {it.resource.id for it in items} | {p["resource_id"] for p in problems}
    for rid in sorted(used, key=lambda x: rank[x]):
        problems += resource_problems(db, by_id[rid])
    problems += _repeats(items)
    return Resolved(items, problems, uses)


def _slot(it: Item) -> tuple[Any, ...]:
    return (it.chapter_sid, it.pos, it.block_sid)


def _repeats(items: list[Item]) -> list[dict[str, Any]]:
    """Hinweis (kein Hindernis): dieselbe Datei zweimal direkt hintereinander."""
    out = []
    seen: set[tuple[str, str]] = set()
    for a, b in pairwise(items):
        if a.resource.id != b.resource.id or _slot(a) != _slot(b):
            continue
        if (a.key, b.key) in seen:
            continue
        seen.add((a.key, b.key))
        out.append(
            {
                "code": "repeat",
                "message": f"„{a.resource.title}“ wird zweimal direkt hintereinander gespielt.",
                "hint": "Falls das nicht gewollt ist, eine der beiden Platzierungen entfernen.",
                "resource_id": a.resource.id,
                "cue_id": b.cue_id,
                "blocking": False,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Abspielfolge (Schätzung)
# ---------------------------------------------------------------------------
def _gap_of(c: Chapter, it: Item) -> int:
    i = next(k for k, b in enumerate(c.blocks) if b.sid == it.block_sid)
    return i if it.pos == "before" else i + 1


def sequence(chapters: list[Chapter], items: list[Item]) -> tuple[list[dict[str, Any]], float]:
    """Kapitelweise Abspielfolge mit geschätzten Zeiten – dieselbe Ordnung wie in der Montage."""
    t = 0.0
    out = []
    live = [c for c in chapters if c.blocks]
    for n, c in enumerate(live):
        mine = [i for i in items if i.chapter_sid == c.sid]
        entries: list[dict[str, Any]] = []
        start = t

        def insert(it: Item, bucket: list[dict[str, Any]]) -> None:
            nonlocal t
            bucket.append(
                {
                    "kind": "insert",
                    "key": it.key,
                    "anchor": it.anchor,
                    "scope": it.scope,
                    "origin": it.origin,
                    "resource_id": it.resource.id,
                    "title": it.resource.title,
                    "start": round(t, 2),
                    "duration": round(it.resource.duration_s, 3),
                }
            )
            t += it.resource.duration_s

        for it in mine:
            if it.pos == "pre":
                insert(it, entries)
        inner: dict[int, list[Item]] = {}
        for it in mine:
            if it.pos in ("before", "after"):
                inner.setdefault(_gap_of(c, it), []).append(it)
        cuts = [0, *sorted(inner), len(c.blocks)]
        for k in range(len(cuts) - 1):
            a, z = cuts[k], cuts[k + 1]
            if k > 0:
                for it in inner[a]:
                    insert(it, entries)
            if z > a:
                part = c.blocks[a:z]
                dur = sum(b.seconds + b.pause_s for b in part)
                dur += (LEAD_S if a == 0 else 0) + (END_S if z == len(c.blocks) else 0)
                entries.append(
                    {
                        "kind": "narration",
                        "start": round(t, 2),
                        "duration": round(dur, 2),
                        "first": part[0].label,
                        "last": part[-1].label,
                        "blocks": len(part),
                    }
                )
                t += dur
        for it in mine:
            if it.pos == "post":
                insert(it, entries)
        out.append(
            {
                "sid": c.sid,
                "idx": c.idx,
                "title": c.title,
                "start": round(start, 2),
                "duration": round(t - start, 2),
                "entries": entries,
            }
        )
        if n < len(live) - 1:
            t += CHAPTER_GAP_S
    return out, round(t, 1)


def overview(db: Session, v: ScriptVersion) -> dict[str, Any]:
    """Alles für die Oberfläche: Aufbau, Ebenen, wirksames Ergebnis, Abspielfolge, Hinweise."""
    chapters = structure(db, v)
    script = load_layer(db, v.id, "script")
    production = load_layer(db, v.id, "production")
    for_script = resolve(db, v, chapters, with_production=False)
    full = resolve(db, v, chapters)
    seq_script, total_script = sequence(chapters, for_script.items)
    seq, total = sequence(chapters, full.items)
    return {
        "version": {"id": v.id, "number": v.number, "status": v.status, "title": v.title},
        "structure": structure_dict(chapters),
        "layers": {"script": layer_dict(script), "production": layer_dict(production)},
        "script": {
            "uses": for_script.uses,
            "problems": for_script.problems,
            "sequence": seq_script,
            "total_seconds": total_script,
            **cost(for_script.items),
        },
        "production": {
            "uses": full.uses,
            "problems": [] if production.skip_all else full.problems,
            "sequence": sequence(chapters, [])[0] if production.skip_all else seq,
            "total_seconds": sequence(chapters, [])[1] if production.skip_all else total,
            **cost([] if production.skip_all else full.items),
        },
        "estimated": True,
    }


def cost(items: list[Item]) -> dict[str, Any]:
    return _cost([(i.resource.id, i.resource.duration_s) for i in items])


def frozen_cost(items: list[dict[str, Any]]) -> dict[str, Any]:
    return _cost([(i["resource_id"], float(i["duration_s"] or 0)) for i in items])


def _cost(uses: list[tuple[str, float]]) -> dict[str, Any]:
    from ..config import get_settings

    rate = get_settings().export_sample_rate
    seconds = sum(d for _, d in uses)
    copies = sum(dict(uses).values())
    # Montage, WAV-Master, zweimal MP3 (128 kbit/s), M4B (96 kbit/s) und Arbeitskopien
    size = seconds * (2 * rate * FRAME + 2 * 16_000 + 12_000) + copies * rate * FRAME
    return {"count": len(uses), "added_seconds": round(seconds, 1), "added_bytes": int(size)}


# ---------------------------------------------------------------------------
# Eingefrorener Stand einer Produktion
# ---------------------------------------------------------------------------
def freeze(items: list[Item]) -> list[dict[str, Any]]:
    return [
        {
            "key": f"{it.key}@{it.anchor}",
            "resource_id": it.resource.id,
            "title": it.resource.title,
            "resource_type": it.resource.resource_type,
            "stored_path": it.resource.stored_path,
            "sha256": it.resource.sha256,
            "size_bytes": it.resource.size_bytes,
            "duration_s": it.resource.duration_s,
            "sample_rate": it.resource.sample_rate,
            "channels": it.resource.channels,
            "codec": it.resource.codec,
            "license_code": it.resource.license_code,
            "license_version": it.resource.license_version,
            "author": it.resource.author,
            "source_url": it.resource.source_url,
            "license_note": it.resource.license_note,
            "scope": it.scope,
            "origin": it.origin,
            "chapter_sid": it.chapter_sid,
            "pos": it.pos,
            "block_sid": it.block_sid,
        }
        for it in items
    ]


# Eingefrorener Stand ``by``: „setting“ = Schalter „Ohne zusätzliche Audioressourcen“ in Schritt 7 galt, sein
# Umlegen macht die Produktion veraltet. „request“ = beim Start ausdrücklich verlangt, Schalter egal.
# Ältere Stände ohne diese Angabe: ohne Ressourcen gilt als verlangt, mit Ressourcen als Schalter.
SKIPPED: dict[str, Any] = {"version": 1, "skipped": True, "items": []}


def current(db: Session, v: ScriptVersion) -> dict[str, Any]:
    """Abspielfolge ohne Prüfung und ohne „Ohne zusätzliche Audioressourcen“ (siehe ``changed_since``)."""
    if not library.listing(db, v.project_id):
        return {"version": 1, "skipped": False, "items": []}
    return {"version": 1, "skipped": False, "items": freeze(resolve(db, v, structure(db, v)).items)}


def ensure_playable(problems: list[dict[str, Any]]) -> None:
    blocking = [p for p in problems if p["blocking"]]
    if blocking:
        more = f" (und {len(blocking) - 3} weitere)" if len(blocking) > 3 else ""
        raise Conflict(
            "Audioressourcen verhindern die Produktion: "
            + " ".join(p["message"] for p in blocking[:3])
            + more,
            "In Schritt 7 korrigieren, die Ressource ausschließen oder „Ohne zusätzliche Audioressourcen "
            "produzieren“ wählen.",
        )


def snapshot(db: Session, v: ScriptVersion, *, skip: bool | None) -> dict[str, Any]:
    """Geprüfter, unveränderlicher Stand für eine neue Produktion (``skip=None``: Wahl aus Schritt 7)."""
    by = "setting" if skip is None else "request"
    if skip or (skip is None and load_layer(db, v.id, "production").skip_all):
        return {**SKIPPED, "by": by}
    if not library.listing(db, v.project_id):
        return {"version": 1, "skipped": False, "by": by, "items": []}
    res = resolve(db, v, structure(db, v))
    ensure_playable(res.problems)
    items = freeze(res.items)
    verify_all(items)
    return {"version": 1, "skipped": False, "by": by, "items": items}


def verify_all(items: list[dict[str, Any]]) -> None:
    done: set[str] = set()
    for it in items:
        if it["stored_path"] not in done:
            verify_original(it)
            done.add(it["stored_path"])


def check_rights(db: Session, items: list[dict[str, Any]]) -> None:
    """Rechte und Lizenz bei jedem (Wieder-)Start erneut prüfen – wie bei Stimmen."""
    for rid in {i["resource_id"] for i in items}:
        r = db.get(AudioResource, rid)
        if r is None or r.rights_confirmed_at is None:
            raise UserFacingError(
                f"Die Nutzungsrechte für „{r.title if r else 'eine Audioressource'}“ sind nicht bestätigt.",
                "In Schritt 1 bestätigen oder eine neue Produktion ohne diese Ressource starten.",
                403,
            )
        lic = library.license_problem(db, r)
        if lic:
            raise UserFacingError(f"„{r.title}“: {lic[0]}", lic[1], 403)


def signature(inserts: dict[str, Any] | None) -> list[list[Any]]:
    """Gleiche Signatur = gleiche Einfügungen in gleicher Folge mit gleichem Nachweis."""
    return [
        [
            i["chapter_sid"],
            i["pos"],
            i.get("block_sid"),
            i["sha256"],
            i.get("license_code"),
            i.get("license_version"),
            i.get("author"),
            i.get("source_url"),
            i.get("title") if i.get("license_code") != "own" or i.get("author") else "",
            # Nur bei besonderen Lizenzen steht der Nachweis in den Credits (siehe attribution_items)
            i.get("license_note") or "" if i.get("license_code") == "other" else "",
        ]
        for i in (inserts or {}).get("items", [])
    ]


def changed_since(db: Session, v: ScriptVersion, inserts: dict[str, Any] | None) -> bool:
    """Würde eine neue Produktion andere Audioressourcen, Reihenfolge oder Nachweise enthalten?"""
    frozen = inserts or {}
    if frozen.get("skipped") and frozen.get("by") != "setting":
        return False  # beim Start ausdrücklich ohne Audioressourcen verlangt
    if frozen.get("by") != "request" and load_layer(db, v.id, "production").skip_all:
        return bool(frozen.get("items"))
    return signature(inserts) != signature(current(db, v))


# ---------------------------------------------------------------------------
# Vorschau
# ---------------------------------------------------------------------------
def preview_items(
    items: list[dict[str, Any]], chapters: list[Chapter], chosen: list[tuple[str, list[str]]]
) -> list[dict[str, Any]]:
    """Einfügungen, die in den Ausschnitt fallen: Kapitelanfang nur mit erstem, -ende nur mit letztem
    Block; im Inneren nur zwischen enthaltenen Blöcken."""
    by_sid = {c.sid: c for c in chapters}
    out = []
    for sid, sids in chosen:
        c = by_sid[sid]
        has = set(sids)
        starts, ends = c.blocks[0].sid in has, c.blocks[-1].sid in has
        for it in items:
            if it["chapter_sid"] != sid:
                continue
            if (
                (it["pos"] == "pre" and starts)
                or (it["pos"] == "post" and ends)
                or (it["pos"] in ("before", "after") and it["block_sid"] in has)
            ):
                out.append(it)
    return out


def boundary_blocks(chapters: list[Chapter], it: dict[str, Any], limit_s: float = 12.0) -> set[str]:
    """Textabschnitte rund um eine Einfügung für die Hörprobe des Übergangs."""
    live = [c for c in chapters if c.blocks]
    ci = next(i for i, c in enumerate(live) if c.sid == it["chapter_sid"])
    c = live[ci]
    if it["pos"] == "pre":
        gap = 0
    elif it["pos"] == "post":
        gap = len(c.blocks)
    else:
        i = next(k for k, b in enumerate(c.blocks) if b.sid == it["block_sid"])
        gap = i if it["pos"] == "before" else i + 1
    before = c.blocks[:gap] or (live[ci - 1].blocks if ci else [])
    after = c.blocks[gap:] or (live[ci + 1].blocks if ci + 1 < len(live) else [])
    chosen: set[str] = set()
    for part in (list(reversed(before)), after):
        total = 0.0
        for b in part:
            chosen.add(b.sid)
            total += b.seconds
            if total >= limit_s:
                break
    return chosen


def attribution_items(inserts: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Nachweise für tatsächlich eingefügte Ressourcen mit Lizenz- oder Urheberangabe."""
    out: dict[str, dict[str, Any]] = {}
    for i in (inserts or {}).get("items", []):
        code = i.get("license_code") or "own"
        if code == "own" and not i.get("author"):
            continue
        hit = out.get(i["resource_id"])
        if hit:
            hit["uses"] += 1
            continue
        url = licenses.license_url(code, i.get("license_version") or "")
        out[i["resource_id"]] = {
            "asset_id": i["resource_id"],
            "title": i["title"],
            "author": i.get("author") or "",
            "author_url": "",
            "provider": "resource",
            "provider_label": "Eigene Datei (Audioressource)",
            "upstream_source": "",
            "provider_item_id": "",
            "source_url": i.get("source_url") or "",
            "license_code": code,
            "license_version": i.get("license_version") or "",
            "license_label": licenses.license_label(code, i.get("license_version") or ""),
            "license_url": url,
            "attribution": licenses.attribution_text(
                title=i["title"],
                author=i.get("author") or "",
                code=code,
                version=i.get("license_version") or "",
                url=url,
                source_url=i.get("source_url") or "",
            )
            + (f" – {i['license_note']}" if code == "other" and i.get("license_note") else ""),
            "attribution_required": licenses.needs_attribution(code),
            "quality": "original",
            "sha256": i["sha256"],
            "imported_at": "",
            "edit_notes": "",
            "modified": False,  # vollständig und unverändert eingefügt
            "uses": 1,
        }
    return list(out.values())
