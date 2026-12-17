"""Celery-Anwendung. Jeder Worker-Container bedient eigene Queues mit Parallelität 1.

* worker      (API-Image):        default, llm  – FFmpeg-Analyse, Ollama-Aufrufe
* worker-asr  (ASR-Image):        asr           – Transkription, Sprecheranalyse
* worker-tts  (TTS-Image):        tts           – Stimmen, Synthese, Mischung, Export
Rechenintensive Aufträge koordinieren sich zusätzlich über einen globalen Redis-Semaphor.
"""

from __future__ import annotations

import json
import logging
import os
import resource
import socket
import threading
import time

from celery import Celery
from celery.signals import worker_process_init, worker_ready

from ..config import apply_thread_limits, get_settings

settings = get_settings()
apply_thread_limits(settings)
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

celery_app = Celery("hoerwerk", broker=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_default_queue="default",
    broker_transport_options={"visibility_timeout": 12 * 3600},
    broker_connection_retry_on_startup=True,
    worker_hijack_root_logger=False,
    task_ignore_result=True,
    worker_send_task_events=False,
)


@celery_app.task(name="hoerwerk.run_job")
def run_job_task(job_id: str) -> None:
    from .. import jobs
    from . import tasks  # noqa: F401 – registriert Handler

    jobs.run_job(job_id)


def _current_rss_mb() -> int | None:
    try:
        pages = int(open("/proc/self/statm").read().split()[1])  # noqa: SIM115
    except (OSError, ValueError, IndexError):
        return None
    return round(pages * os.sysconf("SC_PAGE_SIZE") / 1024 / 1024)


def _capabilities() -> dict[str, object]:
    role = os.environ.get("HOERWERK_ROLE", settings.role)
    info: dict[str, object] = {
        "role": role,
        "host": socket.gethostname(),
        "test_mode": settings.test_mode,
        "cpu_threads": settings.cpu_threads,
        "ts": time.time(),
        # Speicherbedarf dieses Workers (Linux: ru_maxrss in KiB) – für Abnahme- und Grenzwertmessungen.
        "rss_mb": _current_rss_mb(),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
    }
    if role == "worker-tts":
        from ..engines import capabilities

        info["tts"] = capabilities()
    if role == "worker-asr":
        mods = {}
        for m in ("faster_whisper", "sherpa_onnx"):
            try:
                __import__(m)
                mods[m] = True
            except ImportError:
                mods[m] = False
        info["modules"] = mods
    return info


def _heartbeat_loop() -> None:
    from ..engines import unload_idle_models
    from ..redis_client import get_redis

    role = os.environ.get("HOERWERK_ROLE", settings.role)
    while True:
        try:
            get_redis().set(f"hoerwerk:worker:{role}", json.dumps(_capabilities(), default=str), ex=90)
            unload_idle_models()
        except Exception as exc:
            logging.getLogger(__name__).warning("Worker-Heartbeat fehlgeschlagen: %s", type(exc).__name__)
        time.sleep(30)


@worker_ready.connect
def _on_ready(**_: object) -> None:
    threading.Thread(target=_heartbeat_loop, daemon=True, name="worker-heartbeat").start()


@worker_process_init.connect
def _on_init(**_: object) -> None:
    from . import tasks  # noqa: F401
