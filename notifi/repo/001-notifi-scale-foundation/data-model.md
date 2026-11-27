# Phase 1 — Data Model (PostgreSQL 16)

**Feature**: 001-notifi-scale-foundation | **Date**: 2026-11-18
**Nguồn hiện trạng**: `server/app/schema.sql` (SQLite). Mọi ràng buộc `CHECK`/`FOREIGN KEY`/unique phải được port tương đương.

## 1. Bảng giữ nguyên ngữ nghĩa

### devices (kế thừa hiện tại)
| Cột | Kiểu | Ghi chú |
|---|---|---|
| `id` | UUID PK | sinh server-side (giữ như hiện tại) |
| `installation_id` | UUID UNIQUE NOT NULL | app sinh, dùng cho `ON CONFLICT` |
| `fcm_token` | TEXT NOT NULL | |
| `is_active` | BOOLEAN NOT NULL DEFAULT TRUE | |
| `updated_at` | TIMESTAMPTZ | ISO-8601 UTC khi serialize; `created_at` bổ sung (không có trong schema cũ, dùng `updated_at` ban đầu) |

Đăng ký: `INSERT ... ON CONFLICT (installation_id) DO UPDATE SET fcm_token=EXCLUDED.fcm_token, is_active=TRUE, updated_at=now()` — giữ hành vi hiện tại.

### notifications → đổi tên thành `deliveries` (alias view `notifications` để giữ tương thích)
Giữ nguyên tất cả cột máy trạng thái: `id, device_id, title, body, mode, status, attempt_count, next_retry_at, error_code, error, created_at, updated_at, accepted_at`.

**Thêm cột**:
| Cột | Kiểu | Ghi chú |
|---|---|---|
| `campaign_id` | UUID NULL FK → campaigns | null = gửi unicast trực tiếp |
| `priority` | TEXT NOT NULL DEFAULT 'default' CHECK IN ('high','default','bulk') | |
| `channel` | TEXT NOT NULL DEFAULT 'push' | push/email/sms/inapp |
| `channel_id` | TEXT NULL | Android notification channel (orders, chat…) |
| `deleted_at` | TIMESTAMPTZ NULL | soft delete để tránh race xóa |
| `correlation_id` | TEXT NULL | truy vết xuyên suốt |

**Ràng buộc (port từ `schema.sql` hiện tại)**:
- `CHECK (mode IN ('NORMAL','FAIL_FIRST_TWO','ALWAYS_FAIL'))`
- `CHECK (status IN ('CREATED','QUEUED','PROCESSING','RETRY_WAIT','ACCEPTED_BY_FCM','FAILED','UNKNOWN'))`
- `CHECK (error_code IS NULL OR error_code IN ('RETRIES_EXHAUSTED','PERMANENT_ERROR','RATE_LIMITED','UNRECOGNIZED_ERROR','ENQUEUE_FAILED'))` — bổ sung `'JOB_LOST'` (sweeper, FR-012)
- FK `device_id → devices(id)` (giữ như hiện tại, không cascade — giữ hành vi xóa hiện tại)
- Ràng buộc ngữ nghĩa `next_retry_at`/`error_code`/`accepted_at` hiện được đảm bảo bởi `state.transition()` chứ không phải `CHECK`; giữ nguyên (không siết thêm ở PG để tránh phá test)

**Index (giữ + thêm)**: `(device_id, created_at DESC)` như cũ; thêm `(device_id, created_at DESC, id DESC)`, `(status, next_retry_at)`, `(status, updated_at)`, `(campaign_id)`.

**Index**: `(device_id, created_at DESC, id DESC)` cho keyset pagination; `(status, next_retry_at)` cho sweeper; `(status, updated_at)` cho stale PROCESSING; `(campaign_id)`.

### attempts (kế thừa)
Giữ cột: `id, notification_id, number, started_at, finished_at, result, error_source, error_message`.
- `UNIQUE(notification_id, number)`
- `error_source` mở rộng thêm `'DEVICE'` (token chết / UnregisteredError).
- `result` thêm `'SKIPPED_DELETED'` cho trường hợp thông báo bị xóa trước lúc gửi.

## 2. Bảng mới

### campaigns
| Cột | Kiểu | Ghi chú |
|---|---|---|
| `id` | UUID PK | |
| `title`, `body` | TEXT | cùng giới hạn 1–100 / 1–500 |
| `channel` | TEXT NOT NULL | `push` (mở rộng sau) |
| `target_type` | TEXT CHECK IN ('topic','segment','devices') | |
| `target_value` | TEXT / JSONB | topic name / list device_id / segment expr |
| `priority` | TEXT | high/default/bulk |
| `channel_id` | TEXT NULL | |
| `status` | TEXT CHECK IN ('CREATED','FANOUT','DONE','CANCELLED') | |
| `total_deliveries` | INT DEFAULT 0 | đếm khi fan-out |
| `created_at`, `updated_at` | TIMESTAMPTZ | |

### notification_events (append-only)
| Cột | Kiểu | Ghi chú |
|---|---|---|
| `id` | BIGSERIAL PK | |
| `notification_id` | UUID NOT NULL FK | |
| `device_id` | UUID NOT NULL FK | |
| `event_type` | TEXT CHECK IN ('DELIVERED','DISPLAYED','OPENED','DISMISSED','CONVERTED') | |
| `occurred_at` | TIMESTAMPTZ NOT NULL | thời điểm client |
| `dedup_key` | UUID NOT NULL | client sinh |
| `reason` | TEXT NULL | PERMISSION_DENIED, CHANNEL_BLOCKED, … |
| `meta` | JSONB | |
| `received_at` | TIMESTAMPTZ DEFAULT now() | |

`UNIQUE (notification_id, device_id, event_type, dedup_key)`. Index `(notification_id)`.

### notification_metrics (tổng hợp)
`(bucket_date DATE, notification_id UUID NULL, campaign_id UUID NULL, event_type TEXT, count BIGINT, PK(bucket_date, notification_id, event_type))` — cập nhật bởi aggregator.

### api_clients
`(service_id TEXT PK, name TEXT, key_hash TEXT UNIQUE, allowed_priorities TEXT[], allowed_channels TEXT[], is_active BOOLEAN, created_at)`.

### idempotency_keys
`(service_id TEXT, key TEXT, request_hash TEXT, notification_id UUID, created_at, expires_at, PK(service_id, key))`. Index `expires_at`.

### channel_preferences
`(device_id UUID, channel TEXT, category TEXT, enabled BOOLEAN, updated_at, PK(device_id, channel, category))`.

### frequency_caps (tuỳ chọn P4, cấu hình qua env)
`(device_id UUID, category TEXT, window_start TIMESTAMPTZ, count INT, PK(device_id, category, window_start))`.

### sweeper_runs
`(id BIGSERIAL, started_at, finished_at, processing_recovered INT, unknown_recovered INT, retention_deleted INT)`.

## 3. Mapping SQLite → PostgreSQL

| SQLite | PostgreSQL |
|---|---|
| `TEXT` (ISO-8601) | `TIMESTAMPTZ` — parser chấp nhận `...Z` |
| `INTEGER` / `INTEGER 0/1` | `INTEGER` / `BOOLEAN` |
| Placeholder `?` | `%s` |
| `rowid` ORDER BY tie-break | `(created_at, id)` |
| `BEGIN IMMEDIATE` | `conn.transaction()` mặc định |
| `LIKE` | ít dùng; giữ `LIKE` |

**Script migrate**: `scripts/migrate_sqlite_to_pg.py` — chạy trong transaction PG lớn, thứ tự `devices` → `notifications` → `deliveries` (tên bảng PG) → `attempts`; giữ đồng hồ thời gian; đếm số dòng trước/sau và so khớp; abort nếu chênh lệch.

## 4. Entity → User Story

| Entity | Phục vụ |
|---|---|
| devices, deliveries, attempts (giữ) | US1, US2 |
| campaigns | US3 (Fan-out batch/topic) |
| notification_events, notification_metrics | US4 |
| channel_preferences, channel_id trên deliveries | US5 |
| api_clients, idempotency_keys, frequency_caps | US6 (và FR-023) |
| sweeper_runs | US2 quan sát |
