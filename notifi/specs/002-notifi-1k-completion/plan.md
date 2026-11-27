# Implementation Plan: Hoàn thiện 3 vấn đề Notifi ở quy mô ~1.000

**Branch**: `002-notifi-1k-completion` | **Date**: 2026-11-23 | **Spec**: [spec.md](./spec.md)  
**Input**: `specs/002-notifi-1k-completion/spec.md` (cắt gọn từ `repo/001-notifi-scale-foundation/` dựa trên phần đã có sẵn trong codebase).

---

## Summary

Hoàn thiện 3 mảnh còn thiếu cho **Notifi** ở quy mô thực tế **~1.000 thiết bị/lần gửi** trên nền tảng PostgreSQL + Redis Pool/AOF + Priority Queue + Sweeper đã có:
1. **Idempotency & Multi-Producer cơ bản (Vấn đề 4):** Bảng `idempotency_keys` (TTL 24h) + `api_clients` (`X-API-Key`, `AUTH_MODE=off|on`) ngay trong Modular Monolith hiện tại.
2. **Campaign Batch & FCM Topic 1K (Vấn đề 1):** Router `/campaigns` + `fanout_campaign` chia lô 500 qua `messaging.send_each` (partial success) + FCM Topic (`messaging.send`) + stagger delay giữa các lô + UI Web Console.
3. **Event Tracking khép kín (Vấn đề 2):** API `/events` append-only khử trùng + Android `EventQueue` (DataStore) & `WorkManager` (có jitter) bắt `DELIVERED`, `DISPLAYED`/`DISPLAY_BLOCKED`, `OPENED`, `DISMISSED`.

---

## Technical Context

- **Backend**: Python 3.12, FastAPI, Uvicorn, Pydantic v2, `psycopg[binary,pool]`, Alembic, `redis`, `rq`, `firebase-admin` (`messaging.send_each` hỗ trợ batch tối đa 500 message/lần).
- **Database**: PostgreSQL 16 (chính trong Docker) + SQLite WAL (fallback & mặc định cho `pytest` trong `server/tests/conftest.py`). Mọi bảng/cột mới phải đồng bộ ở cả `schema_pg.sql` + Alembic `0002` lẫn `schema.sql` + `db_legacy.py`.
- **Android**: Kotlin, Jetpack Compose, Retrofit/Gson, DataStore Preferences, Firebase Messaging + bổ sung `androidx.work:work-runtime-ktx` cho `WorkManager`.
- **Scale Target**: Tối đa 1.000 thiết bị/campaign (`CAMPAIGN_MAX_TARGETS=1000`, `BATCH_SIZE=500`), batch event ≤ 50/request.

---

## Constitution Check (`.specify/memory/constitution.md`)

| Nguyên tắc | Trạng thái | Ghi chú kiểm soát |
|---|---|---|
| **I. DB là nguồn sự thật, qua `transition()` CAS** | ✅ Đạt | Batch fan-out dùng `transition()` / `UPDATE ... WHERE status = ...` kiểm tra `rowcount`; `campaigns.status` có state riêng. |
| **II. Không giữ transaction DB khi gọi mạng** | ✅ Đạt | Tạo batch `notifications` trong transaction ngắn → đóng transaction → gọi `messaging.send_each` → mở transaction ngắn ghi kết quả từng item. |
| **III. Bảo toàn bằng chứng demo (D01–D04)** | ✅ Đạt | Giữ nguyên `POST /notifications`, `mode` demo, retry policy; chạy hồi quy D01–D04 sau khi xong. |
| **IV. Mặc định an toàn, không gửi trùng** | ✅ Đạt | `Idempotency-Key` bắt buộc chống đúp khi caller cung cấp; `AUTH_MODE=off` chỉ dùng cho demo LAN (`AUTH_MODE=on` bật xác thực `api_clients`). |
| **V. Backward compatible với client hiện có** | ✅ Đạt | API `/devices/*` và `/notifications/*` giữ nguyên hợp đồng cũ; các trường mới optional. |
| **VI. Quan sát được trước khi mở rộng** | ✅ Đạt | Mọi log campaign/batch/event gắn `correlation_id`; tiến độ xem qua `GET /campaigns/{id}` và `GET /notifications/{id}/events`. |

---

## Project Structure (Chỉ các file chạm tới)

```text
specs/002-notifi-1k-completion/
├── spec.md
├── plan.md
├── data-model.md
├── contracts/
│   └── api-contracts.md
└── tasks.md

server/
├── alembic/versions/
│   └── 0002_1k_completion.py           # [MỚI] api_clients, idempotency_keys, campaigns, notification_events + cột notifications
├── app/
│   ├── config.py                       # [SỬA] thêm CAMPAIGN_MAX_TARGETS=1000, CAMPAIGN_BATCH_SIZE=500, BATCH_STAGGER_SEC=1, IDEMPOTENCY_TTL_HOURS=24
│   ├── schema.sql                      # [SỬA] đồng bộ schema SQLite fallback cho pytest
│   ├── db_legacy.py                    # [SỬA] migrate cột mới cho SQLite cũ
│   ├── db/schema_pg.sql                # [SỬA] đồng bộ schema PG cho init_db()
│   ├── models.py                       # [SỬA] Pydantic models cho Campaign, Events, Idempotency/Client
│   ├── auth.py                         # [MỚI] xác thực X-API-Key khi AUTH_MODE=on + phân quyền priority
│   ├── idempotency.py                  # [MỚI] kiểm tra/lưu SHA-256 request_hash + TTL 24h
│   ├── fcm.py                          # [SỬA] thêm send_fcm_topic() và send_fcm_batch() dùng messaging.send_each()
│   ├── worker.py                       # [SỬA] thêm fanout_campaign() xử lý topic + batch 500 + partial retry
│   ├── sweeper.py                      # [SỬA] dọn idempotency_keys hết hạn + notification_events quá RETENTION_DAYS
│   ├── main.py                         # [SỬA] gắn router campaigns và events
│   └── routers/
│       ├── notifications.py            # [SỬA] tích hợp Idempotency-Key + auth dependency + source_service
│       ├── campaigns.py                # [MỚI] POST/GET /campaigns, POST /campaigns/{id}/cancel
│       └── events.py                   # [MỚI] POST /events, GET /notifications/{id}/events
├── static/
│   ├── index.html                      # [SỬA] thêm tab/khối tạo & theo dõi Campaign (Topic / All Active)
│   └── app.js                          # [SỬA] gọi /campaigns, hiển thị funnel events ở chi tiết notification
└── tests/
    ├── test_idempotency_auth.py        # [MỚI]
    ├── test_campaigns.py               # [MỚI]
    └── test_events.py                  # [MỚI]

scripts/
├── create_api_client.py                # [MỚI] CLI tạo API key cho từng service nghiệp vụ
└── loadtest_1k.py                      # [MỚI] benchmark tạo 1.000 devices + campaign batch mock

android/
├── gradle/libs.versions.toml           # [SỬA] thêm androidx-work-runtime-ktx
├── app/build.gradle.kts                # [SỬA] implementation(libs.androidx.work.runtime.ktx)
└── app/src/main/
    ├── AndroidManifest.xml             # [SỬA] đăng ký NotificationDismissReceiver
    └── java/com/example/notification_system/
        ├── NotifiApplication.kt        # [SỬA] khởi tạo EventRepository + subscribe topic mặc định
        ├── MainActivity.kt             # [SỬA] ghi nhận OPENED khi mở từ EXTRA_JOB_ID
        ├── network/
        │   ├── ApiModels.kt            # [SỬA] DTO EventItemDto, EventBatchRequest, EventBatchResponse
        │   └── NotifiApiService.kt     # [SỬA] @POST("events")
        ├── data/
        │   ├── EventQueue.kt           # [MỚI] hàng đợi JSON cục bộ trong DataStore/filesDir + khử trùng
        │   └── EventUploadWorker.kt    # [MỚI] WorkManager gửi batch ≤ 50 với jitter
        └── fcm/
            ├── NotifiMessagingService.kt    # [SỬA] ghi nhận DELIVERED (và đọc channel_id nếu có)
            ├── NotificationHelper.kt        # [SỬA] ghi DISPLAYED / DISPLAY_BLOCKED + gắn deleteIntent
            └── NotificationDismissReceiver.kt # [MỚI] BroadcastReceiver bắt DISMISSED
```

---

## Các quyết định thiết kế chốt cho quy mô 1K

1. **Dùng `messaging.send_each()` cho batch ≤ 500 (thay vì viết HTTP/2 client thủ công):** `firebase-admin` đã hỗ trợ sẵn `send_each` với giới hạn 500 messages/batch và trả danh sách `BatchResponse` từng phần tử. Với 1.000 thiết bị chỉ cần 2 batch — đơn giản, ít lỗi, đúng chuẩn SDK.
2. **Event tracking dùng `notification_events` append-only + `UNIQUE(notification_id, device_id, event_type)`:** Tránh `UPDATE` liên tục lên bảng `notifications`, nhưng không kéo theo Kafka/ClickHouse. Ở quy mô 1.000 máy + WorkManager jitter (1–5s), PostgreSQL xử lý batch 50 event nhẹ nhàng.
3. **Auth mặc định `AUTH_MODE=off`:** Để Web Console và Android app demo hiện tại không bị chặn ngay khi chạy local; khi test hoặc bật chế độ multi-producer chỉ cần đặt `AUTH_MODE=on` và tạo key bằng `scripts/create_api_client.py`.
4. **Giữ nguyên 1 Modular Monolith:** Không tách microservice nội bộ, chỉ thêm cột `source_service` và `api_clients` để chứng minh bài toán Multi-Producer an toàn.
