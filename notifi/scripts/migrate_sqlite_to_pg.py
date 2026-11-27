"""Migrate dữ liệu từ SQLite (server/data/notifi.db) sang PostgreSQL theo thứ tự bảng."""

import argparse
import os
from pathlib import Path
import sqlite3
import sys

import psycopg


def _load_schema_pg() -> str:
    root = Path(__file__).resolve().parent.parent
    for candidate in (
        root / "server" / "app" / "db" / "schema_pg.sql",
        root / "app" / "db" / "schema_pg.sql",
    ):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    raise FileNotFoundError("Không tìm thấy app/db/schema_pg.sql")


def migrate_sqlite_to_pg(sqlite_path: str, pg_dsn: str) -> dict[str, int]:
    src_file = Path(sqlite_path)
    if not src_file.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp SQLite: {sqlite_path}")

    sconn = sqlite3.connect(f"file:{src_file.resolve()}?mode=ro", uri=True)
    sconn.row_factory = sqlite3.Row
    try:
        devices = sconn.execute(
            "SELECT id, installation_id, fcm_token, is_active, updated_at FROM devices"
        ).fetchall()

        notif_cols = {
            r["name"]
            for r in sconn.execute("PRAGMA table_info(notifications)").fetchall()
        }
        has_priority = "priority" in notif_cols
        has_channel_id = "channel_id" in notif_cols
        has_correlation_id = "correlation_id" in notif_cols
        has_deleted_at = "deleted_at" in notif_cols

        notifications = sconn.execute(
            f"""
            SELECT id, device_id, title, body, mode, status,
                   {"priority" if has_priority else "'default' AS priority"},
                   {"channel_id" if has_channel_id else "NULL AS channel_id"},
                   attempt_count, next_retry_at, error_code, error,
                   {"correlation_id" if has_correlation_id else "NULL AS correlation_id"},
                   {"deleted_at" if has_deleted_at else "NULL AS deleted_at"},
                   created_at, updated_at, accepted_at
            FROM notifications
            ORDER BY created_at ASC, rowid ASC
            """
        ).fetchall()

        attempts = sconn.execute(
            """
            SELECT id, notification_id, number, started_at, finished_at,
                   result, error_source, error_message
            FROM attempts
            ORDER BY started_at ASC, number ASC
            """
        ).fetchall()
    finally:
        sconn.close()

    with psycopg.connect(pg_dsn) as pconn:
        with pconn.transaction():
            pconn.execute(_load_schema_pg())

            for row in devices:
                pconn.execute(
                    """
                    INSERT INTO devices (id, installation_id, fcm_token, is_active, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        row["id"],
                        row["installation_id"],
                        row["fcm_token"],
                        bool(row["is_active"]),
                        row["updated_at"],
                    ),
                )

            for row in notifications:
                pconn.execute(
                    """
                    INSERT INTO notifications (
                        id, device_id, title, body, mode, status,
                        priority, channel_id, attempt_count, next_retry_at,
                        error_code, error, correlation_id, deleted_at,
                        created_at, updated_at, accepted_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s
                    )
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        row["id"],
                        row["device_id"],
                        row["title"],
                        row["body"],
                        row["mode"],
                        row["status"],
                        row["priority"] or "default",
                        row["channel_id"],
                        row["attempt_count"],
                        row["next_retry_at"],
                        row["error_code"],
                        row["error"],
                        row["correlation_id"],
                        row["deleted_at"],
                        row["created_at"],
                        row["updated_at"],
                        row["accepted_at"],
                    ),
                )

            for row in attempts:
                pconn.execute(
                    """
                    INSERT INTO attempts (
                        id, notification_id, number, started_at, finished_at,
                        result, error_source, error_message
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        row["id"],
                        row["notification_id"],
                        row["number"],
                        row["started_at"],
                        row["finished_at"],
                        row["result"],
                        row["error_source"],
                        row["error_message"],
                    ),
                )

            # Kiểm tra khớp số lượng bản ghi nguồn đã có mặt trong PostgreSQL.
            checks = [
                ("devices", [r["id"] for r in devices]),
                ("notifications", [r["id"] for r in notifications]),
                ("attempts", [r["id"] for r in attempts]),
            ]
            for table, ids in checks:
                if not ids:
                    continue
                found = pconn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE id = ANY(%s::uuid[])",
                    (ids,),
                ).fetchone()[0]
                if found != len(ids):
                    raise RuntimeError(
                        f"Lệch số dòng ở bảng {table}: SQLite={len(ids)}, PostgreSQL={found}"
                    )

    return {
        "devices": len(devices),
        "notifications": len(notifications),
        "attempts": len(attempts),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate SQLite notifi.db sang PostgreSQL")
    parser.add_argument(
        "--sqlite",
        default="server/data/notifi.db",
        help="Đường dẫn tới file SQLite (mặc định: server/data/notifi.db)",
    )
    parser.add_argument(
        "--pg",
        default=os.getenv("DATABASE_URL", "postgresql://notifi:notifi@localhost:5432/notifi"),
        help="PostgreSQL DSN",
    )
    args = parser.parse_args()

    counts = migrate_sqlite_to_pg(args.sqlite, args.pg)
    print(
        f"Migration hoàn tất: devices={counts['devices']}, "
        f"notifications={counts['notifications']}, attempts={counts['attempts']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
