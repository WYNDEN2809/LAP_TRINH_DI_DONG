# Tài Liệu Hệ Thống — Dự Án Notifi

**Ngày cập nhật:** 24/11/2026  
**Phạm vi tài liệu:** Mô tả đầy đủ kiến trúc, mô hình dữ liệu, cơ chế hàng đợi bất đồng bộ, máy trạng thái, retry & phân loại lỗi, hàng đợi lỗi (DLQ) & gửi thử lại, theo dõi sự kiện từ Android (Event Tracking), vận hành Sweeper, hướng dẫn triển khai và kịch bản demo của hệ thống **Notifi** hiện tại.

---

## 1. Tổng Quan Dự Án

**Notifi** là hệ thống gửi thông báo đẩy (Push Notification) bất đồng bộ tới thiết bị Android thông qua **Firebase Cloud Messaging (FCM)**, gồm 3 tầng phối hợp chặt chẽ:

1. **Web Điều Khiển (HTML / CSS / Vanilla JS)** do FastAPI phục vụ trực tiếp: tạo yêu cầu gửi thông báo, theo dõi lịch sử, xem chi tiết timeline các lần thử và sự kiện phản hồi từ điện thoại, đồng thời quản lý **Hàng đợi lỗi (DLQ)** để gửi thử lại các thông báo thất bại.
2. **Backend xử lý nền (FastAPI + PostgreSQL 16 + Redis 7 / RQ + Sweeper)**:
   - Tách biệt việc tiếp nhận yêu cầu (`202 Accepted`) khỏi quá trình gọi mạng tới FCM.
   - Đảm bảo tính nhất quán bằng máy trạng thái nguyên tử (`transition()` CAS) với cơ sở dữ liệu là **nguồn sự thật duy nhất (Single Source of Truth)**.
   - Tự động phân loại lỗi FCM, thử lại có giãn cách (exponential backoff + jitter, tôn trọng `Retry-After`), tự lưu các thông báo hết lượt thử vào bảng `dead_letters` (DLQ) để gửi thử lại có kiểm soát.
   - Tiến trình **Sweeper** định kỳ phục hồi các công việc bị kẹt và dọn dữ liệu quá hạn.
3. **Ứng dụng Android (Kotlin + Jetpack Compose + Material 3 + WorkManager)**:
   - Tự sinh `installation_id`, đăng ký và tự phục hồi `fcm_token` với backend.
   - Nhận bản tin `data-only` thống nhất ở cả foreground lẫn background, hiển thị thông báo hệ thống chống trùng lặp theo `job_id`, hỗ trợ deep-link mở thẳng màn hình chi tiết.
   - Ghi nhận vòng đời thực tế trên thiết bị (`DELIVERED`, `DISPLAYED`, `DISPLAY_BLOCKED`, `OPENED`, `DISMISSED`) vào hàng đợi cục bộ bền và đồng bộ ngược về server qua WorkManager.

---

## 2. Kiến Trúc Hệ Thống & Trách Nhiệm Thành Phần

### 2.1. Sơ đồ kiến trúc tổng thể

```mermaid
flowchart TB
    subgraph Clients["Tầng Client"]
        Web["Web Điều Khiển<br/>(HTML / CSS / Vanilla JS)"]
        Android["Ứng Dụng Android<br/>(Kotlin / Compose / WorkManager)"]
    end

    subgraph Backend["Môi Trường Docker Compose"]
        API["FastAPI Server (notifi-api)<br/>Cổng 8000"]
        DB[("PostgreSQL 16 (notifi-postgres)<br/>Nguồn sự thật duy nhất")]
        Redis[("Redis 7 AOF (notifi-redis)<br/>Mạng nội bộ 6379")]
        Worker["RQ Worker (notifi-worker)<br/>Priority Queues + --with-scheduler"]
        Sweeper["Sweeper (notifi-sweeper)<br/>Phục hồi kẹt & Dọn retention"]
    end

    subgraph External["Dịch Vụ Ngoài"]
        FCM["Google Firebase Cloud Messaging<br/>(Firebase Admin SDK)"]
    end

    Web -- "POST /notifications, /retry, /dlq/replay<br/>GET lịch sử, chi tiết, events, DLQ" --> API
    Android -- "POST /devices/register, POST /events<br/>GET lịch sử & chi tiết" --> API
    API <-- "Transaction ngắn<br/>(psycopg3 Pool)" --> DB
    API -- "Ping & Enqueue job_id" --> Redis
    Redis -- "Phân phối job & lịch retry" --> Worker
    Worker <-- "Claim PROCESSING, ghi attempts & DLQ" --> DB
    Worker -- "Data-only push (timeout 20s)" --> FCM
    FCM -- "Push Notification" --> Android
    Sweeper <-- "Quét PROCESSING / UNKNOWN / RETRY_WAIT<br/>và dọn dữ liệu cũ" --> DB
    Sweeper <-- "Đối soát & re-enqueue job" --> Redis
```

### 2.2. Công nghệ và vị trí mã nguồn chính

| Thành phần | Công nghệ / Thư viện | Vị trí mã nguồn | Vai trò chính |
|---|---|---|---|
| **API Server** | Python 3.12, FastAPI, Uvicorn, Pydantic v2 | [main.py](file:///d:/Android/android_studio_project/notifi/server/app/main.py), [models.py](file:///d:/Android/android_studio_project/notifi/server/app/models.py), [config.py](file:///d:/Android/android_studio_project/notifi/server/app/config.py) | Tiếp nhận REST API, kiểm tra hợp lệ payload, phục vụ giao diện Web tĩnh và endpoint kiểm tra sức khỏe. |
| **Routers** | FastAPI `APIRouter` | [devices.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/devices.py), [notifications.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/notifications.py), [dlq.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/dlq.py), [events.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/events.py), [ops.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/ops.py) | Quản lý thiết bị, tạo/tra cứu/xóa mềm/gửi thử lại thông báo, quản trị DLQ, tiếp nhận sự kiện và `/ops/health`. |
| **Database & Migration** | PostgreSQL 16 (`psycopg[binary,pool]`), Alembic, SQLite WAL (kiểm thử/fallback) | [postgres.py](file:///d:/Android/android_studio_project/notifi/server/app/db/postgres.py), [schema_pg.sql](file:///d:/Android/android_studio_project/notifi/server/app/db/schema_pg.sql), [db_legacy.py](file:///d:/Android/android_studio_project/notifi/server/app/db_legacy.py), [schema.sql](file:///d:/Android/android_studio_project/notifi/server/app/schema.sql), `server/alembic/versions/` | Lưu trữ bền vững toàn bộ trạng thái nghiệp vụ, lịch sử lần thử, DLQ, sự kiện và khóa idempotency. |
| **State Machine & DLQ** | Python + SQL CAS | [state.py](file:///d:/Android/android_studio_project/notifi/server/app/state.py), [dlq.py](file:///d:/Android/android_studio_project/notifi/server/app/dlq.py) | Kiểm soát chuyển trạng thái nguyên tử (`transition()`), tự động đẩy tin `FAILED` vào `dead_letters` và xử lý replay. |
| **Queue & Worker** | Redis 7 (AOF), RQ (`--with-scheduler`) | [client.py](file:///d:/Android/android_studio_project/notifi/server/app/queue/client.py), [rq_setup.py](file:///d:/Android/android_studio_project/notifi/server/app/queue/rq_setup.py), [scheduler.py](file:///d:/Android/android_studio_project/notifi/server/app/queue/scheduler.py), [worker.py](file:///d:/Android/android_studio_project/notifi/server/app/worker.py) | Quản lý Redis ConnectionPool dùng chung, phân hàng đợi theo độ ưu tiên, thực thi gửi FCM nền và lập lịch retry. |
| **FCM Adapter** | `firebase-admin` SDK | [fcm.py](file:///d:/Android/android_studio_project/notifi/server/app/fcm.py) | Gửi bản tin `data-only`, phân loại ngoại lệ FCM thành 4 nhóm lỗi và ẩn `fcm_token` trong thông báo lỗi. |
| **Idempotency & Auth** | SHA-256 canonical JSON & API Key | [idempotency.py](file:///d:/Android/android_studio_project/notifi/server/app/idempotency.py), [auth.py](file:///d:/Android/android_studio_project/notifi/server/app/auth.py), [create_api_client.py](file:///d:/Android/android_studio_project/notifi/scripts/create_api_client.py) | Chống tạo trùng yêu cầu qua header `Idempotency-Key` (TTL 24h) và hỗ trợ xác thực `X-API-Key` khi bật `AUTH_MODE=on`. |
| **Sweeper** | Python CLI tiến trình riêng | [sweeper.py](file:///d:/Android/android_studio_project/notifi/server/app/sweeper.py) | Định kỳ giải cứu bản ghi kẹt (`PROCESSING`, `UNKNOWN`, `RETRY_WAIT`) và dọn dữ liệu quá hạn theo batch. |
| **Web Điều Khiển** | HTML5, CSS3, Vanilla JS | [index.html](file:///d:/Android/android_studio_project/notifi/server/static/index.html), [style.css](file:///d:/Android/android_studio_project/notifi/server/static/style.css), [app.js](file:///d:/Android/android_studio_project/notifi/server/static/app.js) | Giao diện gửi thông báo, bảng lịch sử phân trang, timeline attempts + phễu sự kiện, nút gửi thử lại và bảng DLQ. |
| **Ứng dụng Android** | Kotlin, Jetpack Compose, Material 3, Retrofit/Gson, DataStore, FCM SDK, WorkManager | [MainActivity.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/MainActivity.kt), [DeviceRepository.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DeviceRepository.kt), [NotifiMessagingService.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotifiMessagingService.kt), [NotificationHelper.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotificationHelper.kt), [EventQueue.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/EventQueue.kt), [EventUploadWorker.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/EventUploadWorker.kt) | Đăng ký thiết bị, nhận và hiển thị push hệ thống, điều hướng chi tiết và đồng bộ sự kiện về backend. |

---

## 3. Mô Hình Dữ Liệu & Các Bất Biến

### 3.1. Sơ đồ quan hệ thực thể (ERD)

```mermaid
erDiagram
    devices ||--o{ notifications : "nhận (device_id)"
    notifications o|--o{ notifications : "gửi thử lại từ (retried_from_id)"
    notifications ||--o{ attempts : "lịch sử thử (notification_id)"
    notifications ||--o| dead_letters : "lưu lỗi DLQ (notification_id)"
    devices ||--o{ dead_letters : "thiết bị đích (device_id)"
    notifications ||--o{ notification_events : "phễu sự kiện (notification_id)"
    devices ||--o{ notification_events : "báo cáo (device_id)"
```

### 3.2. Vai trò từng bảng trong cơ sở dữ liệu

| Bảng | Các cột trọng tâm | Vai trò & ràng buộc chính |
|---|---|---|
| `devices` | `id`, `installation_id` (UNIQUE), `fcm_token`, `is_active`, `updated_at` | Lưu vòng đời thiết bị Android. Tự động chuyển `is_active = FALSE` khi FCM báo `UnregisteredError` và bật lại khi app gọi `/devices/register`. |
| `notifications` | `seq`, `id`, `device_id`, `retried_from_id`, `source_service`, `title`, `body`, `mode`, `status`, `priority`, `channel_id`, `attempt_count`, `next_retry_at`, `error_code`, `error`, `correlation_id`, `deleted_at`, `created_at`, `updated_at`, `accepted_at` | Nguồn sự thật về trạng thái của từng yêu cầu gửi thông báo. Hỗ trợ xóa mềm (`deleted_at`), phân trang keyset theo `(created_at DESC, seq DESC)` và liên kết chuỗi gửi lại qua `retried_from_id`. |
| `attempts` | `id`, `notification_id`, `number`, `started_at`, `finished_at`, `result`, `error_source`, `error_message` | Lưu chi tiết từng lần worker thực thi gửi (`UNIQUE(notification_id, number)`). `finished_at IS NULL` thể hiện lần thử đang chạy hoặc chưa rõ kết quả do worker dừng đột ngột. |
| `dead_letters` | `id`, `notification_id` (UNIQUE), `device_id`, `title`, `body`, `priority`, `channel_id`, `source_service`, `error_code`, `error`, `attempt_count`, `status`, `replay_count`, `last_replayed_notification_id`, `last_replayed_at`, `created_at`, `updated_at` | Hàng đợi lỗi (DLQ) lưu tự động các thông báo rơi vào `FAILED`. Theo dõi trạng thái xử lý (`PENDING` / `REPLAYED` / `DISCARDED`) và số lần gửi thử lại (`replay_count`). |
| `notification_events` | `id`, `notification_id`, `device_id`, `event_type`, `occurred_at`, `received_at`, `dedup_key`, `reason`, `meta` | Bảng append-only ghi các sự kiện từ Android (`DELIVERED`, `DISPLAYED`, `DISPLAY_BLOCKED`, `OPENED`, `DISMISSED`). Khử trùng 100% bằng `UNIQUE(notification_id, device_id, event_type)`. |
| `idempotency_keys` | `service_id`, `endpoint`, `idem_key`, `request_hash`, `resource_id`, `created_at`, `expires_at` | Lưu khóa chống gửi trùng theo `PRIMARY KEY (service_id, endpoint, idem_key)` với TTL mặc định 24 giờ. |
| `api_clients` | `service_id`, `name`, `key_hash` (SHA-256), `allowed_priorities`, `is_active`, `created_at` | Quản lý định danh và quyền chọn `priority` của dịch vụ gọi API khi bật `AUTH_MODE=on`. |
| `sweeper_runs` | `id`, `started_at`, `finished_at`, `processing_recovered`, `unknown_recovered`, `retry_recovered`, `retention_deleted` | Ghi vết mỗi chu kỳ chạy của `notifi-sweeper` để giám sát qua `GET /ops/health`. |

### 3.3. Năm bất biến dữ liệu cốt lõi

1. **Bất biến lỗi:** `error_code` và `error` trên bảng `notifications` chỉ được có giá trị khi `status = 'FAILED'`; ở mọi trạng thái khác bắt buộc là `NULL`.
2. **Bất biến lịch retry:** `next_retry_at` chỉ khác `NULL` khi `status = 'RETRY_WAIT'`.
3. **Bất biến bộ đếm lần thử:** `attempt_count` được tăng đồng thời với việc chèn bản ghi vào `attempts` trong cùng một transaction ngắn trước khi gọi FCM.
4. **Không giữ khóa DB khi gọi mạng:** Mọi lời gọi Redis (`ping`, `enqueue`) và Google FCM (`messaging.send`) đều thực hiện **ngoài transaction ghi DB**.
5. **Trạng thái kết thúc bất biến:** `ACCEPTED_BY_FCM` và `FAILED` là hai trạng thái kết thúc — không chuyển ngược trạng thái trên bản ghi cũ. Khi gửi thử lại một thông báo `FAILED`, hệ thống tạo **bản ghi mới** liên kết qua `retried_from_id` để giữ nguyên dấu vết kiểm toán.

---

## 4. Máy Trạng Thái & Cơ Chế Chuyển Trạng Thái Nguyên Tử

### 4.1. Sơ đồ máy trạng thái thông báo

```mermaid
stateDiagram-v2
    [*] --> CREATED : POST /notifications (Lưu DB trước)

    CREATED --> QUEUED : Enqueue Redis thành công (HTTP 202)
    CREATED --> FAILED : Lỗi kết nối Redis (ENQUEUE_FAILED, HTTP 503)
    CREATED --> UNKNOWN : Ping OK nhưng Enqueue Timeout (HTTP 503)

    CREATED --> PROCESSING : Worker lấy job cực nhanh (attempt_count = 0)
    QUEUED --> PROCESSING : Worker bắt đầu lần thử 1 (attempt_count = 0)
    UNKNOWN --> QUEUED : Sweeper đối soát / re-enqueue thành công
    UNKNOWN --> PROCESSING : Job thực chất đã vào Redis, Worker chạy lần 1
    UNKNOWN --> FAILED : Sweeper xác định mất job không đẩy lại được (JOB_LOST)

    PROCESSING --> ACCEPTED_BY_FCM : FCM chấp nhận (ghi accepted_at)
    PROCESSING --> RETRY_WAIT : Lỗi tạm thời / RATE_LIMITED và còn lượt thử
    RETRY_WAIT --> PROCESSING : Scheduler đánh thức cho lần thử tiếp theo
    RETRY_WAIT --> FAILED : Hết lượt khi phục hồi (RETRIES_EXHAUSTED)

    PROCESSING --> FAILED : Hết lượt (RETRIES_EXHAUSTED) hoặc lỗi PERMANENT / RATE_LIMITED / UNRECOGNIZED

    ACCEPTED_BY_FCM --> [*]
    FAILED --> [*] : Tự động ghi nhận vào dead_letters (DLQ)
```

### 4.2. Cơ chế Compare-And-Swap (`transition()`)

Mọi thay đổi trạng thái bắt buộc đi qua hàm `transition()` tại [state.py](file:///d:/Android/android_studio_project/notifi/server/app/state.py):
- Kiểm tra cặp chuyển đổi hợp lệ theo ma trận `ALLOWED_TRANSITIONS`.
- Tự động xóa `next_retry_at` khi rời `RETRY_WAIT` và xóa `error_code`/`error` khi không ở `FAILED`.
- Thực thi cập nhật có điều kiện `UPDATE notifications SET ... WHERE id = ? AND status IN (...) [AND attempt_count = ?]` và xác minh `cur.rowcount == 1`.
- Nếu `to_state == "FAILED"` và cập nhật thành công (`rowcount == 1`), `transition()` tự động gọi `record_dead_letter(conn, jid)` để lưu bản ghi vào bảng `dead_letters` trong cùng transaction.

Nhờ cơ chế CAS:
- Hai worker không thể cùng claim một lần thử hợp lệ.
- Nếu worker nhận job và chuyển `CREATED → PROCESSING` trước khi API kịp chạy `CREATED → QUEUED`, câu lệnh của API thấy `rowcount == 0` và đọc lại trạng thái thực tế trong DB để trả về mà không ghi đè ngược.

---

## 5. Các Luồng Nghiệp Vụ Chi Tiết

### 5.1. Đăng ký và tự phục hồi thiết bị Android

1. Lần mở đầu tiên, [DevicePrefs.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DevicePrefs.kt) tạo và lưu bền `installation_id` (UUID4) trong Jetpack DataStore (`android:allowBackup="false"`, gỡ cài lại sẽ tạo thiết bị mới).
2. [DeviceRepository.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DeviceRepository.kt) lấy `fcm_token` từ Firebase Messaging SDK và gửi `POST /devices/register`.
3. Server thực hiện `INSERT ... ON CONFLICT(installation_id) DO UPDATE` để cập nhật `fcm_token`, đặt lại `is_active = TRUE` và trả về `device_id`.
4. Khi token thay đổi (`onNewToken`) hoặc mỗi lần mở lại ứng dụng (`onResume`), app gọi `GET /devices/{id}`: nếu server báo `is_active = false` (ví dụ sau `UnregisteredError`) hoặc `404`, app tự đăng ký lại ngay.

### 5.2. Tiếp nhận và gửi một thông báo bất đồng bộ

```mermaid
sequenceDiagram
    autonumber
    participant Web as Web / Client
    participant API as FastAPI (/notifications)
    participant DB as PostgreSQL
    participant Redis as Redis / RQ
    participant Worker as RQ Worker
    participant FCM as Google FCM
    participant App as Android App

    Web->>API: POST /notifications (tùy chọn Idempotency-Key)
    API->>DB: Transaction ngắn: kiểm tra device active & lưu CREATED
    API->>Redis: ping() (2s) -> queue.enqueue(jid, priority)
    alt Lỗi kết nối Redis
        API->>DB: transition(CREATED -> FAILED, ENQUEUE_FAILED) + ghi DLQ
        API-->>Web: HTTP 503 + notification_id
    else Timeout lúc enqueue
        API->>DB: transition(CREATED -> UNKNOWN)
        API-->>Web: HTTP 503 + notification_id
    else Enqueue thành công
        API->>DB: transition(CREATED -> QUEUED)
        API-->>Web: HTTP 202 {id, status, created_at}
    end
    Redis->>Worker: Giao job process_notification(jid)
    Worker->>DB: Transaction 1: claim PROCESSING, tăng attempt_count, tạo attempts
    Worker->>DB: Đọc fcm_token & kiểm tra deleted_at (ngoài write tx)
    Worker->>FCM: Gửi data-only message (timeout 20s)
    FCM-->>Worker: message_id hoặc Exception
    Worker->>DB: Transaction 2: ghi ACCEPTED_BY_FCM / RETRY_WAIT / FAILED (+ DLQ)
    FCM-->>App: Phân phối push data-only
    App->>API: WorkManager POST /events (DELIVERED, DISPLAYED, OPENED, DISMISSED)
```

**Chống xóa đua tranh (Soft-delete race guard):** Nếu người dùng xóa thông báo trong lúc job vừa rời hàng đợi, worker kiểm tra `deleted_at` cả ở đầu Transaction 1 lẫn ngay trước khi gọi FCM. Nếu phát hiện đã xóa, worker bỏ qua gọi FCM và ghi `attempts.result = 'SKIPPED_DELETED'`.

### 5.3. Hàng đợi Redis / RQ & Độ ưu tiên

Tên hàng đợi được sinh từ `REDIS_QUEUE_NAME` (mặc định `notifi`) và worker lắng nghe theo thứ tự ưu tiên từ cao xuống thấp:
1. `notifi:high` — thông báo ưu tiên cao (ví dụ mã OTP / cảnh báo khẩn).
2. `notifi:default` — thông báo thông thường (mặc định).
3. `notifi:bulk` — thông báo ưu tiên thấp.
4. `notifi` — hàng đợi tương thích cũ.

Redis trong Docker Compose bật AOF (`--appendonly yes --appendfsync everysec`) kèm volume `redisdata` và chỉ chạy trong mạng nội bộ Docker (không mở cổng `6379` ra ngoài). Worker dùng `--with-scheduler` để tự đưa các job retry đến hạn về hàng đợi.

### 5.4. Phân loại lỗi FCM & Chiến lược Retry tự động

Hàm `classify_fcm_error()` trong [fcm.py](file:///d:/Android/android_studio_project/notifi/server/app/fcm.py) duyệt toàn bộ chuỗi ngoại lệ (`cause` / `__cause__`) và phân loại thành 4 nhóm:

| Nhóm lỗi | Điều kiện nhận dạng | Xử lý khi còn lượt (`attempt < 3`) | Xử lý khi hết lượt hoặc dừng ngay |
|---|---|---|---|
| **`RETRY_SHORT`** *(Lỗi tạm thời)* | `MockTemporaryError`, `UnavailableError`, `InternalError`, `DeadlineExceededError`, lỗi timeout/kết nối mạng tầng transport | `RETRY_WAIT`, ghi `FAILED_TEMP`, ném exception để RQ retry theo exponential backoff + jitter | `FAILED` (`RETRIES_EXHAUSTED`) + tự động ghi vào `dead_letters` (DLQ) |
| **`RATE_LIMITED`** *(Vượt hạn mức)* | Phản hồi có header `Retry-After`, HTTP `429`, `QuotaExceededError`, `ResourceExhaustedError` | `RETRY_WAIT`, lên lịch job retry riêng qua `schedule_retry_notification` theo `Retry-After` (hoặc backoff) | `FAILED` (`RATE_LIMITED`) + tự động ghi vào `dead_letters` (DLQ) |
| **`PERMANENT`** *(Lỗi vĩnh viễn)* | `UnregisteredError`, `SenderIdMismatchError`, `InvalidArgumentError` | Không retry | `FAILED` (`PERMANENT_ERROR`) + ghi DLQ; riêng `UnregisteredError` tắt `devices.is_active = FALSE` |
| **`UNRECOGNIZED`** *(Lỗi cấu hình / lạ)* | `ThirdPartyAuthError`, `UnauthenticatedError`, `PermissionDeniedError`, `ValueError` thiếu credential hoặc lỗi chưa nhận diện | Không retry | `FAILED` (`UNRECOGNIZED_ERROR`) + ghi DLQ |

- **Công thức giãn cách retry (`next_retry_delay`):** Không có jitter thì khoảng chờ sau lần thử thứ $n$ là $\min(\text{RETRY\_MAX\_SEC},\ \text{RETRY\_BASE\_SEC} \times 2^{n-1})$ (mặc định `5s`, `10s`, trần `120s`). Khi bật `RETRY_JITTER=on`, khoảng chờ được nhân thêm hệ số ngẫu nhiên trong $[0.5, 1.5]$ để tránh bão retry đồng loạt.
- **Ẩn bí mật token:** `sanitize_error_message()` thay thế mọi chuỗi trùng `fcm_token` bằng `[redacted]` và bọc ngoại lệ ném về RQ trong `FcmTemporaryError` khi cần để không làm lộ token trong DB hoặc log/Redis.

### 5.5. Hàng đợi lỗi (DLQ — `dead_letters`) & Gửi thử lại (Replay)

```mermaid
flowchart LR
    Fail["Thông báo hết 3 lần retry<br/>hoặc dừng ở FAILED"] --> Hook["transition() CAS<br/>tự ghi dead_letters (PENDING)"]
    Hook --> List["GET /dlq & Web Console<br/>(Thẻ Hàng đợi lỗi + Nút Gửi thử lại)"]
    List -- "POST /notifications/{id}/retry<br/>hoặc POST /dlq/replay" --> NewJob["Tạo notification mới (mode='NORMAL')<br/>gắn retried_from_id = id gốc"]
    NewJob -- "Enqueue Redis ngoài tx" --> Queued["QUEUED -> Worker gửi FCM"]
    Queued --> Mark["Cập nhật dead_letters:<br/>status = REPLAYED, replay_count += 1"]
    List -- "POST /dlq/{id}/discard" --> Discard["Đánh dấu DISCARDED<br/>(bỏ qua khỏi hàng chờ)"]
```

- **Tự động lưu DLQ:** Mọi bản ghi chuyển sang `FAILED` đều được lưu tự động vào `dead_letters` với `status = 'PENDING'` (bản ghi `notifications` gốc giữ nguyên `FAILED` để bảo toàn bằng chứng kiểm toán và kịch bản D04).
- **Gửi thử lại từng thông báo (`POST /notifications/{id}/retry`):**
  - Kiểm tra bản ghi gốc tồn tại, chưa xóa mềm (`404`), đang ở trạng thái `FAILED` (`409` nếu chưa `FAILED`) và thiết bị đang `is_active = TRUE` (`409` nếu thiết bị chưa sẵn sàng).
  - Hỗ trợ `Idempotency-Key` chống bấm đúp.
  - Tạo bản ghi `notifications` mới gắn `retried_from_id` (mặc định `mode = 'NORMAL'` để gửi thật thay vì lặp lại lỗi giả lập `ALWAYS_FAIL`), đẩy vào Redis ngoài transaction, sau đó đánh dấu bản ghi DLQ sang `REPLAYED` và tăng `replay_count`.
- **Gửi thử lại nhiều mục từ DLQ (`POST /dlq/replay`):** Gửi lại các mục `PENDING` đủ điều kiện (mặc định bỏ qua thiết bị `is_active = FALSE` và mã `PERMANENT_ERROR` trừ khi chỉ định rõ), trả chi tiết danh sách `replayed` và `skipped`.
- **Bỏ qua (`POST /dlq/{notification_id}/discard`):** Đánh dấu `DISCARDED` khi người vận hành không muốn gửi lại thông báo lỗi đó nữa.

### 5.6. Nhận Push trên Android & Event Tracking khép kín vòng đời

1. **Nhận & hiển thị thống nhất (`Data-only`):** Backend gửi `data = {job_id, title, body, [channel_id]}` với `AndroidConfig(priority="high")`. Cả khi app đang mở hay đóng nền, hệ điều hành đều gọi `NotifiMessagingService.onMessageReceived()`.
2. **Chống hiển thị trùng (`tag = job_id`):** `NotificationHelper.showNotification()` gọi `manager.notify(stableTag, stableTag.hashCode(), notification)` với `stableTag = job_id`. Nếu retry tạo lần gửi trùng `job_id`, Android cập nhật đè lên thông báo hiện có thay vì tạo hai thông báo giống nhau.
3. **Deep-link & Bắt sự kiện vuốt bỏ:** Chạm vào thông báo mở `MainActivity` kèm `EXTRA_JOB_ID` vào thẳng `NotificationDetailScreen`; vuốt bỏ kích hoạt `deleteIntent` gửi broadcast tới `NotificationDismissReceiver`.
4. **Phễu 5 sự kiện từ Android về Backend:**

| Sự kiện | Nơi ghi nhận trên Android | Ý nghĩa thực tế |
|---|---|---|
| `DELIVERED` | `NotifiMessagingService.onMessageReceived()` | App trên điện thoại đã nhận được gói data FCM. |
| `DISPLAYED` | `NotificationHelper.showNotification()` sau `manager.notify()` | App đủ quyền, kênh bật và đã gọi hiển thị lên thanh trạng thái. |
| `DISPLAY_BLOCKED` | `NotificationHelper.showNotification()` khi thiếu quyền/kênh tắt | Ghi kèm `reason`: `PERMISSION_DENIED` hoặc `CHANNEL_BLOCKED`. |
| `OPENED` | `MainActivity.onCreate()` / `onNewIntent()` từ `EXTRA_JOB_ID` | Người dùng đã bấm vào thông báo để mở chi tiết. |
| `DISMISSED` | `NotificationDismissReceiver.onReceive()` | Người dùng đã vuốt tắt thông báo hệ thống. |

- **Độ bền phía Android:** Sự kiện được ghi bền ngay xuống file JSON cục bộ qua [EventQueue.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/EventQueue.kt) (tối đa 500 mục, tự khử trùng theo `(notificationId, deviceId, eventType)`) **trước** khi lên lịch [EventUploadWorker.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/EventUploadWorker.kt).
- **Đồng bộ có kiểm soát:** WorkManager gửi tối đa 50 sự kiện/lần tới `POST /events` (vượt 50 trả `413`), chèn jitter ngẫu nhiên 1–5 giây cho `DELIVERED`/`DISPLAYED`/`DISPLAY_BLOCKED` và chạy ngay (`ExistingWorkPolicy.REPLACE`) khi có `OPENED`/`DISMISSED`. Nếu mất mạng, WorkManager tự retry với backoff lũy thừa.
- **Kiểm tra & khử trùng phía server:** `POST /events` xác minh `notification_id` thuộc `device_id` và chưa xóa mềm (sai đưa vào `rejected` với `FOREIGN_NOTIFICATION`), sau đó ghi `INSERT ... ON CONFLICT (notification_id, device_id, event_type) DO NOTHING`.

### 5.7. Chống gửi trùng (`Idempotency-Key`) & Xác thực gọi API

- **`Idempotency-Key` (tối đa 128 ký tự, TTL 24h):** Hỗ trợ trên `POST /notifications` và `POST /notifications/{id}/retry`. Backend băm JSON chuẩn hóa bằng SHA-256 (`request_hash`):
  - Trùng key + cùng payload trong TTL → trả lại đúng bản ghi đã tạo (`202`), không enqueue thêm job.
  - Trùng key + khác payload → trả `409 Conflict`.
  - Hết hạn TTL → xóa khóa cũ và tạo yêu cầu mới.
- **Xác thực (`AUTH_MODE=off|on`):** Mặc định `AUTH_MODE=off` cho demo LAN (gán `source_service='anonymous'`). Khi bật `AUTH_MODE=on`, yêu cầu header `X-API-Key` khớp bản băm SHA-256 trong `api_clients` (thiếu/sai/bị tắt → `401`) và kiểm tra quyền `priority` trong `allowed_priorities` (không đủ quyền → `403`).

### 5.8. Tiến trình Sweeper (`notifi-sweeper`)

Chạy định kỳ mỗi `SWEEP_INTERVAL_SEC = 30` giây ([sweeper.py](file:///d:/Android/android_studio_project/notifi/server/app/sweeper.py)):
1. **Phục hồi `PROCESSING` kẹt** (`updated_at` quá `PROCESSING_STALE_SEC = 120s`): đóng attempt dang dở bằng lỗi `INTERNAL`, chuyển `RETRY_WAIT` + lên lịch lại nếu còn lượt, hoặc `FAILED (RETRIES_EXHAUSTED)` (+ tự ghi DLQ) nếu hết lượt.
2. **Đối soát `UNKNOWN`** (`updated_at` quá `UNKNOWN_STALE_SEC = 60s`): kiểm tra job trong Redis — nếu còn hoạt động thì chuyển `QUEUED`; nếu không có thì thử enqueue lại; thất bại chuyển `FAILED (JOB_LOST)` (+ DLQ).
3. **Phục hồi `RETRY_WAIT` quá hạn** (`next_retry_at` quá 60s mà không còn job hoạt động trong Redis): lên lịch retry lại.
4. **Dọn dữ liệu quá hạn (`RETENTION_DAYS = 30` ngày):** Xóa theo batch (`RETENTION_BATCH_SIZE = 5000`) các thông báo kết thúc/xóa mềm quá hạn (gỡ khóa ngoại `retried_from_id`, xóa `dead_letters`, `notification_events`, `attempts` rồi mới xóa `notifications`), đồng thời xóa `idempotency_keys` hết `expires_at` và `notification_events` quá hạn.

---

## 6. Danh Mục REST API

| Method | Endpoint | Mã thành công | Mục đích |
|---|---|---|---|
| `GET` | `/` và `/static/index.html` | `200` | Phục vụ Web Điều Khiển (nhúng `WEB_DEVICE_ID`, `Cache-Control: no-store`). |
| `GET` | `/health` | `200` | Kiểm tra nhanh tiến trình API đang phản hồi. |
| `GET` | `/ops/health` | `200` | Kiểm tra kết nối DB, Redis, loại `db_backend` và mốc `sweeper_last_run`. |
| `POST` | `/devices/register` | `200` | Đăng ký hoặc cập nhật `fcm_token` theo `installation_id`, bật `is_active=true`. |
| `GET` | `/devices/{device_id}` | `200` | Xem trạng thái `is_active` của thiết bị (không trả `fcm_token`). |
| `POST` | `/notifications` | `202` | Tạo yêu cầu gửi thông báo bất đồng bộ (tùy chọn `Idempotency-Key`, `X-Correlation-ID`, `X-API-Key`). |
| `GET` | `/notifications` | `200` | Lấy lịch sử thông báo của `device_id`, phân trang cursor (`limit` mặc định 50/tối đa 200, `before`). |
| `GET` | `/notifications/{id}` | `200` | Xem chi tiết thông báo (gồm `retried_from_id` nếu là bản gửi lại) và danh sách `attempts`. |
| `POST` | `/notifications/{id}/retry` | `202` | Gửi thử lại một thông báo `FAILED` bằng cách tạo bản ghi mới và cập nhật DLQ. |
| `DELETE` | `/notifications/{id}` | `200` | Xóa mềm một thông báo và hủy job best-effort trong Redis. |
| `DELETE` | `/notifications?device_id=...` | `200` | Xóa mềm toàn bộ thông báo của một thiết bị. |
| `GET` | `/dlq` | `200` | Xem danh sách Hàng đợi lỗi (DLQ) kèm `pending_count` (lọc `status`, `device_id`, `error_code`, `limit`). |
| `POST` | `/dlq/replay` | `202` | Gửi thử lại các thông báo `PENDING` trong DLQ (bỏ qua thiết bị không hoạt động / `PERMANENT_ERROR`). |
| `POST` | `/dlq/{notification_id}/discard` | `200` | Đánh dấu bỏ qua (`DISCARDED`) một bản ghi trong DLQ. |
| `POST` | `/events` | `202` | Tiếp nhận batch `1..50` sự kiện từ Android (`> 50` trả `413`), trả `{accepted, duplicates, rejected}`. |
| `GET` | `/notifications/{id}/events` | `200` | Lấy trình tự sự kiện thực tế của một thông báo theo `occurred_at ASC`. |

---

## 7. Giao Diện Người Dùng

### 7.1. Web Điều Khiển (`http://localhost:8000/`)
- **Thanh trạng thái thiết bị demo:** Hiển thị `WEB_DEVICE_ID` rút gọn (bấm sao chép), trạng thái `Đang hoạt động` / `Chưa hoạt động` và nút `Làm mới`.
- **Khung Gửi thông báo:** Nhập tiêu đề (đếm theo Unicode code point `0/100`), nội dung (`0/500`), chọn chế độ demo (`RANDOM`, `NORMAL`, `FAIL_FIRST_TWO`, `ALWAYS_FAIL`), số lượng và độ ưu tiên hàng đợi (`default`, `high`, `bulk`).
- **Bảng Các lần gửi gần đây:** Tự cập nhật mỗi 2 giây khi tab đang mở (`visibilitychange`), hỗ trợ tải thêm qua keyset cursor và xóa tất cả.
- **Khung Diễn biến:**
  - Vẽ timeline ngang các lần thử (`attempts`) cùng khoảng chờ retry và khung báo lỗi chi tiết khi `FAILED`.
  - Hiển thị khối **Phễu sự kiện thiết bị (Event Tracking)** (`Đã tới máy`, `Đã hiển thị`, `Bị chặn hiển thị`, `Đã mở`, `Đã vuốt tắt`) kèm mốc giờ địa phương.
  - Hiển thị nút **Gửi thử lại** ngay khi chọn một thông báo ở trạng thái `FAILED`, và ghi chú `Gửi lại từ xxxx…yyyy` đối với các bản ghi được tạo từ thao tác gửi thử lại.
- **Thẻ Hàng đợi lỗi (DLQ):** Hiển thị số lượng tin `chờ gửi lại`, danh sách tin lỗi kèm mã lỗi/số lần thử/số lần đã gửi lại, cùng các thao tác **Gửi lại**, **Bỏ qua** và **Gửi lại tất cả**.

### 7.2. Ứng dụng Android
- **Màn hình Danh sách (`NotificationListScreen`):** Hiển thị trạng thái đồng bộ thiết bị, cảnh báo nếu thiếu quyền thông báo (có nút mở cài đặt), danh sách lịch sử có pull-to-refresh và xóa từng mục / xóa tất cả.
- **Màn hình Chi tiết (`NotificationDetailScreen`):** Hiển thị đầy đủ nội dung, mã trạng thái, timeline các lần thử, thông tin lỗi và nút xóa (đồng thời hủy thông báo tương ứng trên khay hệ thống).
- **Quyền runtime Android:** Xin `POST_NOTIFICATIONS` (Android 13+) và `ACCESS_LOCAL_NETWORK` (Android 17 / API 37+) khi khởi động.

---

## 8. Triển Khai & Kịch Bản Kiểm Chứng Demo

### 8.1. Cấu hình và khởi chạy nhanh

1. **Firebase Credential (ngoài Git):**
   - Android: đặt `google-services.json` vào `android/app/` (đã nằm trong `.gitignore`).
   - Backend: đặt service account JSON tại `%USERPROFILE%\.notifi\firebase-service-account.json` (mount chỉ đọc vào `/run/secrets/firebase-service-account.json` trong [docker-compose.yml](file:///d:/Android/android_studio_project/notifi/docker-compose.yml)).
2. **Biến môi trường:** Sao chép [server/.env.example](file:///d:/Android/android_studio_project/notifi/server/.env.example) thành `server/.env` và điền `WEB_DEVICE_ID` sau khi mở app Android lần đầu.
3. **Khởi chạy bằng Docker Desktop:**
   ```powershell
   docker compose up -d --build
   docker compose exec -T api alembic upgrade head
   docker compose ps
   ```
4. **Cấu hình Android:** Đặt `NOTIFI_BASE_URL` trong `android/local.properties` (`http://10.0.2.2:8000/` cho Android Emulator, hoặc `http://<IP-LAN-Laptop>:8000/` cho điện thoại thật kèm mở Firewall bằng `.\setup-net.ps1 -Mode Docker`).

### 8.2. Các kịch bản demo kiểm chứng

| Kịch bản | Thao tác thực hiện | Kết quả mong đợi |
|---|---|---|
| **D01 — Gửi bình thường** | Gửi 1 thông báo `mode = NORMAL` khi worker đang chạy. | `QUEUED → PROCESSING → ACCEPTED_BY_FCM` ở lần thử 1; điện thoại nhận push thật; khung Diễn biến hiện phễu `Đã tới máy → Đã hiển thị → Đã mở` (hoặc `Đã vuốt tắt`). |
| **D02 — Worker dừng & phục hồi** | Chạy `docker compose stop worker` → gửi thông báo → kiểm tra Web → chạy `docker compose start worker`. | Lúc worker tắt: API vẫn trả `202`, trạng thái giữ ở `QUEUED` (`attempt_count = 0`). Khi bật lại: worker xử lý lần lượt theo FIFO tới `ACCEPTED_BY_FCM`. |
| **D03 — Lỗi tạm thời & tự retry** | Gửi thông báo `mode = FAIL_FIRST_TWO`. | Lần 1 & 2 lỗi `MOCK` → `RETRY_WAIT`; lần 3 gọi FCM thật thành công → `ACCEPTED_BY_FCM` (`attempt_count = 3`). |
| **D04 — Hết 3 lần retry vào DLQ & Gửi thử lại** | Gửi thông báo `mode = ALWAYS_FAIL` → đợi hết 3 lần thử → bấm **Gửi thử lại** (ở khung Diễn biến hoặc thẻ **Hàng đợi lỗi (DLQ)**). | Bản ghi gốc dừng ở `FAILED (RETRIES_EXHAUSTED)` và xuất hiện trong **Hàng đợi lỗi (DLQ)** ở trạng thái `Chờ gửi lại`. Bấm **Gửi thử lại** tạo bản ghi mới (`mode = NORMAL`, `Gửi lại từ …`) → gửi FCM thành công, bản ghi DLQ đổi sang `Đã gửi lại`. |
| **Phân biệt FCM nhận vs Hiển thị** | Tắt quyền thông báo hoặc tắt channel trên Android → gửi 1 tin `NORMAL`. | Backend vẫn đạt `ACCEPTED_BY_FCM`, nhưng phễu sự kiện ghi nhận `DELIVERED` + `DISPLAY_BLOCKED (PERMISSION_DENIED / CHANNEL_BLOCKED)` thay vì `DISPLAYED`. |

*(Có thể chạy tự động D01–D04 bằng script [send-demo-cases.ps1](file:///d:/Android/android_studio_project/notifi/scripts/send-demo-cases.ps1) với cờ `-IncludeQueuedPause`.)*

---

## 9. Bảo Mật, Giới Hạn Thiết Kế & Kiểm Thử

### 9.1. Biện pháp an toàn đã áp dụng
- Khóa Firebase Service Account và `.env` được tách hoàn toàn khỏi Git; Redis chỉ chạy trong mạng nội bộ Docker.
- API đọc thiết bị/thông báo không bao giờ trả `fcm_token` hay `installation_id`; lỗi lưu DB/log được ẩn token qua `sanitize_error_message()`.
- Web Console dựng DOM hoàn toàn bằng `document.createElement` và `.textContent` (không dùng `innerHTML`), giảm rủi ro XSS.

### 9.2. Các giới hạn thiết kế cần lưu ý
1. **Ngữ nghĩa `ACCEPTED_BY_FCM`:** Xác nhận Google FCM đã tiếp nhận yêu cầu, không bảo đảm thiết bị chắc chắn đã nhận push nếu máy ngoại tuyến lâu hoặc bị hệ điều hành chặn nền. Event Tracking giúp quan sát thực tế phía thiết bị nhưng không có cơ chế tự bắn lại push khi thiếu `DELIVERED`.
2. **Mô hình giao At-least-once:** PostgreSQL và Redis không dùng giao dịch phân tán 2PC; nếu worker gửi FCM thành công nhưng mất kết nối trước khi ghi DB, quá trình retry hoặc sweeper phục hồi `PROCESSING` có thể gửi lại 1 lần nữa (Android giảm trùng hiển thị bằng `tag = job_id`).
3. **Giới hạn `Retry-After`:** Hàm `next_retry_delay` hiện kẹp độ trễ ở trần `RETRY_MAX_SEC = 120s`, nên nếu FCM yêu cầu `Retry-After` lớn hơn 120 giây thì job có thể được hẹn sớm hơn yêu cầu thực tế.
4. **Môi trường demo:** `AUTH_MODE` mặc định `off` trong Docker Compose, `/events` kiểm tra quyền sở hữu theo cặp `(notification_id, device_id)` chứ chưa xác thực thiết bị bằng token ký riêng, và bản debug Android còn log FCM token trong `BuildConfig.DEBUG`.

### 9.3. Kiểm thử tự động
- **Backend (`server/tests/`):** Kiểm thử máy trạng thái (`test_transitions.py`), phân loại lỗi (`test_classify.py`), độ dài Unicode (`test_length.py`), API & worker (`test_m2_api.py`, `test_m3_worker.py`, `test_m4_delete.py`, `test_m4_web.py`), nền tảng scale & sweeper (`test_scale_foundation.py`, `test_migration.py`), idempotency/auth (`test_idempotency_auth.py`), event tracking (`test_events.py`) và DLQ/gửi thử lại (`test_dlq_retry.py`). Chạy trên cả SQLite và PostgreSQL:
  ```powershell
  docker compose exec -T api pytest -q
  docker compose exec -T -e TEST_DB_BACKEND=postgres -e TEST_POSTGRES_URL=postgresql://notifi:notifi@postgres:5432/notifi api pytest -q
  ```
- **Android (`android/app/src/test/`):** Unit test định dạng hiển thị/nhãn ([NotifiFormattersTest.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/test/java/com/example/notification_system/NotifiFormattersTest.kt)) và hàng đợi sự kiện cục bộ ([EventQueueTest.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/test/java/com/example/notification_system/data/EventQueueTest.kt)):
  ```powershell
  .\android\gradlew.bat -p android :app:assembleDebug :app:testDebugUnitTest
  ```
