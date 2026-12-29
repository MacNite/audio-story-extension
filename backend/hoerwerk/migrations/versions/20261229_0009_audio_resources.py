"""Zusätzliche Audioressourcen: Bibliothek, Platzierungsebenen je Skriptfassung, Zweck von Uploads.

Bestehende Uploads bleiben Hörbuchquellen (Vorgabe ``source``); Projekte ohne Ressourcen ändern sich nicht.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-29 08:44:45.301832
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audio_resources",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("project_id", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("original_filename", sa.String(length=300), nullable=False),
        sa.Column("ext", sa.String(length=10), nullable=False),
        sa.Column("stored_path", sa.String(length=500), nullable=False),
        sa.Column("proxy_path", sa.String(length=500), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("format_name", sa.String(length=80), nullable=False),
        sa.Column("codec", sa.String(length=80), nullable=False),
        sa.Column("duration_s", sa.Float(), nullable=False),
        sa.Column("sample_rate", sa.Integer(), nullable=False),
        sa.Column("channels", sa.Integer(), nullable=False),
        sa.Column("bit_rate", sa.Integer(), nullable=False),
        sa.Column("peak_db", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "notes",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("resource_type", sa.String(length=20), nullable=False),
        sa.Column("default_placement", sa.String(length=20), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("rights_confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rights_statement", sa.Text(), nullable=True),
        sa.Column("license_code", sa.String(length=20), nullable=False),
        sa.Column("license_version", sa.String(length=10), nullable=False),
        sa.Column("author", sa.String(length=300), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("license_note", sa.Text(), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audio_resources_project_id"), "audio_resources", ["project_id"], unique=False)
    op.create_index(op.f("ix_audio_resources_sha256"), "audio_resources", ["sha256"], unique=False)
    op.create_table(
        "audio_cue_plans",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("project_id", sa.String(length=32), nullable=False),
        sa.Column("version_id", sa.String(length=32), nullable=False),
        sa.Column("layer", sa.String(length=12), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "rules",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "anchor_order",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("skip_all", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["script_versions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_id", "layer"),
    )
    op.create_index(op.f("ix_audio_cue_plans_project_id"), "audio_cue_plans", ["project_id"], unique=False)
    op.create_table(
        "audio_cues",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("plan_id", sa.String(length=32), nullable=False),
        sa.Column("project_id", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.String(length=32), nullable=False),
        sa.Column("base_cue_id", sa.String(length=32), nullable=True),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("target_sid", sa.String(length=80), nullable=True),
        sa.Column("target_label", sa.String(length=300), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["plan_id"], ["audio_cue_plans.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resource_id"], ["audio_resources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_audio_cues_plan_id"), "audio_cues", ["plan_id"], unique=False)
    op.create_index(op.f("ix_audio_cues_project_id"), "audio_cues", ["project_id"], unique=False)
    op.create_index(op.f("ix_audio_cues_resource_id"), "audio_cues", ["resource_id"], unique=False)
    op.add_column(
        "uploads", sa.Column("purpose", sa.String(length=16), server_default="source", nullable=False)
    )
    op.add_column("uploads", sa.Column("resource_type", sa.String(length=20), nullable=True))
    op.add_column("uploads", sa.Column("resource_id", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("uploads", "resource_id")
    op.drop_column("uploads", "resource_type")
    op.drop_column("uploads", "purpose")
    op.drop_index(op.f("ix_audio_cues_resource_id"), table_name="audio_cues")
    op.drop_index(op.f("ix_audio_cues_project_id"), table_name="audio_cues")
    op.drop_index(op.f("ix_audio_cues_plan_id"), table_name="audio_cues")
    op.drop_table("audio_cues")
    op.drop_index(op.f("ix_audio_cue_plans_project_id"), table_name="audio_cue_plans")
    op.drop_table("audio_cue_plans")
    op.drop_index(op.f("ix_audio_resources_sha256"), table_name="audio_resources")
    op.drop_index(op.f("ix_audio_resources_project_id"), table_name="audio_resources")
    op.drop_table("audio_resources")
