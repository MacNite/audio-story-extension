"""Kommandozeile: `python -m hoerwerk <befehl>`.

migrate          Datenbank auf den neuesten Stand bringen (mit Sperre gegen parallele Läufe)
serve            Migrationen ausführen und API starten
worker           Celery-Worker der Rolle aus HOERWERK_ROLE starten (worker | worker-asr | worker-tts)
healthcheck      Für Docker-Healthchecks der jeweiligen Rolle
reset-password   Passwort eines Kontos setzen (neues Passwort über Standardeingabe)
acceptance       Abnahmetest mit echten CPU-Modellen (Laufzeit, RTF, Speicher), siehe docs/abnahme.md
speaker-eval     Sprechererkennung mit eigenen, annotierten Aufnahmen messen (docs/speaker-recognition-v2.md)
speaker-export   Geprüftes Projekt als Referenz (RTTM) für speaker-eval ausgeben
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

QUEUES = {"worker": "default,llm", "worker-asr": "asr", "worker-tts": "tts"}


def _wait_for_db(timeout: float = 120) -> None:
    from sqlalchemy import text

    from .db import get_engine

    deadline = time.monotonic() + timeout
    while True:
        try:
            with get_engine().connect() as c:
                c.execute(text("SELECT 1"))
            return
        except Exception as exc:
            if time.monotonic() > deadline:
                print(f"Datenbank nicht erreichbar: {type(exc).__name__}", file=sys.stderr)
                raise SystemExit(2) from exc
            time.sleep(2)


def migrate() -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from .db import get_engine

    _wait_for_db()
    here = Path(__file__).resolve().parent
    cfg = Config()
    cfg.set_main_option("script_location", str(here / "migrations"))
    engine = get_engine()
    with engine.connect() as conn:
        # Beratende Sperre: mehrere Container starten gleichzeitig, nur einer migriert.
        conn.execute(text("SELECT pg_advisory_lock(424242)"))
        try:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(424242)"))
            conn.commit()
    print("Datenbank ist aktuell.")


def serve() -> None:
    import uvicorn

    from .config import get_settings

    s = get_settings()
    s.validate_secrets()
    migrate()
    uvicorn.run(
        "hoerwerk.api.app:app",
        host=os.environ.get("HOERWERK_BIND", "0.0.0.0"),  # noqa: S104 – nur im internen Docker-Netz erreichbar
        port=int(os.environ.get("HOERWERK_PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("HOERWERK_FORWARDED_ALLOW_IPS", "*"),
        log_level=s.log_level.lower(),
        access_log=False,  # Zugriffslogs enthalten Projekt-IDs und Suchbegriffe
        timeout_keep_alive=30,
    )


def worker() -> None:
    from .config import get_settings

    s = get_settings()
    s.validate_secrets()
    role = os.environ.get("HOERWERK_ROLE", s.role)
    if role not in QUEUES:
        print(f"Unbekannte Worker-Rolle: {role}", file=sys.stderr)
        raise SystemExit(2)
    _wait_for_db()
    from .worker.celery_app import celery_app

    celery_app.worker_main(
        [
            "worker",
            "--pool=solo",
            "--concurrency=1",
            "-Q",
            QUEUES[role],
            "-n",
            f"{role}@%h",
            "--loglevel",
            s.log_level.upper(),
            "--without-gossip",
            "--without-mingle",
        ]
    )


def healthcheck() -> None:
    role = os.environ.get("HOERWERK_ROLE", "api")
    try:
        if role == "api":
            port = os.environ.get("HOERWERK_PORT", "8000")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                ok = r.status == 200 and json.loads(r.read()).get("status") == "ok"
        else:
            from .redis_client import get_redis

            raw = get_redis().get(f"hoerwerk:worker:{role}")
            ok = bool(raw) and time.time() - float(json.loads(str(raw)).get("ts", 0)) < 120
    except Exception:
        ok = False
    raise SystemExit(0 if ok else 1)


def reset_password(username: str, make_admin: bool = False) -> None:
    """Notfallzugang auf dem Server: setzt das Passwort, entsperrt das Konto und beendet alle Sitzungen.

    ``--admin`` macht das Konto zusätzlich zur Administration (z. B. wenn niemand mehr Admin-Rechte hat).
    """
    from sqlalchemy import delete, select

    from .db import session_scope
    from .models import AuthSession, User
    from .security import hash_password

    pw = sys.stdin.readline().strip() if not sys.stdin.isatty() else getpass.getpass("Neues Passwort: ")
    if len(pw) < 10:
        print("Passwort muss mindestens 10 Zeichen haben.", file=sys.stderr)
        raise SystemExit(2)
    with session_scope() as db:
        u = db.scalar(select(User).where(User.username == username))
        if u is None:
            u = User(username=username, password_hash=hash_password(pw), is_admin=make_admin)
            db.add(u)
        else:
            u.password_hash = hash_password(pw)
            db.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
        u.disabled = False
        u.must_change_password = False
        if make_admin:
            u.is_admin = True
            u.allow_external_ai = True
    print("Passwort gesetzt, Konto entsperrt; bestehende Sitzungen wurden beendet.")


def textai_rotate_key() -> None:
    """Verschlüsselt gespeicherte API-Schlüssel mit dem aktuellen Master-Schlüssel neu.

    Ablauf: neuen Master-Schlüssel als HOERWERK_TEXTAI_MASTER_KEY(_FILE) bereitstellen, den bisherigen als
    HOERWERK_TEXTAI_MASTER_KEY_PREVIOUS(_FILE), diesen Befehl ausführen, danach den bisherigen entfernen.
    Gibt nur Anzahlen aus, nie Schlüssel.
    """
    from sqlalchemy import select

    from .db import session_scope
    from .models import TextAISecret
    from .textai import secrets as sec

    if not sec.master_keys().available:
        print("Kein gültiger aktueller Master-Schlüssel bereitgestellt.", file=sys.stderr)
        raise SystemExit(2)
    done = skipped = failed = 0
    with session_scope() as db:
        for row in db.scalars(select(TextAISecret)).all():
            try:
                res = sec.reencrypt(bytes(row.ciphertext), row.key_id)
            except sec.SecretLocked:
                failed += 1
                continue
            if res is None:
                skipped += 1
                continue
            row.ciphertext, row.key_id = res
            done += 1
    print(f"Neu verschlüsselt: {done}, bereits aktuell: {skipped}, nicht entschlüsselbar: {failed}")
    if failed:
        raise SystemExit(1)


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["speaker-eval"]:  # eigene Optionen, siehe `speaker-eval --help`
        from .evaluation.runner import main as speaker_eval

        raise SystemExit(speaker_eval(argv[1:]))
    if argv[:1] == ["speaker-export"]:
        from .evaluation.export import main as speaker_export

        raise SystemExit(speaker_export(argv[1:]))
    ap = argparse.ArgumentParser(
        prog="hoerwerk", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("serve")
    sub.add_parser("worker")
    sub.add_parser("healthcheck")
    rp = sub.add_parser("reset-password")
    rp.add_argument("--user", default="admin")
    rp.add_argument("--admin", action="store_true", help="Konto zusätzlich zur Administration machen")
    sub.add_parser("textai-rotate-key", help="API-Schlüssel mit neuem Master-Schlüssel neu verschlüsseln")
    lc = sub.add_parser(
        "textai-live-check",
        help="Echten Text-KI-Anbieter kurz prüfen (erfundene Daten, kann Kosten verursachen)",
    )
    lc.add_argument("--kind", required=True, choices=["openai", "anthropic", "gemini", "openai_compat"])
    lc.add_argument("--model", required=True)
    lc.add_argument("--base-url", default="", help="nur openai_compat; Ziel muss freigegeben sein")
    lc.add_argument("--ich-bestaetige-kosten", action="store_true", dest="confirmed")
    from .acceptance import add_arguments

    sub.add_parser("speaker-eval", help="Sprechererkennung mit annotierten Aufnahmen messen")
    sub.add_parser("speaker-export", help="Geprüftes Projekt als Referenz (RTTM) ausgeben")
    add_arguments(sub.add_parser("acceptance", help="Echtmodell-Abnahmetest"))
    args = ap.parse_args(argv)
    if args.cmd == "migrate":
        migrate()
    elif args.cmd == "serve":
        serve()
    elif args.cmd == "worker":
        worker()
    elif args.cmd == "healthcheck":
        healthcheck()
    elif args.cmd == "reset-password":
        reset_password(args.user, make_admin=args.admin)
    elif args.cmd == "textai-rotate-key":
        textai_rotate_key()
    elif args.cmd == "textai-live-check":
        from .textai import livecheck

        raise SystemExit(livecheck.run(args.kind, args.model, args.base_url, confirmed=args.confirmed))
    elif args.cmd == "acceptance":
        from .acceptance import run

        raise SystemExit(run(args))


if __name__ == "__main__":
    main()
