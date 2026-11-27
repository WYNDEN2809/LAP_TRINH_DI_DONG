"""Shared Redis connection pool và các ngoại lệ enqueue (US1)."""

import os
import threading

from redis import ConnectionPool, Redis
from redis.backoff import NoBackoff
from redis.retry import Retry as RedisRetry

from app.config import get_settings


class EnqueueFailedError(Exception):
    """Chắc chắn enqueue thất bại trước hoặc trong khi gửi lệnh tới Redis."""


class EnqueueTimeoutError(Exception):
    """Redis ping OK nhưng enqueue timeout — chưa rõ job đã vào queue hay chưa."""


_pool_lock = threading.Lock()
_pools: dict[tuple[str, float, int], ConnectionPool] = {}


def clear_redis_pools() -> None:
    """Xóa cache pool trong tiến trình con sau fork hoặc khi đóng ứng dụng."""
    _pools.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=clear_redis_pools)


def _get_pool(redis_url: str, timeout: float) -> ConnectionPool:
    key = (redis_url, float(timeout), os.getpid())
    with _pool_lock:
        pool = _pools.get(key)
        if pool is None:
            pool = ConnectionPool.from_url(
                redis_url,
                socket_connect_timeout=timeout,
                socket_timeout=timeout,
                retry_on_timeout=False,
                retry=RedisRetry(NoBackoff(), 0),
                health_check_interval=30,
            )
            _pools[key] = pool
        return pool


def get_redis_connection(timeout: float | None = None) -> Redis:
    """Trả client Redis dùng lại ConnectionPool dùng chung theo timeout."""
    settings = get_settings()
    effective_timeout = settings.queue_timeout_sec if timeout is None else float(timeout)
    pool = _get_pool(settings.redis_url, effective_timeout)
    return Redis(connection_pool=pool)


def close_redis_pools() -> None:
    with _pool_lock:
        for pool in _pools.values():
            try:
                pool.disconnect()
            except Exception:
                pass
        _pools.clear()
