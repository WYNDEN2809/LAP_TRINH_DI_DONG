"""PostgreSQL connection pool (psycopg 3) và adapter tương thích SQLite interface."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import threading
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

_SCHEMA_PG_FILE = Path(__file__).with_name("schema_pg.sql")

_pool_lock = threading.Lock()
_pools: dict[tuple[str, int], ConnectionPool] = {}


def _reset_pools_in_child() -> None:
    """Đảm bảo worker fork không dùng lại connection pool của tiến trình cha."""
    _pools.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_pools_in_child)


def to_iso_utc(value: Any) -> Any:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        if dt_utc.microsecond:
            return dt_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, UUID):
        return str(value)
    return value


class _PgRow(dict):
    """Dict row hỗ trợ cả truy cập theo tên cột và chỉ số nguyên như sqlite3.Row."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _normalize_row(row: dict[str, Any] | None) -> _PgRow | None:
    if row is None:
        return None
    return _PgRow({k: to_iso_utc(v) for k, v in row.items()})


def qmark_to_percent(sql: str) -> str:
    """Chuyển placeholder `?` ngoài chuỗi literal sang `%s` cho psycopg3."""
    if "?" not in sql:
        return sql
    out: list[str] = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PgCursorAdapter:
    def __init__(self, cursor: psycopg.Cursor[dict[str, Any]]) -> None:
        self._cursor = cursor

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    def fetchone(self) -> _PgRow | None:
        return _normalize_row(self._cursor.fetchone())

    def fetchall(self) -> list[_PgRow]:
        return [_normalize_row(r) for r in self._cursor.fetchall() if r is not None]

    def __iter__(self):
        for row in self._cursor:
            norm = _normalize_row(row)
            if norm is not None:
                yield norm


class PgConnectionAdapter:
    """Bọc psycopg.Connection lấy từ pool để giữ API giống sqlite3.Connection."""

    def __init__(self, raw: psycopg.Connection[dict[str, Any]], pool: ConnectionPool) -> None:
        self._raw: psycopg.Connection[dict[str, Any]] | None = raw
        self._pool = pool

    @property
    def raw(self) -> psycopg.Connection[dict[str, Any]]:
        if self._raw is None:
            raise RuntimeError("PostgreSQL connection đã được đóng")
        return self._raw

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> _PgCursorAdapter:
        pg_sql = qmark_to_percent(sql)
        if params is None or (len(params) == 0 and "%s" not in pg_sql):
            cur = self.raw.execute(pg_sql)
        else:
            cur = self.raw.execute(pg_sql, params)
        return _PgCursorAdapter(cur)

    def executescript(self, sql_script: str) -> None:
        self.raw.execute(sql_script)

    def close(self) -> None:
        if self._raw is not None:
            raw = self._raw
            self._raw = None
            self._pool.putconn(raw)


def _get_pool(database_url: str | None = None) -> ConnectionPool:
    settings = get_settings()
    dsn = database_url or settings.database_url
    key = (dsn, os.getpid())
    with _pool_lock:
        pool = _pools.get(key)
        if pool is None:
            pool = ConnectionPool(
                conninfo=dsn,
                min_size=settings.db_pool_min,
                max_size=settings.db_pool_max,
                kwargs={"autocommit": True, "row_factory": dict_row},
                open=True,
            )
            _pools[key] = pool
        return pool


def close_pool() -> None:
    with _pool_lock:
        for pool in _pools.values():
            try:
                pool.close()
            except Exception:
                pass
        _pools.clear()


def get_connection(database_url: str | None = None) -> PgConnectionAdapter:
    pool = _get_pool(database_url)
    raw = pool.getconn()
    return PgConnectionAdapter(raw, pool)


def init_db(database_url: str | None = None) -> None:
    schema_sql = _SCHEMA_PG_FILE.read_text(encoding="utf-8")
    conn = get_connection(database_url)
    try:
        conn.executescript(schema_sql)
    finally:
        conn.close()


@contextmanager
def transaction(conn: PgConnectionAdapter) -> Generator[PgConnectionAdapter, None, None]:
    with conn.raw.transaction():
        yield conn


def get_db() -> Generator[PgConnectionAdapter, None, None]:
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()
