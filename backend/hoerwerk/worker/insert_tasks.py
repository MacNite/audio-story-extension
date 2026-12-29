"""Zusätzliche Audioressourcen im Worker: technische Prüfung, Arbeitskopien, Montage der Vorschau."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from .. import events, storage
from ..config import get_settings
from ..db import session_scope
from ..errors import UserFacingError
from ..inserts import assembly, placement
from ..jobs import JobContext, handler
from ..models import AudioResource, Production
from ..services import production as prod


@handler("prepare_resource")
def prepare_resource(ctx: JobContext) -> dict[str, Any]:
    """Prüft die Datei technisch und legt die verlustfreie Arbeitskopie an.

    Keine Inhaltsanalyse: weder Transkription noch Sprecher-, Stimm- oder Musikerkennung."""
    from .tasks import _throttled

    rid = ctx.params["resource_id"]
    with session_scope() as db:
        r = db.get(AudioResource, rid)
        if r is None:
            raise UserFacingError("Audioressource nicht gefunden (evtl. entfernt).")
        project_id = r.project_id
        item = {k: getattr(r, k) for k in ("title", "stored_path", "sha256", "channels", "duration_s")}
        codec, rate = r.codec, r.sample_rate
    ctx.progress(step="Audioressource prüfen", done=0, total=1, force=True)
    try:
        assembly.verify_original(item)
        storage.require_free_space(int(float(item["duration_s"] or 0) * 192_000))
        dst = assembly.pcm_path(project_id, item["sha256"])
        peak = assembly.convert(
            storage.resolve(item["stored_path"]), dst, int(item["channels"]), _throttled(ctx.check)
        )
        seconds = assembly.pcm_frames(dst) / get_settings().export_sample_rate
        if seconds <= 0:
            raise UserFacingError("Die Datei enthält keine lesbaren Audiodaten.")
        lossless = codec.startswith("pcm_") or codec == "flac"
        if lossless and seconds < float(item["duration_s"]) - 0.1:
            dst.unlink(missing_ok=True)
            raise UserFacingError("Die Datei ist beschädigt oder unvollständig.")
    except UserFacingError as exc:
        with session_scope() as db:
            r = db.get(AudioResource, rid)
            if r is not None:
                r.status, r.error = "error", exc.message
                events.project_event(project_id, "resources")
        raise
    notes = []
    if peak is not None and peak > 0:
        notes.append(
            f"Spitzenpegel {peak:.1f} dBFS: Beim Umrechnen ins Exportformat werden Spitzen über 0 dBFS "
            "abgeschnitten. Es wird nicht automatisch leiser gestellt – bei Bedarf eine leisere Fassung "
            "hochladen."
        )
    if int(item["channels"]) > 2:
        notes.append(f"{item['channels']} Kanäle werden für den Export auf Stereo zusammengefasst.")
    if not lossless and seconds < float(item["duration_s"]) - 1.0:
        notes.append("Die lesbare Dauer ist kürzer als angegeben – bitte das Ende anhören.")
    target = get_settings().export_sample_rate
    if rate != target:
        notes.append(f"Abtastrate {rate} Hz wird für den Export auf {target} Hz umgerechnet.")
    with session_scope() as db:
        r = db.get(AudioResource, rid)
        if r is not None:
            r.status, r.error = "ready", None
            r.peak_db, r.duration_s, r.notes = peak, seconds, notes
            r.proxy_path = storage.rel(dst)
    events.project_event(project_id, "resources")
    return {"resource_id": rid, "duration": round(seconds, 2)}


def working_copies(
    ctx: JobContext, project_id: str, items: list[dict[str, Any]], abort: assembly.Abort
) -> dict[str, Path]:
    """Arbeitskopien aller Einfügungen (jede Datei höchstens einmal umgerechnet)."""
    unique = {i["sha256"]: i for i in items}
    out = {}
    for n, (sha, item) in enumerate(unique.items()):
        ctx.check()
        ctx.progress(step="Audioressourcen vorbereiten", done=n, total=len(unique), force=True)
        out[sha] = assembly.ensure_pcm(project_id, item, abort)
    return out


def save_fingerprints(production_id: str, fps: dict[str, Any]) -> None:
    with session_scope() as db:
        p = db.get(Production, production_id)
        if p is not None:
            p.mix_fingerprints = dict(fps)


def preview_montage(
    db: Session,
    project_id: str,
    plans: list[prod.ChapterPlan],
    items: list[dict[str, Any]],
    pcm: dict[str, Path],
    out: Path,
    abort: assembly.Abort,
) -> None:
    parts: list[Path] = []
    try:
        for n, cp in enumerate(plans):
            wav = out.with_name(f"{out.stem}-teil-{n}.wav")
            parts.append(wav)
            layout = prod.mix_chapter(db, project_id, cp, wav, loudnorm=True, abort=abort)
            mine = [i for i in items if i["chapter_sid"] == cp.stable_id]
            if mine:
                joined = wav.with_name(f"{out.stem}-montage-{n}.wav")
                parts.append(joined)
                assembly.assemble(wav, layout, mine, pcm, joined, abort)
                wav.unlink()
        assembly.concat([p for p in parts if p.exists()], out, placement.CHAPTER_GAP_S, abort)
    finally:
        for p in parts:
            p.unlink(missing_ok=True)
