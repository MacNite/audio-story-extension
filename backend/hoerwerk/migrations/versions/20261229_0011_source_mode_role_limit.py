"""Quellenart („Mehrere Hörbücher“ / „Kapitel desselben Hörbuchs“) und „Nur vorhandene Rollen verwenden“.

Rein additiv: Vorhandene Projekte behalten das bisherige Verhalten (getrennte Werke, neue Figuren erlaubt).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-29 18:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("source_mode", sa.String(length=24), nullable=False, server_default="separate_books"),
    )
    op.add_column(
        "projects",
        sa.Column("existing_roles_only", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("projects", "existing_roles_only")
    op.drop_column("projects", "source_mode")
