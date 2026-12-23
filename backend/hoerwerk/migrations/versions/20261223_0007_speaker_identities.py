"""Sprechererkennung 2.0: Stimmproben je Modell, dauerhafte Entscheidungen, Rückgängig, Analyseprotokoll.

Bestehende Projekte behalten Sprecher, Zuordnungen, Rollen und Hörproben. Frühere Stimmabdrücke haben
keine Modellangabe und gelten als nicht vergleichbar, bis sie neu berechnet werden.

* Eine ausdrücklich gewählte Höchstzahl (abweichend vom Standard 10) wird zur erwarteten Sprecherzahl.
* Abgelehnte Vorschläge werden zu „verschiedene Stimmen“ – aber nur, wenn keiner der beiden Sprecher
  zusammengeführt wurde: Beim Zusammenführen markierte die alte Fassung auch fremde Vorschläge als
  abgelehnt, ohne dass jemand darüber entschieden hätte.
* Offene alte Vorschläge entfallen (nicht vergleichbare Stimmabdrücke) und entstehen neu.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23 10:00:00
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _common(*parents: str) -> list[sa.Column]:
    cols = [
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    ]
    for p in parents:
        cols.append(
            sa.Column(
                f"{p[:-1]}_id",
                sa.String(length=32),
                sa.ForeignKey(f"{p}.id", ondelete="CASCADE"),
                nullable=False,
                index=True,
            )
        )
    return cols


def upgrade() -> None:
    op.add_column("projects", sa.Column("expected_speakers", sa.Integer(), nullable=True))
    op.add_column("projects", sa.Column("diarization_preset", sa.String(length=20), nullable=True))
    op.add_column(
        "speakers", sa.Column("embedding_model", sa.String(length=160), server_default="", nullable=False)
    )
    op.add_column("speakers", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("speakers", sa.Column("aliases", JSON, server_default=sa.text("'[]'"), nullable=False))
    op.add_column(
        "speaker_matches", sa.Column("tier", sa.String(length=20), server_default="review", nullable=False)
    )
    op.add_column(
        "speaker_matches", sa.Column("evidence", JSON, server_default=sa.text("'{}'"), nullable=False)
    )
    op.add_column("roles", sa.Column("proposals", JSON, server_default=sa.text("'[]'"), nullable=False))
    for name in ("manual", "uncertain"):
        op.add_column(
            "diarization_turns",
            sa.Column(name, sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )
    op.create_table(
        "speaker_samples",
        *_common("projects", "sources"),
        sa.Column("speaker_id", sa.String(length=32), nullable=False, index=True),
        sa.Column("start_s", sa.Float(), nullable=False),
        sa.Column("end_s", sa.Float(), nullable=False),
        sa.Column("vector", JSON, nullable=False),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("quality", sa.Float(), nullable=False),
        sa.Column("metrics", JSON, nullable=False),
    )
    speaker_fk = [
        sa.Column(
            f"speaker_{x}_id",
            sa.String(length=32),
            sa.ForeignKey("speakers.id", ondelete="CASCADE"),
            nullable=False,
        )
        for x in ("a", "b")
    ]
    op.create_table(
        "speaker_constraints",
        *_common("projects"),
        *speaker_fk,
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("origin", sa.String(length=20), nullable=False),
        sa.UniqueConstraint("speaker_a_id", "speaker_b_id"),
    )
    op.create_table(
        "speaker_operations",
        *_common("projects"),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.Column("snapshot", JSON, nullable=False),
    )
    op.create_table(
        "diarization_runs",
        *_common("projects", "sources"),
        sa.Column("engine", sa.String(length=80), nullable=False),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("params", JSON, nullable=False),
        sa.Column("result", JSON, nullable=False),
    )

    # Vorhandene Daten übernehmen
    db = op.get_bind()
    db.execute(
        sa.text(
            "UPDATE projects SET expected_speakers = max_speakers "
            "WHERE max_speakers IS NOT NULL AND max_speakers <> 10"
        )
    )
    rejected = db.execute(
        sa.text(
            "SELECT DISTINCT m.project_id, LEAST(m.speaker_a_id, m.speaker_b_id) AS a, "
            "GREATEST(m.speaker_a_id, m.speaker_b_id) AS b "
            "FROM speaker_matches m "
            "JOIN speakers x ON x.id = m.speaker_a_id AND x.merged_into_id IS NULL "
            "JOIN speakers y ON y.id = m.speaker_b_id AND y.merged_into_id IS NULL "
            "WHERE m.status = 'rejected' AND m.speaker_a_id <> m.speaker_b_id "
            "AND x.project_id = m.project_id AND y.project_id = m.project_id"
        )
    ).all()
    for project_id, a, b in rejected:
        db.execute(
            sa.text(
                "INSERT INTO speaker_constraints "
                "(id, project_id, speaker_a_id, speaker_b_id, kind, origin, created_at) "
                "VALUES (:id, :p, :a, :b, 'different', 'manual', :t)"
            ),
            {"id": uuid.uuid4().hex, "p": project_id, "a": a, "b": b, "t": datetime.now(UTC)},
        )
    db.execute(sa.text("DELETE FROM speaker_matches WHERE status = 'pending'"))


def downgrade() -> None:
    for t in ("diarization_runs", "speaker_operations", "speaker_constraints", "speaker_samples"):
        op.drop_table(t)
    # Zwischenstände kennt die ältere Fassung nicht
    op.execute("UPDATE speaker_matches SET status = 'pending' WHERE status IN ('later', 'unsure')")
    for name in ("uncertain", "manual"):
        op.drop_column("diarization_turns", name)
    op.drop_column("roles", "proposals")
    op.drop_column("speaker_matches", "evidence")
    op.drop_column("speaker_matches", "tier")
    op.drop_column("speakers", "aliases")
    op.drop_column("speakers", "verified_at")
    op.drop_column("speakers", "embedding_model")
    op.drop_column("projects", "diarization_preset")
    op.drop_column("projects", "expected_speakers")
