"""Tests cho US1: Idempotency-Key (TTL 24h) và Multi-Producer API Key (AUTH_MODE=on|off)."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings  # noqa: E402
from app.db import get_connection, init_db, now_utc, transaction  # noqa: E402
from app.main import app  # noqa: E402
from scripts.create_api_client import create_or_update_api_client  # noqa: E402


def _utc_offset(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestIdempotencyAndAuth(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "idem_auth_test.db")
        self._env_backup = {
            k: os.environ.get(k)
            for k in ("DATABASE_PATH", "DB_BACKEND", "AUTH_MODE", "IDEMPOTENCY_TTL_HOURS")
        }
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ["AUTH_MODE"] = "off"
        os.environ["IDEMPOTENCY_TTL_HOURS"] = "24"
        get_settings.cache_clear()
        init_db(self.db_path)

        self.device_id = str(uuid4())
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, 'tok_idem_test', TRUE, ?)",
                    (self.device_id, str(uuid4()), now_utc()),
                )
        finally:
            conn.close()

        self.client = TestClient(app)

    def tearDown(self) -> None:
        for k, val in self._env_backup.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val
        get_settings.cache_clear()
        self._tmpdir.cleanup()

    def test_idempotency_same_payload_returns_existing_without_duplicate_job(self) -> None:
        payload = {
            "device_id": self.device_id,
            "title": "OTP Đăng nhập",
            "body": "Mã xác thực là 123456",
            "mode": "NORMAL",
            "priority": "high",
        }
        headers = {"Idempotency-Key": "otp-req-001"}

        with patch("app.routers.notifications.enqueue_notification", return_value="job-1") as mock_enq:
            r1 = self.client.post("/notifications", json=payload, headers=headers)
            r2 = self.client.post("/notifications", json=payload, headers=headers)

        self.assertEqual(r1.status_code, 202)
        self.assertEqual(r2.status_code, 202)
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(r1.json()["created_at"], r2.json()["created_at"])
        self.assertEqual(r2.json()["status"], "QUEUED")
        mock_enq.assert_called_once()

        # Chỉ có duy nhất 1 dòng notification trong DB
        items = self.client.get(f"/notifications?device_id={self.device_id}").json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_service"], "anonymous")

    def test_idempotency_different_payload_returns_409_conflict(self) -> None:
        headers = {"Idempotency-Key": "order-req-001"}
        payload_a = {
            "device_id": self.device_id,
            "title": "Đơn hàng #1",
            "body": "Đang giao",
            "mode": "NORMAL",
        }
        payload_b = {
            "device_id": self.device_id,
            "title": "Đơn hàng #1",
            "body": "Nội dung đã đổi khác",
            "mode": "NORMAL",
        }

        with patch("app.routers.notifications.enqueue_notification", return_value="job-1") as mock_enq:
            r1 = self.client.post("/notifications", json=payload_a, headers=headers)
            r2 = self.client.post("/notifications", json=payload_b, headers=headers)

        self.assertEqual(r1.status_code, 202)
        self.assertEqual(r2.status_code, 409)
        self.assertIn("Idempotency-Key", r2.json()["detail"])
        mock_enq.assert_called_once()

    def test_idempotency_expired_ttl_allows_new_creation(self) -> None:
        headers = {"Idempotency-Key": "ttl-expired-key"}
        payload = {
            "device_id": self.device_id,
            "title": "Thông báo TTL",
            "body": "Lần 1",
            "mode": "NORMAL",
        }

        with patch("app.routers.notifications.enqueue_notification", return_value="job-1"):
            r1 = self.client.post("/notifications", json=payload, headers=headers)
        self.assertEqual(r1.status_code, 202)
        first_id = r1.json()["id"]

        # Ép expires_at về quá khứ
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "UPDATE idempotency_keys SET expires_at = ? WHERE idem_key = ?",
                    (_utc_offset(-60), "ttl-expired-key"),
                )
        finally:
            conn.close()

        with patch("app.routers.notifications.enqueue_notification", return_value="job-2") as mock_enq:
            r2 = self.client.post("/notifications", json=payload, headers=headers)
        self.assertEqual(r2.status_code, 202)
        self.assertNotEqual(r2.json()["id"], first_id)
        mock_enq.assert_called_once()

    def test_idempotency_key_too_long_returns_422(self) -> None:
        resp = self.client.post(
            "/notifications",
            json={
                "device_id": self.device_id,
                "title": "Test",
                "body": "Body",
                "mode": "NORMAL",
            },
            headers={"Idempotency-Key": "x" * 129},
        )
        self.assertEqual(resp.status_code, 422)

    def test_auth_mode_on_enforces_api_key_and_priority_permissions(self) -> None:
        _, auth_key, _ = create_or_update_api_client(
            service_id="auth",
            name="Auth Service",
            priorities=["high", "default"],
            db_target=self.db_path,
        )
        _, marketing_key, _ = create_or_update_api_client(
            service_id="marketing",
            name="Marketing Service",
            priorities=["default", "bulk"],
            db_target=self.db_path,
        )

        os.environ["AUTH_MODE"] = "on"
        get_settings.cache_clear()

        base_payload = {
            "device_id": self.device_id,
            "title": "Test Auth",
            "body": "Nội dung",
            "mode": "NORMAL",
        }

        # Thiếu key -> 401
        r_no_key = self.client.post("/notifications", json=base_payload)
        self.assertEqual(r_no_key.status_code, 401)

        # Sai key -> 401
        r_bad_key = self.client.post(
            "/notifications",
            json=base_payload,
            headers={"X-API-Key": "invalid-key"},
        )
        self.assertEqual(r_bad_key.status_code, 401)

        # Marketing gửi priority=high -> 403
        r_forbidden = self.client.post(
            "/notifications",
            json={**base_payload, "priority": "high"},
            headers={"X-API-Key": marketing_key},
        )
        self.assertEqual(r_forbidden.status_code, 403)

        # Auth gửi priority=high -> 202 và lưu source_service='auth'
        with patch("app.routers.notifications.enqueue_notification", return_value="job-auth"):
            r_auth = self.client.post(
                "/notifications",
                json={**base_payload, "priority": "high"},
                headers={"X-API-Key": auth_key, "Idempotency-Key": "shared-key"},
            )
        self.assertEqual(r_auth.status_code, 202)
        auth_jid = r_auth.json()["id"]
        detail = self.client.get(f"/notifications/{auth_jid}").json()
        self.assertEqual(detail["source_service"], "auth")

        # Marketing dùng cùng Idempotency-Key 'shared-key' nhưng namespace theo service_id -> tạo job riêng hợp lệ
        with patch("app.routers.notifications.enqueue_notification", return_value="job-mkt"):
            r_mkt = self.client.post(
                "/notifications",
                json={**base_payload, "priority": "bulk"},
                headers={"X-API-Key": marketing_key, "Idempotency-Key": "shared-key"},
            )
        self.assertEqual(r_mkt.status_code, 202)
        self.assertNotEqual(r_mkt.json()["id"], auth_jid)
        mkt_detail = self.client.get(f"/notifications/{r_mkt.json()['id']}").json()
        self.assertEqual(mkt_detail["source_service"], "marketing")

        # Vô hiệu hóa client -> 401
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute("UPDATE api_clients SET is_active = FALSE WHERE service_id = 'marketing'")
        finally:
            conn.close()

        r_disabled = self.client.post(
            "/notifications",
            json={**base_payload, "priority": "bulk"},
            headers={"X-API-Key": marketing_key},
        )
        self.assertEqual(r_disabled.status_code, 401)
