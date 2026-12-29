"""ORM-Modelle. Der verbindliche Projekt- und Jobstatus liegt in PostgreSQL."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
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
    LargeBinary,
    Numeric,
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
    # Administration: Benutzerverwaltung, Einrichtung, KI-Anbieter, Modelle
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Gesperrte Konten können sich nicht anmelden; bestehende Sitzungen werden beim Sperren beendet
    disabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Nach Anlage oder Zurücksetzen durch die Administration: Passwortwechsel vor jeder anderen Aktion
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Darf Übertragungen an externe Text-KI freigeben und starten (Administration immer)
    allow_external_ai: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Darf Online-Geräuschsuchen (Freesound, Openverse) freigeben und auslösen (Administration immer)
    allow_online_sound: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


PROJECT_VISIBILITY = ("private", "shared")
# Hörbuch: bisheriger Ablauf (Soundstudio standardmäßig aus); Hörspiel: Szenen, Geräusche, Atmosphäre
PROJECT_KINDS = ("audiobook", "radio_play")
SPEAKER_MODES = ("one_to_one", "separate")
SOURCE_MODES = ("separate_books", "same_book_chapters")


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
    # Eigentümer (verwaltet Sichtbarkeit, Text-KI-Datenumfang, Löschen). NULL nur nach Altdaten.
    owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    # "private": nur der Eigentümer; "shared": alle angemeldeten Benutzer
    visibility: Mapped[str] = mapped_column(String(16), default="private", server_default="private")
    # "audiobook" | "radio_play" – Altprojekte sind Hörbücher
    kind: Mapped[str] = mapped_column(String(16), default="audiobook", server_default="audiobook")
    # Quellenart: "separate_books" (jede Datei ein eigenes Werk) | "same_book_chapters" (alle Dateien sind
    # Kapitel eines Werks in der festgelegten Reihenfolge). Nur Textkontext, kein Beleg für gleiche Stimmen.
    source_mode: Mapped[str] = mapped_column(
        String(24), default="separate_books", server_default="separate_books"
    )
    # Schritt 5: Text-KI, externer Chat und Importe dürfen nur bestätigte vorhandene Rollen verwenden
    existing_roles_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Altwert „Höchstzahl erkannter Sprecher“: nur noch Richtwert, führt nie zu Zusammenlegungen
    max_speakers: Mapped[int | None] = mapped_column(Integer)
    # Erwartete Sprecherzahl je Quelle (Hinweis bei Abweichung); None = keine Angabe
    expected_speakers: Mapped[int | None] = mapped_column(Integer)
    # Voreinstellung der Sprecheranalyse: fast | balanced | accurate; None = Standard der Konfiguration
    diarization_preset: Mapped[str | None] = mapped_column(String(20))
    # "one_to_one": eine Person = eine Rolle; "separate": getrennt; None = nicht gewählt (wie "separate")
    speaker_mode: Mapped[str | None] = mapped_column(String(16))
    # Stand der letzten Bestätigung von Schritt 3 (Prüfsumme, bewusst offen gelassene Passagen)
    speakers_confirmation: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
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
    # "source": Hörbuchquelle (Analyse, Transkription); "resource": fertige Audioressource zum Einfügen
    purpose: Mapped[str] = mapped_column(String(16), default="source", server_default="source")
    resource_type: Mapped[str | None] = mapped_column(String(20))
    resource_id: Mapped[str | None] = mapped_column(String(32))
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
    # Von Hand entschieden; zusammen mit speaker_id = NULL: bewusst ohne Sprecher
    speaker_manual: Mapped[bool] = mapped_column(Boolean, default=False)
    # Rolle von Hand entschieden; zusammen mit role_id = NULL: bewusst ohne Rolle
    role_manual: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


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
    """Sprecherzeitleiste: Passagen je Stimme mit Zeitbezug zur Originaldatei."""

    __tablename__ = "diarization_turns"
    id: Mapped[str] = _id()
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    speaker_id: Mapped[str] = mapped_column(String(32), index=True)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    # Von Hand zugeordneter Zeitbereich: gilt auch nach neuer Transkription oder Analyse
    manual: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Knappe Entscheidung (zu kurz oder zwei Stimmen ähnlich nah)
    uncertain: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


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
    # Modell des Stimmabdrucks; leer = Altbestand (nicht vergleichbar, erst neu berechnen)
    embedding_model: Mapped[str] = mapped_column(String(160), default="", server_default="")
    speech_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    merged_into_id: Mapped[str | None] = mapped_column(String(32))
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    # Von Hand geprüft: „eine Person“ – bleibt bei jeder neuen Analyse erhalten
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Weitere Namen der Person (z. B. Künstlername); Figuren stehen in den Rollen
    aliases: Mapped[list[Any]] = mapped_column(JSONType, default=list, server_default=text("'[]'"))
    created_at: Mapped[datetime] = _ts()


class SpeakerSample(Base):
    """Einzeln berechneter Stimmabdruck eines Ausschnitts – die Grundlage aller Stimmvergleiche.

    Mehrere Ausschnitte je Sprecher bilden Sprechweisen und Folgen ab. Vektoren verschiedener Modelle
    (``model``) werden nie miteinander verglichen. Bleibt lokal, wird nie an Text-KI übertragen.
    """

    __tablename__ = "speaker_samples"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    speaker_id: Mapped[str] = mapped_column(String(32), index=True)
    start_s: Mapped[float] = mapped_column(Float)
    end_s: Mapped[float] = mapped_column(Float)
    vector: Mapped[list[Any]] = mapped_column(JSONType)
    model: Mapped[str] = mapped_column(String(160))  # Kennung einschließlich Modellstand
    quality: Mapped[float] = mapped_column(Float, default=0.0)  # 0..1, Gewicht im Stimmprofil
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = _ts()


class SpeakerConstraint(Base):
    """Bestätigte Entscheidung über zwei Sprecher – gilt für alle künftigen Analysen.

    ``different``: nie zusammenlegen. „Gleiche Stimme“ steckt in ``Speaker.merged_into_id``.
    """

    __tablename__ = "speaker_constraints"
    __table_args__ = (UniqueConstraint("speaker_a_id", "speaker_b_id"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    speaker_a_id: Mapped[str] = mapped_column(ForeignKey("speakers.id", ondelete="CASCADE"))
    speaker_b_id: Mapped[str] = mapped_column(ForeignKey("speakers.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20), default="different")
    origin: Mapped[str] = mapped_column(String(20), default="manual")  # manual | split
    created_at: Mapped[datetime] = _ts()


class SpeakerOperation(Base):
    """Rückgängig-Protokoll für Sprecherkorrekturen und erneute Analysen (Schnappschuss davor)."""

    __tablename__ = "speaker_operations"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # merge | split | assign | diarize | editor
    label: Mapped[str] = mapped_column(String(300))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _ts()


class DiarizationRun(Base):
    """Nachvollziehbarkeit: womit und mit welchem Ergebnis eine Quelle analysiert wurde."""

    __tablename__ = "diarization_runs"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    engine: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(160))
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = _ts()


class SpeakerMatch(Base):
    __tablename__ = "speaker_matches"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    speaker_a_id: Mapped[str] = mapped_column(String(32))
    speaker_b_id: Mapped[str] = mapped_column(String(32))
    similarity: Mapped[float] = mapped_column(Float)
    # pending | later | unsure (offen) · accepted | rejected (entschieden)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    # reliable: über der kalibrierten Schwelle · review: mehrdeutig, bitte anhören
    tier: Mapped[str] = mapped_column(String(20), default="review", server_default="review")
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, server_default=text("'{}'"))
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
    # Herkunft: speaker (Rollenvorschlag) | manual | import (Manuskript) | bible | outline | "" (Altbestand)
    origin: Mapped[str] = mapped_column(String(20), default="", server_default="")
    # Ausdrückliche Verknüpfung mit einer Figur der Serienbibel (Name wie in der Bibel)
    bible_name: Mapped[str | None] = mapped_column(String(120))
    # Textvorgabe für das Stimmdesign: Beschreibung und Probesatz; Herkunft rules | ai | manual
    voice_instruct: Mapped[str] = mapped_column(Text, default="", server_default="")
    voice_sample: Mapped[str] = mapped_column(Text, default="", server_default="")
    voice_brief_origin: Mapped[str] = mapped_column(String(20), default="", server_default="")
    # Vorschläge „auch dieser Sprecher spricht die Rolle“ für bestätigte Rollen: [{speaker_id, status, …}]
    proposals: Mapped[list[Any]] = mapped_column(JSONType, default=list, server_default=text("'[]'"))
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
    # Herkunft: {"locality": "local"|"external"|"manual", "legacy": bool, "tasks": {...}}
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    # Spätes Ergebnis bei Konflikt (Bibel wurde inzwischen bearbeitet) – zur Prüfung, nicht übernommen
    candidate: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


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
    # Cache-Schlüssel: Projekt, Eingabe, Profil/Ziel, Modell, Parameter, Prompt- und Schemaversion
    cache_key: Mapped[str | None] = mapped_column(String(64))
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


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
    # Prüfsumme der Zuordnung beim Import aus Transkripten: zeigt spätere Änderungen in Schritt 3 an
    assignment_fingerprint: Mapped[str | None] = mapped_column(String(64))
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
    # Maschinenlesbare Fehlerart (z. B. Text-KI: auth, model_missing) für gezielte Abhilfe in der UI
    error_code: Mapped[str | None] = mapped_column(String(40))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------------------
# Text-KI-Anbieter, Aufgabenzuordnung, Freigaben, Verbrauch
# ---------------------------------------------------------------------------
class TextAIProfile(Base):
    """Gespeicherte Verbindung zu einem Text-KI-Anbieter. Schlüssel liegen nie hier im Klartext."""

    __tablename__ = "textai_profiles"
    id: Mapped[str] = _id()
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20))  # ollama|openai|anthropic|gemini|openai_compat
    base_url: Mapped[str | None] = mapped_column(String(300))
    default_model: Mapped[str] = mapped_column(String(200), default="")
    context_tokens: Mapped[int] = mapped_column(Integer, default=8192)
    options: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Steigt bei jeder funktionalen Änderung (Ziel, Optionen, Schlüssel, Aktivierung)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    key_source: Mapped[str] = mapped_column(String(10), default="none")  # none|slot|stored
    secret_slot: Mapped[str | None] = mapped_column(String(40))
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_check_message: Mapped[str | None] = mapped_column(String(300))
    # Altbestand aus der Ollama-Einstellung: eindeutige Kennung gegen doppelte Übernahme
    legacy_key: Mapped[str | None] = mapped_column(String(40), unique=True)
    # Altziel außerhalb der Freigabeliste: erst nach manueller Bestätigung nutzbar
    target_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class TextAISecret(Base):
    """Verschlüsselter Schlüssel (Fernet, Master-Schlüssel-ID), gebunden an Profil und Ziel."""

    __tablename__ = "textai_secrets"
    profile_id: Mapped[str] = mapped_column(
        ForeignKey("textai_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    key_id: Mapped[str] = mapped_column(String(20))
    target_fp: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()


class TextAITaskSetting(Base):
    """Zuordnung je Aufgabe: global (scope_key="global") oder je Projekt (scope_key=project_id).
    Leere Felder = vererbt."""

    __tablename__ = "textai_task_settings"
    __table_args__ = (UniqueConstraint("scope_key", "task"),)
    id: Mapped[str] = _id()
    scope_key: Mapped[str] = mapped_column(String(32))
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    task: Mapped[str] = mapped_column(String(30))  # Aufgaben-ID oder "_default"
    profile_id: Mapped[str | None] = mapped_column(ForeignKey("textai_profiles.id", ondelete="SET NULL"))
    model: Mapped[str | None] = mapped_column(String(200))
    fallback_enabled: Mapped[bool | None] = mapped_column(Boolean)
    fallback_profile_id: Mapped[str | None] = mapped_column(
        ForeignKey("textai_profiles.id", ondelete="SET NULL")
    )
    fallback_model: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = _ts()


class TextAIProjectPolicy(Base):
    __tablename__ = "textai_project_policies"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    data_scope: Mapped[str] = mapped_column(String(20), default="local_only")  # local_only|summaries|excerpts
    budget_limit: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    budget_currency: Mapped[str | None] = mapped_column(String(3))
    updated_at: Mapped[datetime] = _ts()


class TextAIPlan(Base):
    """Serverseitig berechneter Auftragsplan, an den eine Freigabe gebunden wird."""

    __tablename__ = "textai_plans"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    job_kind: Mapped[str] = mapped_column(String(40))
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    plan: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    plan_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_job_id: Mapped[str | None] = mapped_column(String(32))


class TextAIConsent(Base):
    """Freigabe einer externen Übertragung: für einen Auftrag (scope=job) oder eine Aufgabe im Projekt
    (scope=task). Gebunden an Profilrevision, Ziel, Modell, Datenarten und Quellenstand."""

    __tablename__ = "textai_consents"
    __table_args__ = (Index("ix_textai_consents_lookup", "project_id", "task"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    task: Mapped[str] = mapped_column(String(30))
    scope: Mapped[str] = mapped_column(String(10))  # job|task
    profile_id: Mapped[str] = mapped_column(String(32))
    profile_revision: Mapped[int] = mapped_column(Integer)
    target_fp: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(200))
    data_categories: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    source_fp: Mapped[str] = mapped_column(String(64))
    plan_id: Mapped[str | None] = mapped_column(String(32))
    job_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _ts()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TextAIReleaseText(Base):
    """Bearbeitete Freigabefassung (z. B. der Serienbibel) für externe Verarbeitung. Das lokale Original
    bleibt unverändert."""

    __tablename__ = "textai_release_texts"
    __table_args__ = (UniqueConstraint("project_id", "kind"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))  # bible
    content: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    basis_version: Mapped[int] = mapped_column(Integer, default=0)
    reviewed_at: Mapped[datetime] = _ts()


class TextAIUsage(Base):
    """Verbrauchsbuch je Einzelanfrage (stabile Versuchs-ID): Reservierung vor dem Senden, dann Abrechnung."""

    __tablename__ = "textai_usage"
    __table_args__ = (Index("ix_textai_usage_project", "project_id", "status"),)
    id: Mapped[str] = _id()
    attempt_key: Mapped[str] = mapped_column(String(120), unique=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    job_id: Mapped[str | None] = mapped_column(String(32), index=True)
    task: Mapped[str] = mapped_column(String(30))
    profile_id: Mapped[str | None] = mapped_column(String(32))
    profile_name: Mapped[str] = mapped_column(String(80), default="")
    provider_kind: Mapped[str] = mapped_column(String(20), default="")
    model: Mapped[str] = mapped_column(String(200), default="")
    locality: Mapped[str] = mapped_column(String(10), default="local")
    # reserved|settled|unclear|failed|released
    status: Mapped[str] = mapped_column(String(12), default="reserved")
    currency: Mapped[str | None] = mapped_column(String(3))
    reserved_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    cost_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    cost_basis: Mapped[str] = mapped_column(String(12), default="unbekannt")  # gemeldet|geschaetzt|unbekannt
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    est_input_tokens: Mapped[int | None] = mapped_column(Integer)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer)
    price_id: Mapped[str | None] = mapped_column(String(32))
    result_text: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class TextAIPrice(Base):
    """Manuell gepflegte Preise je Million Tokens (versioniert, mit Quelle und Stand)."""

    __tablename__ = "textai_prices"
    id: Mapped[str] = _id()
    provider_kind: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(200))
    currency: Mapped[str] = mapped_column(String(3))
    input_per_mtok: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    output_per_mtok: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    cached_input_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    source: Mapped[str] = mapped_column(String(300))
    as_of: Mapped[str] = mapped_column(String(10))  # JJJJ-MM-TT
    version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------------------
# Soundstudio (Schritt 6, optional): Einstellungen, Bibliothek, Vertonungsplan
# ---------------------------------------------------------------------------
SOUND_INTENSITIES = ("minimal", "balanced", "atmospheric", "cinematic")
SOUND_AUTOMATION = ("manual", "assisted", "automatic")
SOUND_EVENT_TYPES = ("effect", "foley", "ambience", "transition", "music", "silence")
SOUND_ANCHORS = (
    "before_block",
    "block_start",
    "during_block",
    "after_block",
    "sentence_start",
    "sentence_end",
    "scene_start",
    "scene_end",
    "absolute",
)
SOUND_EVENT_STATES = ("open", "candidates", "assigned", "missing", "skipped", "discarded")
SOUND_PRIORITIES = ("required", "normal", "optional")
SOUND_PLAN_STATES = ("draft", "reviewed", "approved", "archived")


class SoundSettings(Base):
    """Soundstudio-Einstellungen je Projekt. Online-Zugriffe nur nach ausdrücklicher Projektfreigabe."""

    __tablename__ = "sound_settings"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    use_sfx: Mapped[bool] = mapped_column(Boolean, default=True)
    use_ambience: Mapped[bool] = mapped_column(Boolean, default=True)
    use_music: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_plan: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_search: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_import: Mapped[bool] = mapped_column(Boolean, default=False)
    require_confirmation: Mapped[bool] = mapped_column(Boolean, default=True)
    intensity: Mapped[str] = mapped_column(String(16), default="balanced")
    automation: Mapped[str] = mapped_column(String(12), default="assisted")
    min_confidence: Mapped[float] = mapped_column(Float, default=0.75)
    # Lizenzrichtlinie: kommerzielle Absicht schließt NC aus; ND ist nie zulässig (Bearbeitung im Mix)
    commercial_use: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_nc: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_by_sa: Mapped[bool] = mapped_column(Boolean, default=True)
    # Projektfreigabe für Online-Suchen (nur Suchbegriffe werden übertragen)
    online_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    online_consent_by: Mapped[str | None] = mapped_column(String(32))
    updated_at: Mapped[datetime] = _ts()


class SoundLibraryAsset(Base):
    """Geräusch in der lokalen Bibliothek. Dateien liegen inhaltsadressiert (SHA-256) unter
    ``sound-library/`` und werden projektübergreifend wiederverwendet."""

    __tablename__ = "sound_library"
    __table_args__ = (UniqueConstraint("provider", "provider_item_id", "quality"),)
    id: Mapped[str] = _id()
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # "shared": für alle angemeldeten Benutzer; "private": Eigentümer (und Projekte, die es verwenden)
    visibility: Mapped[str] = mapped_column(String(16), default="shared")
    provider: Mapped[str] = mapped_column(String(16))  # local|freesound|openverse
    provider_item_id: Mapped[str] = mapped_column(String(120))
    quality: Mapped[str] = mapped_column(String(12), default="original")  # original|preview
    upstream_source: Mapped[str] = mapped_column(String(60), default="")  # z. B. Openverse-Quelle
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(200), default="")
    author_url: Mapped[str] = mapped_column(String(500), default="")
    source_url: Mapped[str] = mapped_column(String(500), default="")
    license_code: Mapped[str] = mapped_column(String(20))  # cc0|pdm|by|by-sa|by-nc|…|own|other
    license_version: Mapped[str] = mapped_column(String(10), default="")
    license_url: Mapped[str] = mapped_column(String(500), default="")
    license_confirmed_by: Mapped[str | None] = mapped_column(String(32))
    license_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attribution: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    category: Mapped[str] = mapped_column(String(40), default="")
    kind: Mapped[str] = mapped_column(String(12), default="effect")  # effect|foley|ambience|music
    loopable: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    sample_rate: Mapped[int] = mapped_column(Integer, default=0)
    channels: Mapped[int] = mapped_column(Integer, default=0)
    format: Mapped[str] = mapped_column(String(20), default="")
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    path: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(12), default="ok")  # ok|missing|damaged
    edit_notes: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    imported_by: Mapped[str | None] = mapped_column(String(32))
    imported_at: Mapped[datetime] = _ts()


class SoundPlan(Base):
    """Vertonungsplan zu einer Skriptfassung: Entwurf → geprüft → freigegeben."""

    __tablename__ = "sound_plans"
    __table_args__ = (UniqueConstraint("project_id", "number"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    script_version_id: Mapped[str] = mapped_column(
        ForeignKey("script_versions.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="draft")
    intensity: Mapped[str] = mapped_column(String(16), default="balanced")
    # Szenen-Fingerabdrücke der letzten Analyse (nur fehlende/veraltete Szenen neu analysieren)
    analysis: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    # Bei Freigabe eingefroren: Ereignisse und Datei-Prüfsummen (reproduzierbare Produktion)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    skip_unresolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[str | None] = mapped_column(String(32))


class SoundEvent(Base):
    """Ein geplantes Geräusch-, Atmosphären-, Musik- oder Stille-Ereignis, verankert an stabilen Blöcken."""

    __tablename__ = "sound_events"
    __table_args__ = (
        UniqueConstraint("plan_id", "stable_id"),
        Index("ix_sound_events_plan_pos", "plan_id", "chapter_sid", "position"),
    )
    id: Mapped[str] = _id()
    plan_id: Mapped[str] = mapped_column(ForeignKey("sound_plans.id", ondelete="CASCADE"))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    stable_id: Mapped[str] = mapped_column(String(32), default=new_id)
    chapter_sid: Mapped[str] = mapped_column(String(32))
    scene_id: Mapped[str] = mapped_column(String(64), default="")
    block_sid: Mapped[str | None] = mapped_column(String(32))
    end_block_sid: Mapped[str | None] = mapped_column(String(32))
    sentence_index: Mapped[int | None] = mapped_column(Integer)
    text_ref: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(Text, default="")
    query_en: Mapped[str] = mapped_column(String(200), default="")
    alt_queries: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    event_type: Mapped[str] = mapped_column(String(12), default="effect")
    category: Mapped[str] = mapped_column(String(40), default="")
    occurrence: Mapped[str] = mapped_column(String(12), default="once")  # once|recurring|continuous
    rationale: Mapped[str] = mapped_column(Text, default="")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    anchor: Mapped[str] = mapped_column(String(16), default="block_start")
    offset_ms: Mapped[int] = mapped_column(Integer, default=0)
    absolute_ms: Mapped[int | None] = mapped_column(Integer)
    gain_db: Mapped[float] = mapped_column(Float, default=-6.0)
    pan: Mapped[float] = mapped_column(Float, default=0.0)
    fade_in_ms: Mapped[int] = mapped_column(Integer, default=0)
    fade_out_ms: Mapped[int] = mapped_column(Integer, default=0)
    loop: Mapped[bool] = mapped_column(Boolean, default=False)
    trim_start_ms: Mapped[int] = mapped_column(Integer, default=0)
    trim_end_ms: Mapped[int | None] = mapped_column(Integer)
    reverb: Mapped[str] = mapped_column(String(12), default="none")  # none|room|hall|outdoor
    duck: Mapped[bool] = mapped_column(Boolean, default=True)
    muted: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    state: Mapped[str] = mapped_column(String(12), default="open")
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)  # bestätigt → bei Neuanalyse geschützt
    manual: Mapped[bool] = mapped_column(Boolean, default=False)  # von Hand bearbeitet → nie überschrieben
    stale: Mapped[bool] = mapped_column(Boolean, default=False)  # Skript hat sich geändert
    origin: Mapped[str] = mapped_column(String(12), default="ai")  # ai|manual|legacy
    library_asset_id: Mapped[str | None] = mapped_column(
        ForeignKey("sound_library.id", ondelete="SET NULL"), index=True
    )
    asset_sha256: Mapped[str] = mapped_column(String(64), default="")
    block_fp: Mapped[str] = mapped_column(String(64), default="")
    candidates: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    search_log: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class SoundSearchCache(Base):
    """Zwischengespeicherte Anbieter-Trefferlisten (nur Metadaten, keine Dateien)."""

    __tablename__ = "sound_search_cache"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(16))
    results: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SoundSecret(Base):
    """Verschlüsselte Zugangsdaten der Geräuschanbieter (Fernet über den vorhandenen Master-Schlüssel)."""

    __tablename__ = "sound_secrets"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)  # freesound_key|freesound_oauth|…
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    key_id: Mapped[str] = mapped_column(String(20))
    target_fp: Mapped[str] = mapped_column(String(64))
    meta: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)  # nie geheim (z. B. Ablaufzeit)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


# ---------------------------------------------------------------------------
# Zusätzliche Audioressourcen: fertige Dateien (Intro, Titelmusik, Trenner …), unverändert eingefügt
# ---------------------------------------------------------------------------
class AudioResource(Base):
    """Hochgeladene Audiodatei eines Projekts. Das Original wird nie verändert, nie analysiert (keine
    Transkription, keine Sprecher- oder Stimmverarbeitung) und nie an andere Dienste übertragen."""

    __tablename__ = "audio_resources"
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    original_filename: Mapped[str] = mapped_column(String(300))
    ext: Mapped[str] = mapped_column(String(10))
    stored_path: Mapped[str] = mapped_column(String(500))
    # Verlustfreie Arbeitskopie zum Abspielen, falls Browser das Original nicht wiedergeben können
    proxy_path: Mapped[str | None] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    format_name: Mapped[str] = mapped_column(String(80), default="")
    codec: Mapped[str] = mapped_column(String(80), default="")
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    sample_rate: Mapped[int] = mapped_column(Integer, default=0)
    channels: Mapped[int] = mapped_column(Integer, default=0)
    bit_rate: Mapped[int] = mapped_column(Integer, default=0)
    peak_db: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="checking")  # checking|ready|error
    error: Mapped[str | None] = mapped_column(Text)
    # Hinweise der technischen Prüfung (Übersteuerung, Umrechnung …) – nie eine Änderung am Original
    notes: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    resource_type: Mapped[str] = mapped_column(String(20), default="other")
    default_placement: Mapped[str] = mapped_column(String(20), default="manual")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    rights_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rights_statement: Mapped[str | None] = mapped_column(Text)
    license_code: Mapped[str] = mapped_column(String(20), default="own")
    license_version: Mapped[str] = mapped_column(String(10), default="")
    author: Mapped[str] = mapped_column(String(300), default="")
    source_url: Mapped[str] = mapped_column(String(500), default="")
    license_note: Mapped[str] = mapped_column(Text, default="")
    # Entfernt, aber noch von Produktionen gebraucht: Original bleibt bis zu deren Löschung liegen
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class AudioCuePlan(Base):
    """Platzierungsebene einer Skriptfassung: ``script`` (Schritt 5) oder ``production`` (Schritt 7)."""

    __tablename__ = "audio_cue_plans"
    __table_args__ = (UniqueConstraint("version_id", "layer"),)
    id: Mapped[str] = _id()
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("script_versions.id", ondelete="CASCADE"))
    layer: Mapped[str] = mapped_column(String(12))
    revision: Mapped[int] = mapped_column(Integer, default=0)
    # Ressourcen-ID → {"placement": Standardregel oder null, "skip": [Kapitel-IDs], "excluded": bool}
    rules: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    # Anker → Reihenfolge der Einträge ("default:<ressource>" bzw. "cue:<id>")
    anchor_order: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    # Nur Produktion: ausdrücklich ohne zusätzliche Audioressourcen
    skip_all: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()


class AudioCue(Base):
    """Einzelplatzierung einer Audioressource an einem stabilen Anker (Kapitel, Szene, Block)."""

    __tablename__ = "audio_cues"
    id: Mapped[str] = _id()
    plan_id: Mapped[str] = mapped_column(ForeignKey("audio_cue_plans.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey("audio_resources.id", ondelete="CASCADE"), index=True)
    # Nur Produktion: ersetzt diese Platzierung aus dem Skript
    base_cue_id: Mapped[str | None] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(20))
    target_sid: Mapped[str | None] = mapped_column(String(80))
    # Bezeichnung des Ziels beim Speichern – erklärt eine später nicht mehr auflösbare Platzierung
    target_label: Mapped[str] = mapped_column(String(300), default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()
