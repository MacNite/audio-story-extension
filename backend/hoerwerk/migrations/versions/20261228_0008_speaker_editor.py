"""Manueller Sprecher- und Rolleneditor: Projektmodus, Handkennung für Rollen, Stand der Bestätigung.

Rein additiv. Bestehende Projekte bleiben ohne gewählten Modus und verhalten sich damit wie bisher
(Sprecher und Rollen getrennt); eine frühere Bestätigung von Schritt 3 gilt weiter.

* Rollen am Abschnitt hat bisher nur der Nutzer gesetzt – sie gelten ab jetzt ausdrücklich als Handarbeit.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-28 10:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.add_column("projects", sa.Column("speaker_mode", sa.String(length=16), nullable=True))
    op.add_column("projects", sa.Column("speakers_confirmation", JSON, nullable=True))
    op.add_column(
        "segments", sa.Column("role_manual", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column("script_versions", sa.Column("assignment_fingerprint", sa.String(length=64), nullable=True))
    op.execute("UPDATE segments SET role_manual = true WHERE role_id IS NOT NULL")


def downgrade() -> None:
    # Rückgängig-Schritte des Editors kennt die ältere Fassung nicht; Zuordnungen und Texte bleiben
    op.execute("DELETE FROM speaker_operations WHERE kind = 'editor'")
    op.execute("DELETE FROM transcript_ops WHERE op = 'editor'")
    op.drop_column("script_versions", "assignment_fingerprint")
    op.drop_column("segments", "role_manual")
    op.drop_column("projects", "speakers_confirmation")
    op.drop_column("projects", "speaker_mode")
