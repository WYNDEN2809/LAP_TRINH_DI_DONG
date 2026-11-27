"""Pydantic request/response models cho Notifi API."""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

NotificationMode = Literal["NORMAL", "FAIL_FIRST_TWO", "ALWAYS_FAIL"]
NotificationPriority = Literal["high", "default", "bulk"]
NotificationStatus = Literal[
    "CREATED",
    "QUEUED",
    "PROCESSING",
    "RETRY_WAIT",
    "ACCEPTED_BY_FCM",
    "FAILED",
    "UNKNOWN",
]
AttemptResult = Literal["ACCEPTED", "FAILED_TEMP", "FAILED_PERMANENT", "SKIPPED_DELETED"]
ErrorSource = Literal["MOCK", "FCM", "INTERNAL", "DEVICE"]
ErrorCode = Literal[
    "RETRIES_EXHAUSTED",
    "PERMANENT_ERROR",
    "RATE_LIMITED",
    "UNRECOGNIZED_ERROR",
    "ENQUEUE_FAILED",
    "JOB_LOST",
]
NotificationEventType = Literal[
    "DELIVERED",
    "DISPLAYED",
    "DISPLAY_BLOCKED",
    "OPENED",
    "DISMISSED",
]
DeadLetterStatus = Literal["PENDING", "REPLAYED", "DISCARDED"]


def _validate_title_code_points(value: str) -> str:
    stripped_len = len(value.strip())
    if stripped_len < 1 or stripped_len > 100:
        raise ValueError("Tiêu đề phải từ 1 đến 100 ký tự sau khi bỏ khoảng trắng hai đầu")
    return value


def _validate_body_code_points(value: str) -> str:
    stripped_len = len(value.strip())
    if stripped_len < 1 or stripped_len > 500:
        raise ValueError("Nội dung phải từ 1 đến 500 ký tự sau khi bỏ khoảng trắng hai đầu")
    return value


class DeviceRegisterRequest(BaseModel):
    installation_id: UUID
    fcm_token: str = Field(..., min_length=1, max_length=4096)

    @field_validator("fcm_token")
    @classmethod
    def validate_token_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("fcm_token không được chỉ chứa khoảng trắng")
        return value


class DeviceResponse(BaseModel):
    id: str
    is_active: bool
    updated_at: str


class NotificationCreateRequest(BaseModel):
    device_id: UUID
    title: str
    body: str
    mode: NotificationMode
    priority: NotificationPriority = "default"
    channel_id: str | None = Field(default=None, max_length=64)

    @field_validator("title")
    @classmethod
    def validate_title_length(cls, value: str) -> str:
        # Đếm theo Unicode code point sau trim; giữ nguyên giá trị gốc khi lưu (spec §4, §7.4).
        return _validate_title_code_points(value)

    @field_validator("body")
    @classmethod
    def validate_body_length(cls, value: str) -> str:
        return _validate_body_code_points(value)


class NotificationCreateResponse(BaseModel):
    id: str
    status: NotificationStatus
    created_at: str


class NotificationItemResponse(BaseModel):
    id: str
    title: str
    body: str
    mode: NotificationMode
    status: NotificationStatus
    priority: NotificationPriority = "default"
    channel_id: str | None = None
    retried_from_id: str | None = None
    source_service: str = "anonymous"
    attempt_count: int
    next_retry_at: str | None
    error_code: ErrorCode | None
    error: str | None
    created_at: str
    updated_at: str
    accepted_at: str | None


class NotificationListResponse(BaseModel):
    items: list[NotificationItemResponse]
    next_cursor: str | None = None


class AttemptResponse(BaseModel):
    number: int
    started_at: str
    finished_at: str | None
    result: AttemptResult | None
    error_source: ErrorSource | None
    error_message: str | None


class NotificationDetailResponse(NotificationItemResponse):
    attempts: list[AttemptResponse]


class NotificationDeleteResponse(BaseModel):
    deleted: bool
    id: str


class NotificationDeleteAllResponse(BaseModel):
    deleted_count: int


class EventItemRequest(BaseModel):
    notification_id: UUID
    device_id: UUID
    event_type: NotificationEventType
    occurred_at: str = Field(..., min_length=1, max_length=64)
    dedup_key: str = Field(..., min_length=1, max_length=128)
    reason: str | None = Field(default=None, max_length=128)
    meta: dict[str, Any] | None = None

    @field_validator("occurred_at")
    @classmethod
    def validate_occurred_at_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("occurred_at không được rỗng")
        return cleaned

    @field_validator("dedup_key")
    @classmethod
    def validate_dedup_key_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("dedup_key không được rỗng")
        return cleaned


class EventBatchRequest(BaseModel):
    events: list[EventItemRequest]


class EventRejectedItem(BaseModel):
    index: int
    reason: str


class EventBatchResponse(BaseModel):
    accepted: int
    duplicates: int
    rejected: list[EventRejectedItem]


class NotificationEventItemResponse(BaseModel):
    event_type: NotificationEventType
    occurred_at: str
    received_at: str
    reason: str | None = None
    meta: dict[str, Any] | None = None


class NotificationEventsResponse(BaseModel):
    notification_id: str
    events: list[NotificationEventItemResponse]


class NotificationRetryRequest(BaseModel):
    mode: NotificationMode = "NORMAL"
    priority: NotificationPriority | None = None


class NotificationRetryResponse(BaseModel):
    id: str
    retried_from_id: str
    status: NotificationStatus
    created_at: str


class DeadLetterItemResponse(BaseModel):
    id: str
    notification_id: str
    device_id: str
    device_is_active: bool
    title: str
    body: str
    priority: NotificationPriority = "default"
    channel_id: str | None = None
    source_service: str = "anonymous"
    error_code: str | None = None
    error: str | None = None
    attempt_count: int
    status: DeadLetterStatus
    replay_count: int
    last_replayed_notification_id: str | None = None
    last_replayed_at: str | None = None
    created_at: str
    updated_at: str


class DeadLetterListResponse(BaseModel):
    items: list[DeadLetterItemResponse]
    pending_count: int


class DlqReplayRequest(BaseModel):
    notification_ids: list[UUID] | None = None
    device_id: UUID | None = None
    mode: NotificationMode = "NORMAL"
    include_permanent: bool = False
    limit: int = Field(default=50, ge=1, le=200)


class DlqReplayItemResponse(BaseModel):
    original_notification_id: str
    new_notification_id: str
    status: NotificationStatus


class DlqSkippedItemResponse(BaseModel):
    notification_id: str
    reason: str


class DlqReplayResponse(BaseModel):
    replayed_count: int
    skipped_count: int
    replayed: list[DlqReplayItemResponse]
    skipped: list[DlqSkippedItemResponse]


class DlqDiscardResponse(BaseModel):
    notification_id: str
    status: DeadLetterStatus


class OpsHealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    db: Literal["ok", "down"]
    redis: Literal["ok", "down"]
    db_backend: Literal["postgres", "sqlite"]
    sweeper_last_run: str | None = None
