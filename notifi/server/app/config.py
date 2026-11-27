"""Cấu hình ứng dụng đọc từ biến môi trường (Scale Foundation)."""

from dataclasses import dataclass
from functools import lru_cache
import os
from typing import Literal

DbBackend = Literal["postgres", "sqlite"]


def _parse_bool(raw: str, default: bool) -> bool:
    val = raw.strip().lower()
    if not val:
        return default
    if val in {"1", "true", "on", "yes"}:
        return True
    if val in {"0", "false", "off", "no"}:
        return False
    return default


def _resolve_db_backend(db_url: str, db_path_env: str) -> DbBackend:
    explicit = os.getenv("DB_BACKEND", "").strip().lower()
    if explicit in {"postgres", "postgresql", "pg"}:
        return "postgres"
    if explicit == "sqlite":
        return "sqlite"

    # Nếu test hoặc legacy set DATABASE_PATH hoặc URL sqlite -> chọn sqlite để giữ tương thích.
    if db_path_env:
        return "sqlite"
    if db_url.startswith(("postgres://", "postgresql://")):
        return "postgres"
    return "sqlite"


def _resolve_database_path(db_url: str, db_path_env: str) -> str:
    if db_path_env:
        return db_path_env
    if db_url.startswith("sqlite:////"):
        return "/" + db_url.removeprefix("sqlite:////")
    if db_url.startswith("sqlite:///"):
        return db_url.removeprefix("sqlite:///")
    return "./data/notifi.db"


@dataclass(frozen=True)
class Settings:
    db_backend: DbBackend
    database_url: str
    database_path: str
    db_pool_min: int
    db_pool_max: int
    redis_url: str
    redis_queue_name: str
    queue_timeout_sec: float
    fcm_credentials_path: str | None
    fcm_call_timeout: float
    web_device_id: str
    retry_base_sec: float
    retry_max_sec: float
    retry_max_attempts: int
    retry_jitter: bool
    processing_stale_sec: int
    unknown_stale_sec: int
    sweep_interval_sec: int
    retention_days: int
    retention_batch_size: int
    default_page_limit: int
    max_page_limit: int
    auth_mode: str
    idempotency_ttl_hours: int


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    db_url = os.getenv("DATABASE_URL", "").strip()
    db_path_env = os.getenv("DATABASE_PATH", "").strip()
    db_backend = _resolve_db_backend(db_url, db_path_env)

    if db_backend == "postgres" and not db_url.startswith(("postgres://", "postgresql://")):
        db_url = "postgresql://notifi:notifi@postgres:5432/notifi"

    cred_path = (
        os.getenv("FCM_CREDENTIALS_PATH", "").strip()
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        or None
    )
    queue_name = (
        os.getenv("REDIS_QUEUE_NAME", "").strip()
        or os.getenv("QUEUE_NAME", "").strip()
        or "notifi"
    )
    return Settings(
        db_backend=db_backend,
        database_url=db_url,
        database_path=_resolve_database_path(db_url, db_path_env),
        db_pool_min=max(1, int(os.getenv("DB_POOL_MIN", "2"))),
        db_pool_max=max(2, int(os.getenv("DB_POOL_MAX", "10"))),
        redis_url=os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0").strip(),
        redis_queue_name=queue_name,
        queue_timeout_sec=float(os.getenv("QUEUE_TIMEOUT_SEC", "5")),
        fcm_credentials_path=cred_path,
        fcm_call_timeout=float(os.getenv("FCM_CALL_TIMEOUT", "20")),
        web_device_id=os.getenv("WEB_DEVICE_ID", "").strip(),
        retry_base_sec=max(1.0, float(os.getenv("RETRY_BASE_SEC", "5"))),
        retry_max_sec=max(1.0, float(os.getenv("RETRY_MAX_SEC", "120"))),
        retry_max_attempts=max(1, int(os.getenv("RETRY_MAX_ATTEMPTS", "3"))),
        retry_jitter=_parse_bool(os.getenv("RETRY_JITTER", "on"), default=True),
        processing_stale_sec=max(10, int(os.getenv("PROCESSING_STALE_SEC", "120"))),
        unknown_stale_sec=max(10, int(os.getenv("UNKNOWN_STALE_SEC", "60"))),
        sweep_interval_sec=max(5, int(os.getenv("SWEEP_INTERVAL_SEC", "30"))),
        retention_days=max(1, int(os.getenv("RETENTION_DAYS", "30"))),
        retention_batch_size=max(100, int(os.getenv("RETENTION_BATCH_SIZE", "5000"))),
        default_page_limit=max(1, int(os.getenv("DEFAULT_PAGE_LIMIT", "50"))),
        max_page_limit=max(1, int(os.getenv("MAX_PAGE_LIMIT", "200"))),
        auth_mode=os.getenv("AUTH_MODE", "off").strip().lower() or "off",
        idempotency_ttl_hours=max(1, int(os.getenv("IDEMPOTENCY_TTL_HOURS", "24"))),
    )
