"""Database abstraction layer (PostgreSQL pool hoặc SQLite legacy/fallback)."""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from app import db_legacy
from app.config import get_settings


def now_utc() -> str:
    """Trả thời gian UTC ISO-8601 kèm hậu tố Z (spec §4)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_after(seconds: float) -> str:
    """Trả mốc thời gian UTC ISO-8601 sau hiện tại `seconds` giây."""
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_postgres() -> bool:
    return get_settings().db_backend == "postgres"


def _target_uses_postgres(db_target: str | None) -> bool:
    if db_target is not None:
        if db_target.startswith(("postgres://", "postgresql://")):
            return True
        return False
    return is_postgres()


def get_connection(db_target: str | None = None) -> Any:
    if _target_uses_postgres(db_target):
        from app.db.postgres import get_connection as pg_get_connection

        return pg_get_connection(db_target)
    return db_legacy.get_connection(db_target)


def init_db(db_target: str | None = None) -> None:
    if _target_uses_postgres(db_target):
        from app.db.postgres import init_db as pg_init_db

        pg_init_db(db_target)
        return
    db_legacy.init_db(db_target)


@contextmanager
def transaction(conn: Any) -> Generator[Any, None, None]:
    if hasattr(conn, "raw"):
        from app.db.postgres import transaction as pg_transaction

        with pg_transaction(conn):
            yield conn
        return
    with db_legacy.transaction(conn):
        yield conn


def get_db() -> Generator[Any, None, None]:
    if is_postgres():
        from app.db.postgres import get_db as pg_get_db

        yield from pg_get_db()
        return
    yield from db_legacy.get_db()


def close_pool() -> None:
    if is_postgres():
        from app.db.postgres import close_pool as pg_close_pool

        pg_close_pool()
