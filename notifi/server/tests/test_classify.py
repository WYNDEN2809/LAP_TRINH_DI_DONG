from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import socket
from types import SimpleNamespace
import unittest

from firebase_admin import exceptions, messaging
import httpx
from google.auth import exceptions as google_auth_exceptions

from app.fcm import MockTemporaryError, classify_fcm_error


def _fake_response(status_code: int = 503, headers: dict[str, str] | None = None):
    return SimpleNamespace(status_code=status_code, headers=headers or {})


class TestClassifyFcmError(unittest.TestCase):
    def test_mock_temporary_error(self) -> None:
        outcome = classify_fcm_error(MockTemporaryError("Mock temporary failure"))
        self.assertEqual(outcome.category, "RETRY_SHORT")
        self.assertTrue(outcome.retryable)
        self.assertEqual(outcome.attempt_result, "FAILED_TEMP")
        self.assertEqual(outcome.error_source, "MOCK")
        self.assertIsNone(outcome.error_code)
        self.assertFalse(outcome.deactivate_device)

    def test_retry_short_firebase_transient_errors(self) -> None:
        for exc in (
            exceptions.UnavailableError("FCM unavailable"),
            exceptions.InternalError("FCM internal error"),
            exceptions.DeadlineExceededError("FCM deadline exceeded"),
        ):
            outcome = classify_fcm_error(exc)
            self.assertEqual(outcome.category, "RETRY_SHORT", msg=type(exc).__name__)
            self.assertTrue(outcome.retryable)
            self.assertEqual(outcome.attempt_result, "FAILED_TEMP")
            self.assertEqual(outcome.error_source, "FCM")
            self.assertIsNone(outcome.error_code)
            self.assertFalse(outcome.deactivate_device)

    def test_retry_short_network_and_timeout_errors(self) -> None:
        cases: list[Exception] = [
            TimeoutError("socket timed out"),
            ConnectionError("connection dropped"),
            socket.gaierror(-2, "Name or service not known"),
            httpx.ReadTimeout("read timeout"),
            httpx.ConnectTimeout("connect timeout"),
            httpx.ConnectError("connect failed"),
            httpx.RemoteProtocolError("peer closed connection"),
            google_auth_exceptions.TransportError("oauth transport error"),
            google_auth_exceptions.RefreshError("transient token refresh", retryable=True),
            exceptions.UnknownError(
                "wrapped transport timeout",
                cause=httpx.ReadTimeout("timed out"),
            ),
        ]
        try:
            import requests

            cases.extend(
                [
                    requests.exceptions.Timeout("requests timeout"),
                    requests.exceptions.ConnectionError("requests connection error"),
                ]
            )
        except ImportError:
            pass

        for exc in cases:
            outcome = classify_fcm_error(exc)
            self.assertEqual(outcome.category, "RETRY_SHORT", msg=repr(exc))
            self.assertTrue(outcome.retryable)
            self.assertEqual(outcome.attempt_result, "FAILED_TEMP")
            self.assertEqual(outcome.error_source, "FCM")
            self.assertIsNone(outcome.error_code)

    def test_rate_limited_by_exception_class(self) -> None:
        for exc in (
            messaging.QuotaExceededError("quota exceeded"),
            exceptions.ResourceExhaustedError("resource exhausted"),
        ):
            outcome = classify_fcm_error(exc)
            self.assertEqual(outcome.category, "RATE_LIMITED")
            self.assertFalse(outcome.retryable)
            self.assertEqual(outcome.attempt_result, "FAILED_PERMANENT")
            self.assertEqual(outcome.error_source, "FCM")
            self.assertEqual(outcome.error_code, "RATE_LIMITED")
            self.assertFalse(outcome.deactivate_device)

    def test_rate_limited_by_retry_after_header_overrides_unavailable_or_internal(self) -> None:
        exc_503 = exceptions.UnavailableError(
            "temporarily overloaded",
            http_response=_fake_response(503, {"Retry-After": "120"}),
        )
        outcome_503 = classify_fcm_error(exc_503)
        self.assertEqual(outcome_503.category, "RATE_LIMITED")
        self.assertFalse(outcome_503.retryable)
        self.assertEqual(outcome_503.error_code, "RATE_LIMITED")
        self.assertEqual(outcome_503.retry_after_seconds, 120)
        self.assertIn("retry_after=120s", outcome_503.error_message)

        exc_500 = exceptions.InternalError(
            "server busy",
            http_response=_fake_response(500, {"retry-after": "0"}),
        )
        outcome_500 = classify_fcm_error(exc_500)
        self.assertEqual(outcome_500.category, "RATE_LIMITED")
        self.assertEqual(outcome_500.retry_after_seconds, 0)
        self.assertIn("retry_after=0s", outcome_500.error_message)

        future_dt = datetime.now(timezone.utc) + timedelta(seconds=45)
        exc_date = messaging.QuotaExceededError(
            "rate limited with date",
            http_response=_fake_response(429, {"Retry-After": format_datetime(future_dt, usegmt=True)}),
        )
        outcome_date = classify_fcm_error(exc_date)
        self.assertEqual(outcome_date.category, "RATE_LIMITED")
        self.assertIsNotNone(outcome_date.retry_after_seconds)
        self.assertGreaterEqual(outcome_date.retry_after_seconds, 1)
        self.assertIn("retry_after=", outcome_date.error_message)

        exc_429 = exceptions.UnknownError(
            "too many requests",
            http_response=_fake_response(429, {}),
        )
        self.assertEqual(classify_fcm_error(exc_429).category, "RATE_LIMITED")

    def test_permanent_errors_and_unregistered_deactivates_device(self) -> None:
        unregistered = classify_fcm_error(messaging.UnregisteredError("Requested entity was not found."))
        self.assertEqual(unregistered.category, "PERMANENT")
        self.assertFalse(unregistered.retryable)
        self.assertEqual(unregistered.attempt_result, "FAILED_PERMANENT")
        self.assertEqual(unregistered.error_code, "PERMANENT_ERROR")
        self.assertTrue(unregistered.deactivate_device)

        for exc in (
            messaging.SenderIdMismatchError("SenderId mismatch"),
            exceptions.InvalidArgumentError("Invalid registration token"),
        ):
            outcome = classify_fcm_error(exc)
            self.assertEqual(outcome.category, "PERMANENT", msg=type(exc).__name__)
            self.assertFalse(outcome.retryable)
            self.assertEqual(outcome.attempt_result, "FAILED_PERMANENT")
            self.assertEqual(outcome.error_code, "PERMANENT_ERROR")
            self.assertFalse(outcome.deactivate_device)

    def test_unrecognized_and_config_errors(self) -> None:
        for exc in (
            messaging.ThirdPartyAuthError("Invalid APNs cert"),
            ValueError("Chưa cấu hình FCM_CREDENTIALS_PATH"),
            google_auth_exceptions.RefreshError("invalid_grant", retryable=False),
            exceptions.PermissionDeniedError("forbidden"),
            RuntimeError("unexpected failure"),
        ):
            outcome = classify_fcm_error(exc)
            self.assertEqual(outcome.category, "UNRECOGNIZED", msg=repr(exc))
            self.assertFalse(outcome.retryable)
            self.assertEqual(outcome.attempt_result, "FAILED_PERMANENT")
            self.assertEqual(outcome.error_source, "FCM")
            self.assertEqual(outcome.error_code, "UNRECOGNIZED_ERROR")
            self.assertTrue(outcome.error_message.startswith(type(exc).__name__))
            self.assertFalse(outcome.deactivate_device)

    def test_secret_token_is_redacted(self) -> None:
        secret = "fcm_secret_token_abc123"
        outcome = classify_fcm_error(
            exceptions.InvalidArgumentError(f"Bad token {secret} in payload"),
            secret=secret,
        )
        self.assertNotIn(secret, outcome.error_message)
        self.assertIn("[redacted]", outcome.error_message)
