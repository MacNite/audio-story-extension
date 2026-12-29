"""„Nur vorhandene Rollen verwenden“: eine zentrale Auflösung und Prüfung der erlaubten Rollen.

Gilt für jeden Weg, auf dem Texte entstehen oder übernommen werden – lokale Modelle, externe Anbieter,
externer Chat, Importe und direkte API-Aufrufe. Grundlage sind Rollen-IDs aus Schritt 3; Namen werden erst
hier in ihre kanonische Schreibweise aufgelöst. Erlaubt sind nur **bestätigte** Rollen, optional eingegrenzt
auf die Rollenauswahl der Fassung. Es wird nie ein Ersatz angelegt, auch kein Erzähler.

Mit ausgeschalteter Einstellung ist ``strict`` falsch und alles verhält sich wie zuvor.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import Conflict
from ..models import Project, Role, ScriptBlock, ScriptVersion, SeriesBible
from . import writing

ROLES_PARAM = "_roles"  # Rollenstand eines Auftrags (nur Prüfsumme und Anzahl, keine Namen)
STAMP = "role_policy"  # Rollenstand eines Ergebnisses (Serienbibel, Handlungsplan)
STEP3 = "Ordne und bestätige die Rollen in Schritt 3 „Sprecher und Hörproben“."
# Vorlagen, die ausdrücklich ohne Erzähler auskommen
_NO_NARRATOR = re.compile(r"ohne\s+erz[äa]hl|(nur|reine[rs]?)\s+dialog", re.IGNORECASE)


class RoleLimit(Conflict):
    """Verstoß gegen „Nur vorhandene Rollen verwenden“ – nichts wurde gespeichert."""

    kind = "role_limit"


@dataclass(frozen=True)
class RolePolicy:
    strict: bool
    names: list[str]
    ids: dict[str, str]  # kanonischer Name → Rollen-ID
    narrator_id: str | None = None
    fingerprint: str = ""  # leer ohne Einschränkung
    excluded: list[str] = field(default_factory=list)  # bekannte, aber nicht zugelassene Rollennamen

    @property
    def limit(self) -> writing.RoleLimits | None:
        """Vorgabe für Prompts und Prüfungen; ``None`` ohne Einschränkung."""
        return writing.RoleLimits(tuple(self.names), tuple(self.excluded)) if self.strict else None

    def stamp(self) -> dict[str, Any] | None:
        if not self.strict:
            return None
        return {"fingerprint": self.fingerprint, "role_ids": sorted(self.ids.values())}


def is_strict(db: Session, project_id: str) -> bool:
    return bool(db.scalar(select(Project.existing_roles_only).where(Project.id == project_id)))


def _roles(db: Session, project_id: str) -> list[Role]:
    return list(
        db.scalars(select(Role).where(Role.project_id == project_id).order_by(Role.created_at, Role.id))
    )


def selected_role_ids(roles: list[Role], names: Iterable[Any]) -> list[str]:
    """Rollenauswahl einer Vorlage (Namen) in stabile IDs übersetzen; Unbekanntes wird ausgelassen."""
    by_name: dict[str, list[str]] = {}
    for r in roles:
        by_name.setdefault(writing._norm(r.name), []).append(r.id)
    out = [by_name[k][0] for n in names if (k := writing._norm(str(n))) in by_name and len(by_name[k]) == 1]
    return list(dict.fromkeys(out))


def bind_selection(db: Session, project_id: str, settings: dict[str, Any]) -> dict[str, Any]:
    """Hält zur Rollenauswahl die IDs fest, damit Umbenennen oder Löschen später erkannt wird."""
    if "roles" not in settings:
        return settings
    roles = _roles(db, project_id)
    wanted = list(settings["roles"] or [])
    if is_strict(db, project_id):
        known = {writing._norm(r.name) for r in roles if r.confirmed}
        unknown = [str(n) for n in wanted if writing._norm(str(n)) not in known]
        if unknown:
            raise RoleLimit(
                "Die Rollenauswahl enthält keine bestätigte Rolle namens: " + ", ".join(unknown[:5]),
                STEP3,
            )
    return {**settings, "role_ids": selected_role_ids(roles, wanted)}


def needs_narrator(settings: dict[str, Any] | None) -> bool:
    return not _NO_NARRATOR.search(str((settings or {}).get("perspective") or ""))


def _subset(allowed: list[Role], roles: list[Role], settings: dict[str, Any]) -> list[Role]:
    """Echte Teilmenge der erlaubten Rollen; keine Auswahl = alle."""
    wanted = [str(n) for n in settings.get("roles") or []]
    ids = [str(x) for x in settings.get("role_ids") or []]
    if not wanted and not ids:
        return allowed
    lost = 0
    if ids and len(ids) == len(wanted):
        by_id = {r.id: r for r in allowed}
        chosen = [by_id[i] for i in ids if i in by_id]
        lost = len(ids) - len(chosen)
    else:  # Altbestand ohne gespeicherte IDs
        chosen_ids = set(selected_role_ids(allowed, wanted))
        chosen = [r for r in allowed if r.id in chosen_ids]
        lost = len(wanted) - len(chosen)
    if lost > 0:
        raise RoleLimit(
            f"Die Rollenauswahl dieser Fassung passt nicht mehr: {lost} "
            f"{'Rolle ist' if lost == 1 else 'Rollen sind'} gelöscht, umbenannt oder nicht mehr bestätigt.",
            "Passe die Rollenauswahl der Fassung an oder bestätige die Rollen in Schritt 3.",
        )
    keep = {r.id for r in chosen}
    return [r for r in allowed if r.id in keep]


def resolve(
    db: Session, project_id: str, settings: dict[str, Any] | None = None, *, narrator: bool = False
) -> RolePolicy:
    """Erlaubte Rollen für einen Erzeugungsweg. ``settings``: Vorlage der Fassung (Teilmenge).

    Mit Einschränkung und ohne erlaubte Rolle (oder ohne benötigten Erzähler) entsteht ein klarer Fehler
    statt einer freien Erzeugung.
    """
    roles = _roles(db, project_id)
    if not is_strict(db, project_id):
        return RolePolicy(False, [r.name for r in roles], {r.name: r.id for r in roles})
    confirmed = [r for r in roles if r.confirmed]
    if not confirmed:
        raise RoleLimit(
            "„Nur vorhandene Rollen verwenden“ ist eingeschaltet, aber es gibt keine bestätigte Rolle.",
            STEP3,
        )
    allowed = _subset(confirmed, roles, settings or {})
    seen: dict[str, str] = {}
    for r in allowed:
        key = writing._norm(r.name)
        if not key or key in seen:
            raise RoleLimit(
                f"Der Rollenname „{r.name}“ ist nicht eindeutig (auch „{seen.get(key, '')}“).",
                "Gib den Rollen in Schritt 3 klar unterscheidbare Namen.",
            )
        seen[key] = r.name
    teller = next((r for r in allowed if r.kind == "narrator"), None)
    if narrator and teller is None:
        raise RoleLimit(
            "Für diese Fassung ist keine bestätigte Erzählerrolle zugelassen – es wird keine angelegt.",
            "Lege in Schritt 3 eine Rolle der Art „Erzähler“ an, nimm sie in die Rollenauswahl auf oder "
            "trage als Perspektive „nur Dialoge, ohne Erzähler“ ein.",
        )
    allowed_ids = {r.id for r in allowed}
    return RolePolicy(
        True,
        [r.name for r in allowed],
        {r.name: r.id for r in allowed},
        teller.id if teller else None,
        writing.fingerprint(["strict", sorted((r.id, r.name, r.kind) for r in allowed)]),
        [r.name for r in roles if r.id not in allowed_ids and writing._norm(r.name) not in seen],
    )


def project_fingerprint(db: Session, project_id: str) -> str:
    """Rollenstand des Projekts für Freigaben und Caches – ohne Ausnahme, wenn (noch) nichts erlaubt ist."""
    if not is_strict(db, project_id):
        return ""
    return writing.fingerprint(
        ["strict", sorted((r.id, r.name, r.kind) for r in _roles(db, project_id) if r.confirmed)]
    )


# ---------------------------------------------------------------------------
# Bindung an Aufträge
# ---------------------------------------------------------------------------
ROLE_JOBS = frozenset({"bible", "outline", "scenes", "rewrite_scene"})


def with_stamp(provenance: dict[str, Any] | None, stamp: dict[str, Any] | None) -> dict[str, Any]:
    """Herkunft mit neuem Rollenstand; ohne Stand entfällt ein alter (Inhalt wurde ohne Prüfung geändert)."""
    out = {k: v for k, v in (provenance or {}).items() if k != STAMP}
    return {**out, STAMP: stamp} if stamp else out


def _policy(db: Session, project_id: str, kind: str, params: dict[str, Any]) -> RolePolicy:
    if kind == "bible":
        return resolve(db, project_id)
    v = db.get(ScriptVersion, str(params.get("version_id") or ""))
    settings = dict(v.settings or {}) if v is not None and v.project_id == project_id else {}
    return resolve(db, project_id, settings, narrator=needs_narrator(settings))


def _require_basis(
    db: Session, project_id: str, kind: str, params: dict[str, Any], policy: RolePolicy
) -> None:
    """Bibel, Plan und geschützte Blöcke, auf denen ein Schreibauftrag aufbaut, müssen zulässig sein."""
    if not policy.strict or kind == "bible":
        return
    require_bible(db, project_id)
    v = db.get(ScriptVersion, str(params.get("version_id") or ""))
    if v is not None and kind == "scenes":
        require_outline(db, v)
    if v is not None and kind == "rewrite_scene":
        require_scene(db, v, str(params.get("scene_id") or ""), policy)


def for_job(db: Session, project_id: str, kind: str, params: dict[str, Any]) -> RolePolicy:
    """Rollenstand für Plan und Start eines Text-KI-Auftrags."""
    policy = _policy(db, project_id, kind, params)
    _require_basis(db, project_id, kind, params, policy)
    return policy


def ensure_current(db: Session, project_id: str, kind: str, params: dict[str, Any]) -> RolePolicy:
    """Prüft im Worker (Start, jede Einheit, spätes Schreiben, Fortsetzung), ob der Rollenstand noch gilt."""
    want = str((params.get(ROLES_PARAM) or {}).get("fingerprint") or "")
    cause = ""
    policy = None
    try:
        policy = _policy(db, project_id, kind, params)
    except RoleLimit as exc:
        cause = f" ({exc.message})"
    if policy is None or policy.fingerprint != want:
        raise Conflict(
            "Die erlaubten Rollen oder die Einstellung „Nur vorhandene Rollen verwenden“ wurden seit dem "
            f"Start geändert – das Ergebnis ist veraltet und wurde verworfen.{cause}",
            "Starte den Schritt erneut, damit der aktuelle Rollenstand gilt.",
        )
    _require_basis(db, project_id, kind, params, policy)
    return policy


# ---------------------------------------------------------------------------
# Prüfung vorhandener Grundlagen
# ---------------------------------------------------------------------------
def _stamp_problem(stamp: Any, policy: RolePolicy) -> str | None:
    if not isinstance(stamp, dict):
        return "stammt aus der Zeit ohne Rollenbegrenzung"
    if not set(stamp.get("role_ids") or []) <= set(policy.ids.values()):
        return "verwendet Rollen, die gelöscht oder nicht mehr bestätigt sind"
    return None


def bible_problem(db: Session, project_id: str, bible: SeriesBible | None) -> str | None:
    """Warum die Serienbibel unter der Rollenbegrenzung nicht als Grundlage taugt."""
    if bible is None or not bible.content or not is_strict(db, project_id):
        return None
    try:
        policy = resolve(db, project_id)
    except RoleLimit as exc:
        return exc.message
    problem = _stamp_problem((bible.provenance or {}).get(STAMP), policy)
    if problem:
        return f"Die Serienbibel {problem}."
    assert policy.limit is not None
    found = writing.character_problems(bible.content, policy.limit)
    return f"Die Serienbibel passt nicht zu den vorhandenen Rollen: {found[0]}." if found else None


def outline_problem(db: Session, v: ScriptVersion) -> str | None:
    """Dasselbe für den Handlungsplan einer Fassung (inkl. ihrer Rollenauswahl)."""
    outline = v.outline or {}
    if not outline.get("chapters") or not is_strict(db, v.project_id):
        return None
    try:
        policy = resolve(db, v.project_id, dict(v.settings or {}))
    except RoleLimit as exc:
        return exc.message
    problem = _stamp_problem((outline.get("provenance") or {}).get(STAMP), policy)
    if problem:
        return f"Der Handlungsplan {problem}."
    assert policy.limit is not None
    found = writing.outline_role_problems(outline, policy.limit)
    return f"Der Handlungsplan passt nicht zu den vorhandenen Rollen: {found[0]}." if found else None


def require_bible_content(db: Session, project_id: str, bible: SeriesBible) -> None:
    """Vor der Übernahme eines späten Ergebnisses: Es muss zum aktuellen Rollenstand passen."""
    problem = bible_problem(db, project_id, bible)
    if problem:
        raise RoleLimit(
            "Das Ergebnis passt nicht zu „Nur vorhandene Rollen verwenden“ und wurde nicht übernommen.",
            problem + " Verwirf es und erzeuge die Serienbibel neu.",
        )


def require_bible(db: Session, project_id: str) -> None:
    b = db.scalar(select(SeriesBible).where(SeriesBible.project_id == project_id))
    problem = bible_problem(db, project_id, b)
    if problem:
        raise RoleLimit(
            problem,
            "Erzeuge die Serienbibel neu oder prüfe und speichere sie unter „Bearbeiten“ nur mit "
            "vorhandenen Rollen.",
        )


def require_outline(db: Session, v: ScriptVersion) -> None:
    problem = outline_problem(db, v)
    if problem:
        raise RoleLimit(problem, "Erzeuge den Handlungsplan neu – vorhandener Text bleibt erhalten.")


def require_scene(db: Session, v: ScriptVersion, scene_id: str, policy: RolePolicy) -> None:
    """Neufassung einer Szene: Planrollen und von Hand gesetzte (geschützte) Blöcke müssen zulässig sein."""
    if policy.limit is None:
        return
    keys = policy.limit.keys
    wrong = {
        str(r)
        for ch in (v.outline or {}).get("chapters") or []
        for sc in ch.get("scenes") or []
        if sc.get("id") == scene_id
        for r in sc.get("roles") or []
        if writing._norm(str(r)) not in keys
    }
    if wrong:
        raise RoleLimit(
            "Der Handlungsplan sieht in dieser Szene nicht erlaubte Rollen vor: " + ", ".join(sorted(wrong)),
            "Passe die Rollen der Szene im Handlungsplan an oder erzeuge den Plan neu.",
        )
    allowed = set(policy.ids.values())
    names = {r.id: r.name for r in _roles(db, v.project_id)}
    fixed = db.scalars(
        select(ScriptBlock).where(
            ScriptBlock.version_id == v.id, ScriptBlock.scene_id == scene_id, ScriptBlock.manual.is_(True)
        )
    )
    blocked = {names.get(b.role_id or "", "Ohne Rolle") for b in fixed if b.role_id not in allowed}
    if blocked:
        raise RoleLimit(
            "Von Hand bearbeitete Blöcke dieser Szene verwenden nicht erlaubte Rollen: "
            + ", ".join(sorted(blocked)),
            "Diese Blöcke bleiben beim Neuschreiben erhalten. Gib ihnen zuerst eine erlaubte Rolle oder "
            "lösche sie.",
        )


def _names(content: dict[str, Any]) -> set[str]:
    """Alle Namen in rollentragenden Feldern einer Serienbibel oder eines Handlungsplans."""
    out: list[Any] = []
    for key in ("characters", "new_characters"):
        out += [c.get("name") for c in content.get(key) or []]
    for r in content.get("relationships") or []:
        out += [r.get("a"), r.get("b")]
    for ch in content.get("chapters") or []:
        for sc in ch.get("scenes") or []:
            out += sc.get("roles") or []
    return {str(n) for n in out if n}


def check_manual(
    db: Session,
    project_id: str,
    old: dict[str, Any],
    new: dict[str, Any],
    settings: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Bearbeitung von Hand: Neue fremde Namen werden abgelehnt, vorhandene dürfen schrittweise entfallen.

    Liefert den Rollenstand, sobald der Inhalt vollständig passt (sonst ``None``)."""
    policy = resolve(db, project_id, settings)
    if policy.limit is None:
        return None
    before = {writing._norm(n) for n in _names(old)}
    foreign = [n for n in sorted(_names(new)) if writing._norm(n) not in policy.limit.keys]
    added = [n for n in foreign if writing._norm(n) not in before]
    if added:
        raise RoleLimit(
            "„Nur vorhandene Rollen verwenden“ ist eingeschaltet. Keine erlaubte Rolle: "
            + ", ".join(added[:5]),
            "Verwende eine vorhandene Rolle oder lege sie bewusst in Schritt 3 an. "
            "Es wurde nichts gespeichert.",
        )
    return None if foreign or new.get("new_characters") else policy.stamp()


def forbid_new_roles(db: Session, project_id: str) -> None:
    """Sperrt das Anlegen von Rollen aus erzeugten Inhalten (Schritt 3 von Hand bleibt möglich)."""
    if is_strict(db, project_id):
        raise RoleLimit(
            "„Nur vorhandene Rollen verwenden“ ist eingeschaltet – aus Serienbibel, Handlungsplan oder "
            "Import werden keine Rollen angelegt.",
            "Lege die Rolle bei Bedarf bewusst in Schritt 3 an oder schalte die Einstellung aus.",
        )


def summary(db: Session, project_id: str) -> dict[str, Any]:
    """Für die Anzeige in Schritt 5."""
    roles = _roles(db, project_id)
    blocker = None
    try:
        if is_strict(db, project_id):
            resolve(db, project_id)
    except RoleLimit as exc:
        blocker = {"message": exc.message, "hint": exc.hint}
    return {
        "existing_roles_only": is_strict(db, project_id),
        "allowed": [{"id": r.id, "name": r.name, "kind": r.kind} for r in roles if r.confirmed],
        "unconfirmed": sum(1 for r in roles if not r.confirmed),
        "blocker": blocker,
    }
