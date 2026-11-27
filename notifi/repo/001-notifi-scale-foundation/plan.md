# Implementation Plan: Nền tảng mở rộng cho Notifi (Scale Foundation)

**Branch**: `001-notifi-scale-foundation` | **Date**: 2026-11-18 | **Spec**: [spec.md](./spec.md)

**Input**: `specs/001-notifi-scale-foundation/spec.md` (lập từ `docs/phan-tich-van-de-va-mo-rong.md`)

## Summary

Đưa Notifi từ một node demo (SQLite single-writer + 1 SimpleWorker tuần tự + Redis AOF off) lên nền tảng có thể scale ngang và mở rộng nghiệp vụ, theo đúng **Bước 1** của lộ trình trong phân tích: PostgreSQL + pool + Redis AOF + worker song song/batch + priority queue + rate limiter + backoff & jitter + sweeper. Trên nền đó mở đường cho các cải tiến **Bước 2–3** (event tracking, đa kênh qua adapter, auth/idempotency/metrics) mà **không phá demo D01–D04**.

Cách tiếp cận: migration theo từng lát cắt có thể rollback; giữ nguyên state machine và hợp đồng API của app Android; mỗi nhóm thay đổi có test hồi quy và bài đo hiệu năng mock FCM.

## Technical Context

**Language/Version**: Python 3.12 (backend), Kotlin + Jetpack Compose (Android), JS thuần (Web Console)

**Primary Dependencies**: FastAPI, Uvicorn, Pydantic v2, Redis-py, RQ 3.x, firebase-admin; đề xuất thêm: `psycopg[binary,pool]` hoặc SQLAlchemy Core + `asyncpg`, `alembic` (migration), `prometheus-client`, `slowapi` hoặc middleware tự viết cho rate limit, `slowapi` chỉ khảo sát

**Storage**: PostgreSQL 15+ (thay SQLite cho `devices`, `notifications`, `attempts`; thêm `campaigns`, `notification_events`, `idempotency_keys`, `channel_preferences`, `sweeper_runs`); Redis 7+ bật AOF

**Testing**: pytest (hiện có 7 file trong `server/tests/`), pytest-asyncio, testcontainers hoặc docker-compose test Postgres/Redis, JUnit cho Android (`NotifiFormattersTest.kt` hiện có)

**Target Platform**: Linux container (Docker Compose) trên WSL2; Android 8.0+ (minSdk theo `android/app/build.gradle.kts`)

**Project Type**: Web service + mobile app + admin web console (mobile + API)

**Performance Goals**: 1.000 notifications/s (mock, batch 500, 3 worker, 4 CPU); campaign 100k mock ≤ 10 phút; p99 `POST /notifications` < 300 ms @ 200 req/s; OTP p95 < 5 s khi bulk queue đầy

**Constraints**: demo D01–D04 phải giữ nguyên; API backward compatible; UTC ISO-8601; ẩn token/secret trong log; không mất job khi Redis/worker restart

**Scale/Scope**: mục tiêu thiết kế 1 triệu delivery/campaign, ~16 file Python backend hiện có, 1 app Android, 1 Web Console

## Constitution Check

*GATE: phải qua trước Phase 0 và kiểm tra lại sau Phase 1.*

| Nguyên tắc | Trạng thái | Ghi chú |
|---|---|---|
| I. DB là nguồn sự thật, qua `transition()` CAS | ✅ | Giữ state machine; đổi SQL `BEGIN IMMEDIATE` → transaction với `SELECT ... FOR UPDATE SKIP LOCKED`/`UPDATE ... WHERE status=ANY(...)` trả `rowcount` |
| II. Không giữ transaction khi gọi mạng | ✅ | Giữ cấu trúc hiện tại của worker và API; sweeper cũng chỉ mở transaction ngắn |
| III. Bảo toàn D01–D04 | ✅ | Task hồi quy chạy lại kịch bản demo sau mỗi phase DB/queue |
| IV. Mặc định an toàn | ⚠️ Có thay đổi hành vi | Auth bật mặc định sẽ chặn Web Console/Android demo → dùng `AUTH_MODE` với giá trị mặc định được chọn ở Phase 0 (`on`), nhưng `.env` demo đặt `off` tường minh + ghi "chỉ LAN" |
| V. Backward compatible | ✅ | Endpoint unicast giữ nguyên; nhóm mới là endpoint bổ sung (`/campaigns`, `/events`, `/metrics`) |
| VI. Quan sát được | ✅ | Metrics là task phase đầu trước khi bật nhiều worker |

**Kết luận**: không có vi phạm cần bác bỏ; 1 điều cần minh bạch (IV) được xử lý bằng cấu hình tường minh.

## Project Structure

### Documentation (feature này)

```text
specs/001-notifi-scale-foundation/
├── spec.md              # Đã tạo
├── plan.md              # File này
├── research.md          # Phase 0 — quyết định kỹ thuật
├── data-model.md        # Phase 1 — schema mới + migration
├── quickstart.md        # Phase 1 — chạy/kiểm chứng nhanh
├── contracts/           # Phase 1 — OpenAPI/contract cho endpoint mới
│   ├── notifications.md
│   ├── campaigns.md
│   ├── events.md
│   └── metrics.md
└── tasks.md             # Phase 2 — danh sách task
```

### Source Code (repository root)

```text
server/
├── app/
│   ├── main.py                 # lifespan: migrate, pools, sweeper bootstrap
│   ├── config.py               # Settings mở rộng (DB URL, pool, auth, rate, retention, backoff)
│   ├── db/                     # [MỚI] thay db.py
│   │   ├── __init__.py         # get_pool(), get_db(), transaction()
│   │   ├── migrations/         # alembic versions
│   │   └── schema.sql          # giữ làm snapshot SQLite cũ
│   ├── state.py                # giữ nguyên ngữ nghĩa transition()
│   ├── models.py               # Pydantic bổ sung (campaign, event, event batch)
│   ├── queue/
│   │   ├── client.py           # [MỚI] Redis pool dùng chung
│   │   ├── scheduler.py        # [MỚI] enqueue theo priority, retry policy
│   │   └── rq_setup.py         # queue names, worker class
│   ├── channels/               # [MỚI]
│   │   ├── base.py             # ChannelAdapter protocol
│   │   ├── fcm.py              # FCM adapter (batch, topic, channel_id payload)
│   │   └── registry.py
│   ├── orchestrator.py         # [MỚI] chọn kênh, preference, frequency cap
│   ├── worker.py               # dùng channels + batch
│   ├── sweeper.py              # [MỚI] recover PROCESSING/UNKNOWN + retention
│   ├── events.py               # [MỚI] ingest event (append-only) + dedup
│   ├── auth.py                 # [MỚI] API key middleware + RBAC
│   ├── ratelimit.py            # [MỚI] token bucket Redis
│   ├── metrics.py              # [MỚI] prometheus collectors
│   ├── fcm.py                  # giữ, tách phần transport sang channels/fcm.py
│   └── routers/
│       ├── devices.py          # thêm auth
│       ├── notifications.py    # pagination, idempotency, auth
│       ├── campaigns.py        # [MỚI]
│       ├── events.py           # [MỚI]
│       └── ops.py              # [MỚI] /metrics, /ops/health
├── static/                     # Web Console: phân trang, SSE, campaign form
└── tests/                      # giữ + thêm: test_m5_alpha (DB pg), test_sweeper, test_events...

android/app/src/main/java/com/example/notification_system/
├── fcm/
│   ├── NotificationHelper.kt   # channel_id dynamic, channels versioned, deleteIntent
│   └── NotifiMessagingService.kt
├── data/EventQueue.kt          # [MỚI] hàng đợi sự kiện local + WorkManager batch
└── network/NotifiApiService.kt # endpoint /events

docker-compose.yml              # thêm postgres, bật AOF redis, nhân bản worker
```

**Structure Decision**: Giữ monorepo hiện tại (backend + Android + static). Backend tái cấu trúc theo **modular monolith**: module `queue/`, `channels/`, `events`, `sweeper` tách file nhưng chạy chung codebase — phù hợp Bước 1–2; ranh giới module là tiền đề cho Bước 3 tách service.

## Complexity Tracking

| Vi phạm | Lý do cần | Phương án đơn giản hơn bị loại vì |
|---|---|---|
| Thêm Alembic + PostgreSQL | SQLite single-writer chặn scale và gây `database is locked` | "Thêm worker trên SQLite" không giải quyết khóa ghi; WAL không cho multi-writer |
| Tách Campaign khỏi Delivery (thêm bảng) | Tránh 1M bản ghi nội dung lặp, cho phép batch/topic, thống kê theo campaign | Giữ 1 bảng `notifications` sẽ phải thêm cột nullable ngày càng nhiều và vẫn phải tạo N bản ghi nội dung lặp |
| Module `channels/` + `orchestrator` | Là cách duy nhất để thêm Email/SMS mà không sửa router/worker | Hard-code FCM hiện tại buộc sửa `notifications.py` + `worker.py` cho từng kênh mới |
| Sweeper như tiến trình riêng | Job kẹt là lỗi hiện hữu; cần chạy độc lập với worker | Cron trong worker sẽ bị dừng cùng worker khi worker chết — đúng tình huống cần phục hồi nhất |
| Prometheus collector | Scale ngang không có metrics là mù | Log-only không trả lời "queue depth hiện tại" theo thời gian thực |

## Phases

### Phase 0 — Research (quyết định kỹ thuật)
Các câu hỏi cần chốt (ghi vào `research.md`):
1. DB: PostgreSQL + driver nào (psycopg3 pool vs asyncpg vs SQLAlchemy Core); giữ `transaction()` API để giảm thay đổi call site.
2. Migration: Alembic hay SQL script thuần (dự án nhỏ); cách migrate 1 lần từ `server/data/notifi.db`.
3. Worker: RQ với `--worker-class rq.worker.Worker` (fork) vs `SimpleWorker` + threads; cách gửi batch trong 1 job (giữ 1 job = 1 delivery hay job = 1 batch?).
4. Priority queue: nhiều RQ Queue (`notifi:high`, `notifi:default`, `notifi:bulk`) + worker `--prefetch`/`--max-jobs`; so sánh với redis sorted set tự quản.
5. Rate phía FCM: token bucket ở worker hay upstream; tích hợp `Retry-After`.
6. Sweeper: interval, ngưỡng PROCESSING (lớn hơn `FCM_CALL_TIMEOUT` 20s, ví dụ 120s), UNKNOWN (≥ 60s), cách phát hiện job còn trong RQ.
7. Auth: API key header (`X-API-Key`) + bảng `api_clients` hay JWT; `AUTH_MODE=off` cho demo LAN.
8. Events ingestion: PostgreSQL append-only + unique index dedup; aggregate job (materialized view hoặc bảng tổng hợp theo phút).
9. Pagination: keyset `(created_at, id)`.
10. Metrics: Prometheus + endpoint `/metrics` tách cổng riêng (`9000`) hay chung `/metrics` bảo vệ bằng auth.

### Phase 1 — Design
- `data-model.md`: schema PG (DDL), mapping từ schema SQLite, migration & giữ ràng buộc CHECK (thành `CHECK`/trigger tương đương), bảng events/idempotency/preferences/campaign.
- `contracts/`: OpenAPI cho `/campaigns`, `/notifications` (thêm `idempotency_key`, pagination), `/events`, `/metrics`, `/ops/health`; quy tắc lỗi (401/403/409/429).
- `quickstart.md`: docker-compose mới, lệnh migrate, kịch bản kiểm chứng D01–D04 + kịch bản mới (sweeper, 429, event).
- Kiểm tra lại Constitution sau thiết kế.

### Phase 2 — Tasks
Sinh `tasks.md` theo user story US1→US6 (xem file `tasks.md`).

## Rollout / Migration Strategy

1. Nhánh `001-notifi-scale-foundation`; mỗi phase merge sau khi `pytest` xanh + demo D01–D04 chạy lại trên bản build tương ứng.
2. **Cutover DB**: dừng `api`+`worker` → chụp bản `notifi.db` → chạy migration → start PG containers → smoke test (danh sách device, gửi NORMAL) → bật lại. Rollback: `DATABASE_URL=sqlite:///...` vẫn dùng được schema cũ trong giai đoạn chuyển tiếp (giữ `db.py` legacy sau feature flag `DB_BACKEND=sqlite|postgres` cho tới khi Phase DB ổn định).
3. Feature flags trong `config.py`: `DB_BACKEND`, `AUTH_MODE`, `RATE_LIMIT_ENABLED`, `EVENTS_ENABLED`, `BATCH_SIZE`, `WORKER_CONCURRENCY`.
4. Sau khi ổn định, xóa nhánh SQLite và cập nhật tài liệu `docs/tai-lieu-hoat-dong-co-che.md`.
