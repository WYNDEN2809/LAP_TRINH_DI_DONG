"""Tests cho Event Tracking (/events, /notifications/{id}/events) và Sweeper retention."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import get_connection, init_db, now_utc, transaction
from app.main import app
from app.sweeper import run_sweep_once
from app.worker import process_notification


def _utc_offset(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestEventsAndSweeperRetention(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "events_test.db")
        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DATABASE_PATH",
                "DB_BACKEND",
                "AUTH_MODE",
                "RETENTION_DAYS",
            )
        }
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["DB_BACKEND"] = "sqlite"
        os.environ["AUTH_MODE"] = "off"
        os.environ["RETENTION_DAYS"] = "30"
        get_settings.cache_clear()
        init_db(self.db_path)

        self.device_a = str(uuid4())
        self.device_b = str(uuid4())
        now = now_utc()
        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                for did, tok in ((self.device_a, "tok_a"), (self.device_b, "tok_b")):
                    conn.execute(
                        "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                        "VALUES (?, ?, ?, TRUE, ?)",
                        (did, str(uuid4()), tok, now),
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

    def _create_notification(self, device_id: str) -> str:
        with patch("app.routers.notifications.enqueue_notification", return_value="job-ev"):
            resp = self.client.post(
                "/notifications",
                json={
                    "device_id": device_id,
                    "title": "Event test",
                    "body": "Funnel tracking",
                    "mode": "NORMAL",
                },
            )
        self.assertEqual(resp.status_code, 202)
        return resp.json()["id"]

    def test_post_events_batch_dedup_foreign_and_get_timeline(self) -> None:
        nid_a = self._create_notification(self.device_a)
        nid_deleted = self._create_notification(self.device_a)
        with patch("app.routers.notifications.cancel_notification_jobs"):
            self.client.delete(f"/notifications/{nid_deleted}")

        t1 = "2026-11-23T10:00:01Z"
        t2 = "2026-11-23T10:00:02Z"
        t3 = "2026-11-23T10:00:05Z"

        batch = {
            "events": [
                {
                    "notification_id": nid_a,
                    "device_id": self.device_a,
                    "event_type": "DELIVERED",
                    "occurred_at": t1,
                    "dedup_key": str(uuid4()),
                    "meta": {"channel_id": "notifi_default"},
                },
                {
                    "notification_id": nid_a,
                    "device_id": self.device_a,
                    "event_type": "DISPLAYED",
                    "occurred_at": t2,
                    "dedup_key": str(uuid4()),
                    "meta": {"channel_id": "notifi_default"},
                },
                # Trùng ngay trong cùng batch
                {
                    "notification_id": nid_a,
                    "device_id": self.device_a,
                    "event_type": "DELIVERED",
                    "occurred_at": t1,
                    "dedup_key": str(uuid4()),
                },
                # Sai device_id -> FOREIGN_NOTIFICATION
                {
                    "notification_id": nid_a,
                    "device_id": self.device_b,
                    "event_type": "OPENED",
                    "occurred_at": t3,
                    "dedup_key": str(uuid4()),
                },
                # Notification đã xóa mềm -> FOREIGN_NOTIFICATION
                {
                    "notification_id": nid_deleted,
                    "device_id": self.device_a,
                    "event_type": "DELIVERED",
                    "occurred_at": t1,
                    "dedup_key": str(uuid4()),
                },
                # Notification không tồn tại -> FOREIGN_NOTIFICATION
                {
                    "notification_id": str(uuid4()),
                    "device_id": self.device_a,
                    "event_type": "DELIVERED",
                    "occurred_at": t1,
                    "dedup_key": str(uuid4()),
                },
            ]
        }

        resp = self.client.post("/events", json=batch)
        self.assertEqual(resp.status_code, 202)
        body = resp.json()
        self.assertEqual(body["accepted"], 2)
        self.assertEqual(body["duplicates"], 1)
        self.assertEqual(
            body["rejected"],
            [
                {"index": 3, "reason": "FOREIGN_NOTIFICATION"},
                {"index": 4, "reason": "FOREIGN_NOTIFICATION"},
                {"index": 5, "reason": "FOREIGN_NOTIFICATION"},
            ],
        )

        # Gửi lại DELIVERED + thêm OPENED -> 1 duplicate, 1 accepted
        resp2 = self.client.post(
            "/events",
            json={
                "events": [
                    {
                        "notification_id": nid_a,
                        "device_id": self.device_a,
                        "event_type": "DELIVERED",
                        "occurred_at": t1,
                        "dedup_key": str(uuid4()),
                    },
                    {
                        "notification_id": nid_a,
                        "device_id": self.device_a,
                        "event_type": "OPENED",
                        "occurred_at": t3,
                        "dedup_key": str(uuid4()),
                    },
                ]
            },
        )
        self.assertEqual(resp2.status_code, 202)
        self.assertEqual(resp2.json()["accepted"], 1)
        self.assertEqual(resp2.json()["duplicates"], 1)
        self.assertEqual(resp2.json()["rejected"], [])

        # GET /notifications/{id}/events
        ev_resp = self.client.get(f"/notifications/{nid_a}/events")
        self.assertEqual(ev_resp.status_code, 200)
        ev_body = ev_resp.json()
        self.assertEqual(ev_body["notification_id"], nid_a)
        self.assertEqual(
            [e["event_type"] for e in ev_body["events"]],
            ["DELIVERED", "DISPLAYED", "OPENED"],
        )
        self.assertEqual(ev_body["events"][0]["meta"], {"channel_id": "notifi_default"})

        # Notification bị xóa mềm hoặc không tồn tại -> 404
        self.assertEqual(self.client.get(f"/notifications/{nid_deleted}/events").status_code, 404)
        self.assertEqual(self.client.get(f"/notifications/{uuid4()}/events").status_code, 404)

    def test_post_events_batch_limits(self) -> None:
        # 0 events -> 422
        r_empty = self.client.post("/events", json={"events": []})
        self.assertEqual(r_empty.status_code, 422)

        # 51 events -> 413 Payload Too Large
        nid = self._create_notification(self.device_a)
        too_many = [
            {
                "notification_id": nid,
                "device_id": self.device_a,
                "event_type": "DELIVERED",
                "occurred_at": now_utc(),
                "dedup_key": str(uuid4()),
            }
            for _ in range(51)
        ]
        r_over = self.client.post("/events", json={"events": too_many})
        self.assertEqual(r_over.status_code, 413)

    def test_sweeper_cleans_expired_idempotency_keys_and_old_events(self) -> None:
        nid_fresh = self._create_notification(self.device_a)
        nid_old = str(uuid4())
        old_ts = _utc_offset(-40 * 86400)
        fresh_ts = now_utc()

        conn = get_connection(self.db_path)
        try:
            with transaction(conn):
                # 1. Expired & valid idempotency keys
                conn.execute(
                    "INSERT INTO idempotency_keys VALUES ('anonymous','notifications','k-expired','h1',?,?,?)",
                    (nid_fresh, old_ts, _utc_offset(-120)),
                )
                conn.execute(
                    "INSERT INTO idempotency_keys VALUES ('anonymous','notifications','k-valid','h2',?,?,?)",
                    (nid_fresh, fresh_ts, _utc_offset(3600)),
                )

                # 2. Old notification with an event (test FK-safe cascade delete)
                conn.execute(
                    "INSERT INTO notifications (id, device_id, title, body, mode, status, "
                    "attempt_count, created_at, updated_at, accepted_at) "
                    "VALUES (?, ?, 'Old', 'Body', 'NORMAL', 'ACCEPTED_BY_FCM', 1, ?, ?, ?)",
                    (nid_old, self.device_a, old_ts, old_ts, old_ts),
                )
                conn.execute(
                    "INSERT INTO notification_events (notification_id, device_id, event_type, "
                    "occurred_at, received_at, dedup_key) VALUES (?, ?, 'DELIVERED', ?, ?, ?)",
                    (nid_old, self.device_a, old_ts, old_ts, str(uuid4())),
                )

                # 3. Old event on a fresh notification (deleted by _cleanup_expired_events)
                conn.execute(
                    "INSERT INTO notification_events (notification_id, device_id, event_type, "
                    "occurred_at, received_at, dedup_key) VALUES (?, ?, 'DELIVERED', ?, ?, ?)",
                    (nid_fresh, self.device_a, old_ts, old_ts, str(uuid4())),
                )
                # 4. Fresh event on fresh notification (kept)
                conn.execute(
                    "INSERT INTO notification_events (notification_id, device_id, event_type, "
                    "occurred_at, received_at, dedup_key) VALUES (?, ?, 'OPENED', ?, ?, ?)",
                    (nid_fresh, self.device_a, fresh_ts, fresh_ts, str(uuid4())),
                )
        finally:
            conn.close()

        with patch("app.sweeper.inspect_rq_job", return_value=("missing", None)):
            summary = run_sweep_once()

        self.assertEqual(summary["retention_deleted"], 1)
        self.assertEqual(summary["idempotency_deleted"], 1)
        self.assertEqual(summary["events_deleted"], 1)

        conn = get_connection(self.db_path)
        try:
            idem_keys = [
                r["idem_key"] for r in conn.execute("SELECT idem_key FROM idempotency_keys").fetchall()
            ]
            self.assertEqual(idem_keys, ["k-valid"])

            remaining_events = [
                r["event_type"]
                for r in conn.execute(
                    "SELECT event_type FROM notification_events WHERE notification_id = ?",
                    (nid_fresh,),
                ).fetchall()
            ]
            self.assertEqual(remaining_events, ["OPENED"])
        finally:
            conn.close()


def test_live_postgres_end_to_end(pg_dsn: str, monkeypatch) -> None:
    """Kiểm thử end-to-end trên PostgreSQL thật: Auth + Idempotency + Notification + Events + Sweeper."""
    from scripts.create_api_client import create_or_update_api_client

    monkeypatch.setenv("DB_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", pg_dsn)
    monkeypatch.setenv("AUTH_MODE", "on")
    get_settings.cache_clear()
    init_db(pg_dsn)

    svc_id = f"pg-svc-{uuid4().hex[:8]}"
    _, api_key, _ = create_or_update_api_client(
        service_id=svc_id,
        name="PG Test Service",
        priorities=["high", "default", "bulk"],
        db_target=pg_dsn,
    )

    dev_id = str(uuid4())
    now = now_utc()
    conn = get_connection(pg_dsn)
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                "VALUES (?, ?, 'tok_pg_e2e', TRUE, ?)",
                (dev_id, str(uuid4()), now),
            )
    finally:
        conn.close()

    client = TestClient(app)
    try:
        # 1. Auth enforcement
        assert client.post(
            "/notifications",
            json={"device_id": dev_id, "title": "NoKey", "body": "B", "mode": "NORMAL"},
        ).status_code == 401

        # 2. Notification + Idempotency on PostgreSQL
        notif_payload = {
            "device_id": dev_id,
            "title": "PG E2E Notification",
            "body": "Notification + Event tracking on PG",
            "mode": "NORMAL",
            "priority": "high",
        }
        idem_headers = {"X-API-Key": api_key, "Idempotency-Key": f"pg-idem-{uuid4().hex[:8]}"}
        with patch("app.routers.notifications.enqueue_notification", return_value="pg-notif-job"):
            r1 = client.post("/notifications", json=notif_payload, headers=idem_headers)
            r2 = client.post("/notifications", json=notif_payload, headers=idem_headers)
        assert r1.status_code == 202
        assert r2.status_code == 202
        assert r1.json()["id"] == r2.json()["id"]
        nid = r1.json()["id"]

        # 3. Worker sends notification on PostgreSQL
        with patch("app.worker.send_fcm_message", return_value="pg-ok"):
            process_notification(nid)

        detail = client.get(f"/notifications/{nid}").json()
        assert detail["status"] == "ACCEPTED_BY_FCM"
        assert detail["source_service"] == svc_id

        # 4. Event Tracking + dedup on PostgreSQL
        ev_resp = client.post(
            "/events",
            json={
                "events": [
                    {
                        "notification_id": nid,
                        "device_id": dev_id,
                        "event_type": "DELIVERED",
                        "occurred_at": now,
                        "dedup_key": str(uuid4()),
                    },
                    {
                        "notification_id": nid,
                        "device_id": dev_id,
                        "event_type": "DELIVERED",
                        "occurred_at": now,
                        "dedup_key": str(uuid4()),
                    },
                    {
                        "notification_id": nid,
                        "device_id": dev_id,
                        "event_type": "OPENED",
                        "occurred_at": now,
                        "dedup_key": str(uuid4()),
                    },
                ]
            },
        )
        assert ev_resp.status_code == 202
        assert ev_resp.json()["accepted"] == 2
        assert ev_resp.json()["duplicates"] == 1

        timeline = client.get(f"/notifications/{nid}/events").json()
        assert [e["event_type"] for e in timeline["events"]] == ["DELIVERED", "OPENED"]

        # 5. Sweeper runs cleanly on PostgreSQL
        with patch("app.sweeper.inspect_rq_job", return_value=("missing", None)):
            summary = run_sweep_once()
        assert "idempotency_deleted" in summary
        assert "events_deleted" in summary
    finally:
        conn = get_connection(pg_dsn)
        try:
            with transaction(conn):
                conn.execute("DELETE FROM notification_events WHERE device_id = ?", (dev_id,))
                conn.execute(
                    "DELETE FROM attempts WHERE notification_id IN (SELECT id FROM notifications WHERE device_id = ?)",
                    (dev_id,),
                )
                conn.execute("DELETE FROM notifications WHERE device_id = ?", (dev_id,))
                conn.execute("DELETE FROM idempotency_keys WHERE service_id = ?", (svc_id,))
                conn.execute("DELETE FROM devices WHERE id = ?", (dev_id,))
                conn.execute("DELETE FROM api_clients WHERE service_id = ?", (svc_id,))
        finally:
            conn.close()
