"""Stimmprofile, Versionen, Berechtigungen zur Nachbildung (Consent) und Synthese-Aufruf."""

from __future__ import annotations

import hashlib
import json
import shutil
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audio, storage
from ..engines import get_tts
from ..engines.base import SynthResult
from ..errors import Conflict, NotFound, UserFacingError
from ..models import (
    ExportFile,
    Production,
    RenderChoice,
    RenderClip,
    Segment,
    Source,
    Speaker,
    SpeakerClip,
    VoiceConsent,
    VoiceDesignCandidate,
    VoiceProfile,
    VoiceVersion,
    utcnow,
)
from . import voice_basis
from .purpose import source_allows

CONSENT_STATEMENT = (
    "Ich bestätige, dass ich berechtigt bin, diese Stimme für das genannte Projekt synthetisch "
    "nachzubilden (eigene Stimme oder ausdrückliche Einwilligung der sprechenden Person bzw. "
    "Rechteinhaber), und dass ich die Ergebnisse nur im angegebenen Umfang nutze."
)


def get_voice(db: Session, voice_id: str) -> VoiceProfile:
    v = db.get(VoiceProfile, voice_id)
    if v is None:
        raise NotFound("Stimme")
    return v


def active_consent(db: Session, voice: VoiceProfile) -> VoiceConsent | None:
    return db.scalar(
        select(VoiceConsent)
        .where(VoiceConsent.voice_id == voice.id, VoiceConsent.revoked_at.is_(None))
        .order_by(VoiceConsent.confirmed_at.desc())
    )


def resolve_speaker(db: Session, speaker_id: str | None) -> str | None:
    """Folgt Zusammenführungen bis zum aktuellen Sprecher."""
    seen: set[str] = set()
    sid = speaker_id
    while sid and sid not in seen:
        seen.add(sid)
        sp = db.get(Speaker, sid)
        if sp is None or not sp.merged_into_id:
            return sid
        sid = sp.merged_into_id
    return sid


def origin_scope_problem(
    db: Session, voice: VoiceProfile, origin: dict[str, Any] | None, consent: VoiceConsent
) -> str | None:
    """Prüft, ob die tatsächliche Herkunft einer Referenzversion vom Umfang der Berechtigung gedeckt ist.

    Die Herkunft stammt aus dem Server (Clip, Sprecher, Quelle beim Anlegen), nie aus der Eingabe.
    """
    origin = origin or {}
    if origin.get("type") != "reference":
        return None  # z. B. aus Stimmdesign abgeleitet – keine echte Person
    src = db.get(Source, origin.get("source_id") or "")
    if src is None or src.project_id != voice.project_id:
        return "Die Quelle der Referenz gehört nicht (mehr) zu diesem Projekt."
    if not source_allows(src, "voice"):
        return f"„{src.display_name}“ ist nicht (mehr) als Stimmquelle mit bestätigten Rechten freigegeben."
    if consent.speaker_id and resolve_speaker(db, origin.get("speaker_id")) != resolve_speaker(
        db, consent.speaker_id
    ):
        return "Die Referenz stammt von einem anderen Sprecher als in der Berechtigung angegeben."
    if consent.source_ids and src.id not in consent.source_ids:
        return "Die Quelle der Referenz ist nicht vom Umfang der Berechtigung gedeckt."
    return None


def ensure_synthesis_allowed(db: Session, version: VoiceVersion) -> VoiceProfile:
    """Serverseitige Prüfung vor jeder Synthese (auch beim Fortsetzen und vor Cache-Treffern)."""
    voice = db.get(VoiceProfile, version.voice_id)
    if voice is None:
        raise NotFound("Stimme")
    if voice.locked:
        raise UserFacingError(
            f"Die Stimme „{voice.name}“ ist gesperrt (Berechtigung widerrufen).",
            "Wähle eine andere Stimme oder bestätige die Berechtigung neu.",
            403,
        )
    voice_basis.ensure_new_use(db, voice, version)
    if voice.kind == "reference":
        consent = db.get(VoiceConsent, version.consent_id) if version.consent_id else None
        if consent is None or consent.revoked_at is not None or consent.voice_id != voice.id:
            raise UserFacingError(
                f"Für die Referenzstimme „{voice.name}“ liegt keine gültige Berechtigung vor.",
                "Bestätige in Schritt 4 deine Berechtigung zur Nachbildung dieser Stimme.",
                403,
            )
        if version.ref_audio_path is None:
            raise UserFacingError("Die Referenzdaten dieser Stimme wurden gelöscht.", None, 403)
        problem = origin_scope_problem(db, voice, version.origin, consent)
        if problem:
            raise UserFacingError(
                f"Referenzstimme „{voice.name}“: {problem}",
                "Wähle eine passende Hörprobe oder bestätige die Berechtigung für diese Herkunft neu.",
                403,
            )
    return voice


def consent_source_ids(db: Session, project_id: str, speaker_id: str) -> list[str]:
    """Quellen, in denen der (zusammengeführte) Sprecher vorkommt – als Standardumfang einer Berechtigung."""
    target = resolve_speaker(db, speaker_id)
    ids = {
        sp.id
        for sp in db.scalars(select(Speaker).where(Speaker.project_id == project_id)).all()
        if resolve_speaker(db, sp.id) == target
    }
    if not ids:
        return []
    srcs = set(db.scalars(select(SpeakerClip.source_id).where(SpeakerClip.speaker_id.in_(ids))).all())
    srcs |= set(db.scalars(select(Segment.source_id).where(Segment.speaker_id.in_(ids))).all())
    return sorted(s for s in srcs if s)


def record_consent(
    db: Session,
    voice: VoiceProfile,
    *,
    username: str,
    scope: str,
    statement: str,
    speaker_id: str | None,
    source_ids: list[str],
) -> VoiceConsent:
    if voice.kind != "reference":
        raise UserFacingError("Eine Berechtigung ist nur für Referenzstimmen nötig.")
    if statement.strip() != CONSENT_STATEMENT:
        raise UserFacingError("Bitte bestätige den vollständigen Berechtigungstext.")
    if len(scope.strip()) < 3:
        raise UserFacingError(
            "Bitte beschreibe den Nutzungsumfang (z. B. „privates Hörspiel, nicht öffentlich“)."
        )
    has_speakers = db.scalar(select(Speaker.id).where(Speaker.project_id == voice.project_id).limit(1))
    if speaker_id:
        sp = db.get(Speaker, speaker_id)
        if sp is None or sp.project_id != voice.project_id:
            raise UserFacingError("Der angegebene Sprecher gehört nicht zu diesem Projekt.")
        speaker_id = resolve_speaker(db, speaker_id)
    elif has_speakers:
        raise UserFacingError(
            "Bitte wähle den Sprecher, dessen Stimme nachgebildet werden darf.",
            "Die Berechtigung gilt nur für die Hörproben genau dieser Person.",
        )
    if source_ids:
        known = set(db.scalars(select(Source.id).where(Source.project_id == voice.project_id)).all())
        if not set(source_ids) <= known:
            raise UserFacingError("Mindestens eine angegebene Quelle gehört nicht zu diesem Projekt.")
    elif speaker_id:
        source_ids = consent_source_ids(db, voice.project_id, speaker_id)
    c = VoiceConsent(
        project_id=voice.project_id,
        voice_id=voice.id,
        speaker_id=speaker_id,
        source_ids=source_ids,
        scope=scope.strip()[:500],
        statement=statement,
        confirmed_by=username,
    )
    db.add(c)
    voice.locked = False
    db.flush()
    return c


def revoke_consent(db: Session, voice: VoiceProfile) -> int:
    n = 0
    for c in db.scalars(
        select(VoiceConsent).where(VoiceConsent.voice_id == voice.id, VoiceConsent.revoked_at.is_(None))
    ).all():
        c.revoked_at = utcnow()
        n += 1
    voice.locked = True
    return n


def productions_using(db: Session, voice: VoiceProfile) -> list[dict[str, Any]]:
    """Fertige Produktionen/Exporte, die mit einer Version dieser Stimme erzeugt wurden."""
    vids = set(db.scalars(select(VoiceVersion.id).where(VoiceVersion.voice_id == voice.id)).all())
    out: list[dict[str, Any]] = []
    if not vids:
        return out
    for p in db.scalars(select(Production).where(Production.project_id == voice.project_id)).all():
        used = {
            s.get("voice_version_id")
            for c in (p.plan or {}).get("chapters", [])
            for b in c.get("blocks", [])
            for s in b.get("sentences", [])
        }
        if used & vids:
            n = len(db.scalars(select(ExportFile.id).where(ExportFile.production_id == p.id)).all())
            out.append({"production_id": p.id, "kind": p.kind, "exports": n})
    return out


def delete_reference_data(db: Session, voice: VoiceProfile) -> dict[str, Any]:
    """Löscht Referenzaudio, Referenztext und alle daraus abgeleiteten Synthesen dieser Stimme.

    Fertige Exporte bleiben bestehen und werden im Ergebnis ausgewiesen (gesonderte Löschung im
    Schritt 6). Bereits erstellte Sicherungen enthalten die Daten weiterhin.
    """
    files = 0
    versions = db.scalars(select(VoiceVersion).where(VoiceVersion.voice_id == voice.id)).all()
    vids = [v.id for v in versions]
    for v in versions:
        if v.ref_audio_path:
            storage.resolve(v.ref_audio_path).unlink(missing_ok=True)
            files += 1
        v.ref_audio_path = None
        v.ref_audio_sha256 = None
        if voice.kind == "reference":
            v.ref_text = None  # Referenztext stammt aus der Aufnahme der Person
    renders = (
        db.scalars(select(RenderClip).where(RenderClip.voice_version_id.in_(vids))).all() if vids else []
    )
    for r in renders:
        storage.resolve(r.path).unlink(missing_ok=True)
        db.query(RenderChoice).filter(RenderChoice.cache_key == r.cache_key).delete()
        db.delete(r)
        files += 1
    vdir = storage.project_dir(voice.project_id) / "voices" / voice.id
    if vdir.exists():
        files += sum(1 for p in vdir.rglob("*") if p.is_file())
        shutil.rmtree(vdir, ignore_errors=True)
    # Blockvorschauen sind abgeleitete Zwischendateien und können diese Stimme enthalten
    pdir = storage.project_dir(voice.project_id) / "previews"
    if pdir.exists():
        files += sum(1 for p in pdir.rglob("*") if p.is_file())
        shutil.rmtree(pdir, ignore_errors=True)
    voice.locked = True
    return {
        "files_deleted": files,
        "renders_deleted": len(renders),
        "productions_affected": productions_using(db, voice),
        "backup_note": "Bereits erstellte Sicherungen enthalten die Daten weiterhin.",
    }


def new_version(
    db: Session,
    voice: VoiceProfile,
    *,
    engine: str,
    model_id: str,
    model_revision: str = "",
    ref_audio_src: str | None = None,
    ref_text: str | None = None,
    standard_voice: str | None = None,
    params: dict[str, Any] | None = None,
    origin: dict[str, Any] | None = None,
    consent_id: str | None = None,
) -> VoiceVersion:
    number = (
        int(db.scalar(select(func.max(VoiceVersion.version)).where(VoiceVersion.voice_id == voice.id)) or 0)
        + 1
    )
    vv = VoiceVersion(
        voice_id=voice.id,
        version=number,
        engine=engine,
        model_id=model_id,
        model_revision=model_revision,
        ref_text=ref_text,
        standard_voice=standard_voice,
        params=params or {},
        origin=origin or {},
        consent_id=consent_id,
    )
    db.add(vv)
    db.flush()
    if ref_audio_src:
        target = storage.project_dir(voice.project_id) / "voices" / voice.id / f"v{number}" / "reference.wav"
        storage.ensure_dir(target.parent)
        with storage.atomic_path(target) as tmp:
            shutil.copyfile(storage.resolve(ref_audio_src), tmp)
        vv.ref_audio_path = storage.rel(target)
        vv.ref_audio_sha256 = storage.sha256_file(target)
        want = (origin or {}).get("clip_sha256") if not (origin or {}).get("derived_from") else None
        if want and want != vv.ref_audio_sha256:
            # Hörprobe während der Übernahme neu zugeschnitten: Herkunft und Audio müssen zusammenpassen
            raise Conflict("Die Hörprobe wurde gerade geändert.", "Wähle die Hörprobe erneut.")
    return vv


def confirm_version(db: Session, voice: VoiceProfile, vv: VoiceVersion) -> VoiceVersion:
    ensure_synthesis_allowed(db, vv)
    if voice.kind in ("design", "reference") and not (vv.ref_audio_path and (vv.ref_text or "").strip()):
        raise UserFacingError("Für diese Stimme fehlen Referenzaudio und exakter Referenztext.")
    vv.confirmed_at = utcnow()
    voice.current_version_id = vv.id
    return vv


def version_seed(vv: VoiceVersion) -> int:
    return int((vv.params or {}).get("seed", 1234))


def synthesize(
    db: Session,
    vv: VoiceVersion,
    text: str,
    *,
    seed: int | None = None,
    params_override: dict[str, Any] | None = None,
) -> SynthResult:
    """Synthese mit genau der gewählten Stimmversion (kein stiller Austausch)."""
    ensure_synthesis_allowed(db, vv)
    engine = get_tts(vv.engine)
    params = {**(vv.params or {}), **(params_override or {})}
    s = version_seed(vv) if seed is None else seed
    if vv.engine == "piper" or (vv.standard_voice and not vv.ref_audio_path):
        res = engine.standard(text, vv.standard_voice or "", params, s)
        ensure_model_revision(vv, res)
        return res
    if not vv.ref_audio_path or not vv.ref_text:
        raise UserFacingError("Diese Stimmversion hat keine Referenz.")
    res = engine.clone(
        text,
        storage.resolve(vv.ref_audio_path),
        vv.ref_text,
        params,
        s,
        # Referenztext gehört zum Prompt: eine Korrektur muss einen neuen Prompt erzeugen
        cache_key=f"{vv.id}:{vv.ref_audio_sha256}:{text_hash(vv.ref_text)}",
    )
    ensure_model_revision(vv, res)
    return res


def text_hash(text: str | None) -> str:
    norm = " ".join((text or "").split())
    return hashlib.sha256(norm.encode()).hexdigest()[:16]


def ensure_model_revision(vv: VoiceVersion, res: SynthResult) -> None:
    """Keine stille Modellersetzung: die Synthese muss mit der bestätigten Modellrevision laufen."""
    want, got = (vv.model_revision or "").strip(), (res.model_revision or "").strip()
    if want and got and want != got:
        raise UserFacingError(
            "Das installierte Modell weicht von der Revision ab, mit der diese Stimme bestätigt wurde.",
            "Lege in Schritt 4 eine neue Version der Stimme an und bestätige sie nach einem Testsatz.",
            409,
        )


def version_to_dict(vv: VoiceVersion) -> dict[str, Any]:
    return {
        "id": vv.id,
        "voice_id": vv.voice_id,
        "version": vv.version,
        "engine": vv.engine,
        "model_id": vv.model_id,
        "model_revision": vv.model_revision,
        "ref_text": vv.ref_text,
        "has_ref_audio": bool(vv.ref_audio_path),
        "standard_voice": vv.standard_voice,
        "params": vv.params or {},
        "origin": vv.origin or {},
        "consent_id": vv.consent_id,
        "confirmed_at": vv.confirmed_at.isoformat() if vv.confirmed_at else None,
        "created_at": vv.created_at.isoformat(),
    }


def candidate_to_dict(c: VoiceDesignCandidate) -> dict[str, Any]:
    return {
        "id": c.id,
        "instruct": c.instruct,
        "text": c.text,
        "seed": c.seed,
        "engine": c.engine,
        "model_id": c.model_id,
        "duration": c.duration_s,
        "selected": c.selected,
        "created_at": c.created_at.isoformat(),
    }


def save_synth(result: SynthResult, target_rel_dir: str, name: str) -> tuple[str, float]:
    target = storage.resolve(target_rel_dir) / name
    storage.ensure_dir(target.parent)
    with storage.atomic_path(target) as tmp:
        audio.write_wav(tmp, result.samples, result.sample_rate)
    return storage.rel(target), result.samples.size / result.sample_rate


def params_hash(d: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:16]


def assert_unlocked_role_voice(voice: VoiceProfile) -> None:
    if voice.locked:
        raise Conflict("Diese Stimme ist gesperrt.", "Berechtigung neu bestätigen oder andere Stimme wählen.")
