"""Benutzerverwaltung: Rollen und Status je Konto, Eigentümer und Sichtbarkeit je Projekt.

Bestehende Konten werden Administratoren (bisher gab es nur das Admin-Konto). Bestehende Projekte
gehören dem ältesten Konto und bleiben für alle sichtbar („shared“) – am Verhalten ändert sich nichts.
Neue Projekte sind standardmäßig privat.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("is_admin", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column(
        "users", sa.Column("disabled", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column(
        "users",
        sa.Column("must_change_password", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "users", sa.Column("allow_external_ai", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE users SET is_admin = true, allow_external_ai = true")

    op.add_column("projects", sa.Column("owner_id", sa.String(length=32), nullable=True))
    op.create_index(op.f("ix_projects_owner_id"), "projects", ["owner_id"], unique=False)
    op.create_foreign_key(
        "fk_projects_owner_id_users", "projects", "users", ["owner_id"], ["id"], ondelete="SET NULL"
    )
    # Altprojekte: für alle sichtbar, Eigentümer = ältestes Konto
    op.add_column(
        "projects",
        sa.Column("visibility", sa.String(length=16), server_default="shared", nullable=False),
    )
    op.alter_column("projects", "visibility", server_default="private")
    op.execute(
        "UPDATE projects SET owner_id = (SELECT id FROM users ORDER BY created_at ASC, id ASC LIMIT 1)"
    )


def downgrade() -> None:
    op.drop_constraint("fk_projects_owner_id_users", "projects", type_="foreignkey")
    op.drop_index(op.f("ix_projects_owner_id"), table_name="projects")
    op.drop_column("projects", "visibility")
    op.drop_column("projects", "owner_id")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "allow_external_ai")
    op.drop_column("users", "must_change_password")
    op.drop_column("users", "disabled")
    op.drop_column("users", "is_admin")
