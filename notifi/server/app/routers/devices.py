"""Router cho /devices (spec §7.2, §7.3)."""

import logging
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.db import get_db, now_utc, transaction
from app.models import DeviceRegisterRequest, DeviceResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/devices", tags=["devices"])


@router.post("/register", response_model=DeviceResponse)
def register_device(
    payload: DeviceRegisterRequest,
    conn: Any = Depends(get_db),
) -> DeviceResponse:
    installation_id = str(payload.installation_id)
    now = now_utc()
    new_id = str(uuid4())

    with transaction(conn):
        existing = conn.execute(
            "SELECT id, fcm_token, is_active FROM devices WHERE installation_id = ?",
            (installation_id,),
        ).fetchone()

        conn.execute(
            """
            INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at)
            VALUES (?, ?, ?, TRUE, ?)
            ON CONFLICT(installation_id) DO UPDATE SET
                fcm_token = excluded.fcm_token,
                is_active = TRUE,
                updated_at = excluded.updated_at
            """,
            (new_id, installation_id, payload.fcm_token, now),
        )

        row = conn.execute(
            "SELECT id, is_active, updated_at FROM devices WHERE installation_id = ?",
            (installation_id,),
        ).fetchone()

        if existing is not None and (
            existing["fcm_token"] != payload.fcm_token or not existing["is_active"]
        ):
            logger.info("device reactivated device_id=%s", row["id"])

    return DeviceResponse(
        id=row["id"],
        is_active=bool(row["is_active"]),
        updated_at=row["updated_at"],
    )


@router.get("/{device_id}", response_model=DeviceResponse)
def get_device(
    device_id: UUID,
    conn: Any = Depends(get_db),
) -> DeviceResponse:
    row = conn.execute(
        "SELECT id, is_active, updated_at FROM devices WHERE id = ?",
        (str(device_id),),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị")

    return DeviceResponse(
        id=row["id"],
        is_active=bool(row["is_active"]),
        updated_at=row["updated_at"],
    )
