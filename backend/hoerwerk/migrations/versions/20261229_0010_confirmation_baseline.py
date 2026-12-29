"""Vergleichsstand für Sprecherbestätigungen aus der Zeit vor dem manuellen Editor (0008).

Ohne gespeicherte Prüfsumme blieb Schritt 3 „Fertig“, egal was danach an der Zuordnung geändert wurde. Der
jetzige Stand gilt als der bestätigte: Die Bestätigung bleibt gültig, erst spätere Änderungen machen sie
„veraltet“. Ob vor dieser Migration schon etwas geändert wurde, ist nachträglich nicht feststellbar.

Die Prüfsumme ist bewusst eine eingefrorene Kopie von ``services.assignments.fingerprint`` zum Stand dieser
Revision: Migrationen dürfen nicht von später geänderten Modellen abhängen. ``test_speaker_migration`` prüft,
dass beide dasselbe Ergebnis liefern.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-29 14:00:00
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEGMENTS = sa.text(
    """
    SELECT g.source_id, md5(coalesce(string_agg(
        concat_ws('|', g.id, coalesce(g.speaker_id, ''), coalesce(g.role_id, ''), g.role_manual),
        ',' ORDER BY g.id), ''))
    FROM segments g JOIN sources s ON s.id = g.source_id
    WHERE s.project_id = :pid AND s.transcript_status IN ('ready', 'approved')
      AND s.rights_confirmed_at IS NOT NULL AND (s.use_text OR s.use_voice)
    GROUP BY g.source_id ORDER BY g.source_id
    """
)
ROLES = sa.text("SELECT id, speaker_ids, confirmed FROM roles WHERE project_id = :pid ORDER BY id")


def _fingerprint(conn: sa.Connection, pid: str) -> str:
    parts = [[sid, value] for sid, value in conn.execute(SEGMENTS, {"pid": pid})]
    links = []
    for rid, raw, confirmed in conn.execute(ROLES, {"pid": pid}):
        speakers = json.loads(raw) if isinstance(raw, str) else raw
        if speakers:
            links.append([rid, sorted(speakers), confirmed])
    return hashlib.sha256(json.dumps([parts, links]).encode()).hexdigest()


def upgrade() -> None:
    conn = op.get_bind()
    ids = conn.execute(
        sa.text(
            "SELECT id FROM projects WHERE speakers_confirmed_at IS NOT NULL "
            "AND coalesce(speakers_confirmation ->> 'fingerprint', '') = ''"
        )
    ).scalars()
    for pid in ids.all():
        conn.execute(
            sa.text("UPDATE projects SET speakers_confirmation = CAST(:v AS jsonb) WHERE id = :pid"),
            {"v": json.dumps({"fingerprint": _fingerprint(conn, pid)}), "pid": pid},
        )


def downgrade() -> None:
    # Nur nachgetragene Stände entfernen; ausdrückliche Bestätigungen enthalten auch die offenen Stellen
    op.execute(
        "UPDATE projects SET speakers_confirmation = NULL "
        "WHERE speakers_confirmation IS NOT NULL AND speakers_confirmation -> 'open' IS NULL"
    )
