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


class TestM4NotificationDelete(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "m4_delete_test.db")
        self._old_db_env = os.environ.get("DATABASE_PATH")
        self._old_backend_env = os.environ.get("DB_BACKEND")
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["DB_BACKEND"] = "sqlite"
        get_settings.cache_clear()
        init_db(self.db_path)

        self.device_a = str(uuid4())
        self.device_b = str(uuid4())
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                for dev in (self.device_a, self.device_b):
                    conn.execute(
                        "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                        "VALUES (?, ?, ?, 1, ?)",
                        (dev, str(uuid4()), f"token-{dev}", now_utc()),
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

    def _insert_notif_with_attempt(self, device_id: str, title: str) -> str:
        jid = str(uuid4())
        now = now_utc()
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO notifications (id, device_id, title, body, mode, status, "
                    "attempt_count, created_at, updated_at) VALUES (?, ?, ?, ?, 'NORMAL', "
                    "'ACCEPTED_BY_FCM', 1, ?, ?)",
                    (jid, device_id, title, "Body", now, now),
                )
                conn.execute(
                    "INSERT INTO attempts (id, notification_id, number, started_at, finished_at, "
                    "result, error_source, error_message) VALUES (?, ?, 1, ?, ?, 'ACCEPTED', 'FCM', NULL)",
                    (str(uuid4()), jid, now, now),
                )
        finally:
            conn.close()
        return jid

    def test_delete_single_notification_and_attempts(self) -> None:
        jid1 = self._insert_notif_with_attempt(self.device_a, "Keep or delete 1")
        jid2 = self._insert_notif_with_attempt(self.device_a, "Keep 2")

        with patch("app.routers.notifications.cancel_notification_jobs") as mock_cancel:
            resp = self.client.delete(f"/notifications/{jid1}")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"deleted": True, "id": jid1})
        mock_cancel.assert_called_once_with([jid1])

        self.assertEqual(self.client.get(f"/notifications/{jid1}").status_code, 404)
        self.assertEqual(self.client.delete(f"/notifications/{jid1}").status_code, 404)

        items = self.client.get(f"/notifications?device_id={self.device_a}").json()["items"]
        self.assertEqual([item["id"] for item in items], [jid2])

    def test_delete_all_for_device_preserves_other_devices(self) -> None:
        a1 = self._insert_notif_with_attempt(self.device_a, "A1")
        a2 = self._insert_notif_with_attempt(self.device_a, "A2")
        b1 = self._insert_notif_with_attempt(self.device_b, "B1")

        with patch("app.routers.notifications.cancel_notification_jobs") as mock_cancel:
            resp = self.client.delete(f"/notifications?device_id={self.device_a}")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"deleted_count": 2})
        self.assertCountEqual(mock_cancel.call_args[0][0], [a1, a2])

        self.assertEqual(
            self.client.get(f"/notifications?device_id={self.device_a}").json()["items"],
            [],
        )
        b_items = self.client.get(f"/notifications?device_id={self.device_b}").json()["items"]
        self.assertEqual([item["id"] for item in b_items], [b1])

    def test_delete_validation_and_not_found(self) -> None:
        self.assertEqual(self.client.delete("/notifications/not-a-uuid").status_code, 422)
        self.assertEqual(self.client.delete("/notifications?device_id=not-a-uuid").status_code, 422)
        self.assertEqual(self.client.delete(f"/notifications?device_id={uuid4()}").status_code, 404)
