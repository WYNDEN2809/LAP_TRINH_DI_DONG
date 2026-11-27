#!/usr/bin/env python3
"""CLI tạo hoặc xoay X-API-Key cho các service nghiệp vụ trong bảng api_clients (US1).

Ví dụ:
    python scripts/create_api_client.py --service-id auth --name "Auth Service" --priorities high,default
    python scripts/create_api_client.py --service-id marketing --name "Marketing" --priorities default,bulk
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import sys

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
for candidate in (SCRIPT_ROOT / "server", SCRIPT_ROOT):
    if (candidate / "app").is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))
        break

from app.auth import ALL_PRIORITIES, hash_api_key  # noqa: E402
from app.db import get_connection, init_db, now_utc, transaction  # noqa: E402


def create_or_update_api_client(
    service_id: str,
    name: str,
    priorities: list[str],
    raw_api_key: str | None = None,
    db_target: str | None = None,
) -> tuple[str, str, list[str]]:
    clean_service_id = service_id.strip()
    if not clean_service_id:
        raise ValueError("service_id không được rỗng")

    normalized_prios = sorted(
        {p.strip().lower() for p in priorities if p.strip()},
        key=lambda x: ("high", "default", "bulk").index(x) if x in ALL_PRIORITIES else 99,
    )
    invalid = [p for p in normalized_prios if p not in ALL_PRIORITIES]
    if invalid or not normalized_prios:
        raise ValueError(f"Danh sách priority không hợp lệ: {priorities} (hợp lệ: high, default, bulk)")

    api_key = (raw_api_key or "").strip() or f"ntf_{secrets.token_urlsafe(32)}"
    key_hash = hash_api_key(api_key)
    allowed_json = json.dumps(normalized_prios)
    now = now_utc()

    init_db(db_target)
    conn = get_connection(db_target)
    try:
        with transaction(conn):
            conn.execute(
                """
                INSERT INTO api_clients (
                    service_id, name, key_hash, allowed_priorities, is_active, created_at
                ) VALUES (?, ?, ?, ?, TRUE, ?)
                ON CONFLICT(service_id) DO UPDATE SET
                    name = excluded.name,
                    key_hash = excluded.key_hash,
                    allowed_priorities = excluded.allowed_priorities,
                    is_active = TRUE
                """,
                (clean_service_id, name.strip() or clean_service_id, key_hash, allowed_json, now),
            )
    finally:
        conn.close()

    return clean_service_id, api_key, normalized_prios


def main() -> None:
    parser = argparse.ArgumentParser(description="Tạo hoặc cập nhật API key cho service gọi Notifi")
    parser.add_argument("--service-id", required=True, help="Mã định danh service (vd: auth, order, marketing)")
    parser.add_argument("--name", default="", help="Tên hiển thị của service")
    parser.add_argument(
        "--priorities",
        default="default,bulk",
        help="Các priority được phép, cách nhau bởi dấu phẩy (mặc định: default,bulk)",
    )
    parser.add_argument("--api-key", default="", help="Tùy chọn chỉ định key thô (để trống để tự sinh)")
    parser.add_argument(
        "--db",
        default=None,
        help="Tùy chọn đường dẫn SQLite hoặc PostgreSQL URL (mặc định đọc từ biến môi trường)",
    )
    args = parser.parse_args()

    prios = [p for p in args.priorities.split(",") if p.strip()]
    service_id, api_key, normalized = create_or_update_api_client(
        service_id=args.service_id,
        name=args.name or args.service_id,
        priorities=prios,
        raw_api_key=args.api_key or None,
        db_target=args.db,
    )
    print(f"Đã tạo/cập nhật API client thành công:")
    print(f"  service_id         : {service_id}")
    print(f"  allowed_priorities : {normalized}")
    print(f"  X-API-Key          : {api_key}")
    print("Lưu ý: Key thô chỉ hiển thị một lần này; DB chỉ lưu SHA-256 hash.")


if __name__ == "__main__":
    main()
