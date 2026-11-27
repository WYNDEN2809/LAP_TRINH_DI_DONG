"""Dead-Letter Queue (DLQ) cho thông báo FAILED và cơ chế gửi thử lại (Replay)."""

from dataclasses import dataclass
import logging
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from app.auth import ApiClient, check_priority_allowed
from app.db import now_utc, transaction
from app.idempotency import (
    compute_request_hash,
    lookup_idempotency_key,
    normalize_idempotency_key,
    save_idempotency_key,
)
from app.queue import (
    EnqueueFailedError,
    EnqueueTimeoutError,
    enqueue_notification,
)

logger = logging.getLogger(__name__)

# Các mã lỗi tạm thời/hạ tầng mặc định cho phép replay hàng loạt từ DLQ
AUTO_REPLAYABLE_ERROR_CODES: frozenset[str] = frozenset(
    {
        "RETRIES_EXHAUSTED",
        "RATE_LIMITED",
        "ENQUEUE_FAILED",
        "JOB_LOST",
        "UNRECOGNIZED_ERROR",
    }
)


@dataclass(frozen=True)
class ReplayOutcome:
    new_notification_id: str
    retried_from_id: str
    status: str
    created_at: str
    enqueue_error_detail: str | None = None


def record_dead_letter(conn: Any, notification_id: str) -> bool:
    """Lưu bản ghi FAILED vào bảng dead_letters bên trong transaction hiện tại."""
    row = conn.execute(
        """
        SELECT id, device_id, title, body, priority, channel_id,
               source_service, status, error_code, error, attempt_count, deleted_at
        FROM notifications
        WHERE id = ?
        """,
        (notification_id,),
    ).fetchone()
    if row is None:
        return False
    if row["status"] != "FAILED" or row["deleted_at"] is not None:
        return False

    now = now_utc()
    dlq_id = str(uuid4())
    cur = conn.execute(
        """
        INSERT INTO dead_letters (
            id, notification_id, device_id,
            title, body, priority, channel_id, source_service,
            error_code, error, attempt_count, status,
            replay_count, last_replayed_notification_id, last_replayed_at,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, NULL, NULL, ?, ?)
        ON CONFLICT (notification_id) DO NOTHING
        """,
        (
            dlq_id,
            row["id"],
            row["device_id"],
            row["title"],
            row["body"],
            row["priority"] or "default",
            row["channel_id"],
            row["source_service"] or "anonymous",
            row["error_code"],
            row["error"],
            int(row["attempt_count"] or 0),
            now,
            now,
        ),
    )
    return cur.rowcount == 1


def _mark_dead_letter_replayed(
    conn: Any,
    original_row: Any,
    new_jid: str,
    replayed_at: str,
) -> None:
    cur = conn.execute(
        """
        UPDATE dead_letters
        SET status = 'REPLAYED',
            replay_count = replay_count + 1,
            last_replayed_notification_id = ?,
            last_replayed_at = ?,
            updated_at = ?
        WHERE notification_id = ?
        """,
        (new_jid, replayed_at, replayed_at, original_row["id"]),
    )
    if cur.rowcount == 0:
        conn.execute(
            """
            INSERT INTO dead_letters (
                id, notification_id, device_id,
                title, body, priority, channel_id, source_service,
                error_code, error, attempt_count, status,
                replay_count, last_replayed_notification_id, last_replayed_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'REPLAYED', 1, ?, ?, ?, ?)
            ON CONFLICT (notification_id) DO UPDATE SET
                status = 'REPLAYED',
                replay_count = dead_letters.replay_count + 1,
                last_replayed_notification_id = excluded.last_replayed_notification_id,
                last_replayed_at = excluded.last_replayed_at,
                updated_at = excluded.updated_at
            """,
            (
                str(uuid4()),
                original_row["id"],
                original_row["device_id"],
                original_row["title"],
                original_row["body"],
                original_row["priority"] or "default",
                original_row["channel_id"],
                original_row["source_service"] or "anonymous",
                original_row["error_code"],
                original_row["error"],
                int(original_row["attempt_count"] or 0),
                new_jid,
                replayed_at,
                replayed_at,
                replayed_at,
            ),
        )


def replay_failed_notification(
    conn: Any,
    original_id: str,
    client: ApiClient,
    *,
    mode: str = "NORMAL",
    priority_override: str | None = None,
    correlation_id: str | None = None,
    raw_idempotency_key: str | None = None,
) -> ReplayOutcome:
    """Tạo bản ghi notification mới liên kết với bản ghi FAILED gốc và đẩy lại vào hàng đợi."""
    from app.state import transition

    idem_key = normalize_idempotency_key(raw_idempotency_key)
    request_hash = (
        compute_request_hash(
            {
                "original_id": original_id,
                "mode": mode,
                "priority": priority_override,
            }
        )
        if idem_key
        else None
    )

    new_jid = str(uuid4())
    now = now_utc()

    with transaction(conn):
        if idem_key and request_hash is not None:
            existing_id = lookup_idempotency_key(
                conn,
                client.service_id,
                "notification_retry",
                idem_key,
                request_hash,
            )
            if existing_id is not None:
                existing_row = conn.execute(
                    "SELECT id, retried_from_id, status, created_at FROM notifications WHERE id = ?",
                    (existing_id,),
                ).fetchone()
                if existing_row is not None:
                    return ReplayOutcome(
                        new_notification_id=existing_row["id"],
                        retried_from_id=existing_row["retried_from_id"] or original_id,
                        status=existing_row["status"],
                        created_at=existing_row["created_at"],
                    )
                conn.execute(
                    "DELETE FROM idempotency_keys WHERE service_id = ? AND endpoint = ? AND idem_key = ?",
                    (client.service_id, "notification_retry", idem_key),
                )

        orig = conn.execute(
            """
            SELECT id, device_id, title, body, mode, status,
                   priority, channel_id, source_service, error_code, error,
                   attempt_count, deleted_at, correlation_id
            FROM notifications
            WHERE id = ? AND deleted_at IS NULL
            """,
            (original_id,),
        ).fetchone()
        if orig is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy thông báo")
        if orig["status"] != "FAILED":
            raise HTTPException(
                status_code=409,
                detail="Chỉ có thể gửi thử lại thông báo ở trạng thái FAILED",
            )

        effective_priority = priority_override or orig["priority"] or "default"
        check_priority_allowed(client, effective_priority)

        device = conn.execute(
            "SELECT id, is_active FROM devices WHERE id = ?",
            (orig["device_id"],),
        ).fetchone()
        if device is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị")
        if not device["is_active"]:
            raise HTTPException(
                status_code=409,
                detail="Thiết bị chưa sẵn sàng, hãy mở app để đăng ký lại",
            )

        if idem_key and request_hash is not None:
            inserted_key = save_idempotency_key(
                conn,
                client.service_id,
                "notification_retry",
                idem_key,
                request_hash,
                new_jid,
            )
            if not inserted_key:
                winner_id = lookup_idempotency_key(
                    conn,
                    client.service_id,
                    "notification_retry",
                    idem_key,
                    request_hash,
                )
                if winner_id is not None:
                    existing_row = conn.execute(
                        "SELECT id, retried_from_id, status, created_at FROM notifications WHERE id = ?",
                        (winner_id,),
                    ).fetchone()
                    if existing_row is not None:
                        return ReplayOutcome(
                            new_notification_id=existing_row["id"],
                            retried_from_id=existing_row["retried_from_id"] or original_id,
                            status=existing_row["status"],
                            created_at=existing_row["created_at"],
                        )

        effective_corr = (correlation_id or "").strip()[:128] or orig["correlation_id"] or new_jid
        effective_source = (
            client.service_id
            if client.service_id != "anonymous"
            else (orig["source_service"] or "anonymous")
        )

        conn.execute(
            """
            INSERT INTO notifications (
                id, device_id, retried_from_id, source_service,
                title, body, mode, status, priority, channel_id,
                correlation_id, attempt_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'CREATED', ?, ?, ?, 0, ?, ?)
            """,
            (
                new_jid,
                orig["device_id"],
                original_id,
                effective_source,
                orig["title"],
                orig["body"],
                mode,
                effective_priority,
                orig["channel_id"],
                effective_corr,
                now,
                now,
            ),
        )

    # Gọi Redis enqueue NGOÀI mọi transaction DB (Constitution Principle II).
    try:
        if effective_priority == "default":
            enqueue_notification(new_jid)
        else:
            enqueue_notification(new_jid, priority=effective_priority)
    except EnqueueFailedError as exc:
        err_msg = str(exc)[:500]
        with transaction(conn):
            transition(
                conn,
                new_jid,
                from_states=["CREATED"],
                to_state="FAILED",
                error_code="ENQUEUE_FAILED",
                error=err_msg,
            )
        logger.warning(
            "retry enqueue failed original_id=%s new_jid=%s reason=%s",
            original_id,
            new_jid,
            err_msg,
        )
        return ReplayOutcome(
            new_notification_id=new_jid,
            retried_from_id=original_id,
            status="FAILED",
            created_at=now,
            enqueue_error_detail="Không đưa được vào hàng đợi",
        )
    except EnqueueTimeoutError as exc:
        with transaction(conn):
            transition(
                conn,
                new_jid,
                from_states=["CREATED"],
                to_state="UNKNOWN",
            )
        logger.warning(
            "retry enqueue timeout original_id=%s new_jid=%s detail=%s",
            original_id,
            new_jid,
            exc,
        )
        return ReplayOutcome(
            new_notification_id=new_jid,
            retried_from_id=original_id,
            status="UNKNOWN",
            created_at=now,
            enqueue_error_detail="Chưa rõ yêu cầu đã được tiếp nhận",
        )

    replayed_at = now_utc()
    with transaction(conn):
        ok = transition(conn, new_jid, from_states=["CREATED"], to_state="QUEUED")
        if ok:
            final_status = "QUEUED"
        else:
            current = conn.execute(
                "SELECT status FROM notifications WHERE id = ?",
                (new_jid,),
            ).fetchone()
            final_status = current["status"] if current is not None else "QUEUED"
        _mark_dead_letter_replayed(conn, orig, new_jid, replayed_at)

    logger.info(
        "notification replayed original_id=%s new_jid=%s status=%s mode=%s priority=%s",
        original_id,
        new_jid,
        final_status,
        mode,
        effective_priority,
    )
    return ReplayOutcome(
        new_notification_id=new_jid,
        retried_from_id=original_id,
        status=final_status,
        created_at=now,
    )
