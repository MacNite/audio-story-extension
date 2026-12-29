"""Bibliothek der zusätzlichen Audioressourcen eines Projekts.

Eine Ressource ist keine Hörbuchquelle: Es entsteht nie ein ``Source``-Datensatz, und ihr Inhalt wird nie
transkribiert, Sprechern zugeordnet, für Stimmen verwendet oder an andere Dienste übertragen. Das Original
bleibt Byte für Byte erhalten (nur lesbar, Prüfsumme); alles Weitere sind ableitbare Arbeitskopien.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import storage
from ..errors import Conflict, NotFound, UserFacingError
from ..models import (
    AudioCue,
    AudioCuePlan,
    AudioResource,
    Production,
    ScriptVersion,
    SoundSettings,
    Upload,
    utcnow,
)
from ..sound import licenses

# Art → (Bezeichnung, vorgeschlagene Platzierung). Die Reihenfolge ist die Vorgabe am selben Punkt.
TYPES: dict[str, tuple[str, str]] = {
    "intro": ("Intro", "book_start"),
    "theme": ("Titelmusik / Theme Song", "book_start"),
    "chapter_intro": ("Kapitel-Intro", "chapter_start"),
    "transition": ("Trenner / Übergang", "between"),
    "chapter_outro": ("Kapitel-Outro", "chapter_end"),
    "outro": ("Outro", "book_end"),
    "other": ("Sonstige", "manual"),
}
PLACEMENTS: dict[str, str] = {
    "book_start": "Einmal am Buchanfang",
    "book_end": "Einmal am Buchende",
    "chapter_start": "Vor jedem Kapitel",
    "chapter_end": "Nach jedem Kapitel",
    "between": "Zwischen den Kapiteln",
    "manual": "Nur manuell",
}
TYPE_RANK = {k: i for i, k in enumerate(TYPES)}

RIGHTS_STATEMENT = (
    "Ich bestätige, dass ich diese Datei besitze oder sie in diesem Projekt und in den daraus erzeugten "
    "Exporten verwenden darf."
)
# Codecs, die gängige Browser direkt abspielen; sonst dient die Arbeitskopie als Hörprobe
PLAYABLE = {"mp3", "aac", "vorbis", "opus", "flac", "pcm_s16le", "pcm_s24le", "pcm_u8", "pcm_f32le"}
LOSSY = {"mp3", "aac", "vorbis", "opus"}


def get(db: Session, resource_id: str, *, removed: bool = False) -> AudioResource:
    r = db.get(AudioResource, resource_id)
    if r is None or (r.removed_at is not None and not removed):
        raise NotFound("Audioressource")
    return r


def listing(db: Session, project_id: str) -> list[AudioResource]:
    return list(
        db.scalars(
            select(AudioResource)
            .where(AudioResource.project_id == project_id, AudioResource.removed_at.is_(None))
            .order_by(AudioResource.sort_order, AudioResource.created_at, AudioResource.id)
        )
    )


def reorder(rows: list[AudioResource]) -> None:
    for i, r in enumerate(rows):
        r.sort_order = i


def sort_in(db: Session, r: AudioResource) -> None:
    """Ordnet eine neue oder umgewidmete Ressource hinter gleiche und frühere Arten ein (Intro vor
    Titelmusik …). Die übrige, vom Nutzer gewählte Reihenfolge bleibt."""
    rows = [x for x in listing(db, r.project_id) if x.id != r.id]
    rank = TYPE_RANK.get(r.resource_type, 99)
    at = 0
    for i, x in enumerate(rows):
        if TYPE_RANK.get(x.resource_type, 99) <= rank:
            at = i + 1
    rows.insert(at, r)
    reorder(rows)


def resource_dir(r: AudioResource) -> Path:
    return storage.project_dir(r.project_id) / "resources" / r.id


def create_from_upload(db: Session, u: Upload, path: Path, info: dict[str, Any], sha: str) -> AudioResource:
    """Übernimmt eine fertig hochgeladene, geprüfte Datei als Audioressource (unverändert, nur lesbar)."""
    kind = u.resource_type if u.resource_type in TYPES else "other"
    ext = Path(u.filename).suffix.lower().lstrip(".")
    r = AudioResource(
        id=u.id,  # stabiler Zielpfad: ein erneuter Abschluss nach einem Fehler landet am selben Ort
        project_id=u.project_id,
        title=(Path(u.filename).stem or "Audioressource")[:300],
        original_filename=u.filename,
        ext=ext,
        stored_path="",
        sha256=sha,
        size_bytes=path.stat().st_size,
        format_name=str(info["format_name"])[:80],
        codec=str(info["codec"])[:80],
        duration_s=info["duration"],
        sample_rate=info["sample_rate"],
        channels=info["channels"],
        bit_rate=info["bit_rate"],
        resource_type=kind,
        default_placement=TYPES[kind][1],
        notes=[],
    )
    target = resource_dir(r) / f"original.{ext}"
    storage.ensure_dir(target.parent)
    target.unlink(missing_ok=True)
    try:
        os.link(path, target)
    except OSError:
        shutil.copyfile(path, target)
    os.chmod(target, 0o440)
    r.stored_path = storage.rel(target)
    db.add(r)
    db.flush()
    sort_in(db, r)
    return r


def file_ok(r: AudioResource) -> bool:
    """Schnelle Prüfung (vorhanden, Größe). Die Prüfsumme wird vor jeder Produktion geprüft."""
    try:
        p = storage.resolve(r.stored_path)
        return p.is_file() and p.stat().st_size == r.size_bytes
    except (OSError, storage.StorageError):
        return False


def license_problem(db: Session, r: AudioResource) -> tuple[str, str] | None:
    """Lizenzprüfung für das unveränderte Einfügen – dieselbe Lizenzliste wie im Soundstudio.

    Die kommerzielle Nutzung gilt für das ganze Projekt; ND bleibt ausgeschlossen, weil das Einfügen in
    eine Produktion als Bearbeitung gelten kann."""
    s = db.get(SoundSettings, r.project_id)
    code = r.license_code
    if code == "own":
        return None
    policy = licenses.Policy(
        commercial_use=bool(s and s.commercial_use),
        allow_nc=True,  # bewusste Wahl für die eigene Datei; kommerzielle Projekte bleiben gesperrt
        allow_by_sa=bool(s.allow_by_sa) if s is not None else True,
    )
    ok, reason = policy.check(code, confirmed=bool(r.license_note.strip()))
    if not ok:
        return reason, "Lizenzangaben der Audioressource in Schritt 1 prüfen oder die Datei ausschließen."
    if licenses.needs_attribution(code) and not r.author.strip():
        return (
            "Die Lizenz verlangt eine Namensnennung, aber die Urheberangabe fehlt.",
            "Urheber in Schritt 1 bei der Audioressource ergänzen.",
        )
    return None


def usage(db: Session, r: AudioResource) -> dict[str, Any]:
    """Wo eine Ressource gebraucht wird: Einzelplatzierungen je Fassung und eingefrorene Produktionen."""
    rows = db.execute(
        select(AudioCuePlan.version_id, AudioCuePlan.layer, func.count(AudioCue.id))
        .join(AudioCue, AudioCue.plan_id == AudioCuePlan.id)
        .where(AudioCue.resource_id == r.id)
        .group_by(AudioCuePlan.version_id, AudioCuePlan.layer)
    ).all()
    numbers: dict[str, int] = {}
    for vid, _layer, n in rows:
        numbers[vid] = numbers.get(vid, 0) + n
    versions = []
    for vid, n in numbers.items():
        v = db.get(ScriptVersion, vid)
        if v is not None:
            versions.append({"number": v.number, "title": v.title, "cues": n})
    return {
        "cues": sum(numbers.values()),
        "versions": sorted(versions, key=lambda x: x["number"]),
        "productions": len(production_ids(db, r.project_id, r.id)),
    }


def production_ids(db: Session, project_id: str, resource_id: str) -> list[str]:
    rows = db.execute(
        select(Production.id, Production.plan["inserts"]).where(Production.project_id == project_id)
    ).all()
    return [
        pid
        for pid, ins in rows
        if isinstance(ins, dict) and any(i.get("resource_id") == resource_id for i in ins.get("items", []))
    ]


def remove(db: Session, r: AudioResource, *, force: bool) -> bool:
    """Entfernt eine Ressource. Verwendungen müssen ausdrücklich bestätigt sein (``force``).

    Braucht eine Produktion das Original noch, bleibt es bis zu deren Löschung liegen (Rückgabe False)."""
    use = usage(db, r)
    if (use["cues"] or use["productions"]) and not force:
        parts = []
        if use["cues"]:
            parts.append(f"{use['cues']} Einzelplatzierung(en)")
        if use["productions"]:
            parts.append(f"{use['productions']} Produktion(en)")
        raise Conflict(
            f"„{r.title}“ wird noch verwendet: " + ", ".join(parts) + ".",
            "Beim Entfernen werden die Platzierungen gelöscht. Fertige Produktionen behalten ihre Datei.",
        )
    for c in db.scalars(select(AudioCue).where(AudioCue.resource_id == r.id)):
        db.delete(c)
    if use["productions"]:
        r.removed_at = utcnow()
        r.enabled = False
        return False
    folder = resource_dir(r)
    db.delete(r)
    db.commit()  # Datei erst nach dem Datensatz löschen
    storage.remove_tree(folder)
    return True


def purge_removed(db: Session, project_id: str) -> None:
    """Löscht entfernte Originale, die keine Produktion mehr braucht (nach dem Löschen einer Produktion)."""
    rows = db.scalars(
        select(AudioResource).where(
            AudioResource.project_id == project_id, AudioResource.removed_at.is_not(None)
        )
    ).all()
    folders = []
    for r in rows:
        if not production_ids(db, project_id, r.id):
            folders.append(resource_dir(r))
            db.delete(r)
    if folders:
        db.commit()
        for f in folders:
            storage.remove_tree(f)


def set_type(db: Session, r: AudioResource, kind: str) -> None:
    if kind not in TYPES:
        raise UserFacingError("Unbekannte Art der Audioressource.")
    if kind == r.resource_type:
        return
    follows = r.default_placement == TYPES.get(r.resource_type, ("", ""))[1]
    r.resource_type = kind
    if follows:  # eine selbst gewählte Platzierung bleibt
        r.default_placement = TYPES[kind][1]
    sort_in(db, r)


def to_dict(db: Session, r: AudioResource) -> dict[str, Any]:
    lic = license_problem(db, r)
    present = file_ok(r)
    return {
        "id": r.id,
        "title": r.title,
        "original_filename": r.original_filename,
        "ext": r.ext,
        "resource_type": r.resource_type,
        "default_placement": r.default_placement,
        "enabled": r.enabled,
        "status": r.status if present else "error",
        "error": r.error if present else "Die Originaldatei fehlt oder wurde verändert.",
        "notes": list(r.notes or []),
        "file_missing": not present,
        "sha256": r.sha256,
        "size_bytes": r.size_bytes,
        "codec": r.codec,
        "lossy": r.codec in LOSSY,
        "duration_s": r.duration_s,
        "sample_rate": r.sample_rate,
        "channels": r.channels,
        "bit_rate": r.bit_rate,
        "rights_confirmed_at": r.rights_confirmed_at.isoformat() if r.rights_confirmed_at else None,
        "license_code": r.license_code,
        "license_version": r.license_version,
        "license_label": licenses.license_label(r.license_code, r.license_version),
        "author": r.author,
        "source_url": r.source_url,
        "license_note": r.license_note,
        "license_problem": lic[0] if lic else None,
        "usage": usage(db, r),
        "url": f"/api/media/resources/{r.id}",
        "download": f"/api/media/resources/{r.id}?download=1",
        "created_at": r.created_at.isoformat(),
    }
