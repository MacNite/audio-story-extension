"""Auftragsverwaltung: Anlegen mit Doppelstartschutz, Zustellung, Ausführung, Wiederaufnahme."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import events
from .config import get_settings
from .db import session_scope
from .errors import Conflict, JobCancelled, JobPaused, JobSuperseded, UserFacingError
from .models import ACTIVE_JOB_STATES, Job, utcnow

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobKind:
    name: str
    queue: str  # default|asr|tts|llm
    heavy: bool
    label: str


JOB_KINDS: dict[str, JobKind] = {
    k.name: k
    for k in [
        JobKind("analyze_source", "default", True, "Quelle analysieren"),
        # Nur technische Prüfung (Lesbarkeit, Spitzenpegel, Abspielfassung) – keine Inhaltsanalyse
        JobKind("prepare_resource", "default", False, "Audioressource prüfen"),
        JobKind("transcribe", "asr", True, "Transkription"),
        JobKind("diarize", "asr", True, "Sprecher erkennen"),
        JobKind("speaker_profiles", "asr", True, "Stimmabdrücke berechnen"),
        JobKind("speaker_split", "asr", True, "Aufteilung vorschlagen"),
        JobKind("isolate_dialogue", "asr", True, "Dialogspur erzeugen"),
        JobKind("suggest_roles", "llm", True, "Rollennamen vorschlagen"),
        JobKind("voice_briefs", "llm", True, "Stimmen beschreiben"),
        JobKind("bible", "llm", True, "Serienbibel erstellen"),
        JobKind("outline", "llm", True, "Handlungsplan erstellen"),
        JobKind("scenes", "llm", True, "Szenen schreiben"),
        JobKind("rewrite_scene", "llm", True, "Szene neu schreiben"),
        JobKind("voice_design", "tts", True, "Stimmvarianten erzeugen"),
        JobKind("voice_test", "tts", True, "Testsatz synthetisieren"),
        JobKind("block_preview", "tts", True, "Textblock vorhören"),
        JobKind("benchmark", "tts", True, "Probesynthese messen"),
        JobKind("production", "tts", True, "Hörbuch erzeugen"),
        JobKind("preview", "tts", True, "Vorschau erzeugen"),
        JobKind("rerender", "tts", True, "Satz neu vertonen"),
        JobKind("model_download_asr", "asr", False, "Modelle laden (Transkription)"),
        JobKind("model_download_tts", "tts", False, "Modelle laden (Sprachsynthese)"),
        JobKind("ollama_pull", "llm", False, "Ollama-Modell laden"),
        # Soundstudio: Planung über die Text-KI, leichte Netzwerkaufträge auf der Standard-Warteschlange
        # (blockieren keine Sprachsynthese), Szenenvorschau mit Synthese auf der TTS-Warteschlange
        JobKind("sound_design", "llm", True, "Vertonung planen"),
        JobKind("sound_search", "default", False, "Geräusche suchen"),
        JobKind("sound_download", "default", False, "Geräusch importieren"),
        JobKind("sound_preview", "tts", True, "Szene mit Geräuschen vorhören"),
    ]
}

TERMINAL = ("succeeded", "failed", "cancelled")

# ---------------------------------------------------------------------------
# Zustellung
# ---------------------------------------------------------------------------
Dispatcher = Callable[[str, str], None]


def _celery_dispatch(job_id: str, queue: str) -> None:
    from .worker.celery_app import celery_app

    celery_app.send_task("hoerwerk.run_job", args=[job_id], queue=queue)


_dispatcher: Dispatcher = _celery_dispatch


def set_dispatcher(fn: Dispatcher) -> None:
    """Für Tests: Aufträge direkt im Prozess ausführen."""
    global _dispatcher
    _dispatcher = fn


def dispatch(job: Job) -> None:
    _dispatcher(job.id, job.queue)


MODE_PARAM = "_mode"


def expected_mode() -> str:
    """Betriebsart, in der ein Auftrag ausgeführt werden muss (Test-Engines nur im Testmodus)."""
    return "test" if get_settings().test_mode else "produktiv"


def create_job(
    db: Session,
    kind: str,
    project_id: str | None,
    params: dict[str, Any] | None = None,
    dedupe: str | None = None,
    allow_existing: bool = True,
    on_created: Callable[[Job], None] | None = None,
) -> Job:
    """Legt einen Auftrag an.

    Ein gleichartiger aktiver Auftrag wird wiederverwendet statt doppelt gestartet. ``on_created`` läuft
    in derselben Transaktion wie das Anlegen (vor dem Versand), damit fachliche Zustände wie
    ``Production.job_id`` nie hinter dem Auftrag zurückliegen.
    """
    spec = JOB_KINDS[kind]
    key = f"{kind}:{project_id or '-'}:{dedupe or ''}"
    existing = db.scalar(select(Job).where(Job.dedupe_key == key, Job.status.in_(ACTIVE_JOB_STATES)))
    if existing:
        if allow_existing:
            return existing
        raise Conflict(f"„{spec.label}“ läuft bereits.", "Warte auf den laufenden Auftrag oder brich ihn ab.")
    job = Job(
        kind=kind,
        queue=spec.queue,
        project_id=project_id,
        dedupe_key=key,
        params={**(params or {}), MODE_PARAM: expected_mode()},
        progress={"step": spec.label, "done": 0, "total": 0},
    )
    db.add(job)
    try:
        db.flush()
    except IntegrityError as exc:  # gleichzeitiger Doppelklick
        db.rollback()
        existing = db.scalar(select(Job).where(Job.dedupe_key == key, Job.status.in_(ACTIVE_JOB_STATES)))
        if existing:
            return existing
        raise Conflict("Auftrag konnte nicht angelegt werden.") from exc
    if on_created is not None:
        on_created(job)
    # Versandzeitpunkt (für die erneute Zustellung, falls die Queue den Auftrag verliert)
    job.heartbeat_at = utcnow()
    db.commit()
    dispatch(job)
    events.job_event(job)
    return job


def user_params(job: Job) -> dict[str, Any]:
    """Parameter ohne interne Felder (für Wiederholungen)."""
    return {k: v for k, v in (job.params or {}).items() if not k.startswith("_")}


def request_control(db: Session, job: Job, action: str) -> Job:
    if job.status in TERMINAL:
        raise Conflict("Der Auftrag ist bereits beendet.")
    if action == "cancel":
        if job.status in ("queued", "waiting", "paused"):
            job.status = "cancelled"
            job.finished_at = utcnow()
            _run_stop_hook(db, job, "cancelled")
        job.control = "cancel"
    elif action == "pause":
        if job.status in ("queued", "waiting"):
            job.status = "paused"
            _run_stop_hook(db, job, "paused")
        job.control = "pause"
    elif action == "resume":
        if job.status != "paused":
            raise Conflict("Nur pausierte Aufträge können fortgesetzt werden.")
        job.control = "none"
        job.status = "queued"
        job.error = None
        job.attempts = 0
        job.heartbeat_at = utcnow()
        db.commit()
        dispatch(job)
    else:
        raise UserFacingError("Unbekannte Aktion.")
    db.commit()
    events.job_event(job)
    return job


def _run_stop_hook(db: Session, job: Job, status: str) -> None:
    """Hält den fachlichen Zustand (Quelle, Produktion) mit dem Auftragsende in derselben Transaktion."""
    from .job_hooks import on_job_stopped

    try:
        on_job_stopped(db, job, status)
    except Exception as exc:  # der Auftragsstatus selbst darf daran nicht scheitern
        log.warning("Statusabgleich für %s (%s) fehlgeschlagen: %s", job.id, job.kind, type(exc).__name__)


# ---------------------------------------------------------------------------
# Ausführung im Worker
# ---------------------------------------------------------------------------
class JobContext:
    def __init__(
        self,
        job_id: str,
        project_id: str | None,
        params: dict[str, Any],
        kind: str,
        attempt: int = 0,
        lease_lost: Callable[[], bool] | None = None,
    ) -> None:
        self.job_id = job_id
        self.project_id = project_id
        self.params = params
        self.kind = kind
        # Jede Übernahme erhält eine eigene Versuchsnummer; nur der aktuelle Versuch darf schreiben.
        self.attempt = attempt
        self.lease_lost = lease_lost
        self._last_flush = 0.0
        self._progress: dict[str, Any] = {}
        self._rate_start: tuple[float, float] | None = None

    # Fortschritt -------------------------------------------------------
    def progress(
        self,
        *,
        step: str | None = None,
        chapter: str | None = None,
        done: float | None = None,
        total: float | None = None,
        message: str | None = None,
        force: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        p = self._progress
        if step is not None:
            if p.get("step") != step:
                self._rate_start = None
            p["step"] = step
        if chapter is not None:
            p["chapter"] = chapter
        if total is not None:
            p["total"] = total
        if done is not None:
            p["done"] = done
            now = time.monotonic()
            if self._rate_start is None or done < self._rate_start[1]:
                self._rate_start = (now, done)
            t0, d0 = self._rate_start
            tot = p.get("total") or 0
            # Restzeit erst, wenn verlässlich messbar (mind. 2 Einheiten und 10 s Messzeit)
            if tot and done - d0 >= 2 and now - t0 >= 10:
                rate = (done - d0) / (now - t0)
                p["eta_seconds"] = round((tot - done) / rate) if rate > 0 else None
            else:
                p.pop("eta_seconds", None)
        if message is not None:
            p["message"] = message
        if extra:
            p.update(extra)
        now = time.monotonic()
        if force or now - self._last_flush > 1.0:
            self._last_flush = now
            self._flush()

    def _flush(self) -> None:
        with session_scope() as db:
            job = db.get(Job, self.job_id)
            if job is None or (self.attempt and job.attempts != self.attempt) or job.status in TERMINAL:
                return
            job.progress = {**(job.progress or {}), **self._progress}
            job.heartbeat_at = utcnow()
            db.flush()
            events.job_event(job)

    def _state(self) -> tuple[str, int, str] | None:
        with session_scope() as db:
            row = db.execute(
                select(Job.control, Job.attempts, Job.status).where(Job.id == self.job_id)
            ).first()
        return (row[0], row[1], row[2]) if row else None

    def check(self) -> None:
        """Zwischen Arbeitseinheiten aufrufen: setzt Pause/Abbruch um und beendet überholte Versuche."""
        state = self._state()
        if state is None:  # Auftrag (z. B. mit dem Projekt) gelöscht → sofort beenden
            raise JobCancelled()
        control, attempts, status = state
        if (self.attempt and attempts != self.attempt) or status in TERMINAL:
            raise JobSuperseded()
        if self.lease_lost is not None and self.lease_lost():
            raise JobSuperseded()
        if control == "cancel":
            raise JobCancelled()
        if control == "pause":
            raise JobPaused()

    def control_requested(self) -> bool:
        state = self._state()
        if state is None:
            return True
        control, attempts, status = state
        if (self.attempt and attempts != self.attempt) or status in TERMINAL:
            return True
        return control in ("cancel", "pause")


Handler = Callable[[JobContext], dict[str, Any] | None]
HANDLERS: dict[str, Handler] = {}


def handler(kind: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return deco


def _claim(job_id: str) -> Job | None:
    with session_scope() as db:
        res = db.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == "queued", Job.control != "cancel")
            .values(status="waiting", heartbeat_at=utcnow(), attempts=Job.attempts + 1)
        )
        if res.rowcount != 1:  # type: ignore[attr-defined]
            return None
        job = db.get(Job, job_id)
        assert job is not None
        events.job_event(job)
        return job


def _finish(
    job_id: str,
    status: str,
    *,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    hint: str | None = None,
    attempt: int | None = None,
    error_code: str | None = None,
) -> bool:
    """Setzt den Endzustand – nur für den aktuellen Versuch und nur, solange der Auftrag aktiv ist."""
    with session_scope() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if job is None:
            return False
        if attempt is not None and (job.attempts != attempt or job.status not in ("waiting", "running")):
            log.info("Ergebnis eines überholten Versuchs von %s verworfen", job_id)
            return False
        job.status = status
        if status in TERMINAL:
            job.finished_at = utcnow()
            job.control = "none"
            if status == "succeeded":
                prog = dict(job.progress or {})
                prog.pop("eta_seconds", None)
                if prog.get("total"):
                    prog["done"] = prog["total"]
                job.progress = prog
        if status == "paused":
            job.control = "none" if job.control == "pause" else job.control
        if result is not None:
            job.result = result
        job.error = error
        job.error_hint = hint
        job.error_code = error_code
        if status in ("failed", "cancelled", "paused"):
            _run_stop_hook(db, job, status)
        db.flush()
        events.job_event(job)
        return True


def run_job(job_id: str) -> None:
    from .locks import HeavySlot

    claimed = _claim(job_id)
    if claimed is None:
        log.info("Auftrag %s nicht (mehr) ausführbar – übersprungen", job_id)
        return
    attempt = claimed.attempts
    settings = get_settings()
    if claimed.attempts > settings.job_max_attempts:
        _finish(
            job_id,
            "failed",
            error="Auftrag nach mehreren Versuchen abgebrochen.",
            hint="Prüfe die Diagnose in der Einrichtung und starte den Schritt erneut.",
            attempt=attempt,
        )
        return
    spec = JOB_KINDS[claimed.kind]
    wanted = (claimed.params or {}).get(MODE_PARAM)
    if wanted is not None and wanted != expected_mode():
        # Kein Testaudio für produktive Aufträge und umgekehrt – vor jeder Erzeugung ablehnen
        _finish(
            job_id,
            "failed",
            error=(f"Dieser Worker läuft im Modus „{expected_mode()}“, der Auftrag verlangt „{wanted}“."),
            hint="HOERWERK_TEST_MODE für API und alle Worker gleich setzen und Container neu starten.",
            attempt=attempt,
        )
        return
    fn = HANDLERS.get(claimed.kind)
    if fn is None:
        _finish(
            job_id,
            "failed",
            error=f"Dieser Worker kann „{spec.label}“ nicht ausführen.",
            hint="Prüfe, ob alle Worker-Container laufen.",
            attempt=attempt,
        )
        return
    slot = None
    ctx = JobContext(
        job_id,
        claimed.project_id,
        {k: v for k, v in (claimed.params or {}).items() if k != MODE_PARAM},
        claimed.kind,
        attempt=attempt,
        lease_lost=lambda: bool(slot is not None and slot.lost),
    )

    stop_hb = threading.Event()

    def heartbeat() -> None:
        while not stop_hb.wait(15):
            try:
                with session_scope() as db:
                    db.execute(
                        update(Job)
                        .where(Job.id == job_id, Job.attempts == attempt)
                        .values(heartbeat_at=utcnow())
                    )
            except Exception:  # noqa: S112
                continue

    hb = threading.Thread(target=heartbeat, daemon=True)
    hb.start()
    try:
        if spec.heavy:

            def on_wait() -> None:
                ctx.progress(message="Wartet auf freie Rechenzeit …", force=True)

            slot = HeavySlot(claimed.kind, on_wait=on_wait, should_abort=ctx.control_requested)
            if not slot.acquire():
                ctx.check()
                raise JobSuperseded()
        with session_scope() as db:
            res = db.execute(
                update(Job)
                .where(Job.id == job_id, Job.attempts == attempt, Job.status == "waiting")
                .values(status="running", started_at=utcnow())
            )
            if res.rowcount != 1:  # type: ignore[attr-defined]
                raise JobSuperseded()
        ctx.progress(message="", force=True)
        result = fn(ctx) or {}
        _finish(job_id, "succeeded", result=result, attempt=attempt)
    except JobSuperseded:
        if slot is not None and slot.lost:
            # Rechenplatz verloren (z. B. Valkey kurz weg): neu einplanen statt parallel weiterzurechnen
            _requeue(job_id, attempt, "Rechenplatz verloren – wird neu eingeplant …")
        else:
            log.info("Auftrag %s: Versuch %d wurde überholt oder beendet – keine Ergebnisse", job_id, attempt)
    except JobPaused:
        _finish(job_id, "paused", attempt=attempt)
    except JobCancelled:
        _finish(job_id, "cancelled", attempt=attempt)
    except UserFacingError as exc:
        code = getattr(exc, "kind", None)
        _finish(
            job_id,
            "failed",
            error=exc.message,
            hint=exc.hint,
            attempt=attempt,
            error_code=str(code) if code else None,
            result=getattr(exc, "job_result", None),
        )
    except Exception as exc:
        log.exception("Auftrag %s (%s) fehlgeschlagen: %s", job_id, claimed.kind, type(exc).__name__)
        _finish(
            job_id,
            "failed",
            error=f"Unerwarteter Fehler ({type(exc).__name__}).",
            hint="Starte den Auftrag erneut. Bleibt der Fehler, prüfe die Container-Logs des Workers.",
            attempt=attempt,
        )
    finally:
        stop_hb.set()
        if slot is not None:
            slot.release()


def _requeue(job_id: str, attempt: int, message: str) -> None:
    with session_scope() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if job is None or job.attempts != attempt or job.status not in ("waiting", "running"):
            return
        job.status = "queued"
        job.heartbeat_at = utcnow()
        job.progress = {**(job.progress or {}), "message": message}
        db.flush()
        events.job_event(job)
        queue = job.queue
    _dispatcher(job_id, queue)


# ---------------------------------------------------------------------------
# Wiederaufnahme nach Neustarts (läuft im API-Prozess)
# ---------------------------------------------------------------------------
def recover_stale_jobs() -> int:
    """Plant unterbrochene und verlorene Aufträge neu ein.

    * „running“/„waiting“ ohne Lebenszeichen → zurück in die Warteschlange (neuer Versuch).
    * „queued“, deren letzter Versand länger als die Frist zurückliegt → erneut zustellen. Der
      Versandzeitpunkt steht in ``heartbeat_at``; mehrfache Zustellung ist unschädlich, weil nur ein
      Worker den Auftrag übernehmen kann (``_claim``).
    """
    settings = get_settings()
    cutoff = utcnow() - timedelta(seconds=settings.job_stale_seconds)
    requeued = 0
    with session_scope() as db:
        stale = db.scalars(
            select(Job)
            .where(Job.status.in_(("running", "waiting")), Job.heartbeat_at < cutoff)
            .with_for_update(skip_locked=True)
        ).all()
        # Aufträge, die nie (oder seit der letzten Zustellung nicht) abgeholt wurden
        lost = db.scalars(
            select(Job)
            .where(
                Job.status == "queued",
                ((Job.heartbeat_at.is_(None)) & (Job.created_at < cutoff)) | (Job.heartbeat_at < cutoff),
            )
            .with_for_update(skip_locked=True)
        ).all()
        for job in stale:
            if job.control == "cancel":
                job.status = "cancelled"
                job.finished_at = utcnow()
                _run_stop_hook(db, job, "cancelled")
            elif job.attempts >= settings.job_max_attempts:
                job.status = "failed"
                job.error = "Der Worker wurde mehrfach unterbrochen."
                job.error_hint = "Prüfe Arbeitsspeicher-Grenzen und Container-Logs; starte dann erneut."
                job.finished_at = utcnow()
                _run_stop_hook(db, job, "failed")
            else:
                job.status = "queued"
                job.heartbeat_at = utcnow()
                job.progress = {**(job.progress or {}), "message": "Wird nach Unterbrechung fortgesetzt …"}
                requeued += 1
        for job in lost:
            job.heartbeat_at = utcnow()
            requeued += 1
        db.flush()
        to_dispatch = [j for j in (*stale, *lost) if j.status == "queued"]
        for job in (*stale, *lost):
            events.job_event(job)
    for job in to_dispatch:
        dispatch(job)
    return requeued


def start_watchdog(interval: float = 30.0) -> threading.Thread:
    def loop() -> None:
        while True:
            time.sleep(interval)
            try:
                n = recover_stale_jobs()
                if n:
                    log.info("%d unterbrochene Aufträge wieder eingeplant", n)
            except Exception as exc:
                log.warning("Watchdog-Fehler: %s", type(exc).__name__)

    t = threading.Thread(target=loop, daemon=True, name="job-watchdog")
    t.start()
    return t
