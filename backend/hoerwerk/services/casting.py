"""Besetzungsabgleich: Welche Personen der Geschichte haben (noch) keine Stimme?

Drei Quellen werden zusammengeführt – vorher kannten sie sich nicht:

* **Rollen** (Schritt 3; tragen die Ausgabestimme, ``Role.voice_id``)
* **Figuren der Serienbibel** (Name + Beschreibung aus den Transkripten, Schritt 5)
* **Verwendung in der aktuellen Skriptfassung** (Blöcke je Rolle, Rollen im Handlungsplan)

Die Zuordnung Figur ↔ Rolle erfolgt über die ausdrückliche Verknüpfung (``Role.bible_name``), sonst über
den gleichen Namen und zuletzt über einen eindeutigen Teilnamen („Lena“ ↔ „Lena Berg“). Für Rollen ohne
bestätigte Stimme entstehen Textvorgaben (Stimmbeschreibung + Probesatz) – regelbasiert oder über die
Text-KI-Aufgabe „Stimmen beschreiben“ – aus denen das Stimmdesign Varianten erzeugt.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import UserFacingError
from ..models import (
    Role,
    ScriptBlock,
    ScriptVersion,
    SeriesBible,
    VoiceDesignCandidate,
    VoiceProfile,
    VoiceVersion,
)

# Reihenfolge = Dringlichkeit in der Oberfläche
STATUS_LABEL = {
    "role_missing": "Rolle fehlt",
    "voice_missing": "Stimme fehlt",
    "locked": "Stimme gesperrt",
    "confirm": "Stimme bestätigen",
    "ready": "Besetzt",
}

# Anrede, Titel und Verwandtschaft zählen beim Teilnamen-Abgleich nicht als Namensbestandteil
_TITLE_WORDS = {
    "herr",
    "frau",
    "fräulein",
    "dr",
    "doktor",
    "prof",
    "professor",
    "kommissar",
    "kommissarin",
    "kapitän",
    "kapitänin",
    "pfarrer",
    "tante",
    "onkel",
    "oma",
    "opa",
    "großvater",
    "großmutter",
    "der",
    "die",
    "das",
    "von",
    "van",
    "de",
    "und",
    "alte",
    "alter",
    "junge",
    "kleine",
    "kleiner",
}

NEUTRAL_SENTENCE = (
    "Manchmal beginnt alles mit einer kleinen Entscheidung, und plötzlich ist nichts mehr, wie es war."
)
MAX_INSTRUCT = 1000
MAX_SAMPLE = 500


# ---------------------------------------------------------------------------
# Namen
# ---------------------------------------------------------------------------
def name_key(name: str | None) -> str:
    s = unicodedata.normalize("NFKC", name or "").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def name_tokens(name: str | None) -> set[str]:
    return {t for t in name_key(name).split() if len(t) >= 2 and t not in _TITLE_WORDS}


def clean_sample(text: str | None) -> str:
    """Probesatz ohne Regie in Klammern (er wird gesprochen und später exakter Referenztext)."""
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", text or "")
    return re.sub(r"\s+", " ", s).strip()[:MAX_SAMPLE]


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + " …"


@dataclass
class Character:
    name: str
    description: str


def bible_characters(db: Session, project_id: str) -> tuple[list[Character], dict[str, Any] | None]:
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    if b is None or not b.content:
        return [], None
    seen: set[str] = set()
    out: list[Character] = []
    for c in (b.content or {}).get("characters") or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        key = name_key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(Character(name[:120], str(c.get("description") or "").strip()))
    return out, dict(b.content)


def match_characters(roles: list[Role], chars: list[Character]) -> dict[str, tuple[int, str]]:
    """Rolle → (Index der Figur, Art der Zuordnung: linked|name|partial). Jede Figur höchstens einmal."""
    out: dict[str, tuple[int, str]] = {}
    used: set[int] = set()
    by_key = {name_key(c.name): i for i, c in enumerate(chars)}
    # 1. ausdrückliche Verknüpfung, 2. gleicher Name
    for how, key_of in (("linked", lambda r: r.bible_name), ("name", lambda r: r.name)):
        for r in roles:
            if r.id in out:
                continue
            k = name_key(key_of(r))
            i = by_key.get(k) if k else None
            if i is not None and i not in used:
                out[r.id] = (i, how)
                used.add(i)
    # 3. eindeutiger Teilname in beide Richtungen (nicht für Rollen mit gelöster Verknüpfung)
    rest = [r for r in roles if r.id not in out and not r.bible_name]
    cand: dict[str, list[int]] = {}
    for r in rest:
        rt = name_tokens(r.name)
        if not rt:
            continue
        cand[r.id] = [
            i
            for i, c in enumerate(chars)
            if i not in used and (ct := name_tokens(c.name)) and (rt <= ct or ct <= rt)
        ]
    # Schrittweise: eindeutige Paare zuerst, danach werden die übrigen Kandidatenlisten kürzer
    changed = True
    while changed:
        changed = False
        singles: dict[int, list[str]] = {}
        for rid, idxs in cand.items():
            avail = [i for i in idxs if i not in used]
            if len(avail) == 1:
                singles.setdefault(avail[0], []).append(rid)
        for i, rids in singles.items():
            if len(rids) == 1:  # zwei Rollen mit derselben einzigen Figur bleiben offen
                out[rids[0]] = (i, "partial")
                used.add(i)
                del cand[rids[0]]
                changed = True
    return out


# ---------------------------------------------------------------------------
# Skriptbezug
# ---------------------------------------------------------------------------
def current_version(db: Session, project_id: str) -> ScriptVersion | None:
    """Entwurf, sonst neueste freigegebene, sonst neueste Fassung (wie die Oberfläche in Schritt 5)."""
    rows = db.scalars(
        select(ScriptVersion)
        .where(ScriptVersion.project_id == project_id, ScriptVersion.status != "archived")
        .order_by(ScriptVersion.number.desc())
    ).all()
    return (
        next((v for v in rows if v.status == "draft"), None)
        or next((v for v in rows if v.status == "approved"), None)
        or (rows[0] if rows else None)
    )


def script_usage(db: Session, v: ScriptVersion | None) -> tuple[dict[str, int], dict[str, tuple[int, str]]]:
    """(Blöcke mit gesprochenem Text je Rollen-ID, {Namensschlüssel: (Szenen im Handlungsplan, Name)})."""
    from .script import spoken_text

    blocks: dict[str, int] = {}
    scenes: dict[str, tuple[int, str]] = {}
    if v is None:
        return blocks, scenes
    for role_id, text in db.execute(
        select(ScriptBlock.role_id, ScriptBlock.text).where(ScriptBlock.version_id == v.id)
    ):
        if role_id and spoken_text(text):
            blocks[role_id] = blocks.get(role_id, 0) + 1
    for ch in (v.outline or {}).get("chapters") or []:
        for sc in ch.get("scenes") or []:
            names = {name_key(str(x)): str(x) for x in sc.get("roles") or []}
            for key, label in names.items():
                if key:
                    n, first = scenes.get(key, (0, label))
                    scenes[key] = (n + 1, first)
    return blocks, scenes


# ---------------------------------------------------------------------------
# Übersicht
# ---------------------------------------------------------------------------
def _voice_info(db: Session, voice: VoiceProfile | None) -> dict[str, Any] | None:
    if voice is None:
        return None
    versions = db.scalars(select(VoiceVersion.id).where(VoiceVersion.voice_id == voice.id)).all()
    candidates = db.scalars(
        select(VoiceDesignCandidate.id).where(VoiceDesignCandidate.voice_id == voice.id)
    ).all()
    return {
        "id": voice.id,
        "name": voice.name,
        "kind": voice.kind,
        "locked": voice.locked,
        "confirmed": bool(voice.current_version_id),
        "versions": len(versions),
        "candidates": len(candidates),
    }


def role_status(voice: dict[str, Any] | None) -> str:
    if voice is None:
        return "voice_missing"
    if voice["locked"]:
        return "locked"
    if voice["confirmed"]:
        return "ready"
    return "confirm"


def overview(db: Session, project_id: str) -> dict[str, Any]:
    roles = list(db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.created_at)))
    chars, bible = bible_characters(db, project_id)
    matches = match_characters(roles, chars)
    v = current_version(db, project_id)
    blocks, scenes = script_usage(db, v)
    voices = {p.id: p for p in db.scalars(select(VoiceProfile).where(VoiceProfile.project_id == project_id))}
    from . import role_policy, voice_basis

    index = voice_basis.Index.load(db, project_id)
    persons: list[dict[str, Any]] = []
    role_keys: set[str] = set()
    for r in roles:
        m = matches.get(r.id)
        ch = chars[m[0]] if m else None
        role_keys.add(name_key(r.name))
        voice = _voice_info(db, voices.get(r.voice_id or ""))
        persons.append(
            {
                "key": r.id,
                "name": r.name,
                "role_id": r.id,
                "role_kind": r.kind,
                "role_origin": r.origin or "",
                "color": r.color,
                "description": r.description or "",
                "bible_name": ch.name if ch else None,
                "bible_description": ch.description if ch else "",
                "bible_match": m[1] if m else None,
                "linked_name": r.bible_name,
                "blocks": blocks.get(r.id, 0),
                "scenes": scenes.get(name_key(r.name), (0, ""))[0],
                "voice": voice,
                "brief": {
                    "instruct": r.voice_instruct or "",
                    "sample": r.voice_sample or "",
                    "origin": r.voice_brief_origin or "",
                },
                "status": role_status(voice),
                # Hörproben aus Schritt 3 zugeordnet: Stimme nur als Referenzstimme
                "reference_required": voice_basis.reference_required(db, r, index),
            }
        )
    matched = {i for i, _ in matches.values()}
    for i, c in enumerate(chars):
        if i in matched:
            continue
        persons.append(
            {
                "key": f"bible:{name_key(c.name)}",
                "name": c.name,
                "role_id": None,
                "role_kind": None,
                "role_origin": None,
                "color": None,
                "description": "",
                "bible_name": c.name,
                "bible_description": c.description,
                "bible_match": None,
                "linked_name": None,
                "blocks": 0,
                "scenes": scenes.get(name_key(c.name), (0, ""))[0],
                "voice": None,
                "brief": {"instruct": "", "sample": "", "origin": ""},
                "status": "role_missing",
                "reference_required": False,
            }
        )
    # Namen aus dem (ggf. manuell bearbeiteten) Handlungsplan ohne Rolle und ohne Bibeleintrag
    char_keys = {name_key(c.name) for c in chars}
    for key, (n, label) in scenes.items():
        if key in role_keys or key in char_keys:
            continue
        persons.append(
            {
                "key": f"outline:{key}",
                "name": label[:120],
                "role_id": None,
                "role_kind": None,
                "role_origin": None,
                "color": None,
                "description": "",
                "bible_name": None,
                "bible_description": "",
                "bible_match": None,
                "linked_name": None,
                "blocks": 0,
                "scenes": n,
                "voice": None,
                "brief": {"instruct": "", "sample": "", "origin": ""},
                "status": "role_missing",
                "reference_required": False,
            }
        )
    summary = {k: sum(1 for p in persons if p["status"] == k) for k in STATUS_LABEL}
    summary["total"] = len(persons)
    # Was die Freigabe des Skripts blockiert: Rollen mit Text ohne bestätigte Stimme
    summary["script_missing"] = sum(1 for p in persons if p["blocks"] and p["status"] != "ready")
    return {
        "persons": persons,
        "summary": summary,
        "status_labels": STATUS_LABEL,
        "script": {"version_id": v.id, "number": v.number, "status": v.status, "title": v.title}
        if v
        else None,
        "bible": {"characters": len(chars)} if bible is not None else None,
        "existing_roles_only": role_policy.is_strict(db, project_id),
    }


# ---------------------------------------------------------------------------
# Rollen aus Figuren
# ---------------------------------------------------------------------------
def create_roles_from_bible(db: Session, project_id: str, names: list[str]) -> list[Role]:
    """Legt für Figuren der Serienbibel Rollen an (Beschreibung und Verknüpfung aus der Bibel).

    Bereits zugeordnete Figuren werden übersprungen; unbekannte Namen sind ein Fehler.
    """
    from . import role_policy
    from .speakers import clean_name, color_for

    role_policy.forbid_new_roles(db, project_id)
    chars, _ = bible_characters(db, project_id)
    by_key = {name_key(c.name): c for c in chars}
    roles = list(db.scalars(select(Role).where(Role.project_id == project_id)))
    matched = {chars[i].name for i, _ in match_characters(roles, chars).values()}
    unknown = [n for n in names if name_key(n) not in by_key]
    if unknown:
        raise UserFacingError(
            "Diese Figuren stehen nicht in der Serienbibel: " + ", ".join(unknown[:5]),
            "Lade die Besetzung neu – die Serienbibel wurde vielleicht inzwischen geändert.",
        )
    taken = {name_key(r.name) for r in roles}
    created: list[Role] = []
    for n in dict.fromkeys(names):
        c = by_key[name_key(n)]
        if c.name in matched:
            continue
        name = clean_name(c.name)
        if name_key(name) in taken:
            continue
        r = Role(
            project_id=project_id,
            name=name,
            kind="character",
            description=c.description[:2000],
            color=color_for(len(roles) + len(created)),
            confirmed=True,
            origin="bible",
            bible_name=c.name,
        )
        db.add(r)
        created.append(r)
        taken.add(name_key(name))
        matched.add(c.name)
    db.flush()
    return created


def ensure_outline_roles(db: Session, project_id: str, characters: list[dict[str, Any]]) -> list[Role]:
    """Rollen für neue Figuren aus dem Handlungsplan (sonst könnten die Szenen sie nicht verwenden)."""
    from . import role_policy
    from .speakers import clean_name, color_for

    role_policy.forbid_new_roles(db, project_id)
    roles = list(db.scalars(select(Role).where(Role.project_id == project_id)))
    taken = {name_key(r.name) for r in roles}
    created: list[Role] = []
    for c in characters:
        name = clean_name(str(c.get("name") or ""))
        if not name_key(name) or name_key(name) in taken:
            continue
        r = Role(
            project_id=project_id,
            name=name,
            kind="character",
            description=str(c.get("description") or "")[:2000],
            color=color_for(len(roles) + len(created)),
            confirmed=True,
            suggested=True,
            origin="outline",
        )
        db.add(r)
        created.append(r)
        taken.add(name_key(name))
    db.flush()
    return created


# ---------------------------------------------------------------------------
# Textvorgaben für das Stimmdesign
# ---------------------------------------------------------------------------
_FEMALE = re.compile(
    r"\b(frau|mädchen|mutter|großmutter|oma|tochter|schwester|tante|nichte|königin|prinzessin|witwe|"
    r"sie ist|\w+(?:erin|istin|orin|antin|entin|ärin))\b"
)
_MALE = re.compile(r"\b(mann|vater|großvater|opa|sohn|bruder|onkel|neffe|könig|prinz|witwer|herr|er ist)\b")
_CHILD = re.compile(r"\b(kind|kindlich|mädchen|schüler(?:in)?)\b")
_AGE = re.compile(r"\b(\d{1,3})\s*-?\s*jährig")
_YOUNG = re.compile(r"\b(jung|junge[rn]?|jugendlich\w*|teenager|studentin|student|zwanzig\w*)\b")
_OLD = re.compile(r"\b(alt|alte[rn]?|älter\w*|greis\w*|großvater|großmutter|oma|opa|rentner\w*|betagt\w*)\b")


def _voice_traits(text: str) -> str:
    """Hörbare Grundmerkmale (Geschlecht, Alter) aus einer Figurenbeschreibung – bewusst vorsichtig."""
    t = unicodedata.normalize("NFKC", text or "").lower()
    female, male = bool(_FEMALE.search(t)), bool(_MALE.search(t))
    gender = "Weibliche" if female and not male else "Männliche" if male and not female else ""
    years = _AGE.search(t)
    age = ""
    if years:
        y = int(years.group(1))
        age = (
            "kindlich und hell"
            if y < 14
            else "jung und frisch"
            if y < 30
            else "älter und reif"
            if y >= 60
            else ""
        )
    elif _CHILD.search(t) and not _OLD.search(t):
        age = "kindlich und hell"
    elif _OLD.search(t):
        age = "älter und reif"
    elif _YOUNG.search(t):
        age = "jung und frisch"
    if gender:
        return f"{gender} Stimme" + (f", {age}" if age else "")
    if age:
        return f"Stimme {age}"
    return "Eigenständige, gut unterscheidbare Stimme"


def rule_brief(
    name: str, kind: str, description: str, *, tone: str = "", setting: str = ""
) -> tuple[str, str]:
    """Regelbasierte Vorgabe ohne Text-KI: Merkmale aus der Beschreibung, Probesatz neutral."""
    desc = _clip(description, 320)
    if kind == "narrator":
        instruct = (
            "Ruhige, gut verständliche Erzählstimme für ein deutschsprachiges Hörbuch; warm, "
            "gleichmäßiges Tempo, klare Aussprache."
        )
        if tone:
            instruct += f" Grundton der Geschichte: {_clip(tone, 160)}."
        return instruct[:MAX_INSTRUCT], NEUTRAL_SENTENCE
    instruct = _voice_traits(f"{name} {description}") + ", Deutsch, natürliche und deutliche Aussprache."
    if desc:
        instruct += f" Passend zur Figur: {desc}"
        if not desc.endswith((".", "!", "?", "…")):
            instruct += "."
    first = name.split()[0] if name.split() else name
    return instruct[:MAX_INSTRUCT], clean_sample(f"Ich bin {first}. {NEUTRAL_SENTENCE}")


def brief_source(r: Role, ch: Character | None, *, external: bool) -> str:
    """Beschreibung, aus der die Vorgabe entsteht.

    Extern nur aus der (Freigabe-)Bibel oder vom Nutzer bzw. vom Handlungsplan stammenden Texten –
    nie die Begründung eines Rollenvorschlags (sie kann Transkriptzitate enthalten).
    """
    if ch is not None and ch.description:
        return ch.description
    if external and ((r.suggested and r.origin != "outline") or r.origin in ("speaker", "")):
        return ""
    return r.description or ""


def apply_rule_briefs(
    db: Session, project_id: str, role_ids: list[str], *, overwrite: bool, only_empty: bool = False
) -> int:
    """Regelbasierte Vorgaben. ``only_empty``: nur fehlende ergänzen (eine vorhandene Beschreibung bleibt,
    ein fehlender Probesatz wird ergänzt); ohne ``overwrite`` bleiben manuell bearbeitete Vorgaben erhalten.
    """
    roles = _roles(db, project_id, role_ids)
    chars, bible = bible_characters(db, project_id)
    matches = match_characters(list(db.scalars(select(Role).where(Role.project_id == project_id))), chars)
    tone = str((bible or {}).get("tone") or "")
    n = 0
    for r in roles:
        m = matches.get(r.id)
        ch = chars[m[0]] if m else None
        instruct, sample = rule_brief(r.name, r.kind, brief_source(r, ch, external=False), tone=tone)
        if only_empty and r.voice_instruct.strip():
            if not r.voice_sample.strip():
                r.voice_sample = sample  # Probesatz ergänzen, Beschreibung und Herkunft bleiben
            continue
        if not overwrite and r.voice_brief_origin == "manual":
            continue
        r.voice_instruct, r.voice_sample, r.voice_brief_origin = instruct, sample, "rules"
        n += 1
    return n


def _roles(db: Session, project_id: str, role_ids: list[str]) -> list[Role]:
    roles = list(
        db.scalars(select(Role).where(Role.project_id == project_id, Role.id.in_(role_ids or ["-"])))
    )
    if len(roles) != len(set(role_ids)):
        raise UserFacingError("Mindestens eine Rolle gehört nicht zu diesem Projekt.")
    return sorted(roles, key=lambda r: role_ids.index(r.id))


# ---------------------------------------------------------------------------
# Eingabe für die Text-KI-Aufgabe „Stimmen beschreiben“
# ---------------------------------------------------------------------------
BRIEF_BATCH = 10


@dataclass
class BriefInput:
    items: list[dict[str, Any]]  # {ref, role_id, name, kind, description}
    tone: str
    setting: str

    def batches(self) -> list[list[dict[str, Any]]]:
        return [self.items[i : i + BRIEF_BATCH] for i in range(0, len(self.items), BRIEF_BATCH)]


def brief_input(db: Session, project_id: str, role_ids: list[str], *, external: bool) -> BriefInput:
    from ..textai.inputs import release_bible

    if not role_ids:
        raise UserFacingError("Wähle mindestens eine Rolle für die Stimmbeschreibung.")
    roles = _roles(db, project_id, role_ids)
    if external:
        rb = release_bible(db, project_id)
        content: dict[str, Any] = rb.content if rb is not None else {}
        chars = [
            Character(str(c.get("name") or "")[:120], str(c.get("description") or ""))
            for c in content.get("characters") or []
            if isinstance(c, dict) and c.get("name")
        ]
    else:
        chars, bc = bible_characters(db, project_id)
        content = bc or {}
    all_roles = list(db.scalars(select(Role).where(Role.project_id == project_id)))
    matches = match_characters(all_roles, chars)
    items = []
    for i, r in enumerate(roles):
        m = matches.get(r.id)
        ch = chars[m[0]] if m else None
        items.append(
            {
                "ref": f"F{i + 1}",
                "role_id": r.id,
                "name": r.name,
                "kind": r.kind,
                "description": _clip(brief_source(r, ch, external=external), 500),
            }
        )
    return BriefInput(
        items, _clip(str(content.get("tone") or ""), 300), _clip(str(content.get("setting") or ""), 400)
    )


def brief_fingerprint(db: Session, project_id: str) -> str:
    """Quellenstand für Freigaben: Freigabefassung der Bibel und die übertragbaren Rollenangaben."""
    from ..textai.inputs import release_bible
    from .writing import fingerprint

    rb = release_bible(db, project_id)
    roles = db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.id)).all()
    return fingerprint(
        [
            rb.content if rb else None,
            [(r.id, r.name, r.kind, brief_source(r, None, external=True)) for r in roles],
        ]
    )


def store_ai_briefs(
    db: Session, project_id: str, items: list[dict[str, Any]], results: dict[str, Any], *, overwrite: bool
) -> int:
    """Übernimmt Antworten der Text-KI; manuell bearbeitete Vorgaben bleiben ohne ``overwrite`` erhalten."""
    n = 0
    for it in items:
        res = results.get(it["ref"])
        r = db.get(Role, it["role_id"])
        if res is None or r is None or r.project_id != project_id:
            continue
        if r.voice_brief_origin == "manual" and not overwrite:
            continue
        r.voice_instruct = str(res.instruct).strip()[:MAX_INSTRUCT]
        r.voice_sample = clean_sample(res.sample) or r.voice_sample
        r.voice_brief_origin = "ai"
        n += 1
    return n


# ---------------------------------------------------------------------------
# Stimmen entwerfen
# ---------------------------------------------------------------------------
def design_targets(db: Session, project_id: str, role_ids: list[str]) -> list[tuple[Role, str | None]]:
    """(Rolle, Grund zum Überspringen oder None). Nur Rollen ohne Stimme bzw. mit unbestätigter
    Design-Stimme; Standard-/Referenzstimmen und bestätigte Stimmen werden nicht angetastet."""
    from . import voice_basis

    index = voice_basis.Index.load(db, project_id)
    out: list[tuple[Role, str | None]] = []
    for r in _roles(db, project_id, role_ids):
        v = db.get(VoiceProfile, r.voice_id) if r.voice_id else None
        if voice_basis.reference_required(db, r, index) and not (v and v.current_version_id):
            out.append((r, "Hörprobe aus Schritt 3 vorhanden – Referenzstimme verwenden"))
        elif v is None:
            out.append((r, None))
        elif v.locked:
            out.append((r, "Stimme gesperrt"))
        elif v.current_version_id:
            out.append((r, "bereits besetzt"))
        elif v.kind != "design":
            out.append((r, "andere Stimmart gewählt"))
        else:
            out.append((r, None))
    return out
