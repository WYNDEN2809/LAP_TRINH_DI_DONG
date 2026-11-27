import os
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from firebase_admin import exceptions, messaging

from app.config import get_settings
from app.db import get_connection, init_db, now_utc, transaction
from app.fcm import FcmTemporaryError, MockTemporaryError
from app.main import app
from app.worker import process_notification


class TestM3WorkerRetryAndErrorHandling(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "m3_test.db")
        self._old_db_env = os.environ.get("DATABASE_PATH")
        self._old_backend_env = os.environ.get("DB_BACKEND")
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["DB_BACKEND"] = "sqlite"
        get_settings.cache_clear()
        init_db(self.db_path)

        self.device_id = str(uuid4())
        self.secret_token = "SECRET_FCM_TOKEN_M3_TEST"
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, ?, 1, ?)",
                    (self.device_id, str(uuid4()), self.secret_token, now_utc()),
                )
        finally:
            conn.close()

        self.client = TestClient(app)

    def tearDown(self) -> None:
        if self._old_db_env is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = self._old_db_env
        if self._old_backend_env is None:
            os.environ.pop("DB_BACKEND", None)
        else:
            os.environ["DB_BACKEND"] = self._old_backend_env
        get_settings.cache_clear()
        self._tmpdir.cleanup()

    def _create_job(self, mode: str, title: str = "Demo M3", body: str = "Body M3") -> str:
        with patch("app.routers.notifications.enqueue_notification", return_value="mock-job"):
            resp = self.client.post(
                "/notifications",
                json={
                    "device_id": self.device_id,
                    "title": title,
                    "body": body,
                    "mode": mode,
                },
            )
        self.assertEqual(resp.status_code, 202)
        return resp.json()["id"]

    def test_fail_first_two_retries_then_real_fcm_succeeds(self) -> None:
        jid = self._create_job("FAIL_FIRST_TWO")

        # Attempt 1: MOCK temporary -> RETRY_WAIT (+5s) -> raises MockTemporaryError
        with patch("app.worker.send_fcm_message") as mock_fcm:
            with self.assertRaises(MockTemporaryError):
                process_notification(jid)
            mock_fcm.assert_not_called()

        d1 = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d1["status"], "RETRY_WAIT")
        self.assertEqual(d1["attempt_count"], 1)
        self.assertIsNotNone(d1["next_retry_at"])
        self.assertIsNone(d1["error_code"])
        self.assertIsNone(d1["error"])
        self.assertEqual(len(d1["attempts"]), 1)
        self.assertEqual(d1["attempts"][0]["result"], "FAILED_TEMP")
        self.assertEqual(d1["attempts"][0]["error_source"], "MOCK")

        # Attempt 2: MOCK temporary -> RETRY_WAIT (+10s) -> raises MockTemporaryError
        with patch("app.worker.send_fcm_message") as mock_fcm:
            with self.assertRaises(MockTemporaryError):
                process_notification(jid)
            mock_fcm.assert_not_called()

        d2 = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d2["status"], "RETRY_WAIT")
        self.assertEqual(d2["attempt_count"], 2)
        self.assertIsNotNone(d2["next_retry_at"])
        self.assertEqual(len(d2["attempts"]), 2)
        self.assertEqual(d2["attempts"][1]["number"], 2)
        self.assertEqual(d2["attempts"][1]["result"], "FAILED_TEMP")
        self.assertEqual(d2["attempts"][1]["error_source"], "MOCK")

        # Attempt 3: calls real FCM; verify attempt_count=3 and next_retry_at cleared while in flight (T36, T39)
        def fake_fcm_send(fcm_token: str, title: str, body: str, job_id: str) -> str:
            c2 = get_connection(self.db_path)
            try:
                row = c2.execute(
                    "SELECT status, attempt_count, next_retry_at, error_code, error "
                    "FROM notifications WHERE id = ?",
                    (jid,),
                ).fetchone()
                self.assertEqual(row["status"], "PROCESSING")
                self.assertEqual(row["attempt_count"], 3)
                self.assertIsNone(row["next_retry_at"])
                self.assertIsNone(row["error_code"])
                self.assertIsNone(row["error"])
                att3 = c2.execute(
                    "SELECT finished_at, result FROM attempts WHERE notification_id = ? AND number = 3",
                    (jid,),
                ).fetchone()
                self.assertIsNone(att3["finished_at"])
                self.assertIsNone(att3["result"])
            finally:
                c2.close()
            return "projects/test/messages/attempt3-ok"

        with patch("app.worker.send_fcm_message", side_effect=fake_fcm_send) as mock_fcm:
            process_notification(jid)
            mock_fcm.assert_called_once()

        d3 = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d3["status"], "ACCEPTED_BY_FCM")
        self.assertEqual(d3["attempt_count"], 3)
        self.assertIsNone(d3["next_retry_at"])
        self.assertIsNone(d3["error_code"])
        self.assertIsNone(d3["error"])
        self.assertIsNotNone(d3["accepted_at"])
        self.assertEqual(len(d3["attempts"]), 3)
        self.assertEqual([a["result"] for a in d3["attempts"]], ["FAILED_TEMP", "FAILED_TEMP", "ACCEPTED"])
        self.assertEqual([a["error_source"] for a in d3["attempts"]], ["MOCK", "MOCK", "FCM"])

    def test_fail_first_two_attempt3_real_temp_error_exhausts_retries(self) -> None:
        jid = self._create_job("FAIL_FIRST_TWO")
        for _ in range(2):
            with self.assertRaises(MockTemporaryError):
                process_notification(jid)

        with patch(
            "app.worker.send_fcm_message",
            side_effect=exceptions.UnavailableError("FCM down on 3rd attempt"),
        ):
            with self.assertRaises(exceptions.UnavailableError):
                process_notification(jid)

        d = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d["status"], "FAILED")
        self.assertEqual(d["attempt_count"], 3)
        self.assertIsNone(d["next_retry_at"])
        self.assertEqual(d["error_code"], "RETRIES_EXHAUSTED")
        self.assertIn("UnavailableError", d["error"])
        self.assertEqual(d["attempts"][2]["result"], "FAILED_TEMP")
        self.assertEqual(d["attempts"][2]["error_source"], "FCM")

    def test_always_fail_stops_after_three_attempts(self) -> None:
        jid = self._create_job("ALWAYS_FAIL")

        with patch("app.worker.send_fcm_message") as mock_fcm:
            for _ in range(3):
                with self.assertRaises(MockTemporaryError):
                    process_notification(jid)
            mock_fcm.assert_not_called()

        d = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d["status"], "FAILED")
        self.assertEqual(d["attempt_count"], 3)
        self.assertIsNone(d["next_retry_at"])
        self.assertEqual(d["error_code"], "RETRIES_EXHAUSTED")
        self.assertIn("MockTemporaryError", d["error"])
        self.assertEqual(len(d["attempts"]), 3)
        self.assertTrue(all(a["result"] == "FAILED_TEMP" for a in d["attempts"]))
        self.assertTrue(all(a["error_source"] == "MOCK" for a in d["attempts"]))

        # Any extra call when already FAILED is a no-op
        process_notification(jid)
        d_after = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d_after["attempt_count"], 3)
        self.assertEqual(len(d_after["attempts"]), 3)

    def test_normal_transient_error_retries_then_succeeds(self) -> None:
        jid = self._create_job("NORMAL")

        # Simulate secret leaking in exception string -> worker must redact before re-raising to RQ
        with patch(
            "app.worker.send_fcm_message",
            side_effect=exceptions.UnavailableError(f"Transient failure for {self.secret_token}"),
        ):
            with self.assertRaises(FcmTemporaryError) as ctx:
                process_notification(jid)
            self.assertNotIn(self.secret_token, str(ctx.exception))

        d1 = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d1["status"], "RETRY_WAIT")
        self.assertEqual(d1["attempt_count"], 1)
        self.assertIsNotNone(d1["next_retry_at"])
        self.assertNotIn(self.secret_token, d1["attempts"][0]["error_message"])

        with patch("app.worker.send_fcm_message", return_value="msg-ok"):
            process_notification(jid)

        d2 = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(d2["status"], "ACCEPTED_BY_FCM")
        self.assertEqual(d2["attempt_count"], 2)
        self.assertIsNone(d2["next_retry_at"])

    def test_unregistered_error_fails_without_retry_and_deactivates_device(self) -> None:
        jid = self._create_job("NORMAL")

        with patch(
            "app.worker.send_fcm_message",
            side_effect=messaging.UnregisteredError("Requested entity was not found."),
        ):
            # Must return normally without raising so RQ does not retry
            process_notification(jid)

        detail_resp = self.client.get(f"/notifications/{jid}")
        self.assertEqual(detail_resp.status_code, 200)
        d = detail_resp.json()
        self.assertEqual(d["status"], "FAILED")
        self.assertEqual(d["attempt_count"], 1)
        self.assertIsNone(d["next_retry_at"])
        self.assertEqual(d["error_code"], "PERMANENT_ERROR")
        self.assertEqual(d["attempts"][0]["result"], "FAILED_PERMANENT")
        self.assertEqual(d["attempts"][0]["error_source"], "FCM")

        dev = self.client.get(f"/devices/{self.device_id}").json()
        self.assertFalse(dev["is_active"])

        # Subsequent POST /notifications returns 409 because device is now inactive
        post_again = self.client.post(
            "/notifications",
            json={
                "device_id": self.device_id,
                "title": "After unregister",
                "body": "Should 409",
                "mode": "NORMAL",
            },
        )
        self.assertEqual(post_again.status_code, 409)

    def test_rate_limited_schedules_retry_with_retry_after_then_fails_when_exhausted(self) -> None:
        jid_rate = self._create_job("NORMAL", title="Rate limited")
        with (
            patch(
                "app.worker.send_fcm_message",
                side_effect=exceptions.UnavailableError(
                    "overloaded",
                    http_response=SimpleNamespace(status_code=503, headers={"Retry-After": "90"}),
                ),
            ),
            patch("app.worker.schedule_retry_notification", return_value=f"{jid_rate}:retry:2") as mock_sched,
        ):
            # Lần 1 còn lượt -> chuyển RETRY_WAIT theo Retry-After=90s, không raise cho RQ
            process_notification(jid_rate)
            mock_sched.assert_called_once()
            self.assertEqual(mock_sched.call_args.kwargs["delay_seconds"], 90)
            self.assertEqual(mock_sched.call_args.kwargs["next_attempt"], 2)

        d_rate = self.client.get(f"/notifications/{jid_rate}").json()
        self.assertEqual(d_rate["status"], "RETRY_WAIT")
        self.assertEqual(d_rate["attempt_count"], 1)
        self.assertIsNotNone(d_rate["next_retry_at"])
        self.assertEqual(d_rate["attempts"][0]["result"], "FAILED_TEMP")
        self.assertIn("retry_after=90s", d_rate["attempts"][0]["error_message"])

        # Lần 2 vẫn bị rate limit -> tiếp tục RETRY_WAIT; lần 3 hết lượt -> FAILED (RATE_LIMITED)
        with (
            patch(
                "app.worker.send_fcm_message",
                side_effect=exceptions.UnavailableError(
                    "overloaded",
                    http_response=SimpleNamespace(status_code=503, headers={"Retry-After": "45"}),
                ),
            ),
            patch("app.worker.schedule_retry_notification", return_value=f"{jid_rate}:retry:3"),
        ):
            process_notification(jid_rate)
            process_notification(jid_rate)

        d_final = self.client.get(f"/notifications/{jid_rate}").json()
        self.assertEqual(d_final["status"], "FAILED")
        self.assertEqual(d_final["error_code"], "RATE_LIMITED")
        self.assertEqual(d_final["attempt_count"], 3)
        self.assertEqual(d_final["attempts"][2]["result"], "FAILED_PERMANENT")

        # Device remains active after RATE_LIMITED
        self.assertTrue(self.client.get(f"/devices/{self.device_id}").json()["is_active"])

    def test_unrecognized_returns_normally_without_retry(self) -> None:
        jid_unrec = self._create_job("NORMAL", title="Unrecognized")
        with patch(
            "app.worker.send_fcm_message",
            side_effect=messaging.ThirdPartyAuthError("Invalid APNs key"),
        ):
            process_notification(jid_unrec)

        d_unrec = self.client.get(f"/notifications/{jid_unrec}").json()
        self.assertEqual(d_unrec["status"], "FAILED")
        self.assertEqual(d_unrec["error_code"], "UNRECOGNIZED_ERROR")
        self.assertIn("ThirdPartyAuthError", d_unrec["error"])
        self.assertEqual(d_unrec["attempts"][0]["result"], "FAILED_PERMANENT")
