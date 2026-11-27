"""Máy trạng thái thông báo và kiểm soát chuyển trạng thái nguyên tử (spec §5.3, §6.2)."""

from collections.abc import Sequence
from typing import Any

from app.db import now_utc

VALID_STATUSES: tuple[str, ...] = (
    "CREATED",
    "QUEUED",
    "PROCESSING",
    "RETRY_WAIT",
    "ACCEPTED_BY_FCM",
    "FAILED",
    "UNKNOWN",
)

VALID_ERROR_CODES: tuple[str, ...] = (
    "RETRIES_EXHAUSTED",
    "PERMANENT_ERROR",
    "RATE_LIMITED",
    "UNRECOGNIZED_ERROR",
    "ENQUEUE_FAILED",
    "JOB_LOST",
)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"QUEUED", "FAILED", "UNKNOWN", "PROCESSING"}),
    "QUEUED": frozenset({"PROCESSING"}),
    "UNKNOWN": frozenset({"PROCESSING", "QUEUED", "FAILED"}),
    "RETRY_WAIT": frozenset({"PROCESSING", "FAILED"}),
    "PROCESSING": frozenset({"ACCEPTED_BY_FCM", "RETRY_WAIT", "FAILED"}),
    "ACCEPTED_BY_FCM": frozenset(),
    "FAILED": frozenset(),
}

_FIRST_TRY_STATES = frozenset({"CREATED", "QUEUED", "UNKNOWN"})
_UPDATABLE_FIELDS = frozenset(
    {"next_retry_at", "error_code", "error", "accepted_at", "attempt_count"}
)


def transition(
    conn: Any,
    jid: str,
    from_states: Sequence[str],
    to_state: str,
    expect_attempt_count: int | None = None,
    **fields: Any,
) -> bool:
    """Chuyển trạng thái notification có kiểm tra trạng thái cũ và rowcount (CAS)."""
    if to_state not in VALID_STATUSES:
        raise ValueError(f"Trạng thái đích không hợp lệ: {to_state}")

    unknown_fields = set(fields) - _UPDATABLE_FIELDS
    if unknown_fields:
        raise ValueError(f"Trường cập nhật không hợp lệ: {sorted(unknown_fields)}")

    if to_state != "RETRY_WAIT":
        if fields.get("next_retry_at") is not None:
            raise ValueError("next_retry_at chỉ được phép đặt khi ở trạng thái RETRY_WAIT")
        fields["next_retry_at"] = None

    if to_state != "FAILED":
        if fields.get("error_code") is not None or fields.get("error") is not None:
            raise ValueError("error_code/error chỉ được phép đặt khi ở trạng thái FAILED")
        fields["error_code"] = None
        fields["error"] = None
    elif fields.get("error_code") is not None and fields["error_code"] not in VALID_ERROR_CODES:
        raise ValueError(f"error_code không hợp lệ: {fields['error_code']}")

    deduped_from = list(dict.fromkeys(from_states))
    allowed_from = [
        state for state in deduped_from if to_state in ALLOWED_TRANSITIONS.get(state, ())
    ]
    if not allowed_from:
        return False

    if to_state == "PROCESSING" and expect_attempt_count is not None and expect_attempt_count != 0:
        allowed_from = [s for s in allowed_from if s not in _FIRST_TRY_STATES]
        if not allowed_from:
            return False

    set_parts = ["status = ?", "updated_at = ?"] + [f"{col} = ?" for col in fields]
    args: list[Any] = [to_state, now_utc(), *fields.values(), jid]

    if to_state == "PROCESSING" and expect_attempt_count is None:
        first_try = [s for s in allowed_from if s in _FIRST_TRY_STATES]
        retry_only = [s for s in allowed_from if s not in _FIRST_TRY_STATES]
        clauses: list[str] = []
        if first_try:
            placeholders = ",".join("?" * len(first_try))
            clauses.append(f"(status IN ({placeholders}) AND attempt_count = 0)")
            args.extend(first_try)
        if retry_only:
            placeholders = ",".join("?" * len(retry_only))
            clauses.append(f"status IN ({placeholders})")
            args.extend(retry_only)
        status_where = f"({' OR '.join(clauses)})"
    else:
        placeholders = ",".join("?" * len(allowed_from))
        status_where = f"status IN ({placeholders})"
        args.extend(allowed_from)
        if expect_attempt_count is not None:
            status_where += " AND attempt_count = ?"
            args.append(expect_attempt_count)

    sql = f"UPDATE notifications SET {', '.join(set_parts)} WHERE id = ? AND {status_where}"
    cur = conn.execute(sql, args)
    if cur.rowcount != 1:
        return False

    # Tự động đưa thông báo thất bại vào hàng đợi lỗi dead_letters (DLQ).
    if to_state == "FAILED":
        from app.dlq import record_dead_letter

        record_dead_letter(conn, jid)

    return True


def set_next_retry_at(conn: Any, jid: str, next_retry_at: str) -> bool:
    """Đặt next_retry_at khi bản ghi đang ở RETRY_WAIT (spec §5.3)."""
    cur = conn.execute(
        "UPDATE notifications SET next_retry_at = ?, updated_at = ? "
        "WHERE id = ? AND status = 'RETRY_WAIT'",
        (next_retry_at, now_utc(), jid),
    )
    return cur.rowcount == 1


def clear_next_retry_at(conn: Any, jid: str) -> bool:
    """Xóa next_retry_at khi bắt đầu attempt mới hoặc kết thúc (spec §5.3)."""
    cur = conn.execute(
        "UPDATE notifications SET next_retry_at = NULL, updated_at = ? WHERE id = ?",
        (now_utc(), jid),
    )
    return cur.rowcount == 1
