# Data Model: `002-notifi-1k-completion` (PostgreSQL 16 + SQLite parity)

> Mọi bảng/cột mới phải được cập nhật đồng thời ở:
> - **PostgreSQL**: `server/app/db/schema_pg.sql` + Alembic `server/alembic/versions/0002_1k_completion.py`
> - **SQLite (pytest/legacy fallback)**: `server/app/schema.sql` + `server/app/db_legacy.py`

---

## 1. Bảng mới

### 1.1. `api_clients` (US1 — Multi-Producer)
| Cột | PostgreSQL | SQLite | Ràng buộc / Ghi chú |
|---|---|---|---|
| `service_id` | `TEXT PRIMARY KEY` | `TEXT PRIMARY KEY` | Ví dụ: `auth`, `order`, `marketing`, `web-demo` |
| `name` | `TEXT NOT NULL` | `TEXT NOT NULL` | Tên hiển thị |
| `key_hash` | `TEXT NOT NULL UNIQUE` | `TEXT NOT NULL UNIQUE` | SHA-256 hex của `X-API-Key` |
| `allowed_priorities` | `TEXT NOT NULL` | `TEXT NOT NULL` | JSON array (dùng chung 2 DB), ví dụ `'["default","bulk"]'` |
| `is_active` | `BOOLEAN NOT NULL DEFAULT TRUE` | `INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))` | |
| `created_at` | `TIMESTAMPTZ NOT NULL` | `TEXT NOT NULL` | UTC ISO-8601 |

### 1.2. `idempotency_keys` (US1 — Chống gửi trùng 24h)
| Cột | PostgreSQL | SQLite | Ràng buộc / Ghi chú |
|---|---|---|---|
| `service_id` | `TEXT NOT NULL` | `TEXT NOT NULL` | `'anonymous'` khi `AUTH_MODE=off` |
| `endpoint` | `TEXT NOT NULL` | `TEXT NOT NULL` | `'notifications'` \| `'campaigns'` |
| `idem_key` | `TEXT NOT NULL` | `TEXT NOT NULL` | Giá trị từ header `Idempotency-Key` (≤ 128 ký tự) |
| `request_hash` | `TEXT NOT NULL` | `TEXT NOT NULL` | SHA-256 canonical JSON của payload |
| `resource_id` | `UUID NOT NULL` | `TEXT NOT NULL` | `notification_id` hoặc `campaign_id` đã tạo |
| `created_at` | `TIMESTAMPTZ NOT NULL` | `TEXT NOT NULL` | |
| `expires_at` | `TIMESTAMPTZ NOT NULL` | `TEXT NOT NULL` | `created_at + 24h` (Sweeper dọn định kỳ) |

- **Primary Key:** `PRIMARY KEY (service_id, endpoint, idem_key)`
- **Index:** `idx_idempotency_expires ON idempotency_keys(expires_at)`

### 1.3. `campaigns` (US2 — Gửi hàng loạt quy mô ~1.000)
| Cột | PostgreSQL | SQLite | Ràng buộc / Ghi chú |
|---|---|---|---|
| `id` | `UUID PRIMARY KEY` | `TEXT PRIMARY KEY` | UUID4 |
| `title` | `TEXT NOT NULL` | `TEXT NOT NULL` | 1–100 Unicode code points |
| `body` | `TEXT NOT NULL` | `TEXT NOT NULL` | 1–500 Unicode code points |
| `mode` | `TEXT NOT NULL DEFAULT 'NORMAL'` | `TEXT NOT NULL DEFAULT 'NORMAL'` | `CHECK (mode IN ('NORMAL','FAIL_FIRST_TWO','ALWAYS_FAIL'))` |
| `priority` | `TEXT NOT NULL DEFAULT 'bulk'` | `TEXT NOT NULL DEFAULT 'bulk'` | `CHECK (priority IN ('high','default','bulk'))` |
| `channel_id` | `TEXT` | `TEXT` | Android channel optional |
| `target_type` | `TEXT NOT NULL` | `TEXT NOT NULL` | `CHECK (target_type IN ('topic','devices','all_active'))` |
| `target_value` | `TEXT` | `TEXT` | Topic name hoặc JSON array `device_ids` (NULL khi `all_active`) |
| `source_service` | `TEXT NOT NULL DEFAULT 'anonymous'` | `TEXT NOT NULL DEFAULT 'anonymous'` | Tên service gọi vào |
| `correlation_id` | `TEXT` | `TEXT` | |
| `status` | `TEXT NOT NULL` | `TEXT NOT NULL` | `CHECK (status IN ('CREATED','FANOUT','DONE','FAILED','CANCELLED'))` |
| `total_targets` | `INTEGER NOT NULL DEFAULT 0` | `INTEGER NOT NULL DEFAULT 0` | Tổng thiết bị mục tiêu (1 nếu `topic`) |
| `error` | `TEXT` | `TEXT` | Lỗi tổng thể nếu `FAILED` |
| `created_at` | `TIMESTAMPTZ NOT NULL` | `TEXT NOT NULL` | |
| `updated_at` | `TIMESTAMPTZ NOT NULL` | `TEXT NOT NULL` | |

### 1.4. `notification_events` (US3 — Event Tracking append-only)
| Cột | PostgreSQL | SQLite | Ràng buộc / Ghi chú |
|---|---|---|---|
| `id` | `BIGSERIAL PRIMARY KEY` | `INTEGER PRIMARY KEY AUTOINCREMENT` | |
| `notification_id` | `UUID NOT NULL REFERENCES notifications(id)` | `TEXT NOT NULL REFERENCES notifications(id)` | |
| `device_id` | `UUID NOT NULL REFERENCES devices(id)` | `TEXT NOT NULL REFERENCES devices(id)` | |
| `event_type` | `TEXT NOT NULL` | `TEXT NOT NULL` | `CHECK (event_type IN ('DELIVERED','DISPLAYED','DISPLAY_BLOCKED','OPENED','DISMISSED'))` |
| `occurred_at` | `TIMESTAMPTZ NOT NULL` | `TEXT NOT NULL` | Thời điểm trên thiết bị Android |
| `received_at` | `TIMESTAMPTZ NOT NULL` | `TEXT NOT NULL` | Thời điểm server tiếp nhận |
| `dedup_key` | `TEXT NOT NULL` | `TEXT NOT NULL` | UUID do client sinh |
| `reason` | `TEXT` | `TEXT` | `PERMISSION_DENIED`, `CHANNEL_BLOCKED`, ... |
| `meta` | `TEXT` | `TEXT` | JSON string tùy chọn (`channel_id`, ...) |

- **Unique Constraint:** `UNIQUE (notification_id, device_id, event_type)` — giúp `INSERT ... ON CONFLICT (notification_id, device_id, event_type) DO NOTHING` hoạt động đồng nhất trên cả PostgreSQL và SQLite, khử trùng 100% theo từng mốc phễu.
- **Indexes:**
  - `idx_events_notification ON notification_events(notification_id, occurred_at ASC)`
  - `idx_events_received ON notification_events(received_at)` (phục vụ retention sweeper)

---

## 2. Mở rộng bảng `notifications` hiện có

Bổ sung 2 cột (nullable / có default để tương thích ngược) và 1 mã lỗi mới:

| Cột mới | PostgreSQL | SQLite | Ghi chú |
|---|---|---|---|
| `campaign_id` | `UUID REFERENCES campaigns(id)` | `TEXT REFERENCES campaigns(id)` | `NULL` nếu gửi unicast qua `POST /notifications` |
| `source_service` | `TEXT NOT NULL DEFAULT 'anonymous'` | `TEXT NOT NULL DEFAULT 'anonymous'` | Service tạo tin (`api_clients.service_id` hoặc `'anonymous'`) |

- **Index mới:** `idx_notifications_campaign_status ON notifications(campaign_id, status)` (hỗ trợ đếm tiến độ campaign nhanh cho `GET /campaigns/{id}`).
- **Mở rộng enum `error_code`:** Thêm `'CANCELLED'` vào `CHECK` constraint của `notifications.error_code` và `VALID_ERROR_CODES` trong `server/app/state.py` (khi campaign bị hủy).
