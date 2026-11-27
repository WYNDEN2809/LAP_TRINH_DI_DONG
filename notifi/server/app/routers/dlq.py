"""Router cho Dead-Letter Queue (/dlq): xem, gửi thử lại hàng loạt và bỏ qua tin FAILED."""

import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from app.auth import ApiClient, resolve_api_client
from app.db import get_db, now_utc, transaction
from app.dlq import AUTO_REPLAYABLE_ERROR_CODES, replay_failed_notification
from app.models import (
    DeadLetterItemResponse,
    DeadLetterListResponse,
    DeadLetterStatus,
    DlqDiscardResponse,
    DlqReplayItemResponse,
    DlqReplayRequest,
    DlqReplayResponse,
    DlqSkippedItemResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dlq", tags=["dlq"])


@router.get("", response_model=DeadLetterListResponse)
def list_dead_letters(
    status: DeadLetterStatus | None = Query(default=None),
    device_id: UUID | None = Query(default=None),
    error_code: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    conn: Any = Depends(get_db),
) -> DeadLetterListResponse:
    where_clauses = ["n.deleted_at IS NULL"]
    params: list[Any] = []
    count_where = ["n.deleted_at IS NULL", "dl.status = 'PENDING'"]
    count_params: list[Any] = []

    if device_id is not None:
        did = str(device_id)
        where_clauses.append("dl.device_id = ?")
        params.append(did)
        count_where.append("dl.device_id = ?")
        count_params.append(did)

    if status is not None:
        where_clauses.append("dl.status = ?")
        params.append(status)

    if error_code is not None and error_code.strip():
        where_clauses.append("dl.error_code = ?")
        params.append(error_code.strip())

    pending_row = conn.execute(
        f"""
        SELECT COUNT(*) AS cnt
        FROM dead_letters dl
        JOIN notifications n ON n.id = dl.notification_id
        WHERE {' AND '.join(count_where)}
        """,
        count_params,
    ).fetchone()
    pending_count = int(pending_row["cnt"] if pending_row is not None else 0)

    params.append(limit)
    rows = conn.execute(
        f"""
        SELECT dl.id, dl.notification_id, dl.device_id, d.is_active AS device_is_active,
               dl.title, dl.body, dl.priority, dl.channel_id,
               dl.source_service, dl.error_code, dl.error, dl.attempt_count,
               dl.status, dl.replay_count, dl.last_replayed_notification_id,
               dl.last_replayed_at, dl.created_at, dl.updated_at
        FROM dead_letters dl
        JOIN notifications n ON n.id = dl.notification_id
        JOIN devices d ON d.id = dl.device_id
        WHERE {' AND '.join(where_clauses)}
        ORDER BY dl.created_at DESC
        LIMIT ?
        """,
        params,
    ).fetchall()

    items = [
        DeadLetterItemResponse(
            id=r["id"],
            notification_id=r["notification_id"],
            device_id=r["device_id"],
            device_is_active=bool(r["device_is_active"]),
            title=r["title"],
            body=r["body"],
            priority=r["priority"] or "default",
            channel_id=r["channel_id"],
            source_service=r["source_service"] or "anonymous",
            error_code=r["error_code"],
            error=r["error"],
            attempt_count=int(r["attempt_count"] or 0),
            status=r["status"],
            replay_count=int(r["replay_count"] or 0),
            last_replayed_notification_id=r["last_replayed_notification_id"],
            last_replayed_at=r["last_replayed_at"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
        for r in rows
    ]
    return DeadLetterListResponse(items=items, pending_count=pending_count)


@router.post("/replay", status_code=202, response_model=DlqReplayResponse)
def replay_dead_letters(
    payload: DlqReplayRequest | None = Body(default=None),
    client: ApiClient = Depends(resolve_api_client),
    conn: Any = Depends(get_db),
) -> DlqReplayResponse:
    req = payload or DlqReplayRequest()
    replayed: list[DlqReplayItemResponse] = []
    skipped: list[DlqSkippedItemResponse] = []

    if req.notification_ids is not None:
        target_ids = list(dict.fromkeys(str(nid) for nid in req.notification_ids))
        for nid in target_ids:
            try:
                outcome = replay_failed_notification(
                    conn,
                    nid,
                    client,
                    mode=req.mode,
                )
            except HTTPException as exc:
                reason = _map_skip_reason(exc.status_code, str(exc.detail))
                skipped.append(DlqSkippedItemResponse(notification_id=nid, reason=reason))
                continue

            if outcome.enqueue_error_detail is not None:
                skipped.append(
                    DlqSkippedItemResponse(notification_id=nid, reason="ENQUEUE_ERROR")
                )
                continue

            replayed.append(
                DlqReplayItemResponse(
                    original_notification_id=nid,
                    new_notification_id=outcome.new_notification_id,
                    status=outcome.status,
                )
            )
    else:
        where_clauses = ["n.deleted_at IS NULL", "dl.status = 'PENDING'"]
        params: list[Any] = []
        if req.device_id is not None:
            where_clauses.append("dl.device_id = ?")
            params.append(str(req.device_id))
        params.append(req.limit)

        rows = conn.execute(
            f"""
            SELECT dl.notification_id, dl.error_code, d.is_active AS device_is_active
            FROM dead_letters dl
            JOIN notifications n ON n.id = dl.notification_id
            JOIN devices d ON d.id = dl.device_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY dl.created_at ASC
            LIMIT ?
            """,
            params,
        ).fetchall()

        for row in rows:
            nid = row["notification_id"]
            if not bool(row["device_is_active"]):
                skipped.append(
                    DlqSkippedItemResponse(notification_id=nid, reason="DEVICE_INACTIVE")
                )
                continue
            err_code = row["error_code"]
            if (
                not req.include_permanent
                and err_code is not None
                and err_code not in AUTO_REPLAYABLE_ERROR_CODES
            ):
                skipped.append(
                    DlqSkippedItemResponse(notification_id=nid, reason="PERMANENT_ERROR")
                )
                continue

            try:
                outcome = replay_failed_notification(
                    conn,
                    nid,
                    client,
                    mode=req.mode,
                )
            except HTTPException as exc:
                reason = _map_skip_reason(exc.status_code, str(exc.detail))
                skipped.append(DlqSkippedItemResponse(notification_id=nid, reason=reason))
                continue

            if outcome.enqueue_error_detail is not None:
                skipped.append(
                    DlqSkippedItemResponse(notification_id=nid, reason="ENQUEUE_ERROR")
                )
                continue

            replayed.append(
                DlqReplayItemResponse(
                    original_notification_id=nid,
                    new_notification_id=outcome.new_notification_id,
                    status=outcome.status,
                )
            )

    logger.info(
        "dlq replay finished replayed=%d skipped=%d service=%s",
        len(replayed),
        len(skipped),
        client.service_id,
    )
    return DlqReplayResponse(
        replayed_count=len(replayed),
        skipped_count=len(skipped),
        replayed=replayed,
        skipped=skipped,
    )


@router.post("/{notification_id}/discard", response_model=DlqDiscardResponse)
def discard_dead_letter(
    notification_id: UUID,
    conn: Any = Depends(get_db),
) -> DlqDiscardResponse:
    nid = str(notification_id)
    now = now_utc()
    with transaction(conn):
        row = conn.execute(
            """
            SELECT dl.status
            FROM dead_letters dl
            JOIN notifications n ON n.id = dl.notification_id
            WHERE dl.notification_id = ? AND n.deleted_at IS NULL
            """,
            (nid,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy bản ghi trong hàng đợi lỗi (DLQ)")

        if row["status"] == "PENDING":
            conn.execute(
                """
                UPDATE dead_letters
                SET status = 'DISCARDED', updated_at = ?
                WHERE notification_id = ? AND status = 'PENDING'
                """,
                (now, nid),
            )
            final_status: DeadLetterStatus = "DISCARDED"
        else:
            final_status = row["status"]

    return DlqDiscardResponse(notification_id=nid, status=final_status)


def _map_skip_reason(status_code: int, detail: str) -> str:
    if status_code == 404:
        return "NOT_FOUND"
    if status_code == 403:
        return "FORBIDDEN_PRIORITY"
    if "Thiết bị chưa sẵn sàng" in detail:
        return "DEVICE_INACTIVE"
    if "FAILED" in detail:
        return "NOT_FAILED"
    return f"HTTP_{status_code}"
