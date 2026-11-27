"""RQ worker xử lý gửi thông báo qua FCM, phân loại lỗi, backoff/Retry-After và chống race xóa."""

import logging
from uuid import uuid4

from rq import get_current_job

from app.config import get_settings
from app.db import get_connection, now_utc, transaction, utc_after
from app.fcm import (
    FcmTemporaryError,
    MockTemporaryError,
    classify_fcm_error,
    send_fcm_message,
)
from app.queue import (
    EnqueueFailedError,
    EnqueueTimeoutError,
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


def _max_attempts() -> int:
    return get_settings().retry_max_attempts


def _should_mock_failure(mode: str, attempt_number: int, max_attempts: int) -> bool:
    if mode == "ALWAYS_FAIL":
        return True
    if mode == "FAIL_FIRST_TWO" and attempt_number < max_attempts:
        return True
    return False


def _record_internal_failure(
    conn,
    notification_id: str,
    attempt_id: str,
    err_msg: str,
) -> None:
    finished_at = now_utc()
    with transaction(conn):
        conn.execute(
            """
            UPDATE attempts
            SET finished_at = ?, result = 'FAILED_PERMANENT',
                error_source = 'INTERNAL', error_message = ?
            WHERE id = ?
            """,
            (finished_at, err_msg[:500], attempt_id),
        )
        transition(
            conn,
            notification_id,
            from_states=["PROCESSING"],
            to_state="FAILED",
            error_code="UNRECOGNIZED_ERROR",
            error=err_msg[:500],
        )


def _record_skipped_deleted(conn, attempt_id: str) -> None:
    finished_at = now_utc()
    with transaction(conn):
        conn.execute(
            """
            UPDATE attempts
            SET finished_at = ?, result = 'SKIPPED_DELETED',
                error_source = 'INTERNAL', error_message = 'Notification deleted before send'
            WHERE id = ?
            """,
            (finished_at, attempt_id),
        )


def _reraise_for_rq_retry(exc: Exception, safe_msg: str, secret: str | None) -> None:
    if isinstance(exc, MockTemporaryError):
        raise exc
    if secret and secret in str(exc):
        raise FcmTemporaryError(safe_msg) from None
    raise exc


def _resolve_rq_or_policy_delay(attempt_number: int) -> int:
    try:
        rq_job = get_current_job()
    except Exception:
        rq_job = None
    intervals = getattr(rq_job, "retry_intervals", None) if rq_job is not None else None
    if isinstance(intervals, list) and intervals:
        try:
            return max(0, int(intervals[0]))
        except (TypeError, ValueError):
            pass
    return next_retry_delay(attempt_number)


def process_notification(notification_id: str) -> None:
    """Thực hiện một attempt gửi FCM (hoặc lỗi MOCK) cho job notification_id."""
    max_attempts = _max_attempts()
    conn = get_connection()
    try:
        attempt_id: str | None = None
        attempt_number = 0
        job_title = ""
        job_body = ""
        job_mode = ""
        job_priority = "default"
        job_channel_id: str | None = None
        correlation_id = notification_id
        device_id = ""

        # Bước 0–2: Kiểm tra điều kiện hợp lệ (chưa bị xóa), chuyển PROCESSING,
        # tăng attempt_count và tạo bản ghi attempt trong cùng transaction ngắn.
        with transaction(conn):
            job = conn.execute(
                """
                SELECT id, device_id, title, body, mode, status, priority,
                       channel_id, attempt_count, deleted_at, correlation_id
                FROM notifications
                WHERE id = ?
                """,
                (notification_id,),
            ).fetchone()
            if job is None:
                logger.warning("notification not found jid=%s", notification_id)
                return
            if job["deleted_at"] is not None:
                logger.info(
                    "notification already deleted jid=%s correlation_id=%s",
                    notification_id,
                    job["correlation_id"] or notification_id,
                )
                return

            correlation_id = job["correlation_id"] or notification_id
            status = job["status"]
            attempt_count = int(job["attempt_count"])
            if status in ("CREATED", "QUEUED", "UNKNOWN") and attempt_count == 0:
                attempt_number = 1
                from_states = ["CREATED", "QUEUED", "UNKNOWN"]
                expect_attempt_count = 0
            elif status == "RETRY_WAIT" and 0 < attempt_count < max_attempts:
                attempt_number = attempt_count + 1
                from_states = ["RETRY_WAIT"]
                expect_attempt_count = attempt_count
            else:
                logger.info(
                    "state not eligible jid=%s correlation_id=%s status=%s attempt_count=%s",
                    notification_id,
                    correlation_id,
                    status,
                    attempt_count,
                )
                return

            now = now_utc()
            ok = transition(
                conn,
                notification_id,
                from_states=from_states,
                to_state="PROCESSING",
                expect_attempt_count=expect_attempt_count,
                attempt_count=attempt_number,
                accepted_at=None,
            )
            if not ok:
                logger.info(
                    "transition to PROCESSING skipped jid=%s correlation_id=%s status=%s",
                    notification_id,
                    correlation_id,
                    status,
                )
                return

            attempt_id = str(uuid4())
            conn.execute(
                """
                INSERT INTO attempts (
                    id, notification_id, number, started_at,
                    finished_at, result, error_source, error_message
                ) VALUES (?, ?, ?, ?, NULL, NULL, NULL, NULL)
                """,
                (attempt_id, notification_id, attempt_number, now),
            )

            device_id = job["device_id"]
            job_title = job["title"]
            job_body = job["body"]
            job_mode = job["mode"]
            job_priority = job["priority"] or "default"
            job_channel_id = job["channel_id"]

        # Đọc thông tin thiết bị ngoài transaction ghi trước khi gọi FCM.
        try:
            device = conn.execute(
                "SELECT fcm_token FROM devices WHERE id = ?",
                (device_id,),
            ).fetchone()
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            _record_internal_failure(conn, notification_id, attempt_id, err_msg)
            logger.error(
                "internal error reading device jid=%s correlation_id=%s attempt=%d error=%s",
                notification_id,
                correlation_id,
                attempt_number,
                err_msg[:500],
            )
            return

        if device is None:
            err_msg = "Không tìm thấy thiết bị tương ứng trong DB"
            _record_internal_failure(conn, notification_id, attempt_id, err_msg)
            logger.error(
                "device missing jid=%s correlation_id=%s attempt=%d",
                notification_id,
                correlation_id,
                attempt_number,
            )
            return

        # Chốt race xóa (FR-015): kiểm tra lại deleted_at ngay trước khi gọi FCM.
        fresh = conn.execute(
            "SELECT deleted_at FROM notifications WHERE id = ?",
            (notification_id,),
        ).fetchone()
        if fresh is None or fresh["deleted_at"] is not None:
            _record_skipped_deleted(conn, attempt_id)
            logger.info(
                "attempt skipped_deleted jid=%s correlation_id=%s attempt=%d",
                notification_id,
                correlation_id,
                attempt_number,
            )
            return

        fcm_token = device["fcm_token"]
        logger.info(
            "attempt started jid=%s correlation_id=%s attempt=%d mode=%s priority=%s",
            notification_id,
            correlation_id,
            attempt_number,
            job_mode,
            job_priority,
        )

        # Bước 3: Gọi FCM hoặc sinh lỗi MOCK ngoài mọi transaction DB.
        try:
            if _should_mock_failure(job_mode, attempt_number, max_attempts):
                raise MockTemporaryError(f"Mock temporary failure (attempt {attempt_number})")

            if job_channel_id:
                message_id = send_fcm_message(
                    fcm_token=fcm_token,
                    title=job_title,
                    body=job_body,
                    job_id=notification_id,
                    channel_id=job_channel_id,
                )
            else:
                message_id = send_fcm_message(
                    fcm_token=fcm_token,
                    title=job_title,
                    body=job_body,
                    job_id=notification_id,
                )
        except Exception as exc:
            outcome = classify_fcm_error(exc, secret=fcm_token)
            finished_at = now_utc()

            # FR-014: RATE_LIMITED tôn trọng Retry-After và dời lịch RETRY_WAIT nếu còn lượt.
            if outcome.category == "RATE_LIMITED" and attempt_number < max_attempts:
                delay_sec = next_retry_delay(
                    attempt_number,
                    retry_after_seconds=outcome.retry_after_seconds,
                )
                retry_at = utc_after(delay_sec)
                with transaction(conn):
                    conn.execute(
                        """
                        UPDATE attempts
                        SET finished_at = ?, result = 'FAILED_TEMP',
                            error_source = ?, error_message = ?
                        WHERE id = ?
                        """,
                        (finished_at, outcome.error_source, outcome.error_message, attempt_id),
                    )
                    transition(
                        conn,
                        notification_id,
                        from_states=["PROCESSING"],
                        to_state="RETRY_WAIT",
                        next_retry_at=retry_at,
                    )

                try:
                    schedule_retry_notification(
                        notification_id,
                        delay_seconds=delay_sec,
                        next_attempt=attempt_number + 1,
                        priority=job_priority,
                    )
                except EnqueueFailedError as sched_exc:
                    with transaction(conn):
                        transition(
                            conn,
                            notification_id,
                            from_states=["RETRY_WAIT"],
                            to_state="FAILED",
                            error_code="ENQUEUE_FAILED",
                            error=str(sched_exc)[:500],
                        )
                except EnqueueTimeoutError:
                    # Giữ ở RETRY_WAIT để sweeper đối soát và đẩy lại khi cần.
                    logger.warning(
                        "rate_limit retry schedule timeout jid=%s correlation_id=%s",
                        notification_id,
                        correlation_id,
                    )

                logger.warning(
                    "attempt rate_limited_retry jid=%s correlation_id=%s attempt=%d delay=%ds next_retry_at=%s error=%s",
                    notification_id,
                    correlation_id,
                    attempt_number,
                    delay_sec,
                    retry_at,
                    outcome.error_message,
                )
                return

            if outcome.retryable and attempt_number < max_attempts:
                delay_sec = _resolve_rq_or_policy_delay(attempt_number)
                retry_at = utc_after(delay_sec)
                with transaction(conn):
                    conn.execute(
                        """
                        UPDATE attempts
                        SET finished_at = ?, result = 'FAILED_TEMP',
                            error_source = ?, error_message = ?
                        WHERE id = ?
                        """,
                        (finished_at, outcome.error_source, outcome.error_message, attempt_id),
                    )
                    transition(
                        conn,
                        notification_id,
                        from_states=["PROCESSING"],
                        to_state="RETRY_WAIT",
                        next_retry_at=retry_at,
                    )
                logger.warning(
                    "attempt failed_temp jid=%s correlation_id=%s attempt=%d source=%s next_retry_at=%s delay=%ds error=%s",
                    notification_id,
                    correlation_id,
                    attempt_number,
                    outcome.error_source,
                    retry_at,
                    delay_sec,
                    outcome.error_message,
                )
                _reraise_for_rq_retry(exc, outcome.error_message, fcm_token)

            if outcome.retryable:
                with transaction(conn):
                    conn.execute(
                        """
                        UPDATE attempts
                        SET finished_at = ?, result = 'FAILED_TEMP',
                            error_source = ?, error_message = ?
                        WHERE id = ?
                        """,
                        (finished_at, outcome.error_source, outcome.error_message, attempt_id),
                    )
                    transition(
                        conn,
                        notification_id,
                        from_states=["PROCESSING"],
                        to_state="FAILED",
                        error_code="RETRIES_EXHAUSTED",
                        error=outcome.error_message,
                    )
                logger.error(
                    "attempt retries_exhausted jid=%s correlation_id=%s attempt=%d source=%s error_code=RETRIES_EXHAUSTED error=%s",
                    notification_id,
                    correlation_id,
                    attempt_number,
                    outcome.error_source,
                    outcome.error_message,
                )
                _reraise_for_rq_retry(exc, outcome.error_message, fcm_token)

            with transaction(conn):
                conn.execute(
                    """
                    UPDATE attempts
                    SET finished_at = ?, result = 'FAILED_PERMANENT',
                        error_source = ?, error_message = ?
                    WHERE id = ?
                    """,
                    (finished_at, outcome.error_source, outcome.error_message, attempt_id),
                )
                transition(
                    conn,
                    notification_id,
                    from_states=["PROCESSING"],
                    to_state="FAILED",
                    error_code=outcome.error_code,
                    error=outcome.error_message,
                )
                if outcome.deactivate_device:
                    conn.execute(
                        "UPDATE devices SET is_active = FALSE, updated_at = ? WHERE id = ?",
                        (finished_at, device_id),
                    )
            logger.error(
                "attempt failed_permanent jid=%s correlation_id=%s attempt=%d source=%s category=%s error_code=%s deactivated=%s error=%s",
                notification_id,
                correlation_id,
                attempt_number,
                outcome.error_source,
                outcome.category,
                outcome.error_code,
                outcome.deactivate_device,
                outcome.error_message,
            )
            return

        # Bước 4: FCM chấp nhận yêu cầu.
        finished_at = now_utc()
        with transaction(conn):
            conn.execute(
                """
                UPDATE attempts
                SET finished_at = ?, result = 'ACCEPTED',
                    error_source = 'FCM', error_message = NULL
                WHERE id = ?
                """,
                (finished_at, attempt_id),
            )
            transition(
                conn,
                notification_id,
                from_states=["PROCESSING"],
                to_state="ACCEPTED_BY_FCM",
                accepted_at=finished_at,
            )
        logger.info(
            "attempt accepted jid=%s correlation_id=%s attempt=%d message_id=%s",
            notification_id,
            correlation_id,
            attempt_number,
            message_id,
        )
    finally:
        conn.close()
