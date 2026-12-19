"""Besetzungsabgleich: Herkunft der Rollen, Verknüpfung mit Figuren der Serienbibel, Stimmvorgaben.

Bestehende Rollen behalten ihre Daten; neue Felder sind leer (Herkunft unbekannt, keine Vorgabe).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-19 10:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("roles", sa.Column("origin", sa.String(length=20), server_default="", nullable=False))
    op.add_column("roles", sa.Column("bible_name", sa.String(length=120), nullable=True))
    op.add_column("roles", sa.Column("voice_instruct", sa.Text(), server_default="", nullable=False))
    op.add_column("roles", sa.Column("voice_sample", sa.Text(), server_default="", nullable=False))
    op.add_column(
        "roles", sa.Column("voice_brief_origin", sa.String(length=20), server_default="", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("roles", "voice_brief_origin")
    op.drop_column("roles", "voice_sample")
    op.drop_column("roles", "voice_instruct")
    op.drop_column("roles", "bible_name")
    op.drop_column("roles", "origin")
