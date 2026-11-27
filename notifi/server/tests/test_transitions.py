import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from app.db import get_connection, init_db, now_utc, transaction
from app.state import clear_next_retry_at, set_next_retry_at, transition


class TestSchemaAndTransitions(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "test.db")
        init_db(self.db_path)
        self.conn = get_connection(self.db_path)
        self.device_id = str(uuid4())
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                "VALUES (?, ?, 'tok_secret', 1, ?)",
                (self.device_id, str(uuid4()), now_utc()),
            )

    def tearDown(self) -> None:
        self.conn.close()
        self._tmpdir.cleanup()

    def _insert_notification(self, status: str = "CREATED", attempt_count: int = 0) -> str:
        jid = str(uuid4())
        now = now_utc()
        with transaction(self.conn):
            self.conn.execute(
                """
                INSERT INTO notifications (
                    id, device_id, title, body, mode, status,
                    attempt_count, created_at, updated_at
                ) VALUES (?, ?, 'Tiêu đề', 'Nội dung', 'NORMAL', ?, ?, ?, ?)
                """,
                (jid, self.device_id, status, attempt_count, now, now),
            )
        return jid

    def test_migrate_from_m1_devices_only_db(self) -> None:
        m1_path = str(Path(self._tmpdir.name) / "m1.db")
        conn = sqlite3.connect(m1_path)
        conn.executescript(
            """
            CREATE TABLE devices (
                id TEXT PRIMARY KEY,
                installation_id TEXT NOT NULL UNIQUE,
                fcm_token TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
                updated_at TEXT NOT NULL
            );
            INSERT INTO devices VALUES ('d1', 'i1', 'tok', 1, '2026-11-16T00:00:00Z');
            """
        )
        conn.close()

        init_db(m1_path)
        migrated = get_connection(m1_path)
        try:
            tables = {
                r[0]
                for r in migrated.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            self.assertTrue({"devices", "notifications", "attempts"}.issubset(tables))
            dev = migrated.execute("SELECT id FROM devices WHERE id='d1'").fetchone()
            self.assertIsNotNone(dev)
        finally:
            migrated.close()

    def test_valid_transitions_happy_path(self) -> None:
        jid = self._insert_notification("CREATED", 0)
        with transaction(self.conn):
            self.assertTrue(transition(self.conn, jid, ["CREATED"], "QUEUED"))
            self.assertTrue(
                transition(
                    self.conn,
                    jid,
                    ["CREATED", "QUEUED", "UNKNOWN"],
                    "PROCESSING",
                    expect_attempt_count=0,
                )
            )
            self.assertTrue(
                transition(
                    self.conn,
                    jid,
                    ["PROCESSING"],
                    "ACCEPTED_BY_FCM",
                    accepted_at=now_utc(),
                )
            )

        row = self.conn.execute("SELECT status, accepted_at FROM notifications WHERE id=?", (jid,)).fetchone()
        self.assertEqual(row["status"], "ACCEPTED_BY_FCM")
        self.assertIsNotNone(row["accepted_at"])

    def test_valid_retry_wait_and_clear_next_retry_at(self) -> None:
        jid = self._insert_notification("PROCESSING", 1)
        with transaction(self.conn):
            self.assertTrue(
                transition(
                    self.conn,
                    jid,
                    ["PROCESSING"],
                    "RETRY_WAIT",
                    next_retry_at="2026-11-16T12:00:05Z",
                )
            )
            self.assertTrue(set_next_retry_at(self.conn, jid, "2026-11-16T12:00:10Z"))

        row = self.conn.execute(
            "SELECT status, next_retry_at FROM notifications WHERE id=?", (jid,)
        ).fetchone()
        self.assertEqual(row["status"], "RETRY_WAIT")
        self.assertEqual(row["next_retry_at"], "2026-11-16T12:00:10Z")

        with transaction(self.conn):
            self.assertTrue(transition(self.conn, jid, ["RETRY_WAIT"], "PROCESSING"))

        row = self.conn.execute(
            "SELECT status, next_retry_at FROM notifications WHERE id=?", (jid,)
        ).fetchone()
        self.assertEqual(row["status"], "PROCESSING")
        self.assertIsNone(row["next_retry_at"])

        with transaction(self.conn):
            self.assertTrue(
                transition(
                    self.conn,
                    jid,
                    ["PROCESSING"],
                    "RETRY_WAIT",
                    next_retry_at="2026-11-16T12:00:20Z",
                )
            )
            self.assertTrue(clear_next_retry_at(self.conn, jid))

        row = self.conn.execute("SELECT next_retry_at FROM notifications WHERE id=?", (jid,)).fetchone()
        self.assertIsNone(row["next_retry_at"])

    def test_invalid_transitions_outside_spec_table_return_false(self) -> None:
        jid_accepted = self._insert_notification("ACCEPTED_BY_FCM", 1)
        jid_failed = self._insert_notification("FAILED", 3)
        jid_queued = self._insert_notification("QUEUED", 0)
        jid_queued_attempted = self._insert_notification("QUEUED", 1)

        with transaction(self.conn):
            # Terminal states cannot transition anywhere
            self.assertFalse(transition(self.conn, jid_accepted, ["ACCEPTED_BY_FCM"], "QUEUED"))
            self.assertFalse(transition(self.conn, jid_accepted, ["ACCEPTED_BY_FCM"], "FAILED", error_code="PERMANENT_ERROR"))
            self.assertFalse(transition(self.conn, jid_failed, ["FAILED"], "QUEUED"))
            self.assertFalse(transition(self.conn, jid_failed, ["FAILED"], "PROCESSING"))

            # Skipped states outside spec §6.2
            self.assertFalse(transition(self.conn, jid_queued, ["QUEUED"], "ACCEPTED_BY_FCM"))
            self.assertFalse(transition(self.conn, jid_queued, ["QUEUED"], "RETRY_WAIT", next_retry_at=now_utc()))
            self.assertFalse(transition(self.conn, jid_queued, ["CREATED"], "PROCESSING"))

            # CREATED/QUEUED/UNKNOWN -> PROCESSING only allowed when attempt_count == 0
            self.assertFalse(transition(self.conn, jid_queued_attempted, ["QUEUED"], "PROCESSING"))
            self.assertFalse(
                transition(
                    self.conn,
                    jid_queued_attempted,
                    ["QUEUED"],
                    "PROCESSING",
                    expect_attempt_count=1,
                )
            )

    def test_invariant_guards_reject_misplaced_fields(self) -> None:
        jid = self._insert_notification("PROCESSING", 1)
        with self.assertRaises(ValueError):
            transition(self.conn, jid, ["PROCESSING"], "ACCEPTED_BY_FCM", next_retry_at=now_utc())
        with self.assertRaises(ValueError):
            transition(self.conn, jid, ["PROCESSING"], "RETRY_WAIT", error_code="PERMANENT_ERROR")
        with self.assertRaises(ValueError):
            transition(self.conn, jid, ["PROCESSING"], "FAILED", error_code="NOT_A_CODE")
