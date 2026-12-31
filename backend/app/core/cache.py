"""Pluggable Cache & Sliding-Window Rate Limiter.

Uses Redis when REDIS_URL is configured (safe across multiple workers/pods),
and falls back to a bounded, thread-safe LRU/TTL in-memory store for local dev.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict, deque
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_MAX_MEMORY_BUCKETS = 10_000
_MAX_MEMORY_CACHE_ITEMS = 512

_mem_lock = threading.Lock()
_mem_rate_buckets: OrderedDict[str, deque[float]] = OrderedDict()
_mem_cache: OrderedDict[str, tuple[float, Any]] = OrderedDict()

_redis_client: Any = None
_redis_init_attempted = False


def _get_redis():
    global _redis_client, _redis_init_attempted
    if _redis_init_attempted:
        return _redis_client
    _redis_init_attempted = True
    settings = get_settings()
    if not settings.redis_url.strip():
        return None
    try:
        import redis  # type: ignore[import-not-found]

        client = redis.Redis.from_url(settings.redis_url.strip(), decode_responses=True, socket_connect_timeout=2)
        client.ping()
        _redis_client = client
        logger.info("Connected to Redis backend for caching and rate limiting.")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Redis unavailable (%s); falling back to bounded in-memory store.", exc.__class__.__name__)
        _redis_client = None
    return _redis_client


def rate_limit_check(key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
    """Return (allowed, retry_after_seconds)."""
    r = _get_redis()
    if r is not None:
        try:
            rkey = f"rl:{key}"
            now_ms = int(time.time() * 1000)
            cutoff_ms = now_ms - window_seconds * 1000
            pipe = r.pipeline()
            pipe.zremrangebyscore(rkey, 0, cutoff_ms)
            pipe.zcard(rkey)
            pipe.zadd(rkey, {f"{now_ms}-{time.monotonic_ns()}": now_ms})
            pipe.expire(rkey, window_seconds + 2)
            _, count, _, _ = pipe.execute()
            if count >= limit:
                return False, window_seconds
            return True, 0
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis rate limit failed (%s); using in-memory fallback.", exc.__class__.__name__)

    now = time.monotonic()
    with _mem_lock:
        dq = _mem_rate_buckets.get(key)
        if dq is None:
            if len(_mem_rate_buckets) >= _MAX_MEMORY_BUCKETS:
                _mem_rate_buckets.popitem(last=False)
            dq = deque()
            _mem_rate_buckets[key] = dq
        else:
            _mem_rate_buckets.move_to_end(key)

        while dq and now - dq[0] > window_seconds:
            dq.popleft()
        if len(dq) >= limit:
            retry_after = max(1, int(window_seconds - (now - dq[0])))
            return False, retry_after
        dq.append(now)
        return True, 0


def cache_get(key: str) -> Any | None:
    r = _get_redis()
    if r is not None:
        try:
            raw = r.get(f"cache:{key}")
            return json.loads(raw) if raw is not None else None
        except Exception:  # noqa: BLE001
            return None

    now = time.monotonic()
    with _mem_lock:
        entry = _mem_cache.get(key)
        if entry is None:
            return None
        expires_at, val = entry
        if now >= expires_at:
            _mem_cache.pop(key, None)
            return None
        _mem_cache.move_to_end(key)
        return val


def cache_set(key: str, value: Any, ttl_seconds: int = 60) -> None:
    r = _get_redis()
    if r is not None:
        try:
            r.setex(f"cache:{key}", ttl_seconds, json.dumps(value, default=str))
            return
        except Exception:  # noqa: BLE001
            pass

    expires_at = time.monotonic() + max(1, ttl_seconds)
    with _mem_lock:
        if key in _mem_cache:
            _mem_cache.move_to_end(key)
        elif len(_mem_cache) >= _MAX_MEMORY_CACHE_ITEMS:
            _mem_cache.popitem(last=False)
        _mem_cache[key] = (expires_at, value)


def cache_delete_prefix(prefix: str) -> None:
    r = _get_redis()
    if r is not None:
        try:
            keys = list(r.scan_iter(match=f"cache:{prefix}*"))
            if keys:
                r.delete(*keys)
        except Exception:  # noqa: BLE001
            pass

    with _mem_lock:
        to_delete = [k for k in _mem_cache if k.startswith(prefix)]
        for k in to_delete:
            _mem_cache.pop(k, None)


def clear_all_caches_for_tests() -> None:
    with _mem_lock:
        _mem_cache.clear()
        _mem_rate_buckets.clear()
