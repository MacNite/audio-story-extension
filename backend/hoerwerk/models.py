"""ORM-Modelle. Der verbindliche Projekt- und Jobstatus liegt in PostgreSQL."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JSONType = JSON().with_variant(JSONB(), "postgresql")


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {dict[str, Any]: JSONType, list[Any]: JSONType}


def _id() -> Mapped[str]:
    return mapped_column(String(32), primary_key=True, default=new_id)


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ---------------------------------------------------------------------------
# Benutzer, Sitzungen, Einstellungen
# ---------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = _id()
    username: Mapped[str] = mapped_column(String(80), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = _ts()
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 des Tokens
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------------------
# Projekt und Quellen (Schritt 1)
# ---------------------------------------------------------------------------
class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = _id()
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    cover_path: Mapped[str | None] = mapped_column(String(500))
    meta: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)  # Autor, Reihe, Sprecherangabe
    last_step: Mapped[int] = mapped_column(Integer, default=1)
    voices_adopted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    speakers_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class Upload(Base):
    __tablename__ = "uploads"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    received_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|complete|aborted
    source_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class Source(Base):
    __tablename__ = "sources"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    original_filename: Mapped[str] = mapped_column(String(300))
    display_name: Mapped[str] = mapped_column(String(300))
    ext: Mapped[str] = mapped_column(String(10))
    stored_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    format_name: Mapped[str] = mapped_column(String(80), default="")
    codec: Mapped[str] = mapped_column(String(80), default="")
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    sample_rate: Mapped[int] = mapped_column(Integer, default=0)
    channels: Mapped[int] = mapped_column(Integer, default=0)
    bit_rate: Mapped[int] = mapped_column(Integer, default=0)
    tags: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    use_text: Mapped[bool] = mapped_column(Boolean, default=True)
    use_voice: Mapped[bool] = mapped_column(Boolean, default=True)
    rights_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rights_statement: Mapped[str | None] = mapped_column(Text)
    duplicate_of_id: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), default="uploaded")  # uploaded|analyzing|ready|error
    error: Mapped[str | None] = mapped_column(Text)
    analysis_path: Mapped[str | None] = mapped_column(String(500))
    peaks_path: Mapped[str | None] = mapped_column(String(500))
    transcript_status: Mapped[str] = mapped_column(String(20), default="none")
    transcript_engine: Mapped[str | None] = mapped_column(String(120))
    transcript_rev: Mapped[int] = mapped_column(Integer, default=0)
    transcript_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    diarization_status: Mapped[str] = mapped_column(String(20), default="none")
    created_at: Mapped[datetime] = _ts()


class SourceChapter(Base):
    __tablename__ = "source_chapters"
    id: Mapped[str] = _id()
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)


# ---------------------------------------------------------------------------
# Transkript (Schritt 2)
# ---------------------------------------------------------------------------
class AsrChunk(Base):
    """Checkpoint je Teilstück: bereits transkribierte Stücke werden nach Neustart übersprungen."""

    __tablename__ = "asr_chunks"
    __table_args__ = (UniqueConstraint("source_id", "chapter_idx", "chunk_idx"),)
    id: Mapped[str] = _id()
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    chapter_idx: Mapped[int] = mapped_column(Integer)
    chunk_idx: Mapped[int] = mapped_column(Integer)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    words: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    engine: Mapped[str] = mapped_column(String(120), default="")


class Segment(Base):
    __tablename__ = "segments"
    __table_args__ = (Index("ix_segments_source_pos", "source_id", "chapter_idx", "position"),)
    id: Mapped[str] = _id()
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    chapter_idx: Mapped[int] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    words: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    uncertain: Mapped[bool] = mapped_column(Boolean, default=False)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    speaker_id: Mapped[str | None] = mapped_column(String(32), index=True)
    role_id: Mapped[str | None] = mapped_column(String(32), index=True)
    speaker_overlap: Mapped[bool] = mapped_column(Boolean, default=False)
    speaker_ambiguous: Mapped[bool] = mapped_column(Boolean, default=False)
    speaker_manual: Mapped[bool] = mapped_column(Boolean, default=False)


class TranscriptOp(Base):
    """Änderungsprotokoll für „Rückgängig“ über Neuladen hinweg."""

    __tablename__ = "transcript_ops"
    id: Mapped[str] = _id()
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    op: Mapped[str] = mapped_column(String(20))
    before: Mapped[list[Any]] = mapped_column(JSONType)  # Segment-Schnappschüsse vor der Änderung
    after_ids: Mapped[list[Any]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _ts()


class DiarizationTurn(Base):
    """Rohsegmente der Sprecheranalyse (Zeitbezug zur Originaldatei)."""

    __tablename__ = "diarization_turns"
    id: Mapped[str] = _id()
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    speaker_id: Mapped[str] = mapped_column(String(32), index=True)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)


# ---------------------------------------------------------------------------
# Sprecher, Hörproben, Rollen (Schritt 3)
# ---------------------------------------------------------------------------
class Speaker(Base):
    __tablename__ = "speakers"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    label: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    color: Mapped[str] = mapped_column(String(16))
    embedding: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    speech_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    merged_into_id: Mapped[str | None] = mapped_column(String(32))
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


class SpeakerMatch(Base):
    __tablename__ = "speaker_matches"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    speaker_a_id: Mapped[str] = mapped_column(String(32))
    speaker_b_id: Mapped[str] = mapped_column(String(32))
    similarity: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|accepted|rejected
    created_at: Mapped[datetime] = _ts()


class SpeakerClip(Base):
    __tablename__ = "speaker_clips"
    id: Mapped[str] = _id()
    speaker_id: Mapped[str] = mapped_column(String(32), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    path: Mapped[str] = mapped_column(String(500))
    ref_text: Mapped[str] = mapped_column(Text)
    ref_text_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    warnings: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


class Role(Base):
    """Erzählte Figur bzw. Erzählerrolle – getrennt von akustischem Sprecher und Ausgabestimme."""

    __tablename__ = "roles"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20), default="character")  # character|narrator
    color: Mapped[str] = mapped_column(String(16))
    speaker_ids: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    voice_id: Mapped[str | None] = mapped_column(String(32))
    suggested: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=True)
    confidence: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    created_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------------------
# Stimmenstudio (Schritt 4)
# ---------------------------------------------------------------------------
class VoiceProfile(Base):
    __tablename__ = "voice_profiles"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    role_id: Mapped[str | None] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))  # design|standard|reference
    current_version_id: Mapped[str | None] = mapped_column(String(32))
    locked: Mapped[bool] = mapped_column(Boolean, default=False)  # z. B. nach Widerruf
    created_at: Mapped[datetime] = _ts()


class VoiceDesignCandidate(Base):
    __tablename__ = "voice_design_candidates"
    id: Mapped[str] = _id()
    voice_id: Mapped[str] = mapped_column(ForeignKey("voice_profiles.id", ondelete="CASCADE"), index=True)
    instruct: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(String(500))
    seed: Mapped[int] = mapped_column(Integer)
    engine: Mapped[str] = mapped_column(String(60))
    model_id: Mapped[str] = mapped_column(String(200))
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


class VoiceConsent(Base):
    __tablename__ = "voice_consents"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    voice_id: Mapped[str] = mapped_column(ForeignKey("voice_profiles.id", ondelete="CASCADE"), index=True)
    speaker_id: Mapped[str | None] = mapped_column(String(32))
    source_ids: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    scope: Mapped[str] = mapped_column(Text)
    statement: Mapped[str] = mapped_column(Text)
    confirmed_by: Mapped[str] = mapped_column(String(80))
    confirmed_at: Mapped[datetime] = _ts()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class VoiceVersion(Base):
    __tablename__ = "voice_versions"
    __table_args__ = (UniqueConstraint("voice_id", "version"),)
    id: Mapped[str] = _id()
    voice_id: Mapped[str] = mapped_column(ForeignKey("voice_profiles.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    engine: Mapped[str] = mapped_column(String(60))
    model_id: Mapped[str] = mapped_column(String(200))
    model_revision: Mapped[str] = mapped_column(String(120), default="")
    ref_audio_path: Mapped[str | None] = mapped_column(String(500))
    ref_audio_sha256: Mapped[str | None] = mapped_column(String(64))
    ref_text: Mapped[str | None] = mapped_column(Text)
    standard_voice: Mapped[str | None] = mapped_column(String(120))
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    origin: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)  # Quelle: Clip/Kandidat/Standard
    consent_id: Mapped[str | None] = mapped_column(String(32))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------------------
# Skript (Schritt 5)
# ---------------------------------------------------------------------------
class SeriesBible(Base):
    __tablename__ = "series_bibles"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=0)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    input_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    updated_at: Mapped[datetime] = _ts()


class ChapterNote(Base):
    """Zwischenergebnis der kapitelweisen Analyse (Cache je Kapiteltext)."""

    __tablename__ = "chapter_notes"
    __table_args__ = (UniqueConstraint("source_id", "chapter_idx"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    chapter_idx: Mapped[int] = mapped_column(Integer)
    fingerprint: Mapped[str] = mapped_column(String(64))
    content: Mapped[dict[str, Any]] = mapped_column(JSONType)


class ScriptVersion(Base):
    __tablename__ = "script_versions"
    __table_args__ = (UniqueConstraint("project_id", "number"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|approved|archived
    mode: Mapped[str] = mapped_column(String(20), default="template")  # template|import|transcript
    title: Mapped[str] = mapped_column(String(200), default="Fortsetzung")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    outline: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    bible_version: Mapped[int | None] = mapped_column(Integer)
    parent_id: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScriptChapter(Base):
    __tablename__ = "script_chapters"
    id: Mapped[str] = _id()
    version_id: Mapped[str] = mapped_column(ForeignKey("script_versions.id", ondelete="CASCADE"), index=True)
    stable_id: Mapped[str] = mapped_column(String(32), default=new_id)
    idx: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")


class ScriptBlock(Base):
    __tablename__ = "script_blocks"
    __table_args__ = (
        UniqueConstraint("version_id", "stable_id"),
        Index("ix_blocks_version_pos", "version_id", "chapter_id", "position"),
    )
    id: Mapped[str] = _id()
    stable_id: Mapped[str] = mapped_column(String(32), default=new_id)
    version_id: Mapped[str] = mapped_column(ForeignKey("script_versions.id", ondelete="CASCADE"))
    chapter_id: Mapped[str] = mapped_column(ForeignKey("script_chapters.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    scene_id: Mapped[str] = mapped_column(String(64), default="")
    role_id: Mapped[str | None] = mapped_column(String(32))
    voice_id: Mapped[str | None] = mapped_column(String(32))  # optionale Abweichung von der Rollenstimme
    text: Mapped[str] = mapped_column(Text, default="")
    direction: Mapped[str] = mapped_column(Text, default="")  # Regieanweisung – wird nie gesprochen
    pause_ms: Mapped[int] = mapped_column(Integer, default=400)
    sfx: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    music: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    origin: Mapped[str] = mapped_column(String(20), default="manual")  # llm|manual|import|transcript


class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # music|sfx
    name: Mapped[str] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(500))
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    license_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------------------
# Produktion (Schritt 6)
# ---------------------------------------------------------------------------
class RenderClip(Base):
    __tablename__ = "render_clips"
    __table_args__ = (UniqueConstraint("cache_key", "variant"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    cache_key: Mapped[str] = mapped_column(String(64), index=True)
    variant: Mapped[int] = mapped_column(Integer, default=0)
    engine: Mapped[str] = mapped_column(String(60))
    model_id: Mapped[str] = mapped_column(String(200))
    model_revision: Mapped[str] = mapped_column(String(120), default="")
    voice_version_id: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    path: Mapped[str] = mapped_column(String(500))
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    sample_rate: Mapped[int] = mapped_column(Integer, default=0)
    qc: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="ok")  # ok|warn|failed
    compute_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    test_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()


class RenderChoice(Base):
    __tablename__ = "render_choices"
    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    variant: Mapped[int] = mapped_column(Integer, default=0)


class Production(Base):
    __tablename__ = "productions"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    script_version_id: Mapped[str] = mapped_column(ForeignKey("script_versions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10), default="full")  # full|preview
    status: Mapped[str] = mapped_column(String(20), default="planned")
    plan: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    mix_fingerprints: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    export_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    job_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExportFile(Base):
    __tablename__ = "export_files"
    id: Mapped[str] = _id()
    production_id: Mapped[str] = mapped_column(ForeignKey("productions.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # m4b|mp3_full|mp3_chapter|wav_master|preview|chapter_wav
    chapter_idx: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300), default="")
    path: Mapped[str] = mapped_column(String(500))
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    probe: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = _ts()


class Benchmark(Base):
    __tablename__ = "benchmarks"
    id: Mapped[str] = _id()
    engine: Mapped[str] = mapped_column(String(60))
    model_id: Mapped[str] = mapped_column(String(200))
    rtf: Mapped[float] = mapped_column(Float)  # Rechenzeit / Audiodauer
    chars_per_audio_second: Mapped[float] = mapped_column(Float)
    cpu_threads: Mapped[int] = mapped_column(Integer)
    test_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    measured_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------------------
# Aufträge
# ---------------------------------------------------------------------------
ACTIVE_JOB_STATES = ("queued", "waiting", "running", "paused")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index(
            "uq_jobs_active_dedupe",
            "dedupe_key",
            unique=True,
            postgresql_where=text("status IN ('queued','waiting','running','paused')"),
        ),
        Index("ix_jobs_project_status", "project_id", "status"),
    )
    id: Mapped[str] = _id()
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))
    queue: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    control: Mapped[str] = mapped_column(String(10), default="none")  # none|pause|cancel
    dedupe_key: Mapped[str] = mapped_column(String(200))
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    progress: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    error_hint: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
