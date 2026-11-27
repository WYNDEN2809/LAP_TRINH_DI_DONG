"""Gọi Firebase Cloud Messaging qua Firebase Admin SDK và phân loại lỗi (spec §8, §9.2, §12.4)."""

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
from pathlib import Path
import socket
import threading
from typing import Any, Literal

import firebase_admin
from firebase_admin import credentials, exceptions, messaging

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

try:
    from google.auth import exceptions as google_auth_exceptions
except ImportError:  # pragma: no cover
    google_auth_exceptions = None  # type: ignore[assignment]

from app.config import get_settings

_firebase_lock = threading.Lock()

ErrorCategory = Literal["RETRY_SHORT", "RATE_LIMITED", "PERMANENT", "UNRECOGNIZED"]
AttemptResult = Literal["FAILED_TEMP", "FAILED_PERMANENT"]
ErrorSource = Literal["MOCK", "FCM", "INTERNAL"]


class MockTemporaryError(Exception):
    """Lỗi tạm thời giả lập cho chế độ demo FAIL_FIRST_TWO và ALWAYS_FAIL (không thuộc lỗi FCM)."""


class FcmTemporaryError(Exception):
    """Bọc lỗi tạm thời FCM sau khi đã loại bỏ dữ liệu nhạy cảm trước khi ném lại cho RQ."""


@dataclass(frozen=True)
class FcmOutcome:
    category: ErrorCategory
    retryable: bool
    attempt_result: AttemptResult
    error_source: ErrorSource
    error_code: str | None
    error_message: str
    deactivate_device: bool = False
    retry_after_seconds: int | None = None


def sanitize_error_message(exc: Exception, secret: str | None = None) -> str:
    """Định dạng '{ClassName}: {message}', ẩn bí mật và giới hạn độ dài."""
    raw_msg = str(exc).strip()
    msg = f"{type(exc).__name__}: {raw_msg}" if raw_msg else type(exc).__name__
    if secret:
        msg = msg.replace(secret, "[redacted]")
    return msg[:500]


def _iter_exception_chain(exc: Exception):
    """Duyệt exc và cause/__cause__ có chống lặp vòng."""
    seen: set[int] = set()
    stack: list[Any] = [exc]
    while stack:
        cur = stack.pop(0)
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        yield cur
        for attr in ("cause", "__cause__"):
            nxt = getattr(cur, attr, None)
            if nxt is not None and id(nxt) not in seen:
                stack.append(nxt)


def _get_header_case_insensitive(headers: Any, target_name: str) -> str | None:
    if headers is None:
        return None
    target_lower = target_name.lower()
    if hasattr(headers, "items"):
        for key, val in headers.items():
            if str(key).lower() == target_lower:
                text = str(val).strip()
                return text if text else None
    elif hasattr(headers, "get"):
        for candidate in (target_name, target_lower, target_name.title()):
            val = headers.get(candidate)
            if val is not None:
                text = str(val).strip()
                if text:
                    return text
    return None


def _parse_retry_after_seconds(raw_value: str) -> int | None:
    try:
        return max(0, int(raw_value))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw_value)
    except (TypeError, ValueError, OverflowError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = (dt - datetime.now(timezone.utc)).total_seconds()
    return max(0, math.ceil(delta))


def _extract_retry_after(exc: Exception) -> tuple[bool, int | None, str | None]:
    for item in _iter_exception_chain(exc):
        for resp_attr in ("http_response", "response"):
            resp = getattr(item, resp_attr, None)
            if resp is None:
                continue
            raw = _get_header_case_insensitive(getattr(resp, "headers", None), "Retry-After")
            if raw is not None:
                return True, _parse_retry_after_seconds(raw), raw
    return False, None, None


def _has_status_429(exc: Exception) -> bool:
    for item in _iter_exception_chain(exc):
        for resp_attr in ("http_response", "response"):
            resp = getattr(item, resp_attr, None)
            if resp is not None and getattr(resp, "status_code", None) == 429:
                return True
    return False


def _is_direct_transient_transport_error(exc: Any) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError, socket.gaierror, socket.herror)):
        return True
    if httpx is not None and isinstance(
        exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
    ):
        return True
    if requests is not None and isinstance(
        exc,
        (
            requests.exceptions.Timeout,
            requests.exceptions.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ),
    ):
        return True
    if google_auth_exceptions is not None:
        if isinstance(exc, google_auth_exceptions.TransportError):
            return True
        if isinstance(exc, google_auth_exceptions.RefreshError) and getattr(
            exc, "retryable", False
        ):
            return True
    return False


def _is_transient_fcm_error(exc: Exception) -> bool:
    if isinstance(
        exc,
        (
            exceptions.UnavailableError,
            exceptions.InternalError,
            exceptions.DeadlineExceededError,
        ),
    ):
        return True
    if _is_direct_transient_transport_error(exc):
        return True
    # Chỉ kiểm tra cause nếu là FirebaseError dạng UnknownError / lỗi chưa rõ không kèm http_response.
    if isinstance(exc, exceptions.FirebaseError) and getattr(exc, "http_response", None) is None:
        cause = getattr(exc, "cause", None) or getattr(exc, "__cause__", None)
        if cause is not None:
            for item in _iter_exception_chain(cause):
                if _is_direct_transient_transport_error(item):
                    return True
    return False


_OPTIONAL_APNS_CLASSES = tuple(
    cls
    for cls in (
        getattr(messaging, "InvalidApnsCredentialError", None),
        getattr(exceptions, "InvalidApnsCredentialError", None),
    )
    if cls is not None
)

_UNRECOGNIZED_FIREBASE_CLASSES = (
    messaging.ThirdPartyAuthError,
    *_OPTIONAL_APNS_CLASSES,
    exceptions.UnauthenticatedError,
    exceptions.PermissionDeniedError,
    exceptions.FailedPreconditionError,
    exceptions.AlreadyExistsError,
    exceptions.OutOfRangeError,
    exceptions.AbortedError,
    exceptions.DataLossError,
    exceptions.CancelledError,
    exceptions.NotFoundError,
)


def classify_fcm_error(exc: Exception, secret: str | None = None) -> FcmOutcome:
    """Phân loại lỗi khi gửi FCM theo spec §9.2."""
    base_msg = sanitize_error_message(exc, secret)

    if isinstance(exc, MockTemporaryError):
        return FcmOutcome(
            category="RETRY_SHORT",
            retryable=True,
            attempt_result="FAILED_TEMP",
            error_source="MOCK",
            error_code=None,
            error_message=base_msg,
        )

    has_retry_after, retry_after_sec, retry_after_raw = _extract_retry_after(exc)
    if has_retry_after:
        prefix = (
            f"retry_after={retry_after_sec}s"
            if retry_after_sec is not None
            else f"retry_after={retry_after_raw}"
        )
        return FcmOutcome(
            category="RATE_LIMITED",
            retryable=False,
            attempt_result="FAILED_PERMANENT",
            error_source="FCM",
            error_code="RATE_LIMITED",
            error_message=f"{prefix}; {base_msg}"[:500],
            retry_after_seconds=retry_after_sec,
        )

    if isinstance(exc, (messaging.QuotaExceededError, exceptions.ResourceExhaustedError)) or _has_status_429(exc):
        return FcmOutcome(
            category="RATE_LIMITED",
            retryable=False,
            attempt_result="FAILED_PERMANENT",
            error_source="FCM",
            error_code="RATE_LIMITED",
            error_message=base_msg,
        )

    if isinstance(exc, messaging.UnregisteredError):
        return FcmOutcome(
            category="PERMANENT",
            retryable=False,
            attempt_result="FAILED_PERMANENT",
            error_source="FCM",
            error_code="PERMANENT_ERROR",
            error_message=base_msg,
            deactivate_device=True,
        )

    if isinstance(exc, (messaging.SenderIdMismatchError, exceptions.InvalidArgumentError)):
        return FcmOutcome(
            category="PERMANENT",
            retryable=False,
            attempt_result="FAILED_PERMANENT",
            error_source="FCM",
            error_code="PERMANENT_ERROR",
            error_message=base_msg,
        )

    if isinstance(exc, (ValueError, *_UNRECOGNIZED_FIREBASE_CLASSES)):
        return FcmOutcome(
            category="UNRECOGNIZED",
            retryable=False,
            attempt_result="FAILED_PERMANENT",
            error_source="FCM",
            error_code="UNRECOGNIZED_ERROR",
            error_message=base_msg,
        )

    if _is_transient_fcm_error(exc):
        return FcmOutcome(
            category="RETRY_SHORT",
            retryable=True,
            attempt_result="FAILED_TEMP",
            error_source="FCM",
            error_code=None,
            error_message=base_msg,
        )

    return FcmOutcome(
        category="UNRECOGNIZED",
        retryable=False,
        attempt_result="FAILED_PERMANENT",
        error_source="FCM",
        error_code="UNRECOGNIZED_ERROR",
        error_message=base_msg,
    )


def get_firebase_app() -> firebase_admin.App:
    """Khởi tạo Firebase App một lần dùng service account ngoài repo."""
    with _firebase_lock:
        try:
            return firebase_admin.get_app()
        except ValueError:
            settings = get_settings()
            cred_path = settings.fcm_credentials_path
            if not cred_path:
                raise ValueError("Chưa cấu hình FCM_CREDENTIALS_PATH / GOOGLE_APPLICATION_CREDENTIALS")
            if not Path(cred_path).is_file():
                raise ValueError(f"Không tìm thấy tệp credential Firebase tại {cred_path}")

            cred = credentials.Certificate(cred_path)
            return firebase_admin.initialize_app(
                cred,
                options={"httpTimeout": settings.fcm_call_timeout},
            )


def send_fcm_message(
    fcm_token: str,
    title: str,
    body: str,
    job_id: str,
    channel_id: str | None = None,
) -> str:
    """Gửi data-only push tới FCM (spec §12.4) để onMessageReceived xử lý cả foreground & background."""
    app = get_firebase_app()
    data_payload = {
        "job_id": job_id,
        "title": title,
        "body": body,
    }
    if channel_id:
        data_payload["channel_id"] = channel_id
    message = messaging.Message(
        data=data_payload,
        token=fcm_token,
        android=messaging.AndroidConfig(priority="high"),
    )
    return messaging.send(message, app=app)
