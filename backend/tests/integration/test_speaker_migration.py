"""Updates bestehender Projekte (0007, 0008) – ohne Verlust von Zuordnungen und Entscheidungen."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import text

import hoerwerk


def test_upgrade_keeps_old_projects_and_downgrade_works(fresh_db: None) -> None:
    from alembic import command
    from alembic.config import Config

    from hoerwerk.db import get_engine

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(hoerwerk.__file__).parent / "migrations"))
    with get_engine().connect() as c:
        c.execute(text("DROP SCHEMA IF EXISTS altbestand CASCADE"))
        c.execute(text("CREATE SCHEMA altbestand"))
        c.execute(text("SET search_path TO altbestand"))
        c.commit()
        cfg.attributes["connection"] = c
        try:
            command.upgrade(cfg, "0006")
            _old_data(c)
            before = _content(c)
            command.upgrade(cfg, "head")
            assert _content(c) == before
            # Höchstzahl: nur eine bewusste Abweichung vom Standard wird zur Erwartung
            assert dict(c.execute(text("SELECT id, expected_speakers FROM projects")).all()) == {
                "p1": 6,
                "p2": None,
            }
            # Nur die echte Ablehnung (s1/s3) wird zur Regel – nicht die Nebenwirkung des Zusammenführens
            rules = c.execute(text("SELECT speaker_a_id, speaker_b_id, kind FROM speaker_constraints")).all()
            assert [tuple(r) for r in rules] == [("s1", "s3", "different")]
            states = dict(c.execute(text("SELECT id, status FROM speaker_matches")).all())
            assert states == {"m1": "rejected", "m1b": "rejected", "m2": "rejected", "m3": "accepted"}
            # Alte Stimmabdrücke bleiben gespeichert, gelten aber ohne Modellangabe als nicht vergleichbar
            assert set(c.execute(text("SELECT embedding_model FROM speakers")).scalars()) == {""}
            command.downgrade(cfg, "0006")
            assert _content(c) == before
            command.upgrade(cfg, "head")
            assert _content(c) == before
        finally:
            c.rollback()
            c.execute(text("SET search_path TO public"))
            c.execute(text("DROP SCHEMA altbestand CASCADE"))
            c.commit()


def test_speaker_editor_revision_keeps_data_and_history(fresh_db: None) -> None:
    """0007 → 0008 → 0007 mit Zuordnungen, freigegebenem Skript und altem Rückgängig-Verlauf."""
    from alembic import command
    from alembic.config import Config

    from hoerwerk.db import get_engine

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(hoerwerk.__file__).parent / "migrations"))
    old_op = (
        '{"speakers": [], "turns": {"q1": []}, "segments": [["g1", "q1", 0, 4, "s1", true, false, false]]}'
    )
    old_step = '[{"id": "g1", "text": "Vorher.", "speaker_id": "s1"}]'

    def history(c: Any) -> Any:
        return [
            [tuple(r) for r in c.execute(text(q)).all()]
            for q in (
                "SELECT id, kind, label, snapshot::jsonb FROM speaker_operations WHERE kind <> 'editor' "
                "ORDER BY id",
                "SELECT id, op, before::jsonb, after_ids::jsonb FROM transcript_ops WHERE op <> 'editor' "
                "ORDER BY id",
                "SELECT id, status, title FROM script_versions ORDER BY id",
                "SELECT id, role_id FROM segments ORDER BY id",
                "SELECT id, speakers_confirmed_at FROM projects ORDER BY id",
            )
        ]

    with get_engine().connect() as c:
        c.execute(text("DROP SCHEMA IF EXISTS altbestand CASCADE"))
        c.execute(text("CREATE SCHEMA altbestand"))
        c.execute(text("SET search_path TO altbestand"))
        c.commit()
        cfg.attributes["connection"] = c
        try:
            command.upgrade(cfg, "0007")
            _old_data(c)
            c.execute(text("UPDATE segments SET role_id = 'r1' WHERE id = 'g2'"))
            c.execute(text("UPDATE projects SET speakers_confirmed_at = now() WHERE id = 'p1'"))
            _insert(c, "speaker_operations", id="o1", project_id="p1", kind="assign", snapshot=old_op)
            _insert(
                c, "transcript_ops", id="x1", source_id="q1", op="edit", before=old_step, after_ids='["g1"]'
            )
            _insert(c, "script_versions", id="v1", project_id="p1", status="approved", title="Fertig")
            c.commit()
            before, past = _content(c), history(c)
            command.upgrade(cfg, "0008")
            assert (_content(c), history(c)) == (before, past)
            # Altbestand arbeitet weiter getrennt, ohne nachträglich „gewählt“ zu haben
            assert set(c.execute(text("SELECT speaker_mode FROM projects")).scalars()) == {None}
            flags = dict(c.execute(text("SELECT id, role_manual FROM segments")).all())
            assert flags == {"g1": False, "g2": True, "g3": False}
            assert c.execute(text("SELECT assignment_fingerprint FROM script_versions")).scalar() is None
            _insert(c, "speaker_operations", id="o2", project_id="p1", kind="editor", snapshot="{}")
            _insert(c, "transcript_ops", id="x2", source_id="q1", op="editor", after_ids='["o2"]')
            c.commit()
            command.downgrade(cfg, "0007")  # alter Stand kennt „editor“ nicht und würde daran scheitern
            assert (_content(c), history(c)) == (before, past)
            assert c.execute(text("SELECT count(*) FROM speaker_operations")).scalar() == 1
            assert c.execute(text("SELECT count(*) FROM transcript_ops")).scalar() == 1
            command.upgrade(cfg, "0008")
            assert (_content(c), history(c)) == (before, past)
        finally:
            c.rollback()
            c.execute(text("SET search_path TO public"))
            c.execute(text("DROP SCHEMA altbestand CASCADE"))
            c.commit()


def test_old_confirmations_get_a_baseline(fresh_db: None) -> None:
    """0009 → 0010: Bestätigung bleibt gültig, danach macht eine Änderung sie veraltet."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.orm import Session

    from hoerwerk.db import get_engine
    from hoerwerk.models import Project
    from hoerwerk.services import assignments as asg

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(hoerwerk.__file__).parent / "migrations"))
    with get_engine().connect() as c:
        c.execute(text("DROP SCHEMA IF EXISTS altbestand CASCADE"))
        c.execute(text("CREATE SCHEMA altbestand"))
        c.execute(text("SET search_path TO altbestand"))
        c.commit()
        cfg.attributes["connection"] = c
        try:
            command.upgrade(cfg, "0007")
            _old_data(c)
            _insert(c, "projects", id="p3", title="Neu bestätigt")
            c.execute(text("UPDATE projects SET speakers_confirmed_at = now() WHERE id IN ('p1', 'p3')"))
            c.execute(
                text(
                    "UPDATE sources SET transcript_status = 'approved', rights_confirmed_at = now(), "
                    "use_text = true"
                )
            )
            c.execute(text("UPDATE sources SET rights_confirmed_at = NULL WHERE id = 'q2'"))
            c.execute(text("UPDATE segments SET role_id = 'r1' WHERE id = 'g2'"))
            c.commit()
            command.upgrade(cfg, "0009")
            kept = '{"open": {"segments": 2}, "fingerprint": "abc"}'
            c.execute(
                text("UPDATE projects SET speakers_confirmation = CAST(:v AS jsonb) WHERE id = 'p3'"),
                {"v": kept},
            )
            c.commit()
            command.upgrade(cfg, "head")
            stamps = dict(c.execute(text("SELECT id, speakers_confirmation FROM projects")).all())
            assert stamps["p2"] is None, "nie bestätigt"
            assert stamps["p3"] == {"open": {"segments": 2}, "fingerprint": "abc"}

            def stale() -> bool:
                with Session(bind=c, join_transaction_mode="create_savepoint") as db:
                    p = db.get(Project, "p1")
                    assert p is not None
                    return asg.confirmation_stale(db, p)

            # Gleiche Prüfsumme wie die Anwendung, über Folgen, Rollen am Abschnitt und Verknüpfungen
            assert stamps["p1"]["fingerprint"] and not stale()
            c.execute(text("UPDATE segments SET speaker_id = 's1' WHERE id = 'g3'"))
            assert not stale(), "Folge ohne bestätigte Rechte zählt nicht"
            c.execute(text("UPDATE segments SET speaker_id = 's2' WHERE id = 'g1'"))
            assert stale()
            c.execute(text("UPDATE segments SET speaker_id = 's1' WHERE id = 'g1'"))
            assert not stale()
            c.execute(text("""UPDATE roles SET speaker_ids = '["s1"]' WHERE id = 'r1'"""))
            assert stale()
            c.commit()
            command.downgrade(cfg, "0009")
            left = dict(c.execute(text("SELECT id, speakers_confirmation FROM projects")).all())
            assert left["p1"] is None and left["p3"] == stamps["p3"]
            command.upgrade(cfg, "head")
        finally:
            c.rollback()
            c.execute(text("SET search_path TO public"))
            c.execute(text("DROP SCHEMA altbestand CASCADE"))
            c.commit()


def _insert(c: Any, table: str, **values: Any) -> None:
    """Füllt übrige Pflichtspalten mit neutralen Werten (die alte Struktur ist hier maßgeblich)."""
    neutral = {
        "text": "",
        "character varying": "",
        "integer": 0,
        "bigint": 0,
        "double precision": 0.0,
        "boolean": False,
        "jsonb": "[]",
        "timestamp with time zone": "2026-12-01T10:00:00Z",
    }
    for name, kind in c.execute(
        text(
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'altbestand' "
            "AND table_name = :t AND is_nullable = 'NO' AND column_default IS NULL"
        ),
        {"t": table},
    ):
        values.setdefault(name, neutral[kind])
    cols = ", ".join(values)
    marks = ", ".join(f":{k}" for k in values)
    c.execute(text(f"INSERT INTO {table} ({cols}) VALUES ({marks})"), values)  # noqa: S608 – feste Namen


def _old_data(c: Any) -> None:
    _insert(c, "projects", id="p1", title="Alt", max_speakers=6)
    _insert(c, "projects", id="p2", title="Standard", max_speakers=10)
    for i in ("q1", "q2"):
        _insert(c, "sources", id=i, project_id="p1", display_name=i, diarization_status="done")
    for i, src, into in (("s1", "q1", None), ("s2", "q1", None), ("s3", "q2", None), ("s4", "q2", "s2")):
        _insert(
            c,
            "speakers",
            id=i,
            project_id="p1",
            source_id=src,
            name=f"Person {i}",
            embedding="[0.6, 0.8]",
            merged_into_id=into,
        )
    for i, a, b, st in (
        ("m1", "s3", "s1", "rejected"),
        ("m1b", "s1", "s3", "rejected"),
        ("m2", "s4", "s1", "rejected"),
        ("m3", "s2", "s4", "accepted"),
        ("m4", "s2", "s3", "pending"),
    ):
        _insert(
            c,
            "speaker_matches",
            id=i,
            project_id="p1",
            speaker_a_id=a,
            speaker_b_id=b,
            status=st,
            similarity=0.7,
        )
    for i, src, spk, manual in (
        ("g1", "q1", "s1", True),
        ("g2", "q1", "s2", False),
        ("g3", "q2", "s2", True),
    ):
        _insert(
            c, "segments", id=i, source_id=src, speaker_id=spk, speaker_manual=manual, text="Satz.", end_s=4
        )
    _insert(c, "diarization_turns", id="t1", source_id="q1", speaker_id="s1", end_s=4)
    _insert(c, "roles", id="r1", project_id="p1", name="Lena", speaker_ids='["s1", "s2"]', confirmed=True)
    c.commit()


def _content(c: Any) -> Any:
    return [
        [tuple(r) for r in c.execute(text(q)).all()]
        for q in (
            "SELECT id, title, max_speakers FROM projects ORDER BY id",
            "SELECT id, name, source_id, merged_into_id, embedding::text FROM speakers ORDER BY id",
            "SELECT id, speaker_id, speaker_manual, text FROM segments ORDER BY id",
            "SELECT id, speaker_id, start_s, end_s FROM diarization_turns ORDER BY id",
            "SELECT id, name, speaker_ids::text, confirmed FROM roles ORDER BY id",
        )
    ]
