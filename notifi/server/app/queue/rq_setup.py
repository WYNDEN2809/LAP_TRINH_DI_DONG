"""Cấu hình tên queue theo priority cho RQ (US3 cơ bản)."""

from redis import Redis
from rq import Queue

from app.config import get_settings

VALID_PRIORITIES: tuple[str, ...] = ("high", "default", "bulk")


def normalize_priority(priority: str | None) -> str:
    if priority in VALID_PRIORITIES:
        return priority
    return "default"


def get_queue_name(priority: str | None = "default") -> str:
    base = get_settings().redis_queue_name
    prio = normalize_priority(priority)
    return f"{base}:{prio}"


def get_all_queue_names() -> list[str]:
    base = get_settings().redis_queue_name
    return [f"{base}:high", f"{base}:default", f"{base}:bulk", base]


def get_queue(connection: Redis, priority: str | None = "default") -> Queue:
    return Queue(name=get_queue_name(priority), connection=connection)
