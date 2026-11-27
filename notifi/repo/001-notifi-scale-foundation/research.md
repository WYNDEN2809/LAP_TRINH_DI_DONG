# Phase 0 — Research & Quyết định kỹ thuật

**Feature**: 001-notifi-scale-foundation | **Date**: 2026-11-18

Mỗi mục ghi: câu hỏi → quyết định → lý do → ảnh hưởng code.

---

## R-01. DB & driver

- **Quyết định**: PostgreSQL 16 (image `postgres:16-alpine`) + `psycopg[binary,pool]` (Psycopg 3) dùng `ConnectionPool`, **không** dùng ORM.
- **Lý do**: Giữ SQL thuần như hiện tại (`conn.execute("...", params)`) để diff thay đổi nhỏ; `psycopg_pool.ConnectionPool` cho concurrent writers. Asyncpg nhanh hơn nhưng cần viết lại toàn bộ call site thành `await`; SQLAlchemy Core thêm lớp trừu tượng không cần thiết.
- **API tương thích**: `db/__init__.py` cung cấp `get_connection()`/`transaction()`/`now_utc()`/`utc_after()` với chữ ký như cũ; `transaction()` → `conn.transaction()` mặc định `READ COMMITTED`.
- **Thay đổi thực chất**: placeholder `?` → `%s`; `row["col"]` giữ được nhờ `row_factory=dict_row`; `cursor.rowcount` vẫn dùng cho CAS.

## R-02. Giữ CAS trong state machine khi đổi DB

- **Quyết định**: `transition()` vẫn `UPDATE ... WHERE id=%s AND status = ANY(%s) AND attempt_count = %s` và kiểm tra `rowcount == 1`. PostgreSQL thực hiện atomic update có khóa row — không cần `SELECT FOR UPDATE`.
- **Lý do**: Hành vi CAS như SQLite, đơn giản, giữ nguyên 100% test `test_transitions.py`.
- **Bổ sung**: giữ ràng buộc `CHECK (next_retry_at IS NOT NULL) = (status = 'RETRY_WAIT')`… bằng `CHECK` của PostgreSQL; các ràng buộc phức tạp (nếu có) chuyển thành trigger `BEFORE INSERT OR UPDATE` tương đương.

## R-03. Migration

- **Quyết định**: Alembic (`server/alembic/`) cho schema PG; script một lần `scripts/migrate_sqlite_to_pg.py` (đọc `notifi.db` bằng `sqlite3`, ghi vào PG theo thứ tự `devices` → `notifications` → `attempts`).
- **Lý do**: Alembic là chuẩn, hỗ trợ downgrade; dự án nhỏ nhưng sẽ tiếp tục thêm bảng — SQL thuần sẽ khó quản version.
- **Rollback**: SQLite schema cũ giữ nguyên trong `server/app/db_legacy.py` (đổi tên `db.py` cũ) + cờ `DB_BACKEND=sqlite` để `api`/`worker` đọc lại bản snapshot.

## R-04. Worker & mô hình job

- **Quyết định**: Giữ **1 RQ job = 1 delivery** (đơn vị CAS hiện tại). Worker dùng `rq.worker.Worker` (fork, `--concurrency` mặc định 4) và mỗi job xử lý tuần tự; batching dùng khi một **campaign** sinh nhiều delivery: job `fanout_campaign(campaign_id, cursor)` lấy `BATCH_SIZE=500` delivery và gọi `messaging.send_each` cho các token đã hợp lệ, sau đó enqueue tiếp lô kế với priority thấp hơn.
- **Lý do**: Giữ nguyên semantics "1 notification = 1 job = 1 CAS" để không phá test/demo D02 (dừng worker → job giữ trong Redis); batch nằm ở tầng fan-out campaign nơi nội dung giống nhau thật sự.
- **Cấu hình**: `WORKER_CONCURRENCY` (mặc định 4), `BATCH_SIZE` (500, max 1000 = giới hạn FCM send_each), `FCM_CALL_TIMEOUT` giữ 20s.

## R-05. Priority queue

- **Quyết định**: Nhiều `rq.Queue`: `notifi:high`, `notifi:default`, `notifi:bulk`. Worker chạy 3 instance RQ (mỗi instance 1 queue) hoặc 1 worker với danh sách queue theo thứ tự ưu tiên không đủ mạnh khi bulk đầy → chọn **worker riêng theo queue** (`notifi-worker-high`, `notifi-worker-default`, `notifi-worker-bulk`), mỗi container `depends_on` redis.
- **Lý do**: RQ không có chế độ "mỗi queue có trọng số" đủ tốt; tách worker theo queue là cách cô lập noisy neighbor đơn giản, phù hợp Bước 1–2.
- **Mapping**: `mode` hiện tại NORMAL → `default`. Ngưỡng: tin OTP/campaign cấu hình `priority=high|default|bulk` trong `NotificationCreateRequest` (mới, optional, mặc định `default` để backward compatible).

## R-06. Backoff, jitter, Retry-After

- **Quyết định**: Dùng RQ `Retry(max=N, interval=...)`, nhưng đặt `next_retry_at` theo công thức `delay = min(max_delay, base * 2^(attempt-1)) * uniform(0.5, 1.5)`; với `RATE_LIMITED` dùng `max(retry_after_seconds, delay) * 1.0` (không jitter vượt quá retry-after). Cấu hình: `RETRY_BASE_SEC=5`, `RETRY_MAX_SEC=120`, `RETRY_MAX_ATTEMPTS=3` (giữ demo D03 = 3 lần).
- **Lý do**: Demo cần 3 lần; production cần chống retry storm. Jitter ±50% đủ để phân tán.
- **Ảnh hưởng**: `queue.RETRY_INTERVALS` thay bằng hàm `next_retry_delay(attempt, error_outcome)` — giữ hằng `RETRY_MAX` để test cũ không vỡ.

## R-07. Sweeper

- **Quyết định**: Process riêng `python -m app.sweeper --interval 30` trong container `notifi-sweeper`. Ngưỡng: `PROCESSING_STALE_SEC=120` (> FCM timeout × 5), `UNKNOWN_STALE_SEC=60`.
  - `PROCESSING` quá hạn: đóng attempt (`finished_at`, `result='FAILED_TEMP'`, `error_source='INTERNAL'`, `error_message='stale_processing_recovered'`), transition sang `RETRY_WAIT` nếu `attempt_count < MAX`+enqueue lại, ngược lại `FAILED/UNRECOGNIZED_ERROR`.
  - `UNKNOWN` quá hạn: `Job.fetch(id)`; nếu còn → `transition(QUEUED)`; nếu không → enqueue lại (CAS chống trùng) hoặc `FAILED/JOB_LOST`.
  - Theo dõi: bảng/`INSERT INTO sweeper_runs` + metrics.
- **Lý do**: Trả lời FR-011/FR-012, tránh job kẹt.

## R-08. Race khi xóa

- **Quyết định**: `delete_notification`/`delete_all` **đánh dấu** trước: thêm cột `deleted_at TIMESTAMPTZ` (soft delete) trong transaction; sau đó gọi `cancel_notification_jobs`, rồi hard-delete/retention job (hoặc xóa hẳn ngay vẫn được nhưng worker đọc lại trạng thái trước khi gửi). Worker, ngay trước lời gọi FCM, chạy `SELECT 1 FROM notifications WHERE id=%s AND deleted_at IS NULL` — nếu không có, đóng attempt `FAILED_PERMANENT` lý do `DELETED` và dừng.
- **Lý do**: Tránh race DB-trước/Redis-sau như phân tích mục 2.2.
- **Backward compatible**: `GET /notifications` lọc `deleted_at IS NULL`; `DELETE` vẫn trả 200 như cũ.

## R-09. Auth & phân quyền

- **Quyết định**: API key static trong `api_clients(service_id, name, key_hash, allowed_priorities[], allowed_events[])`, key gửi qua header `X-API-Key`. Hỗ trợ `AUTH_MODE=off` tường minh cho demo LAN.
- **Lý do**: Service-to-service đơn giản; JWT/OAuth quá mức cho giai đoạn này; API key đủ cho FR-026/FR-027 và dễ xoay.
- **WEB_DEVICE_ID**: nếu có `WEB_CONSOLE_KEY` (tạo từ `api_clients` role `web`), Web Console không nhúng `WEB_DEVICE_ID` trong HTML mà lưu trong localStorage/i18n sau khi đăng nhập key; demo có `AUTH_MODE=off` vẫn giữ hành vi cũ.

## R-10. Rate limit

- **Quyết định**: Middleware token bucket Redis (`INCR` + `EXPIRE` theo cửa sổ, hoặc Lua script) theo `(client_id, route_group)`; cấu hình `RATE_LIMIT_PER_MIN` (mặc định 600 cho `/notifications`, 6000 cho `/devices`).
- **Lý do**: Tận dụng Redis đã có; không thêm dependency nặng (slowapi cũng dựa trên Redis/memory nhưng kém linh hoạt với per-client).

## R-11. Events ingestion & aggregation

- **Quyết định**: Bảng `notification_events(notification_id, device_id, event_type, occurred_at, dedup_key, meta, received_at)` với `UNIQUE(notification_id, device_id, event_type, dedup_key)`, `ON CONFLICT DO NOTHING`. Endpoint `/events` nhận batch (≤ 50) từ app/Web. Aggregator job mỗi 60s cập nhật `notification_metrics` (count theo event_type/ngày) — **chưa** dùng Kafka/ClickHouse.
- **Lý do**: Đủ scale cho mục tiêu; giữ khả năng thay bằng broker khi tách service. Dedup key từ app = UUID client-generated (tránh FCM giao trùng đếm 2).
- **Client**: `EventQueue.kt` (Room hoặc SharedPreferences + file) + WorkManager periodic 15 phút với initial delay random 0–15 phút (jitter), gửi batch; `DELIVERED`/`DISPLAYED` không gửi realtime.

## R-12. Pagination & Web Console

- **Quyết định**: `GET /notifications?device_id=<uuid>&limit=<n>&before=<created_at,id>` keyset; response thêm `next_cursor`. Web Console dùng `EventSource('/notifications/stream')` (SSE) cho danh sách của `WEB_DEVICE_ID`; fallback poll 10s khi SSE lỗi.
- **Lý do**: Trả lời FR-008/FR-009 mà không cần framework frontend.

## R-13. Metrics

- **Quyết định**: `prometheus-client`, endpoint `/metrics` trên cổng riêng `:9091` (container `api` mở thêm), bảo vệ bằng `METRICS_TOKEN` nếu public. Custom gauges update mỗi 10s từ DB/Redis (queue length `LLEN`, oldest job ts).

## R-14. Retention

- **Quyết định**: Trong sweeper, mỗi 24h: xóa `notifications` đã kết thúc > `RETENTION_DAYS` (mặc định 30), cascade `attempts`; events giữ > `EVENT_RETENTION_DAYS` (90). Chạy theo batch 5.000 để không khóa bảng lâu.
- **Lý do**: Trả lời FR-025, chạy chung nhịp với sweeper.

## R-15. Cấu hình mới (`config.py`)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `DB_BACKEND` | `postgres` | `postgres` \| `sqlite` (legacy, rollback) |
| `DATABASE_URL` | — | `postgresql://notifi:notifi@postgres:5432/notifi` |
| `DB_POOL_MIN/MAX` | 2 / 10 | Pool size |
| `REDIS_APPENDONLY` | — | compose chỉ, không đọc code |
| `AUTH_MODE` | `on` | `off` cho demo LAN |
| `RATE_LIMIT_ENABLED` / `RATE_LIMIT_PER_MIN` | `on` / 600 | |
| `RETRY_BASE_SEC` / `RETRY_MAX_SEC` / `RETRY_MAX_ATTEMPTS` | 5 / 120 / 3 | |
| `PROCESSING_STALE_SEC` / `UNKNOWN_STALE_SEC` / `SWEEP_INTERVAL_SEC` | 120 / 60 / 30 | |
| `BATCH_SIZE` / `WORKER_CONCURRENCY` | 500 / 4 | |
| `EVENTS_ENABLED` | `on` | |
| `RETENTION_DAYS` / `EVENT_RETENTION_DAYS` | 30 / 90 | |
| `METRICS_PORT` / `METRICS_TOKEN` | 9091 / — | |

> Giá trị mặc định giữ **hành vi demo D01–D04** nguyên vẹn (`RETRY_MAX_ATTEMPTS=3`).
