"""Cơ chế chống gửi trùng Idempotency-Key với SHA-256 request_hash và TTL 24h (US1)."""

from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from fastapi import HTTPException

from app.config import get_settings
from app.db import now_utc, utc_after

MAX_IDEMPOTENCY_KEY_LEN = 128


def normalize_idempotency_key(raw_key: str | None) -> str | None:
    """Chuẩn hóa và kiểm tra độ dài header Idempotency-Key (tối đa 128 ký tự)."""
    if raw_key is None:
        return None
    key = raw_key.strip()
    if not key:
        return None
    if len(key) > MAX_IDEMPOTENCY_KEY_LEN:
        raise HTTPException(
            status_code=422,
            detail=f"Idempotency-Key tối đa {MAX_IDEMPOTENCY_KEY_LEN} ký tự",
        )
    return key


def compute_request_hash(payload: dict[str, Any]) -> str:
    """Sinh SHA-256 từ JSON chuẩn hóa (sorted keys, không thừa khoảng trắng)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_utc(ts: str) -> datetime:
    normalized = ts.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_expired(expires_at: str, current_utc: str) -> bool:
    try:
        return _parse_utc(expires_at) <= _parse_utc(current_utc)
    except ValueError:
        return expires_at <= current_utc


def lookup_idempotency_key(
    conn: Any,
    service_id: str,
    endpoint: str,
    idem_key: str,
    request_hash: str,
) -> str | None:
    """Kiểm tra key đã tồn tại trong TTL hay chưa.

    - Chưa có hoặc đã hết hạn (xóa luôn bản ghi hết hạn) -> trả None.
    - Còn hạn & khớp request_hash -> trả resource_id đã lưu.
    - Còn hạn & khác request_hash -> raise HTTP 409 Conflict.
    """
    row = conn.execute(
        """
        SELECT request_hash, resource_id, expires_at
        FROM idempotency_keys
        WHERE service_id = ? AND endpoint = ? AND idem_key = ?
        """,
        (service_id, endpoint, idem_key),
    ).fetchone()
    if row is None:
        return None

    if _is_expired(str(row["expires_at"]), now_utc()):
        conn.execute(
            """
            DELETE FROM idempotency_keys
            WHERE service_id = ? AND endpoint = ? AND idem_key = ?
            """,
            (service_id, endpoint, idem_key),
        )
        return None

    if row["request_hash"] != request_hash:
        raise HTTPException(
            status_code=409,
            detail="Idempotency-Key đã dùng cho payload khác",
        )

    return str(row["resource_id"])


def save_idempotency_key(
    conn: Any,
    service_id: str,
    endpoint: str,
    idem_key: str,
    request_hash: str,
    resource_id: str,
) -> bool:
    """Lưu bản ghi idempotency với TTL cấu hình (mặc định 24h). Trả False nếu đua tranh khóa."""
    settings = get_settings()
    created_at = now_utc()
    expires_at = utc_after(settings.idempotency_ttl_hours * 3600)
    cur = conn.execute(
        """
        INSERT INTO idempotency_keys (
            service_id, endpoint, idem_key, request_hash, resource_id, created_at, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (service_id, endpoint, idem_key) DO NOTHING
        """,
        (service_id, endpoint, idem_key, request_hash, resource_id, created_at, expires_at),
    )
    return cur.rowcount == 1
