"""Ratenbegrenzung und Abkühlphasen je Anbieter (über Redis, gemeinsam für API und Worker)."""

from __future__ import annotations

import threading
import time

from ..redis_client import get_redis

_local: dict[str, tuple[int, int]] = {}
_local_cool: dict[str, float] = {}
_lock = threading.Lock()


def _minute() -> int:
    return int(time.time() // 60)


def cooling(provider: str) -> float | None:
    """Verbleibende Sekunden einer Abkühlphase (nach HTTP 429) oder ``None``."""
    try:
        ttl = get_redis().pttl(f"sound:cool:{provider}")
        if ttl and ttl > 0:
            return ttl / 1000.0
        return None
    except Exception:
        with _lock:
            until = _local_cool.get(provider, 0.0)
        left = until - time.time()
        return left if left > 0 else None


def cool_down(provider: str, seconds: float) -> None:
    seconds = max(1.0, min(float(seconds), 3600.0))
    try:
        get_redis().set(f"sound:cool:{provider}", "1", px=int(seconds * 1000))
    except Exception:
        with _lock:
            _local_cool[provider] = time.time() + seconds


def take(provider: str, per_minute: int) -> float | None:
    """Verbraucht eine Anfrage im aktuellen Minutenfenster. Liefert Wartezeit, wenn das Limit erreicht
    ist (dann wird nichts verbraucht)."""
    left = cooling(provider)
    if left:
        return left
    minute = _minute()
    try:
        r = get_redis()
        key = f"sound:rl:{provider}:{minute}"
        n = int(r.incr(key))
        if n == 1:
            r.expire(key, 120)
        if n > per_minute:
            return 60.0 - (time.time() % 60)
        return None
    except Exception:
        with _lock:
            m, n = _local.get(provider, (minute, 0))
            if m != minute:
                m, n = minute, 0
            if n >= per_minute:
                return 60.0 - (time.time() % 60)
            _local[provider] = (m, n + 1)
        return None
