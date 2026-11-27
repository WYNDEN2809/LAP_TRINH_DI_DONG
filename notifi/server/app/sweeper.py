"""Sweeper định kỳ phục hồi job kẹt (PROCESSING/UNKNOWN/RETRY_WAIT) và dọn dữ liệu cũ (US2)."""

import argparse
import logging
import signal
import time
from typing import Any

from app.config import get_settings
from app.db import close_pool, get_connection, init_db, now_utc, transaction, utc_after
from app.queue import (
    EnqueueFailedError,
    EnqueueTimeoutError,
    close_redis_pools,
    enqueue_notification,
    inspect_rq_job,
    next_retry_delay,
    schedule_retry_notification,
)
from app.state import transition

logger = logging.getLogger(__name__)
if not logging.getLogger().handlers and not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

_ACTIVE_RQ_STATUSES = frozenset({"queued", "started", "deferred", "scheduled"})


def _recover_stale_processing(conn: Any) -> int:
    settings = get_settings()
    max_attempts = settings.retry_max_attempts
    stale_before = utc_after(-settings.processing_stale_sec)

    rows = conn.execute(
        """
        SELECT id, attempt_count, priority, correlation_id
        FROM notifications
        WHERE status = 'PROCESSING' AND deleted_at IS NULL AND updated_at < ?
        ORDER BY updated_at ASC
        LIMIT 500
        """,
        (stale_before,),
    ).fetchall()

    recovered = 0
    for row in rows:
        jid = row["id"]
        attempt_count = int(row["attempt_count"])
        priority = row["priority"] or "default"
        correlation_id = row["correlation_id"] or jid
        finished_at = now_utc()
        should_schedule = False
        delay_sec = 0

        with transaction(conn):
            if attempt_count < max_attempts:
                delay_sec = next_retry_delay(max(1, attempt_count))
                ok = transition(
                    conn,
                    jid,
                    from_states=["PROCESSING"],
                    to_state="RETRY_WAIT",
                    expect_attempt_count=attempt_count,
                    next_retry_at=utc_after(delay_sec),
                )
                should_schedule = ok
            else:
                ok = transition(
                    conn,
                    jid,
                    from_states=["PROCESSING"],
                    to_state="FAILED",
                    expect_attempt_count=attempt_count,
                    error_code="RETRIES_EXHAUSTED",
                    error="stale_processing_recovered",
                )

            if ok:
                conn.execute(
                    """
                    UPDATE attempts
                    SET finished_at = ?, result = 'FAILED_TEMP',
                        error_source = 'INTERNAL', error_message = 'stale_processing_recovered'
                    WHERE notification_id = ? AND finished_at IS NULL
                    """,
                    (finished_at, jid),
                )

        if not ok:
            continue

        recovered += 1
        logger.warning(
            "recovered stale PROCESSING jid=%s correlation_id=%s attempt_count=%d scheduled_retry=%s",
            jid,
            correlation_id,
            attempt_count,
            should_schedule,
        )
        if should_schedule:
            try:
                schedule_retry_notification(
                    jid,
                    delay_seconds=delay_sec,
                    next_attempt=attempt_count + 1,
                    priority=priority,
                )
            except Exception as exc:
                logger.warning(
                    "failed scheduling retry for recovered PROCESSING jid=%s error=%s",
                    jid,
                    type(exc).__name__,
                )

    return recovered


def _recover_stale_unknown(conn: Any) -> int:
    settings = get_settings()
    unknown_before = utc_after(-settings.unknown_stale_sec)

    rows = conn.execute(
        """
        SELECT id, attempt_count, priority, correlation_id
        FROM notifications
        WHERE status = 'UNKNOWN' AND deleted_at IS NULL AND updated_at < ?
        ORDER BY updated_at ASC
        LIMIT 500
        """,
        (unknown_before,),
    ).fetchall()

    recovered = 0
    for row in rows:
        jid = row["id"]
        priority = row["priority"] or "default"
        correlation_id = row["correlation_id"] or jid

        rq_state, rq_job = inspect_rq_job(jid)
        if rq_state == "error":
            logger.warning("redis unreachable while inspecting UNKNOWN jid=%s", jid)
            continue

        if rq_state == "found" and rq_job is not None:
            job_status = rq_job.get_status(refresh=False)
            if job_status in _ACTIVE_RQ_STATUSES:
                with transaction(conn):
                    if transition(conn, jid, from_states=["UNKNOWN"], to_state="QUEUED"):
                        recovered += 1
                        logger.info(
                            "reconciled UNKNOWN->QUEUED from existing RQ job jid=%s correlation_id=%s",
                            jid,
                            correlation_id,
                        )
                continue

        # Job không còn trong Redis (hoặc đã failed/canceled): thử enqueue lại.
        try:
            enqueue_notification(jid, priority=priority)
        except EnqueueTimeoutError:
            logger.warning("re-enqueue timeout for UNKNOWN jid=%s", jid)
            continue
        except EnqueueFailedError as exc:
            with transaction(conn):
                if transition(
                    conn,
                    jid,
                    from_states=["UNKNOWN"],
                    to_state="FAILED",
                    error_code="JOB_LOST",
                    error=f"Job missing in Redis and re-enqueue failed: {str(exc)[:400]}",
                ):
                    recovered += 1
                    logger.error(
                        "marked UNKNOWN->FAILED (JOB_LOST) jid=%s correlation_id=%s",
                        jid,
                        correlation_id,
                    )
            continue

        with transaction(conn):
            if transition(conn, jid, from_states=["UNKNOWN"], to_state="QUEUED"):
                recovered += 1
                logger.info(
                    "re-enqueued UNKNOWN->QUEUED jid=%s correlation_id=%s",
                    jid,
                    correlation_id,
                )

    return recovered


def _has_active_rq_job_for_notification(jid: str, next_attempt: int) -> str:
    """Trả 'active' | 'missing' | 'error' cho job gốc hoặc retry job."""
    for candidate in (jid, f"{jid}:retry:{next_attempt}"):
        state, job = inspect_rq_job(candidate)
        if state == "error":
            return "error"
        if state == "found" and job is not None:
            if job.get_status(refresh=False) in _ACTIVE_RQ_STATUSES:
                return "active"
    return "missing"


def _recover_stale_retry_wait(conn: Any) -> int:
    settings = get_settings()
    max_attempts = settings.retry_max_attempts
    overdue_before = utc_after(-settings.unknown_stale_sec)

    rows = conn.execute(
        """
        SELECT id, attempt_count, priority, correlation_id
        FROM notifications
        WHERE status = 'RETRY_WAIT'
          AND deleted_at IS NULL
          AND next_retry_at IS NOT NULL
          AND next_retry_at < ?
        ORDER BY next_retry_at ASC
        LIMIT 500
        """,
        (overdue_before,),
    ).fetchall()

    recovered = 0
    for row in rows:
        jid = row["id"]
        attempt_count = int(row["attempt_count"])
        priority = row["priority"] or "default"
        correlation_id = row["correlation_id"] or jid

        if attempt_count >= max_attempts:
            with transaction(conn):
                if transition(
                    conn,
                    jid,
                    from_states=["RETRY_WAIT"],
                    to_state="FAILED",
                    expect_attempt_count=attempt_count,
                    error_code="RETRIES_EXHAUSTED",
                    error="Retry attempts exhausted during recovery",
                ):
                    recovered += 1
            continue

        probe = _has_active_rq_job_for_notification(jid, attempt_count + 1)
        if probe in ("error", "active"):
            continue

        try:
            schedule_retry_notification(
                jid,
                delay_seconds=0,
                next_attempt=attempt_count + 1,
                priority=priority,
            )
            recovered += 1
            logger.warning(
                "re-scheduled missing RETRY_WAIT job jid=%s correlation_id=%s next_attempt=%d",
                jid,
                correlation_id,
                attempt_count + 1,
            )
        except Exception as exc:
            logger.warning(
                "failed re-scheduling RETRY_WAIT jid=%s error=%s",
                jid,
                type(exc).__name__,
            )

    return recovered


def _cleanup_expired_notifications(conn: Any) -> int:
    settings = get_settings()
    cutoff = utc_after(-settings.retention_days * 86400)
    batch_size = settings.retention_batch_size

    rows = conn.execute(
        """
        SELECT id
        FROM notifications
        WHERE (deleted_at IS NOT NULL AND deleted_at < ?)
           OR (status IN ('ACCEPTED_BY_FCM', 'FAILED') AND updated_at < ?)
        LIMIT ?
        """,
        (cutoff, cutoff, batch_size),
    ).fetchall()
    if not rows:
        return 0

    ids = [r["id"] for r in rows]
    placeholders = ",".join("?" * len(ids))
    with transaction(conn):
        conn.execute(
            f"UPDATE notifications SET retried_from_id = NULL WHERE retried_from_id IN ({placeholders})",
            ids,
        )
        conn.execute(
            f"UPDATE dead_letters SET last_replayed_notification_id = NULL WHERE last_replayed_notification_id IN ({placeholders})",
            ids,
        )
        conn.execute(
            f"DELETE FROM dead_letters WHERE notification_id IN ({placeholders})",
            ids,
        )
        conn.execute(
            f"DELETE FROM notification_events WHERE notification_id IN ({placeholders})",
            ids,
        )
        conn.execute(
            f"DELETE FROM attempts WHERE notification_id IN ({placeholders})",
            ids,
        )
        cur = conn.execute(
            f"DELETE FROM notifications WHERE id IN ({placeholders})",
            ids,
        )
        deleted = cur.rowcount

    if deleted:
        logger.info("retention deleted notifications count=%d cutoff=%s", deleted, cutoff)
    return deleted


def _cleanup_expired_idempotency_keys(conn: Any) -> int:
    settings = get_settings()
    now = now_utc()
    batch_size = settings.retention_batch_size

    rows = conn.execute(
        """
        SELECT service_id, endpoint, idem_key
        FROM idempotency_keys
        WHERE expires_at < ?
        LIMIT ?
        """,
        (now, batch_size),
    ).fetchall()
    if not rows:
        return 0

    deleted = 0
    with transaction(conn):
        for r in rows:
            cur = conn.execute(
                """
                DELETE FROM idempotency_keys
                WHERE service_id = ? AND endpoint = ? AND idem_key = ?
                """,
                (r["service_id"], r["endpoint"], r["idem_key"]),
            )
            deleted += cur.rowcount

    if deleted:
        logger.info("retention deleted idempotency_keys count=%d now=%s", deleted, now)
    return deleted


def _cleanup_expired_events(conn: Any) -> int:
    settings = get_settings()
    cutoff = utc_after(-settings.retention_days * 86400)
    batch_size = settings.retention_batch_size

    rows = conn.execute(
        """
        SELECT id
        FROM notification_events
        WHERE received_at < ?
        LIMIT ?
        """,
        (cutoff, batch_size),
    ).fetchall()
    if not rows:
        return 0

    ids = [r["id"] for r in rows]
    placeholders = ",".join("?" * len(ids))
    with transaction(conn):
        cur = conn.execute(
            f"DELETE FROM notification_events WHERE id IN ({placeholders})",
            ids,
        )
        deleted = cur.rowcount

    if deleted:
        logger.info("retention deleted notification_events count=%d cutoff=%s", deleted, cutoff)
    return deleted


def run_sweep_once(conn: Any = None) -> dict[str, int]:
    """Chạy một lượt sweeper và lưu bản ghi vào sweeper_runs."""
    own_conn = conn is None
    active_conn = get_connection() if own_conn else conn
    started_at = now_utc()
    try:
        proc_rec = _recover_stale_processing(active_conn)
        unk_rec = _recover_stale_unknown(active_conn)
        retry_rec = _recover_stale_retry_wait(active_conn)
        ret_del = _cleanup_expired_notifications(active_conn)
        idem_del = _cleanup_expired_idempotency_keys(active_conn)
        events_del = _cleanup_expired_events(active_conn)
        finished_at = now_utc()

        with transaction(active_conn):
            active_conn.execute(
                """
                INSERT INTO sweeper_runs (
                    started_at, finished_at, processing_recovered,
                    unknown_recovered, retry_recovered, retention_deleted
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (started_at, finished_at, proc_rec, unk_rec, retry_rec, ret_del),
            )

        return {
            "processing_recovered": proc_rec,
            "unknown_recovered": unk_rec,
            "retry_recovered": retry_rec,
            "retention_deleted": ret_del,
            "idempotency_deleted": idem_del,
            "events_deleted": events_del,
        }
    finally:
        if own_conn:
            active_conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Notifi Sweeper process")
    parser.add_argument("--once", action="store_true", help="Chạy 1 lượt rồi thoát")
    parser.add_argument("--interval", type=int, default=0, help="Chu kỳ quét (giây)")
    args = parser.parse_args()

    init_db()
    settings = get_settings()
    interval = args.interval if args.interval > 0 else settings.sweep_interval_sec

    running = True

    def _stop(_signum, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    logger.info(
        "sweeper started interval=%ds processing_stale=%ds unknown_stale=%ds retention_days=%d",
        interval,
        settings.processing_stale_sec,
        settings.unknown_stale_sec,
        settings.retention_days,
    )
    try:
        while running:
            try:
                summary = run_sweep_once()
                if any(summary.values()):
                    logger.info("sweeper cycle summary=%s", summary)
            except Exception as exc:
                logger.exception("sweeper cycle failed: %s", type(exc).__name__)
            if args.once or not running:
                break
            time.sleep(interval)
    finally:
        close_redis_pools()
        close_pool()


if __name__ == "__main__":
    main()
