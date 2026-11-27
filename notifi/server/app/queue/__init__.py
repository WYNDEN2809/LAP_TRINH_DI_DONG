"""Facade package cho hàng đợi Redis/RQ."""

from app.queue.client import (
    EnqueueFailedError,
    EnqueueTimeoutError,
    clear_redis_pools,
    close_redis_pools,
    get_redis_connection,
)
from app.queue.rq_setup import (
    VALID_PRIORITIES,
    get_all_queue_names,
    get_queue,
    get_queue_name,
    normalize_priority,
)
from app.queue.scheduler import (
    JOB_TIMEOUT_SEC,
    PING_TIMEOUT_SEC,
    WORKER_TASK_PATH,
    build_retry_intervals,
    cancel_notification_jobs,
    enqueue_notification,
    fetch_rq_job,
    inspect_rq_job,
    next_retry_delay,
    schedule_retry_notification,
)

__all__ = [
    "EnqueueFailedError",
    "EnqueueTimeoutError",
    "JOB_TIMEOUT_SEC",
    "PING_TIMEOUT_SEC",
    "VALID_PRIORITIES",
    "WORKER_TASK_PATH",
    "build_retry_intervals",
    "cancel_notification_jobs",
    "clear_redis_pools",
    "close_redis_pools",
    "enqueue_notification",
    "fetch_rq_job",
    "inspect_rq_job",
    "get_all_queue_names",
    "get_queue",
    "get_queue_name",
    "get_redis_connection",
    "next_retry_delay",
    "normalize_priority",
    "schedule_retry_notification",
]
