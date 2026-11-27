"""Xác thực Multi-Producer qua X-API-Key khi AUTH_MODE=on (US1)."""

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from fastapi import Depends, Header, HTTPException

from app.config import get_settings
from app.db import get_db

ALL_PRIORITIES: frozenset[str] = frozenset({"high", "default", "bulk"})


@dataclass(frozen=True)
class ApiClient:
    service_id: str
    name: str
    allowed_priorities: frozenset[str]


ANONYMOUS_CLIENT = ApiClient(
    service_id="anonymous",
    name="Anonymous",
    allowed_priorities=ALL_PRIORITIES,
)


def hash_api_key(raw_key: str) -> str:
    """Băm X-API-Key bằng SHA-256 hex; không lưu hoặc log key thô."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def parse_allowed_priorities(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset({"default", "bulk"})
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            valid = {str(p).strip().lower() for p in parsed if str(p).strip().lower() in ALL_PRIORITIES}
            return frozenset(valid)
    except (ValueError, TypeError):
        pass
    return frozenset()


def resolve_api_client(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    conn: Any = Depends(get_db),
) -> ApiClient:
    """Dependency xác định caller service: trả anonymous khi AUTH_MODE=off, kiểm tra X-API-Key khi on."""
    settings = get_settings()
    if settings.auth_mode != "on":
        return ANONYMOUS_CLIENT

    key = (x_api_key or "").strip()
    if not key:
        raise HTTPException(status_code=401, detail="Thiếu header X-API-Key")

    key_hash = hash_api_key(key)
    row = conn.execute(
        """
        SELECT service_id, name, allowed_priorities, is_active
        FROM api_clients
        WHERE key_hash = ?
        """,
        (key_hash,),
    ).fetchone()

    if row is None or not bool(row["is_active"]):
        raise HTTPException(
            status_code=401,
            detail="X-API-Key không hợp lệ hoặc đã bị vô hiệu hóa",
        )

    allowed = parse_allowed_priorities(row["allowed_priorities"])
    return ApiClient(
        service_id=row["service_id"],
        name=row["name"],
        allowed_priorities=allowed,
    )


def check_priority_allowed(client: ApiClient, priority: str) -> None:
    """Kiểm tra service có được phép sử dụng priority này khi AUTH_MODE=on hay không."""
    if get_settings().auth_mode != "on":
        return
    if priority not in client.allowed_priorities:
        raise HTTPException(
            status_code=403,
            detail=f"Service '{client.service_id}' không có quyền gửi với priority='{priority}'",
        )
