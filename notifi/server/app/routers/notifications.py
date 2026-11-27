"""Router cho /notifications (Scale Foundation: priority, soft delete, keyset pagination)."""

import base64
import json
import logging
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from app.auth import ApiClient, check_priority_allowed, resolve_api_client
from app.config import get_settings
from app.db import get_db, is_postgres, now_utc, transaction
from app.dlq import replay_failed_notification
from app.idempotency import (
    compute_request_hash,
    lookup_idempotency_key,
    normalize_idempotency_key,
    save_idempotency_key,
)
from app.models import (
    AttemptResponse,
    NotificationCreateRequest,
    NotificationCreateResponse,
    NotificationDeleteAllResponse,
    NotificationDeleteResponse,
    NotificationDetailResponse,
    NotificationItemResponse,
    NotificationListResponse,
    NotificationRetryRequest,
    NotificationRetryResponse,
)
from app.queue import (
    EnqueueFailedError,
    EnqueueTimeoutError,
    cancel_notification_jobs,
    enqueue_notification,
)
from app.state import transition

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _row_to_item(row: Any) -> NotificationItemResponse:
    status = row["status"]
    keys = row.keys() if hasattr(row, "keys") else ()
    return NotificationItemResponse(
        id=row["id"],
        title=row["title"],
        body=row["body"],
        mode=row["mode"],
        status=status,
        priority=row["priority"] or "default",
        channel_id=row["channel_id"],
        retried_from_id=row["retried_from_id"] if "retried_from_id" in keys else None,
        source_service=(row["source_service"] if "source_service" in keys else None) or "anonymous",
        attempt_count=row["attempt_count"],
        next_retry_at=row["next_retry_at"] if status == "RETRY_WAIT" else None,
        error_code=row["error_code"],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        accepted_at=row["accepted_at"],
    )


def _encode_cursor(created_at: str, tie: int) -> str:
    payload = json.dumps({"c": created_at, "t": int(tie)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, int]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        created_at = data["c"]
        tie = data["t"]
        if not isinstance(created_at, str) or not created_at or not isinstance(tie, int):
            raise ValueError("invalid cursor fields")
        return created_at, tie
    except Exception as exc:
        raise HTTPException(status_code=422, detail="Cursor phân trang không hợp lệ") from exc


@router.post("", status_code=202, response_model=NotificationCreateResponse)
def create_notification(
    payload: NotificationCreateRequest,
    x_correlation_id: str | None = Header(default=None, alias="X-Correlation-ID"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: ApiClient = Depends(resolve_api_client),
    conn: Any = Depends(get_db),
):
    check_priority_allowed(client, payload.priority)
    idem_key = normalize_idempotency_key(idempotency_key)
    request_hash = compute_request_hash(payload.model_dump(mode="json")) if idem_key else None

    device_id = str(payload.device_id)
    jid = str(uuid4())
    correlation_id = (x_correlation_id or "").strip()[:128] or jid
    now = now_utc()

    # Lưu bản ghi CREATED (và khóa idempotency nếu có) trước khi gọi Redis; đóng transaction trước lúc enqueue.
    with transaction(conn):
        if idem_key and request_hash is not None:
            existing_id = lookup_idempotency_key(
                conn,
                client.service_id,
                "notifications",
                idem_key,
                request_hash,
            )
            if existing_id is not None:
                existing_row = conn.execute(
                    "SELECT id, status, created_at FROM notifications WHERE id = ?",
                    (existing_id,),
                ).fetchone()
                if existing_row is not None:
                    logger.info(
                        "notification idempotent_hit jid=%s service=%s",
                        existing_row["id"],
                        client.service_id,
                    )
                    return NotificationCreateResponse(
                        id=existing_row["id"],
                        status=existing_row["status"],
                        created_at=existing_row["created_at"],
                    )
                conn.execute(
                    "DELETE FROM idempotency_keys WHERE service_id = ? AND endpoint = ? AND idem_key = ?",
                    (client.service_id, "notifications", idem_key),
                )

        device = conn.execute(
            "SELECT id, is_active FROM devices WHERE id = ?",
            (device_id,),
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
                "notifications",
                idem_key,
                request_hash,
                jid,
            )
            if not inserted_key:
                # Đua tranh đồng thời cùng Idempotency-Key: đọc bản ghi thắng cuộc.
                winner_id = lookup_idempotency_key(
                    conn,
                    client.service_id,
                    "notifications",
                    idem_key,
                    request_hash,
                )
                if winner_id is not None:
                    existing_row = conn.execute(
                        "SELECT id, status, created_at FROM notifications WHERE id = ?",
                        (winner_id,),
                    ).fetchone()
                    if existing_row is not None:
                        return NotificationCreateResponse(
                            id=existing_row["id"],
                            status=existing_row["status"],
                            created_at=existing_row["created_at"],
                        )

        conn.execute(
            """
            INSERT INTO notifications (
                id, device_id, source_service, title, body, mode, status,
                priority, channel_id, correlation_id,
                attempt_count, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'CREATED', ?, ?, ?, 0, ?, ?)
            """,
            (
                jid,
                device_id,
                client.service_id,
                payload.title,
                payload.body,
                payload.mode,
                payload.priority,
                payload.channel_id,
                correlation_id,
                now,
                now,
            ),
        )

    try:
        if payload.priority == "default":
            enqueue_notification(jid)
        else:
            enqueue_notification(jid, priority=payload.priority)
    except EnqueueFailedError as exc:
        err_msg = str(exc)[:500]
        with transaction(conn):
            transition(
                conn,
                jid,
                from_states=["CREATED"],
                to_state="FAILED",
                error_code="ENQUEUE_FAILED",
                error=err_msg,
            )
        logger.warning(
            "enqueue failed jid=%s correlation_id=%s reason=%s",
            jid,
            correlation_id,
            err_msg,
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Không đưa được vào hàng đợi",
                "notification_id": jid,
            },
        )
    except EnqueueTimeoutError as exc:
        with transaction(conn):
            transition(
                conn,
                jid,
                from_states=["CREATED"],
                to_state="UNKNOWN",
            )
        logger.warning(
            "enqueue timeout jid=%s correlation_id=%s detail=%s",
            jid,
            correlation_id,
            exc,
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Chưa rõ yêu cầu đã được tiếp nhận",
                "notification_id": jid,
            },
        )

    with transaction(conn):
        ok = transition(conn, jid, from_states=["CREATED"], to_state="QUEUED")
        if ok:
            final_status = "QUEUED"
        else:
            current = conn.execute(
                "SELECT status FROM notifications WHERE id = ?",
                (jid,),
            ).fetchone()
            final_status = current["status"] if current is not None else "QUEUED"

    logger.info(
        "notification queued jid=%s correlation_id=%s service=%s status=%s mode=%s priority=%s",
        jid,
        correlation_id,
        client.service_id,
        final_status,
        payload.mode,
        payload.priority,
    )
    return NotificationCreateResponse(id=jid, status=final_status, created_at=now)


@router.get("", response_model=NotificationListResponse)
def list_notifications(
    device_id: UUID = Query(...),
    limit: int | None = Query(default=None, ge=1),
    before: str | None = Query(default=None),
    conn: Any = Depends(get_db),
) -> NotificationListResponse:
    settings = get_settings()
    effective_limit = settings.default_page_limit if limit is None else limit
    if effective_limit > settings.max_page_limit:
        raise HTTPException(
            status_code=422,
            detail=f"limit tối đa là {settings.max_page_limit}",
        )

    device_id_str = str(device_id)
    device = conn.execute(
        "SELECT id FROM devices WHERE id = ?",
        (device_id_str,),
    ).fetchone()
    if device is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị")

    tie_col = "seq" if is_postgres() else "rowid"
    where_clauses = ["device_id = ?", "deleted_at IS NULL"]
    params: list[Any] = [device_id_str]

    if before is not None and before.strip():
        cursor_created, cursor_tie = _decode_cursor(before.strip())
        where_clauses.append(f"(created_at < ? OR (created_at = ? AND {tie_col} < ?))")
        params.extend([cursor_created, cursor_created, cursor_tie])

    params.append(effective_limit + 1)
    where_sql = " AND ".join(where_clauses)
    rows = conn.execute(
        f"""
        SELECT id, title, body, mode, status, priority, channel_id,
               retried_from_id, source_service,
               attempt_count, next_retry_at, error_code, error,
               created_at, updated_at, accepted_at, {tie_col} AS _tie
        FROM notifications
        WHERE {where_sql}
        ORDER BY created_at DESC, {tie_col} DESC
        LIMIT ?
        """,
        params,
    ).fetchall()

    has_more = len(rows) > effective_limit
    page_rows = rows[:effective_limit]
    next_cursor = (
        _encode_cursor(page_rows[-1]["created_at"], page_rows[-1]["_tie"])
        if has_more and page_rows
        else None
    )

    return NotificationListResponse(
        items=[_row_to_item(row) for row in page_rows],
        next_cursor=next_cursor,
    )


@router.get("/{notification_id}", response_model=NotificationDetailResponse)
def get_notification_detail(
    notification_id: UUID,
    conn: Any = Depends(get_db),
) -> NotificationDetailResponse:
    jid = str(notification_id)
    row = conn.execute(
        """
        SELECT id, title, body, mode, status, priority, channel_id,
               retried_from_id, source_service,
               attempt_count, next_retry_at, error_code, error,
               created_at, updated_at, accepted_at
        FROM notifications
        WHERE id = ? AND deleted_at IS NULL
        """,
        (jid,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy thông báo")

    attempt_rows = conn.execute(
        """
        SELECT number, started_at, finished_at, result, error_source, error_message
        FROM attempts
        WHERE notification_id = ?
        ORDER BY number ASC
        """,
        (jid,),
    ).fetchall()

    item = _row_to_item(row)
    attempts = [
        AttemptResponse(
            number=a["number"],
            started_at=a["started_at"],
            finished_at=a["finished_at"],
            result=a["result"],
            error_source=a["error_source"],
            error_message=a["error_message"],
        )
        for a in attempt_rows
    ]
    return NotificationDetailResponse(**item.model_dump(), attempts=attempts)


@router.post("/{notification_id}/retry", status_code=202, response_model=NotificationRetryResponse)
def retry_notification(
    notification_id: UUID,
    payload: NotificationRetryRequest | None = Body(default=None),
    x_correlation_id: str | None = Header(default=None, alias="X-Correlation-ID"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: ApiClient = Depends(resolve_api_client),
    conn: Any = Depends(get_db),
):
    req = payload or NotificationRetryRequest()
    outcome = replay_failed_notification(
        conn,
        str(notification_id),
        client,
        mode=req.mode,
        priority_override=req.priority,
        correlation_id=x_correlation_id,
        raw_idempotency_key=idempotency_key,
    )
    if outcome.enqueue_error_detail is not None:
        return JSONResponse(
            status_code=503,
            content={
                "detail": outcome.enqueue_error_detail,
                "notification_id": outcome.new_notification_id,
                "retried_from_id": outcome.retried_from_id,
            },
        )
    return NotificationRetryResponse(
        id=outcome.new_notification_id,
        retried_from_id=outcome.retried_from_id,
        status=outcome.status,
        created_at=outcome.created_at,
    )


@router.delete("/{notification_id}", response_model=NotificationDeleteResponse)
def delete_notification(
    notification_id: UUID,
    conn: Any = Depends(get_db),
) -> NotificationDeleteResponse:
    jid = str(notification_id)
    now = now_utc()
    with transaction(conn):
        cur = conn.execute(
            """
            UPDATE notifications
            SET deleted_at = ?, updated_at = ?
            WHERE id = ? AND deleted_at IS NULL
            """,
            (now, now, jid),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy thông báo")

    cancel_notification_jobs([jid])
    logger.info("notification soft-deleted jid=%s", jid)
    return NotificationDeleteResponse(deleted=True, id=jid)


@router.delete("", response_model=NotificationDeleteAllResponse)
def delete_all_notifications(
    device_id: UUID = Query(...),
    conn: Any = Depends(get_db),
) -> NotificationDeleteAllResponse:
    device_id_str = str(device_id)
    now = now_utc()
    with transaction(conn):
        device = conn.execute(
            "SELECT id FROM devices WHERE id = ?",
            (device_id_str,),
        ).fetchone()
        if device is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị")

        rows = conn.execute(
            "SELECT id FROM notifications WHERE device_id = ? AND deleted_at IS NULL",
            (device_id_str,),
        ).fetchall()
        jids = [row["id"] for row in rows]

        deleted_count = 0
        if jids:
            cur = conn.execute(
                """
                UPDATE notifications
                SET deleted_at = ?, updated_at = ?
                WHERE device_id = ? AND deleted_at IS NULL
                """,
                (now, now, device_id_str),
            )
            deleted_count = cur.rowcount

    cancel_notification_jobs(jids)
    logger.info(
        "notifications soft-cleared device_id=%s deleted_count=%d",
        device_id_str,
        deleted_count,
    )
    return NotificationDeleteAllResponse(deleted_count=deleted_count)
