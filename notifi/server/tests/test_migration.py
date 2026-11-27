"""Tests cho script migrate_sqlite_to_pg.py (mock PG hoặc live PG nếu có TEST_POSTGRES_URL)."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db_legacy import get_connection, init_db, now_utc, transaction  # noqa: E402
from scripts.migrate_sqlite_to_pg import migrate_sqlite_to_pg  # noqa: E402


class _FakeResult:
    def __init__(self, count: int) -> None:
        self._count = count

    def fetchone(self):
        return (self._count,)


class _FakePgConn:
    def __init__(self, mismatch_table: str | None = None) -> None:
        self.executed: list[tuple[str, tuple | None]] = []
        self.inserted_ids: dict[str, list[str]] = {
            "devices": [],
            "notifications": [],
            "attempts": [],
        }
        self.mismatch_table = mismatch_table

    @contextmanager
    def transaction(self):
        yield self

    def execute(self, sql: str, params=None):
        self.executed.append((sql, params))
        if "INSERT INTO devices" in sql and params:
            self.inserted_ids["devices"].append(params[0])
        elif "INSERT INTO notifications" in sql and params:
            self.inserted_ids["notifications"].append(params[0])
        elif "INSERT INTO attempts" in sql and params:
            self.inserted_ids["attempts"].append(params[0])
        elif "SELECT COUNT(*) FROM " in sql and params:
            table = sql.split("SELECT COUNT(*) FROM ")[1].split()[0]
            if self.mismatch_table == table:
                return _FakeResult(0)
            return _FakeResult(len(params[0]))
        return _FakeResult(0)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class TestMigrateSqliteToPg(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.sqlite_path = str(Path(self._tmpdir.name) / "source.db")
        init_db(self.sqlite_path)
        self.dev_id = str(uuid4())
        self.notif_id = str(uuid4())
        self.att_id = str(uuid4())
        now = now_utc()
        conn = get_connection(self.sqlite_path)
        try:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at) "
                    "VALUES (?, ?, 'tok', 1, ?)",
                    (self.dev_id, str(uuid4()), now),
                )
                conn.execute(
                    "INSERT INTO notifications (id, device_id, title, body, mode, status, "
                    "attempt_count, created_at, updated_at) VALUES (?, ?, 'T', 'B', 'NORMAL', "
                    "'ACCEPTED_BY_FCM', 1, ?, ?)",
                    (self.notif_id, self.dev_id, now, now),
                )
                conn.execute(
                    "INSERT INTO attempts (id, notification_id, number, started_at, finished_at, "
                    "result, error_source) VALUES (?, ?, 1, ?, ?, 'ACCEPTED', 'FCM')",
                    (self.att_id, self.notif_id, now, now),
                )
        finally:
            conn.close()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_missing_sqlite_file_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            migrate_sqlite_to_pg(str(Path(self._tmpdir.name) / "none.db"), "postgresql://x")

    def test_migrate_orders_devices_notifications_attempts_and_verifies_counts(self) -> None:
        fake_pg = _FakePgConn()
        with patch("scripts.migrate_sqlite_to_pg.psycopg.connect", return_value=fake_pg):
            counts = migrate_sqlite_to_pg(self.sqlite_path, "postgresql://fake")

        self.assertEqual(counts, {"devices": 1, "notifications": 1, "attempts": 1})
        self.assertEqual(fake_pg.inserted_ids["devices"], [self.dev_id])
        self.assertEqual(fake_pg.inserted_ids["notifications"], [self.notif_id])
        self.assertEqual(fake_pg.inserted_ids["attempts"], [self.att_id])

    def test_migrate_aborts_when_row_count_mismatches(self) -> None:
        fake_pg = _FakePgConn(mismatch_table="notifications")
        with patch("scripts.migrate_sqlite_to_pg.psycopg.connect", return_value=fake_pg):
            with self.assertRaises(RuntimeError):
                migrate_sqlite_to_pg(self.sqlite_path, "postgresql://fake")


def test_live_postgres_migration_roundtrip(pg_dsn: str, tmp_path: Path) -> None:
    sqlite_file = str(tmp_path / "live_src.db")
    init_db(sqlite_file)
    dev_id = str(uuid4())
    notif_id = str(uuid4())
    att_id = str(uuid4())
    now = now_utc()
    conn = sqlite3.connect(sqlite_file)
    try:
        conn.execute(
            "INSERT INTO devices VALUES (?, ?, 'tok', 1, ?)",
            (dev_id, str(uuid4()), now),
        )
        conn.execute(
            "INSERT INTO notifications (id, device_id, title, body, mode, status, "
            "attempt_count, created_at, updated_at) VALUES (?, ?, 'T', 'B', 'NORMAL', "
            "'ACCEPTED_BY_FCM', 1, ?, ?)",
            (notif_id, dev_id, now, now),
        )
        conn.execute(
            "INSERT INTO attempts (id, notification_id, number, started_at, finished_at, "
            "result, error_source) VALUES (?, ?, 1, ?, ?, 'ACCEPTED', 'FCM')",
            (att_id, notif_id, now, now),
        )
        conn.commit()
    finally:
        conn.close()

    counts = migrate_sqlite_to_pg(sqlite_file, pg_dsn)
    assert counts == {"devices": 1, "notifications": 1, "attempts": 1}
