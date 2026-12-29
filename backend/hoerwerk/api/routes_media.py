"""Auslieferung von Audiodateien mit HTTP-Range (Player springt ohne Volldownload).

Es werden ausschließlich Dateien ausgeliefert, deren Pfad in der Datenbank steht und
die innerhalb des Datenverzeichnisses liegen. Freie Pfadangaben aus dem Browser gibt es nicht.

Jede Hörprobe lässt sich mit `?download=1` herunterladen. Den Dateinamen bestimmt der Server aus
Namen und IDs – Inhalte (Skripttext) stehen nie in der URL und damit nie in Zugriffslogs.
"""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from .. import storage
from ..errors import NotFound
from ..inserts import library as inserts
from ..models import (
    Asset,
    ExportFile,
    Job,
    Production,
    RenderClip,
    Source,
    SpeakerClip,
    VoiceDesignCandidate,
    VoiceProfile,
    VoiceVersion,
)
from ..services import isolation
from .deps import DB, AuthDep, get_project

router = APIRouter(prefix="/api/media", tags=["Medien"])

MEDIA_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
SAFE_NAME = re.compile(r"[^A-Za-z0-9ÄÖÜäöüß._ -]+")


def _send(rel: str | None, download_name: str | None = None) -> FileResponse:
    if not rel:
        raise NotFound("Datei")
    path = storage.resolve(rel)
    if not path.is_file():
        raise NotFound("Datei")
    mt = (
        MEDIA_TYPES.get(path.suffix.lower())
        or mimetypes.guess_type(path.name)[0]
        or "application/octet-stream"
    )
    headers = {"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"}
    if download_name:
        safe = SAFE_NAME.sub("_", download_name).strip() or "download"
        return FileResponse(path, media_type=mt, filename=safe, headers=headers)
    return FileResponse(path, media_type=mt, headers=headers, content_disposition_type="inline")


def _dl(download: bool, stem: str, rel: str | None) -> str | None:
    """Dateiname für den Download (Endung der tatsächlichen Datei) – oder None für Wiedergabe."""
    if not download or not rel:
        return None
    return f"{stem.strip()[:120] or 'hoerprobe'}{Path(rel).suffix.lower()}"


def _voice_name(db: DB, voice_id: str) -> str:
    v = db.get(VoiceProfile, voice_id)
    return v.name if v else "Stimme"


@router.get("/sources/{source_id}/original")
def source_original(source_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    s = db.get(Source, source_id)
    if s is None:
        raise NotFound("Quelle")
    return _send(s.stored_path, s.original_filename if download else None)


@router.get("/resources/{resource_id}")
def audio_resource(resource_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    """Originaldatei einer Audioressource. Spielt der Browser das Format nicht, dient die verlustfreie
    Arbeitskopie als Hörprobe; der Download ist immer das unveränderte Original."""
    r = inserts.get(db, resource_id)
    if download:
        return _send(r.stored_path, _dl(True, Path(r.original_filename).stem, r.stored_path))
    return _send(r.stored_path if r.codec in inserts.PLAYABLE or not r.proxy_path else r.proxy_path)


@router.get("/sources/{source_id}/analysis")
def source_analysis(source_id: str, _: AuthDep, db: DB) -> FileResponse:
    s = db.get(Source, source_id)
    if s is None:
        raise NotFound("Quelle")
    return _send(s.analysis_path)


@router.get("/sources/{source_id}/dialogue")
def source_dialogue(source_id: str, _: AuthDep, db: DB) -> FileResponse:
    """Experimentelle Dialogspur zum Vergleich mit dem Original."""
    s = db.get(Source, source_id)
    if s is None:
        raise NotFound("Quelle")
    return _send(storage.rel(isolation.track_path(s.project_id, s.id)))


@router.get("/clips/{clip_id}")
def clip(clip_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    c = db.get(SpeakerClip, clip_id)
    if c is None:
        raise NotFound("Hörprobe")
    return _send(c.path, _dl(download, f"Hörprobe {c.id[:8]}", c.path))


@router.get("/candidates/{candidate_id}")
def candidate(candidate_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    c = db.get(VoiceDesignCandidate, candidate_id)
    if c is None:
        raise NotFound("Stimmvariante")
    return _send(c.path, _dl(download, f"Stimmvariante {_voice_name(db, c.voice_id)} {c.id[:6]}", c.path))


@router.get("/voice-versions/{version_id}/reference")
def version_reference(version_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    v = db.get(VoiceVersion, version_id)
    if v is None:
        raise NotFound("Stimmversion")
    stem = f"Referenz {_voice_name(db, v.voice_id)} v{v.version}"
    return _send(v.ref_audio_path, _dl(download, stem, v.ref_audio_path))


@router.get("/renders/{clip_id}")
def render(clip_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    c = db.get(RenderClip, clip_id)
    if c is None:
        raise NotFound("Satzaufnahme")
    return _send(c.path, _dl(download, f"Satz {c.id[:8]} Variante {c.variant + 1}", c.path))


@router.get("/exports/{export_id}")
def export(export_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    e = db.get(ExportFile, export_id)
    if e is None:
        raise NotFound("Export")
    name = None
    document = e.kind in DOCUMENT_KINDS
    # Lizenznachweise als HTML werden nie im App-Ursprung angezeigt, sondern heruntergeladen
    if download or e.kind == "licenses_html":
        p = db.get(Production, e.production_id)
        proj = get_project(db, p.project_id) if p else None
        base = (proj.title if proj else "hoerbuch")[:80]
        suffix = Path(e.path).suffix
        if document:
            name = f"{base} - {e.title}"
        else:
            name = f"{base} - {e.title}{suffix}" if e.chapter_idx is not None else f"{base}{suffix}"
    return _send(e.path, name)


DOCUMENT_KINDS = ("credits_txt", "credits_json", "licenses_md", "licenses_html")


@router.get("/assets/{asset_id}")
def asset(asset_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    a = db.get(Asset, asset_id)
    if a is None:
        raise NotFound("Datei")
    return _send(a.path, _dl(download, Path(a.name).stem, a.path))


@router.get("/projects/{project_id}/cover")
def cover(project_id: str, _: AuthDep, db: DB) -> FileResponse:
    p = get_project(db, project_id)
    return _send(p.cover_path)


@router.get("/jobs/{job_id}/result")
def job_result(job_id: str, _: AuthDep, db: DB, download: bool = False) -> FileResponse:
    """Ergebnisaudio eines Auftrags (Testsatz, Blockvorschau) – nur innerhalb des Projektordners."""
    j = db.get(Job, job_id)
    if j is None or not j.project_id or j.kind not in ("voice_test", "block_preview"):
        raise NotFound("Ergebnis")
    rel = (j.result or {}).get("path")
    if not rel:
        raise NotFound("Ergebnis")
    path = storage.resolve(rel)
    if storage.project_dir(j.project_id).resolve() not in path.resolve().parents:
        raise NotFound("Ergebnis")
    label = "Testsatz" if j.kind == "voice_test" else "Blockvorschau"
    return _send(rel, _dl(download, f"{label} {j.id[:8]}", rel))
