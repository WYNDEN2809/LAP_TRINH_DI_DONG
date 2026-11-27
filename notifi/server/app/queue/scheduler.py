"""Lập lịch enqueue, exponential backoff + jitter và dời lịch Retry-After (US1, US2)."""

from collections.abc import Sequence
from contextlib import suppress
from datetime import timedelta
import random

import redis
from rq import Retry
from rq.exceptions import NoSuchJobError
from rq.job import Job

from app.config import get_settings
from app.queue.client import (
    EnqueueFailedError,
    EnqueueTimeoutError,
    get_redis_connection,
)
from app.queue.rq_setup import get_queue

JOB_TIMEOUT_SEC = 60
PING_TIMEOUT_SEC = 2.0
WORKER_TASK_PATH = "app.worker.process_notification"


def next_retry_delay(
    attempt_number: int,
    retry_after_seconds: int | None = None,
    jitter: bool | None = None,
) -> int:
    """Tính số giây chờ trước lần thử kế tiếp (exponential backoff + jitter hoặc Retry-After)."""
    settings = get_settings()
    max_sec = max(1.0, settings.retry_max_sec)

    if retry_after_seconds is not None:
        return max(0, min(int(max_sec), int(retry_after_seconds)))

    base = settings.retry_base_sec * (2 ** max(0, attempt_number - 1))
    capped = min(max_sec, base)

    use_jitter = settings.retry_jitter if jitter is None else jitter
    if use_jitter:
        capped = capped * random.uniform(0.5, 1.5)
        capped = min(max_sec, max(1.0, capped))

    return max(1, round(capped))


def build_retry_intervals(
    max_attempts: int | None = None,
    jitter: bool | None = None,
) -> list[int]:
    """Sinh danh sách khoảng chờ retry truyền cho RQ Retry."""
    settings = get_settings()
    total = settings.retry_max_attempts if max_attempts is None else max(1, max_attempts)
    return [next_retry_delay(attempt, jitter=jitter) for attempt in range(1, total)]


def _build_rq_retry(intervals: list[int]) -> Retry | None:
    if not intervals:
        return None
    return Retry(max=len(intervals), interval=intervals)


def enqueue_notification(
    notification_id: str,
    priority: str = "default",
) -> str:
    """Ping Redis rồi enqueue job xử lý thông báo; không tự enqueue lại khi lỗi."""
    settings = get_settings()
    ping_timeout = min(PING_TIMEOUT_SEC, settings.queue_timeout_sec)

    ping_conn = get_redis_connection(timeout=ping_timeout)
    try:
        if not ping_conn.ping():
            raise EnqueueFailedError("Redis ping thất bại")
    except EnqueueFailedError:
        raise
    except (redis.exceptions.RedisError, OSError) as exc:
        raise EnqueueFailedError(f"Không kết nối được Redis ({type(exc).__name__})") from exc

    enqueue_conn = get_redis_connection(timeout=settings.queue_timeout_sec)
    intervals = build_retry_intervals(settings.retry_max_attempts)
    try:
        queue = get_queue(enqueue_conn, priority=priority)
        job = queue.enqueue(
            WORKER_TASK_PATH,
            notification_id,
            job_id=notification_id,
            job_timeout=JOB_TIMEOUT_SEC,
            retry=_build_rq_retry(intervals),
        )
        return job.id
    except (redis.exceptions.TimeoutError, TimeoutError) as exc:
        raise EnqueueTimeoutError(f"Timeout khi đẩy job vào Redis ({type(exc).__name__})") from exc
    except (redis.exceptions.RedisError, OSError) as exc:
        raise EnqueueFailedError(f"Không đưa được job vào hàng đợi ({type(exc).__name__})") from exc


def schedule_retry_notification(
    notification_id: str,
    delay_seconds: int,
    next_attempt: int,
    priority: str = "default",
) -> str:
    """Đẩy lại job vào queue (ngay lập tức hoặc sau delay_seconds) cho retry/recovery."""
    settings = get_settings()
    conn = get_redis_connection(timeout=settings.queue_timeout_sec)
    retry_job_id = f"{notification_id}:retry:{next_attempt}"

    try:
        existing = fetch_rq_job(retry_job_id)
        if existing is not None:
            status = existing.get_status(refresh=False)
            if status in ("queued", "started", "deferred", "scheduled"):
                return retry_job_id
            with suppress(Exception):
                existing.delete()

        remaining_intervals = [
            next_retry_delay(attempt)
            for attempt in range(next_attempt, settings.retry_max_attempts)
        ]
        queue = get_queue(conn, priority=priority)
        if delay_seconds > 0:
            job = queue.enqueue_in(
                timedelta(seconds=delay_seconds),
                WORKER_TASK_PATH,
                notification_id,
                job_id=retry_job_id,
                job_timeout=JOB_TIMEOUT_SEC,
                retry=_build_rq_retry(remaining_intervals),
            )
        else:
            job = queue.enqueue(
                WORKER_TASK_PATH,
                notification_id,
                job_id=retry_job_id,
                job_timeout=JOB_TIMEOUT_SEC,
                retry=_build_rq_retry(remaining_intervals),
            )
        return job.id
    except (redis.exceptions.TimeoutError, TimeoutError) as exc:
        raise EnqueueTimeoutError(f"Timeout khi lên lịch retry ({type(exc).__name__})") from exc
    except (redis.exceptions.RedisError, OSError) as exc:
        raise EnqueueFailedError(f"Không lên lịch lại được job ({type(exc).__name__})") from exc


def inspect_rq_job(job_id: str) -> tuple[str, Job | None]:
    """Kiểm tra trạng thái job trong Redis: ('found', Job) | ('missing', None) | ('error', None)."""
    settings = get_settings()
    timeout = min(PING_TIMEOUT_SEC, settings.queue_timeout_sec)
    conn = get_redis_connection(timeout=timeout)
    try:
        return "found", Job.fetch(job_id, connection=conn)
    except NoSuchJobError:
        return "missing", None
    except Exception:
        return "error", None


def fetch_rq_job(job_id: str) -> Job | None:
    """Đọc job từ Redis theo job_id; trả None nếu không tồn tại hoặc Redis lỗi."""
    state, job = inspect_rq_job(job_id)
    return job if state == "found" else None


def cancel_notification_jobs(notification_ids: Sequence[str]) -> None:
    """Best-effort hủy/xóa job (gồm cả retry job) trong Redis/RQ khi xóa thông báo."""
    ids = [nid for nid in notification_ids if nid]
    if not ids:
        return

    settings = get_settings()
    timeout = min(PING_TIMEOUT_SEC, settings.queue_timeout_sec)
    conn = get_redis_connection(timeout=timeout)
    max_attempts = max(3, settings.retry_max_attempts)

    try:
        for nid in ids:
            candidate_ids = [nid] + [f"{nid}:retry:{n}" for n in range(2, max_attempts + 2)]
            for job_id in candidate_ids:
                with suppress(Exception):
                    job = Job.fetch(job_id, connection=conn)
                    with suppress(Exception):
                        job.cancel()
                    with suppress(Exception):
                        job.delete()
    except Exception:
        return
