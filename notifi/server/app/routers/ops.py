"""Router vận hành /ops/health kiểm tra DB, Redis và sweeper (US6 cơ bản)."""

import logging
from typing import Literal

from fastapi import APIRouter

from app.config import get_settings
from app.db import get_connection
from app.models import OpsHealthResponse
from app.queue import get_redis_connection

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ops", tags=["ops"])


@router.get("/health", response_model=OpsHealthResponse)
def ops_health() -> OpsHealthResponse:
    settings = get_settings()
    db_status: Literal["ok", "down"] = "down"
    redis_status: Literal["ok", "down"] = "down"
    sweeper_last_run: str | None = None

    try:
        conn = get_connection()
        try:
            conn.execute("SELECT 1").fetchone()
            db_status = "ok"
            row = conn.execute(
                "SELECT finished_at FROM sweeper_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if row is not None:
                sweeper_last_run = row["finished_at"]
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("ops_health db check failed: %s", type(exc).__name__)

    try:
        rconn = get_redis_connection(timeout=2.0)
        if rconn.ping():
            redis_status = "ok"
    except Exception as exc:
        logger.warning("ops_health redis check failed: %s", type(exc).__name__)

    overall: Literal["ok", "degraded"] = (
        "ok" if db_status == "ok" and redis_status == "ok" else "degraded"
    )
    return OpsHealthResponse(
        status=overall,
        db=db_status,
        redis=redis_status,
        db_backend=settings.db_backend,
        sweeper_last_run=sweeper_last_run,
    )
