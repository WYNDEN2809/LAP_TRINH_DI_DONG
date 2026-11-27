"""Router cho Event Tracking: POST /events (batch <= 50) và GET /notifications/{id}/events (US3)."""

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.db import get_db, now_utc, transaction
from app.models import (
    EventBatchRequest,
    EventBatchResponse,
    EventRejectedItem,
    NotificationEventItemResponse,
    NotificationEventsResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["events"])

MAX_EVENT_BATCH_SIZE = 50


def _parse_meta(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass
    return None


@router.post("/events", status_code=202, response_model=EventBatchResponse)
def ingest_events(
    payload: EventBatchRequest,
    conn: Any = Depends(get_db),
) -> EventBatchResponse:
    events = payload.events
    if len(events) == 0:
        raise HTTPException(status_code=422, detail="Danh sách events không được rỗng")
    if len(events) > MAX_EVENT_BATCH_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"Mỗi request chỉ chấp nhận tối đa {MAX_EVENT_BATCH_SIZE} events",
        )

    unique_nids = list(dict.fromkeys(str(ev.notification_id) for ev in events))
    placeholders = ",".join("?" * len(unique_nids))
    owner_rows = conn.execute(
        f"""
        SELECT id, device_id
        FROM notifications
        WHERE id IN ({placeholders}) AND deleted_at IS NULL
        """,
        unique_nids,
    ).fetchall()
    owner_by_nid = {row["id"]: row["device_id"] for row in owner_rows}

    received_at = now_utc()
    accepted = 0
    duplicates = 0
    rejected: list[EventRejectedItem] = []

    with transaction(conn):
        for idx, ev in enumerate(events):
            nid = str(ev.notification_id)
            did = str(ev.device_id)
            if owner_by_nid.get(nid) != did:
                rejected.append(EventRejectedItem(index=idx, reason="FOREIGN_NOTIFICATION"))
                continue

            meta_json = (
                json.dumps(ev.meta, ensure_ascii=False, separators=(",", ":"))
                if ev.meta is not None
                else None
            )
            cur = conn.execute(
                """
                INSERT INTO notification_events (
                    notification_id, device_id, event_type,
                    occurred_at, received_at, dedup_key, reason, meta
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (notification_id, device_id, event_type) DO NOTHING
                """,
                (
                    nid,
                    did,
                    ev.event_type,
                    ev.occurred_at,
                    received_at,
                    ev.dedup_key,
                    ev.reason,
                    meta_json,
                ),
            )
            if cur.rowcount == 1:
                accepted += 1
            else:
                duplicates += 1

    logger.info(
        "events ingested batch=%d accepted=%d duplicates=%d rejected=%d",
        len(events),
        accepted,
        duplicates,
        len(rejected),
    )
    return EventBatchResponse(
        accepted=accepted,
        duplicates=duplicates,
        rejected=rejected,
    )


@router.get("/notifications/{notification_id}/events", response_model=NotificationEventsResponse)
def get_notification_events(
    notification_id: UUID,
    conn: Any = Depends(get_db),
) -> NotificationEventsResponse:
    jid = str(notification_id)
    notif = conn.execute(
        "SELECT id FROM notifications WHERE id = ? AND deleted_at IS NULL",
        (jid,),
    ).fetchone()
    if notif is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy thông báo")

    rows = conn.execute(
        """
        SELECT event_type, occurred_at, received_at, reason, meta
        FROM notification_events
        WHERE notification_id = ?
        ORDER BY occurred_at ASC, id ASC
        """,
        (jid,),
    ).fetchall()

    items = [
        NotificationEventItemResponse(
            event_type=row["event_type"],
            occurred_at=row["occurred_at"],
            received_at=row["received_at"],
            reason=row["reason"],
            meta=_parse_meta(row["meta"]),
        )
        for row in rows
    ]
    return NotificationEventsResponse(notification_id=jid, events=items)
