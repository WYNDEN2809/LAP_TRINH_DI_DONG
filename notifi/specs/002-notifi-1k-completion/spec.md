# Feature Specification: Hoàn thiện Idempotency/Multi-Producer, Campaign Batch 1K và Event Tracking

**Feature Branch**: `002-notifi-1k-completion`  
**Created**: 2026-11-23  
**Status**: Implemented  
**Input**: Hoàn thiện 3 vấn đề còn thiếu (1: gửi hàng loạt quy mô ~1.000, 2: Event Tracking, 4: Đa service & Idempotency) dựa trên nền tảng `Scale Foundation` đã có trong `server/` và `android/`.

---

## Bối cảnh & Phạm vi (Kế thừa vs. Cắt gọn cho quy mô ~1.000)

**Đã có sẵn trong mã nguồn hiện tại (không làm lại):**
- PostgreSQL 16 + connection pool (`server/app/db/postgres.py`, Alembic `0001_scale_foundation`) và SQLite fallback (`db_legacy.py`).
- Redis AOF + shared `ConnectionPool` (`server/app/queue/client.py`).
- Priority queues `notifi:high | notifi:default | notifi:bulk` (`server/app/queue/rq_setup.py`).
- Exponential backoff + jitter + `RETRY_WAIT` cho `RATE_LIMITED` (`server/app/queue/scheduler.py`, `worker.py`).
- `notifi-sweeper` phục hồi `PROCESSING`/`UNKNOWN`/`RETRY_WAIT` và dọn dữ liệu cũ (`server/app/sweeper.py`).
- Soft delete, keyset pagination, `X-Correlation-ID`, `GET /ops/health`, truyền `channel_id` phía backend.

**Phạm vi tính năng này (quy mô mục tiêu ~1.000 thiết bị / campaign):**
- Hoàn thiện đúng **3 vấn đề**:
  1. **Vấn đề 4 (phần thực dụng):** Idempotency Key + Multi-Producer API Key (`AUTH_MODE=off|on`) trên cùng Modular Monolith.
  2. **Vấn đề 1 (quy mô 1K):** Campaign Broadcast/Batch qua `messaging.send_each` (lô ≤ 500 token) + FCM Topics + nhịp giãn lô nhẹ.
  3. **Vấn đề 2 (Event Tracking):** Đóng phễu `DELIVERED → DISPLAYED → OPENED / DISMISSED` từ Android (WorkManager + jitter) về PostgreSQL/SQLite.

**Ngoài phạm vi (chủ ý loại bỏ để tránh over-engineering ở quy mô 1K):**
- Không tách microservice nội bộ (không Outbox, không Kafka/ClickHouse/CDC, không đa DB).
- Không chuyển worker sang `asyncio` hay phân mảnh (sharding/partitioning) bảng DB.
- Không tích hợp nhà cung cấp Email/SMS/APNs thật (giữ ngoài phạm vi của 3 vấn đề đang chọn).

---

## User Scenarios & Testing

### User Story 1 - Chống gửi trùng (Idempotency) & Nhiều service cùng gọi vào (Priority: P1)

Các service nghiệp vụ khác nhau (`auth`, `order`, `marketing`, `web-demo`) cần gọi API tạo thông báo/chiến dịch một cách an toàn khi mạng chập chờn (retry không tạo 2 tin giống nhau) và có phân tách định danh/quyền tối thiểu.

**Why this priority**: Ít rủi ro nhất, đụng nhẹ schema và router hiện có, bảo vệ mọi API gửi tin (kể cả unicast lẫn campaign) khỏi gửi đúp.

**Independent Test**: Gửi 2 request `POST /notifications` giống hệt nhau cùng header `Idempotency-Key` ⇒ chỉ 1 job được tạo/enqueue; gửi trùng key nhưng khác payload ⇒ `409 Conflict`. Bật `AUTH_MODE=on` ⇒ thiếu key trả `401`, service không được phép priority `high` trả `403`.

**Acceptance Scenarios**:

1. **Given** request `POST /notifications` có `Idempotency-Key: k1`, **When** gửi lại đúng payload đó trong vòng 24 giờ, **Then** server trả lại đúng thông báo đã tạo (`id`, `status`, `created_at`) và không tạo bản ghi hay RQ job mới.
2. **Given** `Idempotency-Key: k1` đã dùng cho payload A, **When** caller gửi lại `k1` với payload B khác nội dung/đích, **Then** server trả `409 Conflict`.
3. **Given** `AUTH_MODE=on` và `api_clients` cấu hình `service_id=marketing` chỉ được `allowed_priorities=['default','bulk']`, **When** gọi không có `X-API-Key` ⇒ `401`; khi `marketing` gửi `priority='high'` ⇒ `403`.
4. **Given** `AUTH_MODE=off` (mặc định demo LAN), **When** Web Console hoặc curl cũ gọi không có `X-API-Key`, **Then** hệ thống vẫn hoạt động bình thường với `source_service='anonymous'`.

---

### User Story 2 - Gửi hàng loạt quy mô ~1.000 thiết bị qua Batch `send_each` & FCM Topic (Priority: P2)

Người vận hành cần gửi 1 thông báo tới ~1.000 thiết bị (hoặc toàn bộ thiết bị đang active) qua Web Console/API trong vài giây mà không làm tắc tin `priority=high` (OTP) và xử lý chính xác lỗi từng thiết bị trong lô.

**Why this priority**: Giải quyết triệt để bài toán gửi nhiều người (không lặp 1.000 HTTP calls từ client hay gọi `messaging.send()` từng cái) với độ phức tạp phù hợp quy mô 1.000.

**Independent Test**: Tạo 1.000 thiết bị giả trong DB (xen kẽ một số token hỏng mock `UnregisteredError`); gọi `POST /campaigns` với `target.type="all_active"` (hoặc danh sách `device_ids`); xác nhận hệ thống chia 2 lô × 500 qua `send_each`, hoàn tất ≤ 15 giây, token hỏng bị tắt `is_active=false` mà không làm hỏng các thiết bị còn lại, và tin `high` vẫn đi qua trước.

**Acceptance Scenarios**:

1. **Given** `target.type="devices"` (≤ 1.000 IDs) hoặc `"all_active"` (giới hạn `CAMPAIGN_MAX_TARGETS=1000`), **When** gọi `POST /campaigns`, **Then** API lưu 1 bản ghi `campaigns`, enqueue `fanout_campaign` và trả `202 Accepted` ngay.
2. **Given** campaign có 1.000 thiết bị hợp lệ, **When** worker fan-out, **Then** tạo `notifications` theo lô `BATCH_SIZE=500` trong transaction ngắn, gọi `send_fcm_batch` (`messaging.send_each`), và có khoảng nghỉ `BATCH_STAGGER_SEC` giữa các lô nếu > 1 lô.
3. **Given** trong lô 500 token có 3 token trả `UnregisteredError` và 2 token trả lỗi tạm thời, **When** xử lý kết quả batch, **Then** 495 bản ghi thành công chuyển `ACCEPTED_BY_FCM`, 3 bản ghi lỗi vĩnh viễn chuyển `FAILED` (`PERMANENT_ERROR`, `error_source='DEVICE'`) + đặt `devices.is_active=false`, và 2 bản ghi lỗi tạm thời được xếp lịch retry riêng lẻ.
4. **Given** `target.type="topic"` (ví dụ `notifi_all`), **When** fan-out chạy, **Then** server chỉ gọi đúng 1 lệnh `messaging.send(Message(topic=...))` và cập nhật trạng thái campaign `DONE`.
5. **Given** `bulk` queue đang chạy campaign 1.000 delivery, **When** tạo 1 tin `priority=high`, **Then** worker ưu tiên `notifi:high` xử lý trước, p95 < 3 giây.

---

### User Story 3 - Event Tracking khép kín vòng đời (Server + Android) (Priority: P3)

Người gửi và quản trị viên cần biết sau khi FCM chấp nhận (`ACCEPTED_BY_FCM`), thiết bị Android có thực sự nhận được (`DELIVERED`), có hiển thị lên màn hình hay bị chặn quyền (`DISPLAYED` / `DISPLAY_BLOCKED`), và người dùng có bấm mở (`OPENED`) hay vuốt bỏ (`DISMISSED`) hay không.

**Why this priority**: Hoàn chỉnh vòng đời thông báo trên cả thiết bị thật lẫn Web/App mà vẫn giữ tải ghi an toàn cho 1.000 máy bằng batch + jitter ở Android.

**Independent Test**: Gửi 1 thông báo tới emulator/điện thoại thật; lần lượt nhận tin, bấm mở, và thử 1 tin khác rồi vuốt bỏ; kiểm tra `GET /notifications/{id}/events` hiển thị đúng trình tự sự kiện và gửi trùng `POST /events` bị khử trùng 100%.

**Acceptance Scenarios**:

1. **Given** app Android nhận data push trong `NotifiMessagingService.onMessageReceived`, **When** xử lý message có `job_id`, **Then** app xếp hàng sự kiện `DELIVERED` vào local queue.
2. **Given** `NotificationHelper.showNotification` chạy, **When** đủ quyền và gọi `manager.notify(...)` thành công, **Then** xếp hàng `DISPLAYED`; nếu thiếu quyền `POST_NOTIFICATIONS` hoặc kênh bị tắt, **Then** xếp hàng `DISPLAY_BLOCKED` kèm `reason` (`PERMISSION_DENIED` / `CHANNEL_BLOCKED`).
3. **Given** người dùng bấm vào thông báo mở `MainActivity` hoặc vuốt tắt qua `deleteIntent`, **When** hành động xảy ra, **Then** Android ghi nhận `OPENED` hoặc `DISMISSED`.
4. **Given** WorkManager đồng bộ event về `POST /events`, **When** gửi batch (≤ 50 events) với random jitter 1–5 giây cho `DELIVERED`/`DISPLAYED`, **Then** server ghi append-only vào `notification_events`, trả `{accepted, duplicates, rejected}` với mã `202`.
5. **Given** client gửi trùng sự kiện cùng `(notification_id, device_id, event_type)` (hoặc `dedup_key`), **When** server xử lý, **Then** không ghi thêm dòng trùng và đếm vào `duplicates`.

---

### Edge Cases

- Caller gửi `POST /campaigns` với `target.type="all_active"` khi hệ thống có > `CAMPAIGN_MAX_TARGETS` (1.000) thiết bị active ⇒ trả `422` gợi ý dùng `topic` hoặc chia nhỏ danh sách `device_ids`.
- Thiết bị bị xóa mềm (`deleted_at IS NOT NULL`) hoặc bị hủy campaign (`POST /campaigns/{id}/cancel`) giữa lúc các lô sau đang chờ stagger delay ⇒ lô sau kiểm tra trạng thái campaign `CANCELLED` và dừng fan-out ngay.
- `notification_id` trong `POST /events` không thuộc `device_id` tương ứng ⇒ đưa vào `rejected` với `FOREIGN_NOTIFICATION`, không làm fail các event hợp lệ khác trong cùng batch.
- App Android bị kill ngay sau khi nhận FCM ở background ⇒ sự kiện đã ghi xuống local queue (DataStore) trước khi lên lịch WorkManager nên không bị mất khi máy mở lại/có mạng.
- Chạy `pytest` mặc định trên SQLite (`TEST_DB_BACKEND=sqlite`) và chạy Docker trên PostgreSQL (`DB_BACKEND=postgres`) đều phải tạo đủ bảng/cột mới không lỗi.

---

## Functional Requirements

- **FR-001**: `POST /notifications` và `POST /campaigns` MUST hỗ trợ header `Idempotency-Key` (tối đa 128 ký tự, TTL 24 giờ): trùng key + cùng SHA-256 payload trả lại bản ghi đã tạo; trùng key + khác payload trả `409 Conflict`.
- **FR-002**: Hệ thống MUST hỗ trợ `api_clients` và header `X-API-Key` khi `AUTH_MODE=on` (trả `401` nếu thiếu/sai key, `403` nếu `priority` không nằm trong `allowed_priorities`), và giữ `AUTH_MODE=off` mặc định cho môi trường demo LAN.
- **FR-003**: Hệ thống MUST cung cấp `POST /campaigns`, `GET /campaigns/{id}`, `GET /campaigns` và `POST /campaigns/{id}/cancel` hỗ trợ `target.type` gồm `topic`, `devices` (≤ 1.000), `all_active` (≤ `CAMPAIGN_MAX_TARGETS=1000`).
- **FR-004**: Fan-out campaign `devices`/`all_active` MUST chia lô `BATCH_SIZE ≤ 500`, tạo `notifications` theo batch trong transaction ngắn (không giữ khóa DB khi gọi FCM), và gọi `messaging.send_each` xử lý partial success riêng từng thiết bị.
- **FR-005**: Lỗi từng item trong batch `UnregisteredError` MUST chuyển riêng delivery đó thành `FAILED` (`PERMANENT_ERROR`, `error_source='DEVICE'`) và tắt `devices.is_active=false`; lỗi tạm thời/429 trong batch MUST được xếp lịch retry riêng theo `next_retry_delay`.
- **FR-006**: Hệ thống MUST cung cấp `POST /events` (nhận batch ≤ 50 sự kiện, vượt → `413`) và `GET /notifications/{id}/events`, lưu append-only vào `notification_events` và khử trùng 100% theo `(notification_id, device_id, event_type)`.
- **FR-007**: App Android MUST ghi nhận `DELIVERED`, `DISPLAYED` (hoặc `DISPLAY_BLOCKED`), `OPENED`, `DISMISSED` vào local queue và đồng bộ về `POST /events` qua `WorkManager` (có jitter cho `DELIVERED`/`DISPLAYED`).
- **FR-008**: Sweeper (`server/app/sweeper.py`) MUST dọn cả `idempotency_keys` đã hết hạn và `notification_events` quá `RETENTION_DAYS` theo batch.
- **FR-009**: Toàn bộ thay đổi MUST tương thích ngược với API unicast hiện có và giữ nguyên 4 kịch bản demo D01–D04.

---

## Success Criteria (Quy mô 1.000)

- **SC-001**: Campaign 1.000 thiết bị (mock FCM, 2 lô × 500) hoàn tất ≤ 15 giây, 0 lỗi DB lock, 100% đạt trạng thái cuối.
- **SC-002**: Khi `bulk` queue đang chạy campaign 1.000 delivery, tin `priority=high` vẫn đạt p95 < 3 giây.
- **SC-003**: Test tự động chứng minh `Idempotency-Key` không tạo bản ghi thứ 2 (cùng payload) và trả `409` (khác payload); `AUTH_MODE=on` chặn 100% request không hợp lệ (`401`/`403`).
- **SC-004**: Test trên thiết bị/emulator Android thật ghi nhận đủ phễu `DELIVERED → DISPLAYED → OPENED` (và `DISMISSED` khi vuốt tắt), khử trùng 100% khi gửi lặp `POST /events`.
- **SC-005**: Toàn bộ bộ `pytest` cũ + mới xanh trên SQLite và PostgreSQL; D01–D04 không hồi quy.
