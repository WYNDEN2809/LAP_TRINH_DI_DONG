"""Tests cho Dead-Letter Queue (dead_letters) và tính năng gửi thử lại (/retry, /dlq)."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from firebase_admin import messaging

from app.config import get_settings
from app.db import get_connection, init_db, now_utc, transaction
from app.fcm import MockTemporaryError
from app.main import app
from app.sweeper import run_sweep_once
from app.worker import process_notification


def _utc_offset(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestDlqAndRetry(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "dlq_test.db")
        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DATABASE_PATH",
                "DB_BACKEND",
                "AUTH_MODE",
                "RETRY_MAX_ATTEMPTS",
                "RETRY_JITTER",
                "RETENTION_DAYS",
            )
        }
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ["AUTH_MODE"] = "off"
        os.environ["RETRY_MAX_ATTEMPTS"] = "3"
        os.environ["RETRY_JITTER"] = "off"
        os.environ["RETENTION_DAYS"] = "30"
        get_settings.cache_clear()
        init_db(self.db_path)

        self.device_a = str(uuid4())
        self.device_b = str(uuid4())
        now = now_utc()
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, 'tok_a', TRUE, ?)",
                    (self.device_a, str(uuid4()), now),
                )
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, 'tok_b', TRUE, ?)",
                    (self.device_b, str(uuid4()), now),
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

    def _create_notification(self, device_id: str, mode: str = "ALWAYS_FAIL", title: str = "Fail demo") -> str:
        with patch("app.routers.notifications.enqueue_notification", return_value="job-init"):
            resp = self.client.post(
                "/notifications",
                json={
                    "device_id": device_id,
                    "title": title,
                    "body": "Nội dung thử lại",
                    "mode": mode,
                },
            )
        self.assertEqual(resp.status_code, 202)
        return resp.json()["id"]

    def _exhaust_always_fail(self, jid: str) -> None:
        for _ in range(3):
            with self.assertRaises(MockTemporaryError):
                process_notification(jid)

    def test_exhausted_retries_recorded_in_dlq_and_single_retry_succeeds(self) -> None:
        orig_id = self._create_notification(self.device_a, mode="ALWAYS_FAIL", title="D04 Lỗi 3 lần")
        self._exhaust_always_fail(orig_id)

        # Kiểm tra bản ghi đã tự động vào bảng dead_letters (DLQ)
        dlq_res = self.client.get(f"/dlq?device_id={self.device_a}")
        self.assertEqual(dlq_res.status_code, 200)
        dlq_data = dlq_res.json()
        self.assertEqual(dlq_data["pending_count"], 1)
        self.assertEqual(len(dlq_data["items"]), 1)
        item = dlq_data["items"][0]
        self.assertEqual(item["notification_id"], orig_id)
        self.assertEqual(item["error_code"], "RETRIES_EXHAUSTED")
        self.assertEqual(item["status"], "PENDING")
        self.assertEqual(item["attempt_count"], 3)
        self.assertEqual(item["replay_count"], 0)

        # Gửi thử lại (hỗ trợ Idempotency-Key chống bấm đúp)
        headers = {"Idempotency-Key": "retry-key-001"}
        with patch("app.dlq.enqueue_notification", return_value="retry-job") as mock_enq:
            r1 = self.client.post(f"/notifications/{orig_id}/retry", headers=headers)
            r2 = self.client.post(f"/notifications/{orig_id}/retry", headers=headers)

        self.assertEqual(r1.status_code, 202)
        self.assertEqual(r2.status_code, 202)
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(r1.json()["retried_from_id"], orig_id)
        self.assertEqual(r1.json()["status"], "QUEUED")
        mock_enq.assert_called_once()

        new_id = r1.json()["id"]
        self.assertNotEqual(new_id, orig_id)

        # Bản ghi mới chạy mode='NORMAL' mặc định -> thành công khi gọi FCM
        with patch("app.worker.send_fcm_message", return_value="projects/p/messages/replay-ok"):
            process_notification(new_id)

        new_detail = self.client.get(f"/notifications/{new_id}").json()
        self.assertEqual(new_detail["status"], "ACCEPTED_BY_FCM")
        self.assertEqual(new_detail["mode"], "NORMAL")
        self.assertEqual(new_detail["retried_from_id"], orig_id)

        # Bản ghi gốc vẫn bất biến ở FAILED
        orig_detail = self.client.get(f"/notifications/{orig_id}").json()
        self.assertEqual(orig_detail["status"], "FAILED")
        self.assertEqual(orig_detail["error_code"], "RETRIES_EXHAUSTED")

        # DLQ đã cập nhật thành REPLAYED và pending_count về 0
        dlq_after = self.client.get(f"/dlq?device_id={self.device_a}").json()
        self.assertEqual(dlq_after["pending_count"], 0)
        self.assertEqual(dlq_after["items"][0]["status"], "REPLAYED")
        self.assertEqual(dlq_after["items"][0]["replay_count"], 1)
        self.assertEqual(dlq_after["items"][0]["last_replayed_notification_id"], new_id)

    def test_retry_guards_404_409_non_failed_inactive_and_deleted(self) -> None:
        # 404 nếu không tồn tại
        self.assertEqual(self.client.post(f"/notifications/{uuid4()}/retry").status_code, 404)

        # 409 nếu đang ở QUEUED / ACCEPTED_BY_FCM (chưa FAILED)
        queued_id = self._create_notification(self.device_a, mode="NORMAL", title="Not failed")
        r_queued = self.client.post(f"/notifications/{queued_id}/retry")
        self.assertEqual(r_queued.status_code, 409)

        # 409 nếu thiết bị is_active = FALSE (ví dụ UnregisteredError)
        unreg_id = self._create_notification(self.device_b, mode="NORMAL", title="Unreg")
        with patch(
            "app.worker.send_fcm_message",
            side_effect=messaging.UnregisteredError("Token expired"),
        ):
            process_notification(unreg_id)

        r_inactive = self.client.post(f"/notifications/{unreg_id}/retry")
        self.assertEqual(r_inactive.status_code, 409)
        self.assertIn("Thiết bị chưa sẵn sàng", r_inactive.json()["detail"])

        # Xóa mềm bản ghi FAILED -> ẩn khỏi DLQ và retry trả 404
        fail_id = self._create_notification(self.device_a, mode="ALWAYS_FAIL", title="Deleted fail")
        self._exhaust_always_fail(fail_id)
        with patch("app.routers.notifications.cancel_notification_jobs"):
            self.client.delete(f"/notifications/{fail_id}")
        self.assertEqual(self.client.post(f"/notifications/{fail_id}/retry").status_code, 404)
        self.assertEqual(self.client.get(f"/dlq?device_id={self.device_a}").json()["pending_count"], 0)

    def test_dlq_batch_replay_and_discard(self) -> None:
        # 1. Tin RETRIES_EXHAUSTED trên device_a (active) -> phải được replay
        fail_ok = self._create_notification(self.device_a, mode="ALWAYS_FAIL", title="Retryable 1")
        self._exhaust_always_fail(fail_ok)

        # 2. Tin RETRIES_EXHAUSTED thứ 2 nhưng bị operator bỏ qua (DISCARDED)
        fail_discard = self._create_notification(self.device_a, mode="ALWAYS_FAIL", title="To discard")
        self._exhaust_always_fail(fail_discard)
        disc_resp = self.client.post(f"/dlq/{fail_discard}/discard")
        self.assertEqual(disc_resp.status_code, 200)
        self.assertEqual(disc_resp.json()["status"], "DISCARDED")

        # 3. Tin UnregisteredError trên device_b -> device_b bị tắt -> phải bị skip với DEVICE_INACTIVE
        fail_unreg = self._create_notification(self.device_b, mode="NORMAL", title="Unreg B")
        with patch(
            "app.worker.send_fcm_message",
            side_effect=messaging.UnregisteredError("Token invalid"),
        ):
            process_notification(fail_unreg)

        # Gửi lại hàng loạt từ DLQ
        with patch("app.dlq.enqueue_notification", return_value="batch-replay-job"):
            rep_resp = self.client.post("/dlq/replay", json={"mode": "NORMAL"})
        self.assertEqual(rep_resp.status_code, 202)
        rep = rep_resp.json()
        self.assertEqual(rep["replayed_count"], 1)
        self.assertEqual(rep["skipped_count"], 1)
        self.assertEqual(rep["replayed"][0]["original_notification_id"], fail_ok)
        self.assertEqual(rep["skipped"][0]["notification_id"], fail_unreg)
        self.assertEqual(rep["skipped"][0]["reason"], "DEVICE_INACTIVE")

    def test_sweeper_retention_cleans_dead_letters_and_retried_from_fk_safely(self) -> None:
        orig_id = self._create_notification(self.device_a, mode="ALWAYS_FAIL", title="Old failed")
        self._exhaust_always_fail(orig_id)

        with patch("app.dlq.enqueue_notification", return_value="replay-fresh"):
            new_id = self.client.post(f"/notifications/{orig_id}/retry").json()["id"]

        # Đẩy updated_at của bản ghi gốc quá RETENTION_DAYS=30
        old_ts = _utc_offset(-40 * 86400)
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "UPDATE notifications SET created_at = ?, updated_at = ? WHERE id = ?",
                    (old_ts, old_ts, orig_id),
                )
        finally:
            conn.close()

        with patch("app.sweeper.inspect_rq_job", return_value=("missing", None)):
            summary = run_sweep_once()
        self.assertEqual(summary["retention_deleted"], 1)

        # Bản ghi gốc & DLQ đã bị dọn, bản ghi replay mới vẫn còn an toàn với retried_from_id=None
        self.assertEqual(self.client.get(f"/notifications/{orig_id}").status_code, 404)
        fresh = self.client.get(f"/notifications/{new_id}")
        self.assertEqual(fresh.status_code, 200)
        self.assertIsNone(fresh.json()["retried_from_id"])


def test_live_postgres_dlq_and_retry_roundtrip(pg_dsn: str, monkeypatch) -> None:
    """Kiểm thử end-to-end DLQ & gửi thử lại trên PostgreSQL 16 thật."""
    monkeypatch.setenv("DB_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", pg_dsn)
    monkeypatch.setenv("AUTH_MODE", "off")
    monkeypatch.setenv("RETRY_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("RETRY_JITTER", "off")
    get_settings.cache_clear()
    init_db(pg_dsn)

    dev_id = str(uuid4())
    now = now_utc()
    conn = get_connection(pg_dsn)
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                "VALUES (?, ?, 'tok_pg_dlq', TRUE, ?)",
                (dev_id, str(uuid4()), now),
            )
    finally:
        conn.close()

    client = TestClient(app)
    try:
        with patch("app.routers.notifications.enqueue_notification", return_value="pg-fail"):
            orig_id = client.post(
                "/notifications",
                json={
                    "device_id": dev_id,
                    "title": "PG DLQ Test",
                    "body": "Fail 3 times then retry",
                    "mode": "ALWAYS_FAIL",
                },
            ).json()["id"]

        for _ in range(3):
            try:
                process_notification(orig_id)
            except MockTemporaryError:
                pass

        dlq = client.get(f"/dlq?device_id={dev_id}").json()
        assert dlq["pending_count"] == 1
        assert dlq["items"][0]["notification_id"] == orig_id

        with patch("app.dlq.enqueue_notification", return_value="pg-replay"):
            rep = client.post(f"/dlq/replay", json={"device_id": dev_id, "mode": "NORMAL"})
        assert rep.status_code == 202
        assert rep.json()["replayed_count"] == 1
        new_id = rep.json()["replayed"][0]["new_notification_id"]

        with patch("app.worker.send_fcm_message", return_value="pg-replay-ok"):
            process_notification(new_id)

        detail = client.get(f"/notifications/{new_id}").json()
        assert detail["status"] == "ACCEPTED_BY_FCM"
        assert detail["retried_from_id"] == orig_id
        assert client.get(f"/dlq?device_id={dev_id}").json()["pending_count"] == 0
    finally:
        conn = get_connection(pg_dsn)
        try:
            with transaction(conn):
                conn.execute("DELETE FROM dead_letters WHERE device_id = ?", (dev_id,))
                conn.execute(
                    "UPDATE notifications SET retried_from_id = NULL WHERE device_id = ?",
                    (dev_id,),
                )
                conn.execute("DELETE FROM notification_events WHERE device_id = ?", (dev_id,))
                conn.execute(
                    "DELETE FROM attempts WHERE notification_id IN (SELECT id FROM notifications WHERE device_id = ?)",
                    (dev_id,),
                )
                conn.execute("DELETE FROM notifications WHERE device_id = ?", (dev_id,))
                conn.execute("DELETE FROM devices WHERE id = ?", (dev_id,))
        finally:
            conn.close()
