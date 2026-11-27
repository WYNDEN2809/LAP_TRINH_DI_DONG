---
description: "Danh sách task triển khai Notifi Scale Foundation"
---

# Tasks: Nền tảng mở rộng cho Notifi (Scale Foundation)

**Input**: Design documents từ `specs/001-notifi-scale-foundation/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: BẮT BUỘC (constitution §Workflow: mỗi task triển khai đi kèm test).

**Đường dẫn**: Backend `server/`, Android `android/app/src/main/java/com/example/notification_system/`, Web `server/static/`.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: chạy song song được (file khác nhau, không phụ thuộc)
- **[Story]**: US1..US6 theo `spec.md`

---

## Phase 1: Setup (Hạ tầng dùng chung)

- [ ] T001 Tạo nhánh `001-notifi-scale-foundation`; sao lưu snapshot `server/data/notifi.db.bak` và commit trạng thái trước khi đổi DB
- [ ] T002 [P] Bổ sung dependency trong `server/requirements.txt`: `psycopg[binary,pool]`, `alembic`, `prometheus-client`
- [ ] T003 [P] Mở rộng `server/app/config.py` với toàn bộ biến mới ở `research.md` §R-15 (có default giữ hành vi demo: `RETRY_MAX_ATTEMPTS=3`)
- [ ] T004 [P] Thêm service `postgres:16-alpine` + volume `pgdata` + healthcheck vào `docker-compose.yml`; đổi Redis `--appendonly yes --appendfsync everysec`
- [ ] T005 [P] Thêm `server/tests/conftest.py` hỗ trợ test cả 2 backend (`DB_BACKEND`), fixture tạo/drop schema PG per-test
- [ ] T006 Cập nhật `server/.env.example` và `docs/env-notes.md` với biến mới (không commit secret)

**Checkpoint**: `docker compose up postgres redis` chạy; `pytest` cũ vẫn xanh trên SQLite.

---

## Phase 2: Foundational (Bắt buộc trước mọi user story)

**⚠️ Mọi user story phụ thuộc Phase này.**

- [ ] T007 Tạo `server/alembic.ini` + `server/alembic/`; version 0001 dựng schema PG tương đương SQLite (`devices`, `notifications`/`deliveries`, `attempts` + index theo `data-model.md`)
- [ ] T008 Tạo `server/app/db/__init__.py`: `ConnectionPool` psycopg3, `get_connection()`, `transaction()`, `now_utc()`, `utc_after()` cùng chữ ký cũ; `DB_BACKEND=postgres|sqlite` chọn implementation
- [ ] T009 Đổi tên `server/app/db.py` → `server/app/db_legacy.py`; cập nhật import trong `main.py`, `worker.py`, `state.py`, routers
- [ ] T010 [P] Viết `scripts/migrate_sqlite_to_pg.py` (thứ tự devices → notifications → attempts, đếm dòng, abort khi lệch) + test `server/tests/test_migration.py`
- [ ] T011 Chạy migration trên dữ liệu thật; xác nhận số dòng khớp; chạy hồi quy D01–D04 trên PG (ghi kết quả vào `docs/m5-notes.md`)

**Checkpoint**: API + worker chạy trên PostgreSQL; demo D01–D04 xanh; còn 0 tham chiếu `BEGIN IMMEDIATE` trong code đường chính.

---

## Phase 3: US1 — Scale ngang không giẫm khóa ghi (P1) 🎯 MVP

**Goal**: Nhiều api/worker ghi song song; latency ổn định.
**Independent Test**: 3 worker + 2 api, 5.000 thông báo → mỗi thông báo xử lý đúng 1 lần, không lỗi khóa.

- [ ] T012 [P] [US1] Test `server/tests/test_pg_concurrency.py`: N worker CAS cùng job → chỉ 1 thắng, không exception
- [ ] T013 [US1] Chuyển `server/app/queue.py` sang `server/app/queue/client.py` với **Redis pool dùng chung** (module-level `ConnectionPool`), xóa `_close_redis` mỗi lần
- [ ] T014 [US1] Cập nhật `server/app/worker.py` và routers dùng pool mới; giữ `retry_on_timeout=False` và phân biệt `EnqueueFailed/Timeout`
- [ ] T015 [US1] Thêm `WORKER_CONCURRENCY` vào lệnh worker trong `docker-compose.yml` (`--worker-class rq.worker.Worker`) và cho phép `--scale worker=N`
- [ ] T016 [P] [US1] Viết `scripts/loadtest_notifications.py` (đo p99 tạo thông báo, đếm duplicate xử lý)
- [ ] T017 [US1] Chạy loadtest theo SC-001/SC-007; ghi kết quả vào `docs/m5-notes.md`

**Checkpoint**: Kết quả đo đạt SC-001, SC-007; D01–D04 vẫn xanh.

---

## Phase 4: US2 — Không kẹt job; retry thông minh (P2)

**Goal**: Mọi delivery tới trạng thái cuối; tôn trọng Retry-After; không race khi xóa.
**Independent Test**: Kill worker, restart Redis, FCM mock 429 → mọi delivery kết thúc.

- [ ] T018 [P] [US2] Test `server/tests/test_sweeper.py`: PROCESSING stale → RETRY_WAIT/FAILED; UNKNOWN stale job mất → enqueue lại; job còn → QUEUED
- [ ] T019 [US2] Tạo `server/app/sweeper.py` (chu kỳ `SWEEP_INTERVAL_SEC=30`, ngưỡng 120/60s, `sweeper_runs`, log correlation) + lệnh chạy `python -m app.sweeper`; thêm container `sweeper` vào compose
- [ ] T020 [US2] Refactor retry trong `server/app/worker.py`: gọi `queue.scheduler.next_retry_delay(attempt, outcome)` (exponential + jitter, chặn max) và dùng `retry_after_seconds` khi `RATE_LIMITED`; cấu hình RQ `Retry` tương ứng
- [ ] T021 [P] [US2] Test `server/tests/test_retry_policy.py` + cập nhật `test_m3_worker.py` cho backoff mới (giữ 3 lần cho demo)
- [ ] T022 [US2] Thêm soft delete: cột `deleted_at` (Alembic 0002), cập nhật `server/app/routers/notifications.py` (`DELETE` đánh dấu trước, sau đó cancel job), lọc `deleted_at IS NULL` ở list/detail
- [ ] T023 [US2] Trong `worker.process_notification` kiểm tra `deleted_at IS NULL` ngay trước khi gọi FCM; nếu bị xóa → attempt `SKIPPED_DELETED` và dừng
- [ ] T024 [P] [US2] Test `server/tests/test_delete_race.py` mô phỏng worker đang gửi khi xóa
- [ ] T025 [US2] Thêm `error_code='JOB_LOST'` vào `server/app/models.py` và `schema`/Alembic; `DEVICE` vào `AttemptResponse.error_source`
- [ ] T026 [US2] Thêm retention trong sweeper (`RETENTION_DAYS`, `EVENT_RETENTION_DAYS`) xóa theo lô 5.000 + test `server/tests/test_retention.py`

**Checkpoint**: SC-004, SC-005 đạt; D02 (dừng worker) và D03 vẫn đúng.

---

## Phase 5: US3 — Campaign, batch/topic, priority, pagination (P3)

**Goal**: Gửi 100k–1M không tắc OTP; Web Console phân trang.
**Independent Test**: `loadtest_campaign.py --count 100000` hoàn tất ≤ 10 phút; OTP p95 < 5s khi bulk đầy.

- [ ] T027 [P] [US3] Alembic 0003: bảng `campaigns` + cột `deliveries.campaign_id`, `priority`, `channel`, `channel_id`; test `server/tests/test_campaign_model.py`
- [ ] T028 [US3] Tạo `server/app/queue/rq_setup.py` với 3 queue `notifi:high|default|bulk`; `queue/scheduler.py` chọn queue theo `priority`; compose thêm worker riêng từng queue
- [ ] T029 [US3] Tạo router `server/app/routers/campaigns.py` theo `contracts/campaigns.md` + job `fanout_campaign` (topic: 1 lệnh; devices: lô `BATCH_SIZE`) trong `server/app/worker.py`
- [ ] T030 [P] [US3] Test `server/tests/test_campaigns_api.py` (202, 404, idempotency, cancel)
- [ ] T031 [P] [US3] Test `server/tests/test_fanout.py` (fan-out 1.000 mock → 1.000 delivery, không lặp, batch đúng size)
- [ ] T032 [US3] Batch gửi FCM trong `server/app/channels/fcm.py` (`messaging.send_each`, ≤ 1000 token, partial success), dùng bởi fan-out job
- [ ] T033 [US3] `GET /notifications` keyset pagination (`limit`, `before`, `next_cursor`) trong `server/app/routers/notifications.py`; test `test_m2_api.py` bổ sung
- [ ] T034 [US3] Web Console (`server/static/app.js`, `index.html`): phân trang, form campaign, SSE `/notifications/stream` (fallback poll 10s); SSE endpoint ở `server/app/routers/notifications.py`
- [ ] T035 [P] [US3] `scripts/loadtest_campaign.py` + `scripts/loadtest_priority.py`; ghi SC-002/SC-003

**Checkpoint**: SC-002, SC-003 đạt; app Android không cần đổi (backward compatible).

---

## Phase 6: US4 — Event tracking (P4)

**Goal**: Phễu DELIVERED → DISPLAYED → OPENED/DISMISSED.
**Independent Test**: Tương tác app thật → sự kiện đúng thứ tự, khử trùng 100%.

- [ ] T036 [P] [US4] Alembic 0004: `notification_events`, `notification_metrics`; test `server/tests/test_events_model.py`
- [ ] T037 [US4] Tạo `server/app/routers/events.py` theo `contracts/events.md` (batch ≤ 50, dedup, out-of-order check) + `server/app/events.py` (ingest)
- [ ] T038 [P] [US4] Test `server/tests/test_events_api.py` (trùng dedup_key, không thuộc device, thứ tự phễu, >50 → 413)
- [ ] T039 [US4] Aggregator job (60s) cập nhật `notification_metrics`; thêm `GET /notifications/{id}/events`; test `test_events_aggregate.py`
- [ ] T040 [P] [US4] Android: `data/EventQueue.kt` (lưu local) + endpoint `NotifiApiService.postEvents`
- [ ] T041 [US4] Android: WorkManager periodic batch gửi (initial delay random jitter); chỉ `OPENED`/`DISMISSED`/`CONVERTED` gửi realtime
- [ ] T042 [US4] Android `NotificationHelper.kt`: ghi `DELIVERED` (nhận message), `DISPLAYED` (sau notify, hoặc `reason=PERMISSION_DENIED`), `deleteIntent` → `DISMISSED`, `contentIntent` → `OPENED`
- [ ] T043 [P] [US4] Unit test Android `EventQueueTest.kt`

**Checkpoint**: SC-006 đạt trên thiết bị thật.

---

## Phase 7: US5 — Đa kênh (P5)

**Goal**: Adapter + orchestrator; Android channel động.
**Independent Test**: Adapter giả email trong test; payload `channel_id=orders`.

- [ ] T044 [P] [US5] Alembic 0005: `channel_preferences`, `frequency_caps`; model tương ứng
- [ ] T045 [US5] Tạo `server/app/channels/base.py` (`ChannelAdapter` protocol), `fcm.py` (chuyển logic `send_fcm_message` từ `server/app/fcm.py`, thêm `channel_id` vào data payload), `registry.py`
- [ ] T046 [US5] Tạo `server/app/orchestrator.py`: chọn adapter theo `channel`, áp preference + frequency cap; routers gọi orchestrator thay adapter trực tiếp
- [ ] T047 [P] [US5] Test `server/tests/test_orchestrator.py` (adapter gi, preference tắt → skip, cap chặn)
- [ ] T048 [P] [US5] Test `server/tests/test_channels_routing.py` (queue theo channel × priority)
- [ ] T049 [US5] Android: `NotificationHelper.kt` danh mục kênh (`orders`, `chat`, `promotions`, `system`, `notifi_default`), định tuyến theo `message.data["channel_id"]` với fallback; versioned channel (`notifi_default_v2`) + xóa kênh cũ
- [ ] T050 [US5] Android: đọc `importance == IMPORTANCE_NONE` → `DISPLAYED` không gửi, ghi `reason=CHANNEL_BLOCKED`
- [ ] T051 [P] [US5] Unit test Android `NotificationHelperChannelTest.kt`

---

## Phase 8: US6 — Auth, rate limit, metrics, idempotency (P6)

**Goal**: API an toàn, chống trùng, quan sát được.
**Independent Test**: 401 không key; idempotency 1 bản ghi; 429; `/metrics` trả số liệu.

- [ ] T052 [P] [US6] Alembic 0006: `api_clients`, `idempotency_keys`; `scripts/create_api_client.py`
- [ ] T053 [US6] `server/app/auth.py`: middleware `X-API-Key`, RBAC `allowed_priorities`, `allowed_channels`, `AUTH_MODE=on|off`; gắn vào `main.py`
- [ ] T054 [P] [US6] Test `server/tests/test_auth.py` (401/403, demo off)
- [ ] T055 [US6] Idempotency trong `POST /notifications` + `/campaigns` (hash payload, 24h, 409 khi khác payload)
- [ ] T056 [P] [US6] Test `server/tests/test_idempotency.py`
- [ ] T057 [US6] `server/app/ratelimit.py` token bucket Redis + middleware; `429` + `Retry-After`; test `test_ratelimit.py`
- [ ] T058 [P] [US6] `server/app/metrics.py` (prometheus-client) + collector cập nhật gauge mỗi 10s; cổng `METRICS_PORT`; `/ops/health`; test `test_metrics.py`
- [ ] T059 [US6] Web Console: bỏ nhúng `WEB_DEVICE_ID` trong HTML khi `AUTH_MODE=on`, dùng key/session; cập nhật `main.py` render
- [ ] T060 [US6] Android + `scripts/send-demo-cases.ps1`: thêm header API key từ cấu hình (giữ chạy khi `AUTH_MODE=off`)

**Checkpoint**: SC-008, SC-009 đạt.

---

## Phase 9: Polish & Cross-Cutting

- [ ] T061 [P] Cập nhật `docs/tai-lieu-hoat-dong-co-che.md`, `docs/env-notes.md`, tạo `docs/m5-notes.md` (kết quả đo, quyết định)
- [ ] T062 [P] Bổ sung `server/tests/` cho tất cả route mới; chạy `pytest -q` toàn bộ xanh
- [ ] T063 Chạy `quickstart.md` từ đầu đến cuối trên môi trường sạch (WSL2 + emulator + điện thoại thật)
- [ ] T064 Kịch bản rollback (DB_BACKEND=sqlite) được thử 1 lần và ghi chú
- [ ] T065 [P] Rà soát Constitution sau khi hoàn tất; xóa code chết (legacy `db.py` nếu đã bỏ hỗ trợ sqlite)

---

## Dependencies & Execution Order

### Phase Dependencies

- Setup (Phase 1) → Foundational (Phase 2) → User Stories (Phase 3–8) → Polish (Phase 9)
- **Foundational chặn tất cả**: T011 (migration thật + D01–D04) là gate bắt buộc.

### User Story Dependencies

- US1: sau Foundational — không phụ thuộc story khác
- US2: sau Foundational; dùng queue pool từ T013 (US1) → thực tế US1 trước
- US3: sau US1 (queue/priority) và US2 (fan-out dùng lại retry policy)
- US4: sau US1 (DB ghi append-only); độc lập US5/US6
- US5: sau US3 (campaign theo channel); phần Android kênh có thể làm song song với US3
- US6: sau Foundational; idempotency (T055) cần campaign (T029) nếu áp cho `/campaigns`; có thể tách T055 thành T055a (notifications) sớm hơn

### Parallel Opportunities

- Phase 1: T002–T005 song song
- US2: T018/T021/T024 song song với T019–T020
- US3: T027/T030/T031/T035 (script) song song
- US4: T036/T038/T040/T043 song song
- US5: T044/T047/T048/T051 song song
- US6: T052/T054/T056/T058 song song

### MVP

US1 + US2 (Phase 3–4) là MVP có giá trị: hệ thống chạy nhiều node và không bao giờ kẹt job.
