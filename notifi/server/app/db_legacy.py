"""Kết nối SQLite (WAL) legacy/fallback, khởi tạo schema và helper transaction."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from app.config import get_settings

_SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def now_utc() -> str:
    """Trả thời gian UTC ISO-8601 kèm hậu tố Z (spec §4)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_after(seconds: float) -> str:
    """Trả mốc thời gian UTC ISO-8601 sau hiện tại `seconds` giây."""
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or get_settings().database_path
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def _migrate_sqlite_columns(conn: sqlite3.Connection) -> None:
    """Bổ sung cột mới nếu mở từ SQLite schema cũ (tương thích backward)."""
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(notifications)").fetchall()
    }
    migrations = [
        ("priority", "ALTER TABLE notifications ADD COLUMN priority TEXT NOT NULL DEFAULT 'default'"),
        ("channel_id", "ALTER TABLE notifications ADD COLUMN channel_id TEXT"),
        ("correlation_id", "ALTER TABLE notifications ADD COLUMN correlation_id TEXT"),
        ("deleted_at", "ALTER TABLE notifications ADD COLUMN deleted_at TEXT"),
        ("retried_from_id", "ALTER TABLE notifications ADD COLUMN retried_from_id TEXT"),
        ("source_service", "ALTER TABLE notifications ADD COLUMN source_service TEXT NOT NULL DEFAULT 'anonymous'"),
    ]
    for col_name, ddl in migrations:
        if col_name not in cols:
            conn.execute(ddl)


def init_db(db_path: str | None = None) -> None:
    schema_sql = _SCHEMA_FILE.read_text(encoding="utf-8")
    conn = get_connection(db_path)
    try:
        # Tạo bảng mới nếu chưa có; với DB cũ thì bổ sung cột trước khi tạo index mới.
        conn.executescript(
            """
            PRAGMA journal_mode = WAL;
            PRAGMA foreign_keys = ON;
            """
        )
        existing_tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "notifications" in existing_tables:
            _migrate_sqlite_columns(conn)
        conn.executescript(schema_sql)
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Generator[sqlite3.Connection, None, None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def get_db() -> Generator[sqlite3.Connection, None, None]:
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()
