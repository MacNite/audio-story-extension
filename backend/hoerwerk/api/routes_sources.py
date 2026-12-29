"""Schritt 1: fortsetzbare Uploads, Quellenverwaltung, Wellenformen, Start der Transkription."""

from __future__ import annotations

import json
import os
import shutil
import zlib
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Header, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from .. import audio, jobs, storage
from ..config import get_settings
from ..errors import Conflict, NotFound, UserFacingError
from ..inserts import library as inserts
from ..models import Segment, Source, SourceChapter, Upload, utcnow
from ..serializers import job_to_dict
from ..services.assignments import busy_sources
from .deps import DB, AuthDep, get_project

router = APIRouter(prefix="/api", tags=["Quellen"])

RIGHTS_STATEMENT = (
    "Ich bestätige, dass ich die Rechte an dieser ungeschützten Datei besitze oder sie für dieses private "
    "Projekt verarbeiten darf."
)


def source_to_dict(db: Any, s: Source) -> dict[str, Any]:
    chapters = db.scalars(
        select(SourceChapter).where(SourceChapter.source_id == s.id).order_by(SourceChapter.idx)
    ).all()
    segs = db.scalar(select(func.count()).select_from(Segment).where(Segment.source_id == s.id))
    return {
        "id": s.id,
        "project_id": s.project_id,
        "original_filename": s.original_filename,
        "display_name": s.display_name,
        "ext": s.ext,
        "sha256": s.sha256,
        "size_bytes": s.size_bytes,
        "format_name": s.format_name,
        "codec": s.codec,
        "duration_s": s.duration_s,
        "sample_rate": s.sample_rate,
        "channels": s.channels,
        "bit_rate": s.bit_rate,
        "tags": s.tags or {},
        "sort_order": s.sort_order,
        "use_text": s.use_text,
        "use_voice": s.use_voice,
        "rights_confirmed_at": s.rights_confirmed_at.isoformat() if s.rights_confirmed_at else None,
        "duplicate_of_id": s.duplicate_of_id,
        "status": s.status,
        "error": s.error,
        "transcript_status": s.transcript_status,
        "transcript_rev": s.transcript_rev,
        "transcript_approved_at": s.transcript_approved_at.isoformat() if s.transcript_approved_at else None,
        "diarization_status": s.diarization_status,
        "segments": segs,
        "chapters": [{"idx": c.idx, "title": c.title, "start": c.start_s, "end": c.end_s} for c in chapters],
        "has_peaks": bool(s.peaks_path),
    }


def get_source(db: Any, source_id: str) -> Source:
    s = db.get(Source, source_id)
    if s is None:
        raise NotFound("Quelle")
    return s


# ---------------------------------------------------------------------------
# Fortsetzbarer Upload (ähnlich tus: Offset-basiertes Anhängen von Teilen)
# ---------------------------------------------------------------------------
class UploadIn(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    size: int = Field(gt=0)
    # „source“: Hörbuchquelle; „resource“: fertige Audioressource (nie analysiert oder transkribiert)
    purpose: Literal["source", "resource"] = "source"
    resource_type: str | None = Field(default=None, max_length=20)


def _lock_upload(db: Any, upload_id: str) -> None:
    """Anfügen, Abschließen und Abbrechen je Upload nacheinander (Transaktionssperre in PostgreSQL)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    ok = db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": f"upload:{upload_id}"})
    if not ok:
        raise Conflict(
            "Für diese Datei läuft gerade eine andere Übertragung.",
            "Die Datei nur in einem Tab hochladen – der Upload setzt danach automatisch fort.",
        )


PROBE_BYTES = 1024 * 1024


def upload_probe(path: Path, received: int) -> dict[str, int]:
    """CRC32 über Anfang und Ende der empfangenen Bytes.

    Der Browser vergleicht beides mit der lokal gewählten Datei, bevor er fortsetzt – zwei verschiedene,
    gleich große Dateien mit gleichem Namen werden so nicht zusammengesetzt.
    """
    n = min(received, PROBE_BYTES)
    if n <= 0 or not path.exists():
        return {"probe_bytes": 0, "head_crc32": 0, "tail_crc32": 0}
    with open(path, "rb") as f:
        head = zlib.crc32(f.read(n))
        f.seek(received - n)
        tail = zlib.crc32(f.read(n))
    return {"probe_bytes": n, "head_crc32": head, "tail_crc32": tail}


def _upload_path(upload_id: str) -> Path:
    if not upload_id.isalnum():
        raise UserFacingError("Ungültige Upload-ID.")
    return storage.ensure_dir(storage.uploads_dir()) / f"{upload_id}.part"


def upload_to_dict(u: Upload) -> dict[str, Any]:
    return {
        "id": u.id,
        "filename": u.filename,
        "size": u.size_bytes,
        "offset": u.received_bytes,
        "status": u.status,
        "source_id": u.source_id,
        "purpose": u.purpose,
        "resource_type": u.resource_type,
        "resource_id": u.resource_id,
        "chunk_size": min(get_settings().max_chunk_bytes, 8 * 1024 * 1024),
    }


@router.post("/projects/{project_id}/uploads")
def create_upload(project_id: str, body: UploadIn, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_settings()
    get_project(db, project_id)
    ext = Path(body.filename).suffix.lower().lstrip(".")
    if ext not in audio.ALLOWED_EXTENSIONS:
        raise UserFacingError(
            f"Dateityp .{ext or '?'} wird nicht unterstützt.",
            "Erlaubt: MP3, M4A, M4B, WAV, FLAC, OGG (ohne Kopierschutz).",
        )
    if body.size > s.max_upload_bytes:
        raise UserFacingError(
            f"Die Datei ist größer als erlaubt ({s.max_upload_bytes / 1e9:.0f} GB).",
            "HOERWERK_MAX_UPLOAD_BYTES anpassen oder Datei teilen.",
        )
    if body.purpose == "resource" and (body.resource_type or "other") not in inserts.TYPES:
        raise UserFacingError("Unbekannte Art der Audioressource.")
    storage.require_free_space(body.size * 3)  # Original + Upload + Analysefassung
    u = Upload(
        project_id=project_id,
        filename=Path(body.filename).name[:300],
        size_bytes=body.size,
        purpose=body.purpose,
        resource_type=(body.resource_type or "other") if body.purpose == "resource" else None,
    )
    db.add(u)
    db.flush()
    _upload_path(u.id).touch()
    return upload_to_dict(u)


@router.get("/projects/{project_id}/uploads")
def list_uploads(
    project_id: str, _: AuthDep, db: DB, purpose: Literal["source", "resource"] = "source"
) -> list[dict[str, Any]]:
    """Unterbrochene Uploads je Zweck – ein Audioressourcen-Upload erscheint nie als Hörbuchquelle."""
    rows = db.scalars(
        select(Upload).where(
            Upload.project_id == project_id, Upload.status == "open", Upload.purpose == purpose
        )
    ).all()
    return [upload_to_dict(u) for u in rows]


@router.get("/uploads/{upload_id}")
def get_upload(upload_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    u = db.get(Upload, upload_id)
    if u is None:
        raise NotFound("Upload")
    p = _upload_path(u.id)
    actual = p.stat().st_size if p.exists() else 0
    if actual != u.received_bytes:
        u.received_bytes = actual
    return {**upload_to_dict(u), **upload_probe(p, actual if u.status == "open" else 0)}


@router.patch("/uploads/{upload_id}")
async def append_chunk(
    upload_id: str, request: Request, _: AuthDep, db: DB, upload_offset: int = Header(alias="Upload-Offset")
) -> dict[str, Any]:
    s = get_settings()
    u = db.get(Upload, upload_id)
    if u is None or u.status != "open":
        raise NotFound("Offener Upload")
    _lock_upload(db, u.id)
    path = _upload_path(u.id)
    current = path.stat().st_size if path.exists() else 0
    if upload_offset != current:
        raise Conflict(f"Versatz passt nicht (Server hat {current} Bytes).", "Upload setzt automatisch fort.")
    written = 0
    with open(path, "ab") as f:
        async for chunk in request.stream():
            written += len(chunk)
            if written > s.max_chunk_bytes or current + written > u.size_bytes:
                f.truncate(current)
                raise UserFacingError("Upload-Teil zu groß.")
            f.write(chunk)
        f.flush()
        os.fsync(f.fileno())
    u.received_bytes = current + written
    u.updated_at = utcnow()
    return upload_to_dict(u)


@router.post("/uploads/{upload_id}/complete")
def complete_upload(upload_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    u = db.get(Upload, upload_id)
    if u is None:
        raise NotFound("Upload")
    _lock_upload(db, u.id)
    db.refresh(u)
    if u.status == "complete" and u.source_id:
        return source_to_dict(db, get_source(db, u.source_id))
    if u.status == "complete" and u.resource_id:
        return inserts.to_dict(db, inserts.get(db, u.resource_id))
    if u.status != "open":
        raise Conflict("Dieser Upload wurde abgebrochen.", "Datei erneut hochladen.")
    path = _upload_path(u.id)
    size = path.stat().st_size if path.exists() else 0
    if size != u.size_bytes:
        raise Conflict(f"Upload unvollständig ({size} von {u.size_bytes} Bytes).")
    ext = Path(u.filename).suffix.lower().lstrip(".")
    try:
        info = audio.validate_audio_file(path, ext)
    except UserFacingError:
        # Abweisung in einer eigenen, abgeschlossenen Transaktion festhalten (sonst bliebe der Upload
        # nach dem Rollback „offen“ – ohne Datei)
        u.status = "aborted"
        db.commit()
        path.unlink(missing_ok=True)
        raise
    if u.purpose == "resource":
        # Fertige Audioressource: kein Source-Datensatz, keine Analyse, keine Transkription – nur eine
        # technische Prüfung (lesbar, Spitzenpegel, verlustfreie Arbeitskopie)
        storage.require_free_space(size + int(float(info["duration"] or 0) * 192_000))
        r = inserts.create_from_upload(db, u, path, info, storage.sha256_file(path))
        u.status = "complete"
        u.resource_id = r.id
        db.flush()
        jobs.create_job(db, "prepare_resource", u.project_id, {"resource_id": r.id}, dedupe=r.id)
        path.unlink(missing_ok=True)
        return inserts.to_dict(db, r)
    # Laufzeitbasierte Platzprüfung: Analysefassung (16 kHz, 16 Bit) + Zwischenstände, unabhängig davon,
    # wie stark das Original komprimiert ist
    storage.require_free_space(int(float(info["duration"] or 0) * 32000 * 1.5))
    sha = storage.sha256_file(path)
    dup = db.scalar(select(Source).where(Source.project_id == u.project_id, Source.sha256 == sha))
    order = (
        int(db.scalar(select(func.max(Source.sort_order)).where(Source.project_id == u.project_id)) or 0) + 1
    )
    src = Source(
        id=u.id,  # stabiler Zielpfad: ein erneuter Abschluss nach einem Fehler landet am selben Ort
        project_id=u.project_id,
        original_filename=u.filename,
        display_name=Path(u.filename).stem[:300],
        ext=ext,
        stored_path="",
        sha256=sha,
        size_bytes=size,
        format_name=info["format_name"],
        codec=info["codec"],
        duration_s=info["duration"],
        sample_rate=info["sample_rate"],
        channels=info["channels"],
        bit_rate=info["bit_rate"],
        tags={k: v for k, v in info["tags"].items() if not k.startswith("hoerwerk_")},
        sort_order=order,
        duplicate_of_id=dup.id if dup else None,
    )
    db.add(src)
    db.flush()
    target = storage.project_dir(u.project_id) / "sources" / src.id / f"original.{ext}"
    storage.ensure_dir(target.parent)
    # Die Upload-Datei bleibt bis nach dem Commit erhalten: erst verknüpfen (oder kopieren), dann entfernen.
    # Ein verwaister Rest eines früheren, gescheiterten Abschlusses wird ersetzt.
    target.unlink(missing_ok=True)
    try:
        os.link(path, target)
    except OSError:
        shutil.copyfile(path, target)
    os.chmod(target, 0o440)  # Original bleibt unverändert
    src.stored_path = storage.rel(target)
    # Kapitelmarken lückenlos/überlappungsfrei machen: jede Passage wird genau einmal transkribiert
    chapters = audio.normalize_chapters(info["chapters"], info["duration"])
    for i, c in enumerate(chapters):
        db.add(
            SourceChapter(
                source_id=src.id, idx=i, title=str(c["title"])[:300], start_s=c["start"], end_s=c["end"]
            )
        )
    u.status = "complete"
    u.source_id = src.id
    db.flush()
    # create_job bestätigt die Transaktion (Quelle, Kapitel, Auftrag) – erst danach die Upload-Datei löschen
    jobs.create_job(db, "analyze_source", u.project_id, {"source_id": src.id}, dedupe=src.id)
    path.unlink(missing_ok=True)
    return source_to_dict(db, src)


@router.delete("/uploads/{upload_id}")
def abort_upload(upload_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    u = db.get(Upload, upload_id)
    if u is None:
        raise NotFound("Upload")
    _lock_upload(db, u.id)
    if u.status == "complete":
        raise Conflict(
            "Der Upload ist bereits abgeschlossen.", "Die Datei kann in der Liste gelöscht werden."
        )
    u.status = "aborted"
    db.commit()
    _upload_path(u.id).unlink(missing_ok=True)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Quellen
# ---------------------------------------------------------------------------
@router.get("/projects/{project_id}/sources")
def list_sources(project_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    get_project(db, project_id)
    rows = db.scalars(select(Source).where(Source.project_id == project_id).order_by(Source.sort_order)).all()
    return {
        "sources": [source_to_dict(db, s) for s in rows],
        "disk": storage.disk_status(),
        "rights_statement": RIGHTS_STATEMENT,
    }


class SourcePatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=300)
    use_text: bool | None = None
    use_voice: bool | None = None


@router.patch("/sources/{source_id}")
def patch_source(source_id: str, body: SourcePatch, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_source(db, source_id)
    if body.display_name is not None:
        s.display_name = body.display_name.strip()
    if body.use_text is not None:
        s.use_text = body.use_text
    if body.use_voice is not None:
        s.use_voice = body.use_voice
    if not s.use_text and not s.use_voice:
        raise UserFacingError("Eine Quelle muss Text- oder Stimmquelle sein (oder beides).")
    return source_to_dict(db, s)


class OrderIn(BaseModel):
    ids: list[str]


@router.post("/projects/{project_id}/sources/order")
def reorder(project_id: str, body: OrderIn, _: AuthDep, db: DB) -> dict[str, bool]:
    rows = {s.id: s for s in db.scalars(select(Source).where(Source.project_id == project_id))}
    if set(body.ids) != set(rows):
        raise UserFacingError("Die Reihenfolge muss alle Quellen enthalten.")
    for i, sid in enumerate(body.ids):
        rows[sid].sort_order = i + 1
    return {"ok": True}


class RightsIn(BaseModel):
    confirmed: bool
    statement: str = ""


@router.post("/sources/{source_id}/rights")
def confirm_rights(source_id: str, body: RightsIn, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_source(db, source_id)
    if body.confirmed:
        if body.statement != RIGHTS_STATEMENT:
            raise UserFacingError("Bitte bestätige den Text zu den Nutzungsrechten.")
        s.rights_confirmed_at = utcnow()
        s.rights_statement = body.statement
    else:
        s.rights_confirmed_at = None
        s.rights_statement = None
    return source_to_dict(db, s)


@router.delete("/sources/{source_id}")
def delete_source(source_id: str, _: AuthDep, db: DB) -> dict[str, bool]:
    s = get_source(db, source_id)
    folder = storage.project_dir(s.project_id) / "sources" / s.id
    # Hörproben dieser Quelle liegen im projektweiten Clip-Ordner: Pfade vorher ermitteln, nach dem Commit
    # nur die nicht mehr referenzierten Dateien entfernen
    from ..models import SpeakerClip

    clip_paths = [
        c.path for c in db.scalars(select(SpeakerClip).where(SpeakerClip.source_id == s.id)) if c.path
    ]
    from ..services import editor_history
    from ..services import identities as idn

    editor_history.forget_source(db, s.project_id, s.id)
    idn.rehome(db, s)  # Personen, die auch in anderen Quellen sprechen, bleiben erhalten
    project_id = s.project_id
    db.delete(s)
    db.commit()
    db.expire_all()
    idn.after_change(db, project_id)
    db.commit()
    still_used = set(db.scalars(select(SpeakerClip.path).where(SpeakerClip.path.in_(clip_paths))).all())
    for rel in clip_paths:
        if rel not in still_used:
            storage.resolve(rel).unlink(missing_ok=True)
    storage.remove_tree(folder)
    return {"ok": True}


@router.post("/sources/{source_id}/reanalyze")
def reanalyze(source_id: str, _: AuthDep, db: DB) -> dict[str, Any]:
    s = get_source(db, source_id)
    s.status = "uploaded"
    s.error = None
    return job_to_dict(jobs.create_job(db, "analyze_source", s.project_id, {"source_id": s.id}, dedupe=s.id))


@router.get("/sources/{source_id}/peaks")
def peaks(source_id: str, _: AuthDep, db: DB) -> FileResponse:
    s = get_source(db, source_id)
    if not s.peaks_path:
        raise NotFound("Wellenform")
    return FileResponse(
        storage.resolve(s.peaks_path),
        media_type="application/json",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/sources/{source_id}/region-peaks")
def region_peaks(
    source_id: str, start: float, end: float, _: AuthDep, db: DB, points: int = 600
) -> dict[str, Any]:
    s = get_source(db, source_id)
    if not s.analysis_path:
        raise NotFound("Analysefassung")
    if end <= start or end - start > 600:
        raise UserFacingError("Bereich ungültig (max. 10 Minuten).")
    return audio.region_peaks(storage.resolve(s.analysis_path), start, end, max(50, min(points, 4000)))


class TranscribeIn(BaseModel):
    source_ids: list[str] | None = None
    force: bool = False


@router.post("/projects/{project_id}/transcribe")
def start_transcription(project_id: str, body: TranscribeIn, _: AuthDep, db: DB) -> list[dict[str, Any]]:
    get_project(db, project_id)
    q = select(Source).where(Source.project_id == project_id)
    if body.source_ids:
        q = q.where(Source.id.in_(body.source_ids))
    sources = db.scalars(q.order_by(Source.sort_order)).all()
    if not sources:
        raise UserFacingError("Keine Quelle vorhanden.", "Lade zuerst ein Hörbuch hoch.")
    missing = [s.display_name for s in sources if not s.rights_confirmed_at]
    if missing:
        raise UserFacingError(
            "Nutzungsrechte nicht bestätigt: " + ", ".join(missing),
            "Bestätige die Rechte je Quelle in Schritt 1.",
        )
    not_ready = [s.display_name for s in sources if s.status != "ready"]
    if not_ready:
        raise UserFacingError("Noch nicht analysiert: " + ", ".join(not_ready), "Warte auf die Analyse.")
    # Erst vollständig prüfen: Eine laufende Sprechererkennung arbeitet auf denselben Abschnitten
    busy = busy_sources(db, project_id)
    clash = [s.display_name for s in sources if busy.get(s.id, {}).get("kind") == "diarize"]
    if clash and (body.force or any(s.transcript_status not in ("ready", "approved") for s in sources)):
        raise Conflict(
            "Die Sprechererkennung läuft noch für: " + ", ".join(clash),
            "Warte auf den Auftrag oder brich ihn ab.",
        )
    out = []
    for s in sources:
        if s.transcript_status in ("ready", "approved") and not body.force:
            continue
        edited = db.scalar(
            select(func.count())
            .select_from(Segment)
            .where(Segment.source_id == s.id, Segment.edited.is_(True))
        )
        if edited and not body.force:
            raise Conflict(
                f"„{s.display_name}“ enthält bearbeitete Abschnitte.",
                "Bestätige das Überschreiben ausdrücklich.",
            )
        if body.force:
            from ..models import AsrChunk

            for c in db.scalars(select(AsrChunk).where(AsrChunk.source_id == s.id)).all():
                db.delete(c)
        s.transcript_status = "queued"
        out.append(
            job_to_dict(
                jobs.create_job(
                    db, "transcribe", project_id, {"source_id": s.id, "force": body.force}, dedupe=s.id
                )
            )
        )
    project = get_project(db, project_id)
    project.last_step = max(project.last_step, 2)
    return out


def load_peaks(source: Source) -> dict[str, Any]:
    if not source.peaks_path:
        return {}
    return json.loads(storage.resolve(source.peaks_path).read_text())
