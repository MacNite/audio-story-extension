"""Globale Rechenzeit-Koordination über alle Worker hinweg.

Ein Redis-Semaphor mit Leases stellt sicher, dass auf CPU standardmäßig höchstens ein
rechenintensiver Auftrag (Transkription, Sprecheranalyse, Synthese, Ollama, Mischung)
gleichzeitig läuft. Leases verfallen automatisch, wenn ein Worker abstürzt.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable

from .config import get_settings
from .redis_client import get_redis

KEY = "hoerwerk:heavy-slots"

_ACQUIRE = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local holder = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now)
if redis.call('ZSCORE', key, holder) then
  redis.call('ZADD', key, now + ttl, holder)
  return 1
end
if redis.call('ZCARD', key) < limit then
  redis.call('ZADD', key, now + ttl, holder)
  return 1
end
return 0
"""

_RENEW = """
local key = KEYS[1]
if redis.call('ZSCORE', key, ARGV[2]) then
  redis.call('ZADD', key, tonumber(ARGV[1]), ARGV[2])
  return 1
end
return 0
"""


class HeavySlot:
    """Kontextmanager: wartet auf einen freien Rechenplatz und erneuert die Lease im Hintergrund."""

    def __init__(
        self,
        label: str,
        on_wait: Callable[[], None] | None = None,
        should_abort: Callable[[], bool] | None = None,
    ) -> None:
        s = get_settings()
        self.holder = f"{label}:{uuid.uuid4().hex[:8]}"
        self.ttl = s.heavy_lock_ttl_seconds
        self.limit = max(1, s.max_heavy_jobs)
        self.on_wait = on_wait
        self.should_abort = should_abort
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.acquired = False
        # Wird gesetzt, wenn die Lease nicht erneuert werden konnte (abgelaufen/fremd übernommen).
        self.lost = False

    def _try(self) -> bool:
        r = get_redis()
        return bool(r.eval(_ACQUIRE, 1, KEY, time.time(), self.ttl, self.limit, self.holder))

    def acquire(self, poll: float = 1.0) -> bool:
        waited = False
        while not self._try():
            if not waited and self.on_wait:
                self.on_wait()
            waited = True
            if self.should_abort and self.should_abort():
                return False
            time.sleep(poll)
        self.acquired = True
        self._thread = threading.Thread(target=self._renew_loop, daemon=True)
        self._thread.start()
        return True

    def _renew_loop(self) -> None:
        r = get_redis()
        last_ok = time.monotonic()
        while not self._stop.wait(self.ttl / 3):
            try:
                if r.eval(_RENEW, 1, KEY, time.time() + self.ttl, self.holder):
                    last_ok = time.monotonic()
                else:
                    self.lost = True  # Lease abgelaufen – ein anderer Auftrag kann den Platz haben
                    return
            except Exception:  # nächster Versuch folgt
                if time.monotonic() - last_ok > self.ttl:
                    self.lost = True
                    return
                continue

    def release(self) -> None:
        self._stop.set()
        if self.acquired:
            try:
                get_redis().zrem(KEY, self.holder)
            finally:
                self.acquired = False

    def __enter__(self) -> HeavySlot:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def slots_in_use() -> int:
    r = get_redis()
    r.zremrangebyscore(KEY, "-inf", time.time())
    return int(r.zcard(KEY))
