---
description: "Danh sách task hoàn thiện 3 vấn đề Notifi ở quy mô ~1.000"
---

# Tasks: `002-notifi-1k-completion`

**Input**: `specs/002-notifi-1k-completion/{spec.md, plan.md, data-model.md, contracts/api-contracts.md}`  
**Nguyên tắc**: Không phá vỡ demo D01–D04; giữ toàn bộ `pytest` cũ xanh trên SQLite mặc định và chạy tốt trên PostgreSQL.

## Format: `[ID] [P?] [Story] Description`
- **[P]**: Có thể làm song song (khác file, không phụ thuộc).
- **[Story]**: `US1` (Idempotency & Multi-Producer), `US2` (Campaign Batch 1K & Topic), `US3` (Event Tracking).

---

## Phase 1: Schema & Migration (Nền dùng chung)

- [x] T001 [P] Cập nhật `server/app/config.py`: thêm `campaign_max_targets` (`1000`), `campaign_batch_size` (`500`), `batch_stagger_sec` (`1.0`), `idempotency_ttl_hours` (`24`).
- [x] T002 [P] Cập nhật `server/app/db/schema_pg.sql` và tạo `server/alembic/versions/0002_1k_completion.py` bổ sung 4 bảng (`api_clients`, `idempotency_keys`, `campaigns`, `notification_events`), cột `notifications.campaign_id` + `notifications.source_service`, và enum `error_code='CANCELLED'`.
- [x] T003 [P] Cập nhật `server/app/schema.sql`, `server/app/db_legacy.py` (migrate cột cho SQLite cũ) và `server/app/state.py` (`VALID_ERROR_CODES` thêm `'CANCELLED'`).
- [x] T004 Cập nhật `server/app/models.py` thêm Pydantic request/response cho Campaign, Events và bổ sung `campaign_id`/`source_service` (optional) khi cần.

**Checkpoint**: Chạy `pytest` hiện có xanh trên SQLite; chạy `alembic upgrade head` sạch trên PostgreSQL.

---

## Phase 2: US1 — Idempotency & Multi-Producer API Key (P1)

**Goal**: Chống gửi trùng 24h và phân tách caller service khi `AUTH_MODE=on`, không vỡ demo `AUTH_MODE=off`.

- [x] T005 [P] [US1] Tạo `server/app/auth.py`: dependency `resolve_api_client` kiểm tra `X-API-Key` theo SHA-256 trong `api_clients` khi `AUTH_MODE=on` (`401`/`403` theo `allowed_priorities`), trả `anonymous` khi `AUTH_MODE=off`; tạo CLI `scripts/create_api_client.py`.
- [x] T006 [US1] Tạo `server/app/idempotency.py`: canonical SHA-256 `request_hash`, kiểm tra/lưu `idempotency_keys` (TTL 24h), trả kết quả cũ nếu khớp hash hoặc raise `409 Conflict` nếu khác payload.
- [x] T007 [US1] Tích hợp `resolve_api_client` và `Idempotency-Key` vào `POST /notifications` trong `server/app/routers/notifications.py` (lưu `source_service`, giữ hành vi 202/503 cũ).
- [x] T008 [P] [US1] Viết `server/tests/test_idempotency_auth.py`: test trùng `Idempotency-Key` (cùng payload → 1 job; khác payload → `409`; hết hạn TTL → tạo mới) và test `AUTH_MODE=on|off` (`401`, `403`, pass).

**Checkpoint**: `test_idempotency_auth.py` và toàn bộ `test_m2_api.py` xanh.

---

## Phase 3: US2 — Campaign Batch 1K (`send_each`) & FCM Topic (P2)

**Goal**: Gửi tới ~1.000 thiết bị trong ≤ 15s qua lô 500 hoặc 1 lệnh Topic mà không chặn tin `high`.

- [x] T009 [P] [US2] Cập nhật `server/app/fcm.py`: thêm `send_fcm_topic(topic, title, body, campaign_id, channel_id)` và `send_fcm_batch(items)` dùng `firebase_admin.messaging.send_each(...)` trả kết quả từng phần tử (`BatchResponse`).
- [x] T010 [US2] Tạo `server/app/routers/campaigns.py` (`POST /campaigns`, `GET /campaigns`, `GET /campaigns/{id}`, `POST /campaigns/{id}/cancel`) có tích hợp `Idempotency-Key`, `resolve_api_client`, giới hạn `CAMPAIGN_MAX_TARGETS=1000`, và gắn router vào `server/app/main.py`.
- [x] T011 [US2] Cập nhật `server/app/worker.py`: thêm job `fanout_campaign(campaign_id)` xử lý:
  - `topic` → gọi `send_fcm_topic`, cập nhật campaign `DONE`/`FAILED`.
  - `devices` / `all_active` → chia chunk `BATCH_SIZE=500`, bulk insert `notifications` (`CREATED -> QUEUED`) theo transaction ngắn, gọi `send_fcm_batch` ngoài transaction (hoặc mock theo `mode`), cập nhật partial success (`ACCEPTED_BY_FCM` / `FAILED` + tắt `is_active` riêng thiết bị `UnregisteredError` với `error_source='DEVICE'` / xếp lịch retry riêng cho lỗi tạm thời & `RATE_LIMITED`), chừa stagger `BATCH_STAGGER_SEC` giữa các lô và kiểm tra `status == 'CANCELLED'` trước mỗi lô.
- [x] T012 [P] [US2] Viết `server/tests/test_campaigns.py`: test tạo campaign `topic` / `devices` / `all_active` (> 1.000 → `422`), `Idempotency-Key`, `cancel` giữa chừng, partial success 500 token (mock `UnregisteredError` + transient error), và kiểm chứng `priority=high` không bị nghẽn bởi `bulk`.
- [x] T013 [P] [US2] Viết `scripts/loadtest_1k.py` tạo 1.000 thiết bị giả và chạy 1 campaign mock FCM để đo thời gian hoàn tất (mục tiêu SC-001 ≤ 15s) và kiểm tra tin `high` (SC-002 < 3s).

**Checkpoint**: Campaign 1.000 mock chạy đạt SC-001 và SC-002.

---

## Phase 4: US3 — Event Tracking Backend & Retention (P3)

**Goal**: Tiếp nhận batch event từ Android, khử trùng 100% và dọn dữ liệu quá hạn.

- [x] T014 [US3] Tạo `server/app/routers/events.py` (`POST /events` batch ≤ 50, vượt → `413`; `GET /notifications/{id}/events`), kiểm tra `notification_id` thuộc `device_id` (`FOREIGN_NOTIFICATION`), ghi `INSERT ... ON CONFLICT DO NOTHING` theo `(notification_id, device_id, event_type)` và gắn router vào `server/app/main.py`.
- [x] T015 [US3] Cập nhật `GET /campaigns/{id}` trong `server/app/routers/campaigns.py` bổ sung `event_counts` tổng hợp từ `notification_events` theo `campaign_id`.
- [x] T016 [US3] Cập nhật `server/app/sweeper.py`: bổ sung bước dọn `idempotency_keys` đã hết `expires_at` và `notification_events` quá `RETENTION_DAYS`.
- [x] T017 [P] [US3] Viết `server/tests/test_events.py`: test batch hợp lệ (`202`), trùng event trả `duplicates`, khác `device_id` trả `rejected/FOREIGN_NOTIFICATION`, > 50 event trả `413`, `GET /notifications/{id}/events`, và test sweeper dọn `idempotency_keys` + `notification_events`.

**Checkpoint**: `test_events.py` xanh; backend hoàn chỉnh đủ 3 vấn đề.

---

## Phase 5: US3 + Topic — Cập nhật Android & Web Console (P3)

**Goal**: Thiết bị Android gửi đủ phễu `DELIVERED -> DISPLAYED/DISPLAY_BLOCKED -> OPENED/DISMISSED` và subscribe topic; Web Console tạo/xem được campaign + funnel events.

- [x] T018 [P] [US3] Android deps & DTO: thêm `androidx-work-runtime-ktx` vào `android/gradle/libs.versions.toml` và `android/app/build.gradle.kts`; thêm `EventItemDto`, `EventBatchRequest`, `EventBatchResponse` và `@POST("events")` vào `ApiModels.kt` & `NotifiApiService.kt`.
- [x] T019 [US3] Android `data/EventQueue.kt` & `data/EventUploadWorker.kt`: hàng đợi cục bộ lưu bền trong DataStore/filesDir + WorkManager gửi batch ≤ 50 kèm random jitter 1–5s cho `DELIVERED`/`DISPLAYED`/`DISPLAY_BLOCKED` và chạy ngay (`ExistingWorkPolicy`) khi có `OPENED`/`DISMISSED`.
- [x] T020 [US3] Android tracking hooks & Topic:
  - `NotifiApplication.kt`: khởi tạo queue, subscribe topic mặc định `notifi_all`.
  - `NotifiMessagingService.kt`: ghi nhận `DELIVERED` trong `onMessageReceived` (và đọc `channel_id` fallback `notifi_default`).
  - `NotificationHelper.kt` & `NotificationDismissReceiver.kt` (khai báo `AndroidManifest.xml`): ghi `DISPLAYED` sau `notify()`, `DISPLAY_BLOCKED` khi thiếu quyền/channel tắt, gắn `deleteIntent` ghi `DISMISSED`.
  - `MainActivity.kt`: ghi `OPENED` khi mở từ `EXTRA_JOB_ID`.
- [x] T021 [P] [US3] Viết unit test Android `EventQueueTest.kt` (lưu/đọc/khử trùng queue cục bộ, chia batch ≤ 50).
- [x] T022 [P] [US2] Web Console (`server/static/index.html`, `server/static/app.js`): thêm mục tạo Campaign (`Topic: notifi_all` hoặc `All Active Devices`), hiển thị tiến độ trạng thái + `event_counts`, và hiển thị timeline `events` trong khung Chi tiết thông báo.

**Checkpoint**: Build Android `./gradlew :app:assembleDebug testDebugUnitTest` xanh; nhận push thật trên emulator/điện thoại thấy đủ event trên Web Console.

---

## Phase 6: Verification & Regression

- [x] T023 Chạy toàn bộ `pytest -q` trong `server/` trên SQLite và PostgreSQL (`TEST_DB_BACKEND=postgres`).
- [x] T024 Chạy `scripts/loadtest_1k.py` và chạy lại đầy đủ 4 kịch bản demo D01–D04 (`scripts/send-demo-cases.ps1`) xác nhận không hồi quy.
- [x] T025 Cập nhật `docs/env-notes.md`, `docs/tai-lieu-hoat-dong-co-che.md` và ghi chú biến môi trường mới vào `server/.env.example`.
