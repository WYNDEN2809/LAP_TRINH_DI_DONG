"""Pytest fixtures hỗ trợ kiểm thử SQLite mặc định và PostgreSQL tùy chọn."""

import os
from pathlib import Path
import sys

import pytest

SERVER_DIR = Path(__file__).resolve().parent.parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app.config import get_settings  # noqa: E402
from app.db import close_pool  # noqa: E402
from app.queue import clear_redis_pools  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_caches(monkeypatch):
    monkeypatch.setenv("DB_BACKEND", os.getenv("TEST_DB_BACKEND", "sqlite"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
    clear_redis_pools()
    close_pool()


@pytest.fixture()
def pg_dsn():
    dsn = os.getenv("TEST_POSTGRES_URL", "").strip()
    if not dsn:
        pytest.skip("TEST_POSTGRES_URL chưa được cấu hình")
    return dsn
