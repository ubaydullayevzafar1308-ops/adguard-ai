"""Per-host rate limit shared by all workers, state in Redis.

Adaptive pause as in crawler/tg_snowball.py: on 429 wait Retry-After (or 60 s) and
double the interval (max 30 s); after 50 successes in a row multiply it by 0.8
(min TG_MIN_INTERVAL_SEC).
"""

import logging
import time
from typing import Any

import redis

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_INTERVAL = 30.0
WAIT_429 = 60
SPEEDUP_AFTER = 50
ATTEMPTS = 3

_redis: redis.Redis | None = None


class RateLimited(Exception):
    """Could not get a request slot for the host in time."""


def get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis


def _k(host: str, name: str) -> str:
    return f"rl:{host}:{name}"


def get_interval(host: str) -> float:
    v = get_redis().get(_k(host, "interval"))
    return float(v) if v else float(settings.TG_MIN_INTERVAL_SEC)


def acquire(host: str, max_wait: float = 120.0) -> None:
    """Block until this worker may send a request to `host` (SET NX with TTL = interval)."""
    r = get_redis()
    deadline = time.monotonic() + max_wait
    while True:
        paused_ms = r.pttl(_k(host, "pause"))
        if paused_ms <= 0:
            interval_ms = max(1, int(get_interval(host) * 1000))
            if r.set(_k(host, "slot"), "1", nx=True, px=interval_ms):
                return
            wait = max(r.pttl(_k(host, "slot")), 50) / 1000
        else:
            wait = paused_ms / 1000
        if time.monotonic() + wait > deadline:
            raise RateLimited(f"{host}: no slot within {max_wait}s")
        time.sleep(min(wait, 5.0))


def report_429(host: str, retry_after: str | None) -> float:
    ra = (retry_after or "").strip()
    wait = int(ra) if ra.isdigit() else WAIT_429
    r = get_redis()
    interval = min(get_interval(host) * 2, MAX_INTERVAL)
    pipe = r.pipeline()
    pipe.set(_k(host, "pause"), "1", ex=max(wait, 1))
    pipe.set(_k(host, "interval"), interval)
    pipe.set(_k(host, "streak"), 0)
    pipe.execute()
    logger.warning("%s: 429, pause %ss, interval now %.1fs", host, wait, interval)
    return interval


def report_success(host: str) -> float:
    r = get_redis()
    streak = r.incr(_k(host, "streak"))
    interval = get_interval(host)
    if streak >= SPEEDUP_AFTER:
        interval = max(interval * 0.8, float(settings.TG_MIN_INTERVAL_SEC))
        pipe = r.pipeline()
        pipe.set(_k(host, "interval"), interval)
        pipe.set(_k(host, "streak"), 0)
        pipe.execute()
    return interval


def polite_get(client: Any, url: str, host: str | None = None) -> Any:
    """GET through the shared limiter; retries 429 up to 3 times."""
    from urllib.parse import urlsplit

    host = host or (urlsplit(url).hostname or "")
    for _ in range(ATTEMPTS):
        acquire(host, max_wait=MAX_INTERVAL + WAIT_429 + 5)
        resp = client.get(url)
        if resp.status_code == 429:
            report_429(host, resp.headers.get("Retry-After"))
            continue
        report_success(host)
        return resp
    raise RateLimited(f"{host}: 429 {ATTEMPTS} times in a row")
