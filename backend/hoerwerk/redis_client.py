"""Redis-Verbindungen (synchron für Worker/API, asynchron für SSE)."""

from __future__ import annotations

from functools import lru_cache

import redis
import redis.asyncio as aioredis

from .config import get_settings


@lru_cache(maxsize=1)
def get_redis() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=10)


def get_async_redis() -> aioredis.Redis:
    return aioredis.Redis.from_url(get_settings().redis_url, decode_responses=True)
