"""Migration 0009: bestehende Uploads bleiben Hörbuchquellen, Rückweg ohne Verlust."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

import hoerwerk


def test_existing_uploads_stay_sources(fresh_db: None) -> None:
    from alembic import command
    from alembic.config import Config

    from hoerwerk.db import get_engine

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(hoerwerk.__file__).parent / "migrations"))
    with get_engine().connect() as c:
        c.execute(text("DROP SCHEMA IF EXISTS altressourcen CASCADE"))
        c.execute(text("CREATE SCHEMA altressourcen"))
        c.execute(text("SET search_path TO altressourcen"))
        c.commit()
        cfg.attributes["connection"] = c
        try:
            command.upgrade(cfg, "0008")
            c.execute(text("ALTER TABLE uploads DROP CONSTRAINT IF EXISTS uploads_project_id_fkey"))
            c.execute(
                text(
                    "INSERT INTO uploads (id, project_id, filename, size_bytes, received_bytes, status, "
                    "created_at, updated_at) VALUES ('u1', 'p1', 'buch.mp3', 10, 5, 'open', now(), now())"
                )
            )
            command.upgrade(cfg, "head")
            assert c.execute(text("SELECT purpose, resource_type, resource_id FROM uploads")).one() == (
                "source",
                None,
                None,
            )
            assert c.execute(text("SELECT count(*) FROM audio_resources")).scalar() == 0
            command.downgrade(cfg, "0008")
            assert c.execute(text("SELECT id, received_bytes FROM uploads")).one() == ("u1", 5)
            command.upgrade(cfg, "head")
        finally:
            c.rollback()
            c.execute(text("SET search_path TO public"))
            c.execute(text("DROP SCHEMA IF EXISTS altressourcen CASCADE"))
            c.commit()
