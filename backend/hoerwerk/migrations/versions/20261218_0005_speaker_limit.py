"""Höchstzahl erkannter Sprecher je Quelle als Projekteinstellung.

Leer bedeutet: Standard aus der Konfiguration (`HOERWERK_DIARIZATION_MAX_SPEAKERS`, 10).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-18 18:05:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("max_speakers", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "max_speakers")
