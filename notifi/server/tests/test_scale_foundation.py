"""Tests cho nền tảng mở rộng cơ bản (Scale Foundation: Pool, Priority, Sweeper, Retry, Pagination, Soft Delete)."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_connection, init_db, now_utc, transaction
from app.db.postgres import qmark_to_percent
from app.main import app
from app.queue import (
    EnqueueFailedError,
    clear_redis_pools,
    get_queue_name,
    get_redis_connection,
    next_retry_delay,
)
from app.sweeper import run_sweep_once
from app.worker import process_notification


def _utc_offset(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestScaleFoundation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "scale_test.db")
        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DATABASE_PATH",
                "DB_BACKEND",
                "RETRY_BASE_SEC",
                "RETRY_MAX_SEC",
                "RETRY_MAX_ATTEMPTS",
                "RETRY_JITTER",
                "PROCESSING_STALE_SEC",
                "UNKNOWN_STALE_SEC",
                "RETENTION_DAYS",
            )
        }
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ["RETRY_BASE_SEC"] = "5"
        os.environ["RETRY_MAX_SEC"] = "120"
        os.environ["RETRY_MAX_ATTEMPTS"] = "3"
        os.environ["RETRY_JITTER"] = "off"
        os.environ["PROCESSING_STALE_SEC"] = "120"
        os.environ["UNKNOWN_STALE_SEC"] = "60"
        os.environ["RETENTION_DAYS"] = "30"
        get_settings.cache_clear()
        clear_redis_pools()
        init_db(self.db_path)

        self.device_id = str(uuid4())
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, 'tok_scale', TRUE, ?)",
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
        clear_redis_pools()
        self._tmpdir.cleanup()

    def test_qmark_to_percent_preserves_string_literals(self) -> None:
        sql = "SELECT * FROM t WHERE a = ? AND note = 'is this ? ok''?' AND b = ?"
        self.assertEqual(
            qmark_to_percent(sql),
            "SELECT * FROM t WHERE a = %s AND note = 'is this ? ok''?' AND b = %s",
        )

    def test_shared_redis_connection_pool_is_reused(self) -> None:
        c1 = get_redis_connection(timeout=5.0)
        c2 = get_redis_connection(timeout=5.0)
        self.assertIs(c1.connection_pool, c2.connection_pool)

    def test_priority_queue_names_and_create_notification(self) -> None:
        self.assertEqual(get_queue_name("high"), "notifi:high")
        self.assertEqual(get_queue_name("default"), "notifi:default")
        self.assertEqual(get_queue_name("bulk"), "notifi:bulk")
        self.assertEqual(get_queue_name("invalid"), "notifi:default")

        with patch("app.routers.notifications.enqueue_notification", return_value="job-1") as mock_enq:
            resp = self.client.post(
                "/notifications",
                json={
                    "device_id": self.device_id,
                    "title": "OTP",
                    "body": "123456",
                    "mode": "NORMAL",
                    "priority": "high",
                    "channel_id": "system",
                },
            )
        self.assertEqual(resp.status_code, 202)
        jid = resp.json()["id"]
        mock_enq.assert_called_once_with(jid, priority="high")

        detail = self.client.get(f"/notifications/{jid}").json()
        self.assertEqual(detail["priority"], "high")
        self.assertEqual(detail["channel_id"], "system")

    def test_retry_policy_exponential_backoff_jitter_and_retry_after(self) -> None:
        # Jitter off -> deterministic exponential 5, 10, 20, capped at 120
        self.assertEqual(next_retry_delay(1, jitter=False), 5)
        self.assertEqual(next_retry_delay(2, jitter=False), 10)
        self.assertEqual(next_retry_delay(3, jitter=False), 20)
        self.assertEqual(next_retry_delay(10, jitter=False), 120)

        # Jitter on -> within [0.5 * base, 1.5 * base]
        for _ in range(20):
            d = next_retry_delay(2, jitter=True)
            self.assertGreaterEqual(d, 5)
            self.assertLessEqual(d, 15)

        # Retry-After respected and clamped to retry_max_sec
        self.assertEqual(next_retry_delay(1, retry_after_seconds=30), 30)
        self.assertEqual(next_retry_delay(1, retry_after_seconds=999), 120)

    def test_keyset_pagination_and_invalid_cursor(self) -> None:
        with patch("app.routers.notifications.enqueue_notification", return_value="ok"):
            created_ids = []
            for i in range(12):
                r = self.client.post(
                    "/notifications",
                    json={
                        "device_id": self.device_id,
                        "title": f"Item {i}",
                        "body": f"Body {i}",
                        "mode": "NORMAL",
                    },
                )
                self.assertEqual(r.status_code, 202)
                created_ids.append(r.json()["id"])

        p1 = self.client.get(f"/notifications?device_id={self.device_id}&limit=5")
        self.assertEqual(p1.status_code, 200)
        j1 = p1.json()
        self.assertEqual(len(j1["items"]), 5)
        self.assertIsNotNone(j1["next_cursor"])

        p2 = self.client.get(
            f"/notifications?device_id={self.device_id}&limit=5&before={j1['next_cursor']}"
        )
        self.assertEqual(p2.status_code, 200)
        j2 = p2.json()
        self.assertEqual(len(j2["items"]), 5)
        self.assertIsNotNone(j2["next_cursor"])

        p3 = self.client.get(
            f"/notifications?device_id={self.device_id}&limit=5&before={j2['next_cursor']}"
        )
        self.assertEqual(p3.status_code, 200)
        j3 = p3.json()
        self.assertEqual(len(j3["items"]), 2)
        self.assertIsNone(j3["next_cursor"])

        collected = [x["id"] for x in j1["items"] + j2["items"] + j3["items"]]
        self.assertEqual(collected, list(reversed(created_ids)))

        bad = self.client.get(f"/notifications?device_id={self.device_id}&before=not-valid")
        self.assertEqual(bad.status_code, 422)

    def test_soft_delete_race_guard_skips_fcm(self) -> None:
        with patch("app.routers.notifications.enqueue_notification", return_value="ok"):
            jid = self.client.post(
                "/notifications",
                json={
                    "device_id": self.device_id,
                    "title": "To delete",
                    "body": "Race test",
                    "mode": "NORMAL",
                },
            ).json()["id"]

        # Giả lập xóa diễn ra sau khi worker đã đọc job ở đầu transaction nhưng trước lúc gọi FCM.
        orig_execute = None
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                conn.execute(
                    "UPDATE notifications SET deleted_at = ? WHERE id = ?",
                    (now_utc(), jid),
                )
        finally:
            conn.close()

        # Khi deleted_at đã có từ đầu, worker skip không tạo attempt.
        with patch("app.worker.send_fcm_message") as mock_fcm:
            process_notification(jid)
            mock_fcm.assert_not_called()

        # Giả lập race đúng lúc giữa transaction 1 (chưa xóa) và pre-send check (đã xóa).
        with patch("app.routers.notifications.enqueue_notification", return_value="ok"):
            jid2 = self.client.post(
                "/notifications",
                json={
                    "device_id": self.device_id,
                    "title": "Race mid-attempt",
                    "body": "Race test 2",
                    "mode": "NORMAL",
                },
            ).json()["id"]

        real_get_conn = get_connection

        def raced_get_connection(*args, **kwargs):
            c = real_get_conn(*args, **kwargs)
            orig_exec = c.execute

            def wrapped_exec(sql, params=()):
                if "SELECT deleted_at FROM notifications WHERE id = ?" in sql:
                    orig_exec(
                        "UPDATE notifications SET deleted_at = ? WHERE id = ?",
                        (now_utc(), jid2),
                    )
                return orig_exec(sql, params)

            # sqlite3.Connection không cho gán attribute execute trực tiếp, nên bọc qua proxy nhỏ.
            class ConnProxy:
                def __getattr__(self, name):
                    return getattr(c, name)

                def execute(self, sql, params=()):
                    return wrapped_exec(sql, params)

            return ConnProxy()

        with (
            patch("app.worker.get_connection", side_effect=raced_get_connection),
            patch("app.worker.send_fcm_message") as mock_fcm,
        ):
            process_notification(jid2)
            mock_fcm.assert_not_called()

        c2 = get_connection(self.db_path)
        try:
            att = c2.execute(
                "SELECT result, error_source FROM attempts WHERE notification_id = ?",
                (jid2,),
            ).fetchone()
            self.assertEqual(att["result"], "SKIPPED_DELETED")
            self.assertEqual(att["error_source"], "INTERNAL")
        finally:
            c2.close()

    def test_sweeper_recovers_stale_processing_unknown_and_retention(self) -> None:
        stale_ts = _utc_offset(-300)
        old_ts = _utc_offset(-40 * 86400)
        jid_proc_retry = str(uuid4())
        jid_proc_exhaust = str(uuid4())
        jid_unk_found = str(uuid4())
        jid_unk_reenqueue = str(uuid4())
        jid_unk_lost = str(uuid4())
        jid_old_done = str(uuid4())

        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                # 1. Stale PROCESSING (attempt 1 -> RETRY_WAIT)
                conn.execute(
                    "INSERT INTO notifications (id, device_id, title, body, mode, status, attempt_count, created_at, updated_at) "
                    "VALUES (?, ?, 'P1', 'B', 'NORMAL', 'PROCESSING', 1, ?, ?)",
                    (jid_proc_retry, self.device_id, stale_ts, stale_ts),
                )
                conn.execute(
                    "INSERT INTO attempts (id, notification_id, number, started_at) VALUES (?, ?, 1, ?)",
                    (str(uuid4()), jid_proc_retry, stale_ts),
                )

                # 2. Stale PROCESSING (attempt 3 -> FAILED RETRIES_EXHAUSTED)
                conn.execute(
                    "INSERT INTO notifications (id, device_id, title, body, mode, status, attempt_count, created_at, updated_at) "
                    "VALUES (?, ?, 'P3', 'B', 'NORMAL', 'PROCESSING', 3, ?, ?)",
                    (jid_proc_exhaust, self.device_id, stale_ts, stale_ts),
                )
                conn.execute(
                    "INSERT INTO attempts (id, notification_id, number, started_at) VALUES (?, ?, 3, ?)",
                    (str(uuid4()), jid_proc_exhaust, stale_ts),
                )

                # 3. Stale UNKNOWN variants
                for jid, title in (
                    (jid_unk_found, "U-found"),
                    (jid_unk_reenqueue, "U-reenqueue"),
                    (jid_unk_lost, "U-lost"),
                ):
                    conn.execute(
                        "INSERT INTO notifications (id, device_id, title, body, mode, status, attempt_count, created_at, updated_at) "
                        "VALUES (?, ?, ?, 'B', 'NORMAL', 'UNKNOWN', 0, ?, ?)",
                        (jid, self.device_id, title, stale_ts, stale_ts),
                    )

                # 4. Old terminal notification past retention_days=30
                conn.execute(
                    "INSERT INTO notifications (id, device_id, title, body, mode, status, attempt_count, created_at, updated_at, accepted_at) "
                    "VALUES (?, ?, 'Old', 'B', 'NORMAL', 'ACCEPTED_BY_FCM', 1, ?, ?, ?)",
                    (jid_old_done, self.device_id, old_ts, old_ts, old_ts),
                )
                conn.execute(
                    "INSERT INTO attempts (id, notification_id, number, started_at, finished_at, result, error_source) "
                    "VALUES (?, ?, 1, ?, ?, 'ACCEPTED', 'FCM')",
                    (str(uuid4()), jid_old_done, old_ts, old_ts),
                )
        finally:
            conn.close()

        def fake_inspect(jid: str):
            if jid == jid_unk_found:
                return "found", SimpleNamespace(get_status=lambda refresh=False: "queued")
            return "missing", None

        def fake_enqueue(jid: str, priority: str = "default"):
            if jid == jid_unk_lost:
                raise EnqueueFailedError("Redis dead")
            return jid

        with (
            patch("app.sweeper.inspect_rq_job", side_effect=fake_inspect),
            patch("app.sweeper.enqueue_notification", side_effect=fake_enqueue),
            patch("app.sweeper.schedule_retry_notification", return_value="retry-job") as mock_sched,
        ):
            summary = run_sweep_once()

        self.assertEqual(summary["processing_recovered"], 2)
        self.assertEqual(summary["unknown_recovered"], 3)
        self.assertEqual(summary["retention_deleted"], 1)
        mock_sched.assert_called_once()

        self.assertEqual(self.client.get(f"/notifications/{jid_proc_retry}").json()["status"], "RETRY_WAIT")
        d_ex = self.client.get(f"/notifications/{jid_proc_exhaust}").json()
        self.assertEqual(d_ex["status"], "FAILED")
        self.assertEqual(d_ex["error_code"], "RETRIES_EXHAUSTED")
        self.assertEqual(d_ex["attempts"][0]["result"], "FAILED_TEMP")

        self.assertEqual(self.client.get(f"/notifications/{jid_unk_found}").json()["status"], "QUEUED")
        self.assertEqual(self.client.get(f"/notifications/{jid_unk_reenqueue}").json()["status"], "QUEUED")
        d_lost = self.client.get(f"/notifications/{jid_unk_lost}").json()
        self.assertEqual(d_lost["status"], "FAILED")
        self.assertEqual(d_lost["error_code"], "JOB_LOST")

        # Retention purged old row
        self.assertEqual(self.client.get(f"/notifications/{jid_old_done}").status_code, 404)

    def test_ops_health_endpoint(self) -> None:
        with (
            patch("app.sweeper.inspect_rq_job", return_value=("missing", None)),
            patch("app.routers.ops.get_redis_connection", return_value=SimpleNamespace(ping=lambda: True)),
        ):
            run_sweep_once()
            resp = self.client.get("/ops/health")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["db"], "ok")
        self.assertEqual(body["redis"], "ok")
        self.assertEqual(body["db_backend"], "sqlite")
        self.assertIsNotNone(body["sweeper_last_run"])

        with patch("app.routers.ops.get_redis_connection", side_effect=RuntimeError("down")):
            degraded = self.client.get("/ops/health").json()
        self.assertEqual(degraded["status"], "degraded")
        self.assertEqual(degraded["redis"], "down")
