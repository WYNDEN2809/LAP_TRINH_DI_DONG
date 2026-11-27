import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_connection, init_db, now_utc, transaction
from app.main import app
from app.queue import EnqueueFailedError, EnqueueTimeoutError
from app.worker import process_notification


class TestM2ApiAndWorker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "api_test.db")
        self._old_db_env = os.environ.get("DATABASE_PATH")
        self._old_backend_env = os.environ.get("DB_BACKEND")
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["DB_BACKEND"] = "sqlite"
        get_settings.cache_clear()
        init_db(self.db_path)

        self.active_device_id = str(uuid4())
        self.inactive_device_id = str(uuid4())
        self.secret_token = "SECRET_FCM_TOKEN_DO_NOT_LEAK"
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, ?, 1, ?)",
                    (self.active_device_id, str(uuid4()), self.secret_token, now_utc()),
                )
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, ?, 0, ?)",
                    (self.inactive_device_id, str(uuid4()), self.secret_token, now_utc()),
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

    def test_post_notifications_validation_404_409(self) -> None:
        # Invalid JSON -> 400
        resp = self.client.post(
            "/notifications",
            content="{bad json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(resp.status_code, 400)

        # Invalid title -> 422 with loc ["body", "title"]
        resp = self.client.post(
            "/notifications",
            json={
                "device_id": self.active_device_id,
                "title": "   ",
                "body": "Nội dung",
                "mode": "NORMAL",
            },
        )
        self.assertEqual(resp.status_code, 422)
        locs = [err["loc"] for err in resp.json()["detail"]]
        self.assertIn(["body", "title"], locs)

        # Invalid mode -> 422
        resp = self.client.post(
            "/notifications",
            json={
                "device_id": self.active_device_id,
                "title": "OK",
                "body": "OK",
                "mode": "INVALID_MODE",
            },
        )
        self.assertEqual(resp.status_code, 422)

        # Unknown device -> 404
        resp = self.client.post(
            "/notifications",
            json={
                "device_id": str(uuid4()),
                "title": "OK",
                "body": "OK",
                "mode": "NORMAL",
            },
        )
        self.assertEqual(resp.status_code, 404)

        # Inactive device -> 409 exact message
        resp = self.client.post(
            "/notifications",
            json={
                "device_id": self.inactive_device_id,
                "title": "OK",
                "body": "OK",
                "mode": "NORMAL",
            },
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(
            resp.json()["detail"],
            "Thiết bị chưa sẵn sàng, hãy mở app để đăng ký lại",
        )

    def test_enqueue_failed_returns_503_and_marks_failed(self) -> None:
        with patch("app.routers.notifications.enqueue_notification", side_effect=EnqueueFailedError("Redis down")):
            resp = self.client.post(
                "/notifications",
                json={
                    "device_id": self.active_device_id,
                    "title": "Test 503",
                    "body": "Redis stopped",
                    "mode": "NORMAL",
                },
            )
        self.assertEqual(resp.status_code, 503)
        body = resp.json()
        self.assertEqual(body["detail"], "Không đưa được vào hàng đợi")
        jid = body["notification_id"]

        detail = self.client.get(f"/notifications/{jid}")
        self.assertEqual(detail.status_code, 200)
        data = detail.json()
        self.assertEqual(data["status"], "FAILED")
        self.assertEqual(data["error_code"], "ENQUEUE_FAILED")
        self.assertIn("Redis down", data["error"])
        self.assertNotIn(self.secret_token, detail.text)

    def test_enqueue_timeout_returns_503_and_marks_unknown(self) -> None:
        with patch("app.routers.notifications.enqueue_notification", side_effect=EnqueueTimeoutError("timeout")):
            resp = self.client.post(
                "/notifications",
                json={
                    "device_id": self.active_device_id,
                    "title": "Test timeout",
                    "body": "Unknown enqueue",
                    "mode": "NORMAL",
                },
            )
        self.assertEqual(resp.status_code, 503)
        body = resp.json()
        self.assertEqual(body["detail"], "Chưa rõ yêu cầu đã được tiếp nhận")
        jid = body["notification_id"]

        detail = self.client.get(f"/notifications/{jid}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["status"], "UNKNOWN")

    def test_enqueue_success_worker_execution_and_queries(self) -> None:
        with patch("app.routers.notifications.enqueue_notification", return_value="mock-job"):
            resp = self.client.post(
                "/notifications",
                json={
                    "device_id": self.active_device_id,
                    "title": "  Có bài tập mới  ",
                    "body": "Môn Hệ phân tán",
                    "mode": "NORMAL",
                },
            )
        self.assertEqual(resp.status_code, 202)
        created = resp.json()
        self.assertEqual(created["status"], "QUEUED")
        jid = created["id"]

        # Verify worker processes notification without holding SQLite write lock during FCM
        def fake_fcm_send(fcm_token: str, title: str, body: str, job_id: str) -> str:
            self.assertEqual(fcm_token, self.secret_token)
            self.assertEqual(title, "  Có bài tập mới  ")
            self.assertEqual(job_id, jid)
            # Concurrent read/write should succeed while FCM is in flight
            c2 = get_connection(self.db_path)
            try:
                row = c2.execute("SELECT status FROM notifications WHERE id=?", (jid,)).fetchone()
                self.assertEqual(row["status"], "PROCESSING")
                with transaction(c2):
                    c2.execute("UPDATE devices SET updated_at = updated_at WHERE id = ?", (self.active_device_id,))
            finally:
                c2.close()
            return "projects/test/messages/123"

        with patch("app.worker.send_fcm_message", side_effect=fake_fcm_send):
            process_notification(jid)

        detail = self.client.get(f"/notifications/{jid}")
        self.assertEqual(detail.status_code, 200)
        d = detail.json()
        self.assertEqual(d["status"], "ACCEPTED_BY_FCM")
        self.assertEqual(d["attempt_count"], 1)
        self.assertIsNotNone(d["accepted_at"])
        self.assertIsNone(d["next_retry_at"])
        self.assertEqual(len(d["attempts"]), 1)
        self.assertEqual(d["attempts"][0]["number"], 1)
        self.assertEqual(d["attempts"][0]["result"], "ACCEPTED")
        self.assertEqual(d["attempts"][0]["error_source"], "FCM")
        self.assertNotIn(self.secret_token, detail.text)
        self.assertNotIn("device_id", d)

        # List endpoint
        lst = self.client.get(f"/notifications?device_id={self.active_device_id}")
        self.assertEqual(lst.status_code, 200)
        items = lst.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], jid)
        self.assertNotIn("device_id", items[0])
        self.assertNotIn(self.secret_token, lst.text)
        self.assertEqual(self.client.get(f"/notifications?device_id={uuid4()}").status_code, 404)
        self.assertEqual(self.client.get("/notifications?device_id=bad").status_code, 422)
        self.assertEqual(self.client.get("/notifications").status_code, 422)
        self.assertEqual(self.client.get(f"/notifications/{uuid4()}").status_code, 404)

    def test_list_limit_50_newest_first(self) -> None:
        with patch("app.routers.notifications.enqueue_notification", return_value="mock-job"):
            ids = []
            for i in range(55):
                r = self.client.post(
                    "/notifications",
                    json={
                        "device_id": self.active_device_id,
                        "title": f"Msg {i}",
                        "body": f"Body {i}",
                        "mode": "NORMAL",
                    },
                )
                self.assertEqual(r.status_code, 202)
                ids.append(r.json()["id"])

        lst = self.client.get(f"/notifications?device_id={self.active_device_id}")
        self.assertEqual(lst.status_code, 200)
        items = lst.json()["items"]
        self.assertEqual(len(items), 50)
        self.assertEqual(items[0]["id"], ids[-1])
        self.assertEqual(items[-1]["id"], ids[5])
