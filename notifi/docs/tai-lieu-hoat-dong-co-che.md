# Tài Liệu Hoạt Động & Cơ Chế Kỹ Thuật — Hệ Thống Notifi

> [!NOTE]
> Tài liệu này mô tả chi tiết kiến trúc, mô hình dữ liệu, máy trạng thái, cơ chế hàng đợi bất đồng bộ (Redis/RQ), chiến lược phân loại lỗi & thử lại (Retry), cũng như cơ chế phối hợp giữa Backend, Web điều khiển và ứng dụng Android của dự án **Notifi**.

---

## 1. Tổng Quan & Mục Tiêu Cốt Lõi

**Notifi** là hệ thống gửi thông báo đẩy (Push Notification) bất đồng bộ từ Web điều khiển tới thiết bị Android thông qua **Firebase Cloud Messaging (FCM)**, được thiết kế để chứng minh 4 cơ chế kỹ thuật quan trọng trong các hệ thống phân tán:

1. **Tách biệt tiếp nhận và xử lý (Non-blocking API)**: Khi người dùng bấm gửi thông báo, API chỉ kiểm tra hợp lệ, lưu bản ghi vào SQLite và đẩy công việc (job) vào hàng đợi Redis rồi trả về ngay mã `202 Accepted` mà không bắt client phải chờ quá trình gọi FCM.
2. **Độ bền hàng đợi khi Worker gián đoạn (Queue Persistence — Kịch bản D02)**: Khi tiến trình Worker bị dừng, API vẫn tiếp nhận yêu cầu bình thường và các công việc được giữ an toàn trong Redis ở trạng thái `QUEUED`. Khi Worker khởi động lại, toàn bộ công việc tồn đọng được lấy ra xử lý tuần tự theo đúng thứ tự FIFO.
3. **Thử lại tự động theo lịch trình (Scheduled Retry — Kịch bản D03)**: Khi gặp lỗi tạm thời (mất mạng, timeout, lỗi máy chủ FCM 5xx hoặc lỗi giả lập `MOCK`), Worker sử dụng cơ chế `Retry(max=2, interval=[5, 10])` của RQ kèm `--with-scheduler` để tự động thử lại sau **5 giây** (lần 2) và **10 giây** (lần 3), tối đa **3 lần thực hiện**.
4. **Phân loại lỗi & Dừng an toàn (Error Classification & Fail-safe — Kịch bản D04)**:
   - Nếu lỗi tạm thời kéo dài hết cả 3 lần thử, hệ thống dừng hẳn và đánh dấu `FAILED` (`RETRIES_EXHAUSTED`).
   - Nếu gặp lỗi vĩnh viễn (token bị hủy, sai cấu hình) hoặc bị giới hạn tần suất (`RATE_LIMITED` / có header `Retry-After`), Worker ghi nhận `FAILED` và **dừng ngay lập tức** ở lần thử hiện tại mà không thử lại vô ích.

> [!IMPORTANT]
> **Nguồn sự thật duy nhất (Single Source of Truth):** Trạng thái nghiệp vụ của mỗi thông báo và lịch sử từng lần thử (`attempts`) được quyết định bởi **SQLite**, hoàn toàn độc lập với trạng thái nội bộ của job trong Redis/RQ.

---

## 2. Kiến Trúc Tổng Thể & Các Thành Phần

### 2.1. Sơ đồ kiến trúc

```mermaid
flowchart TB
    subgraph Client["Tầng Giao Diện (Clients)"]
        Web["Web Điều Khiển<br/>(HTML / CSS / Vanilla JS)"]
        Android["Ứng Dụng Android<br/>(Kotlin / Compose / Material 3)"]
    end

    subgraph Backend["Môi Trường Docker / WSL2"]
        API["FastAPI Server (notifi-api)<br/>Cổng 8000"]
        DB[("SQLite Database<br/>(notifi.db - Chế độ WAL)")]
        Redis[("Redis Queue (notifi-redis)<br/>Mạng nội bộ 6379")]
        Worker["RQ Worker (notifi-worker)<br/>SimpleWorker --with-scheduler"]
    end

    subgraph External["Dịch Vụ Bên Ngoài"]
        FCM["Google Firebase Cloud Messaging<br/>(Firebase Admin SDK)"]
    end

    Web -- "1. POST /notifications<br/>GET /notifications, /devices/{id}" --> API
    Android -- "POST /devices/register<br/>GET /notifications, /devices/{id}" --> API
    API -- "2. Đọc/Ghi trạng thái<br/>(Transaction ngắn)" --> DB
    API -- "3. Ping & Enqueue Job" --> Redis
    Worker -- "4. Lấy Job & Lập lịch Retry<br/>(5s -> 10s)" --> Redis
    Worker -- "5. Cập nhật trạng thái<br/>& Ghi lịch sử attempts" --> DB
    Worker -- "6. Gửi Data-only Message<br/>(Timeout 20s)" --> FCM
    FCM -- "7. Push Notification<br/>(High Priority)" --> Android
```

### 2.2. Bảng phân rã thành phần mã nguồn

| Thành phần | Công nghệ / Thư viện | Tệp mã nguồn chính | Vai trò chính |
| :--- | :--- | :--- | :--- |
| **API Server** | Python 3.12, FastAPI, Uvicorn | [main.py](file:///d:/Android/android_studio_project/notifi/server/app/main.py), [devices.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/devices.py), [notifications.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/notifications.py) | Cung cấp REST API đăng ký thiết bị, tạo/truy vấn thông báo và phục vụ trang Web tĩnh. |
| **Database Layer** | SQLite 3 (`journal_mode=WAL`) | [schema.sql](file:///d:/Android/android_studio_project/notifi/server/app/schema.sql), [db.py](file:///d:/Android/android_studio_project/notifi/server/app/db.py), [state.py](file:///d:/Android/android_studio_project/notifi/server/app/state.py) | Lưu trữ bền vững thiết bị, thông báo, lịch sử lần thử và kiểm soát máy trạng thái nguyên tử. |
| **Queue & Worker** | Redis 7, RQ 3.0 (`SimpleWorker`) | [queue.py](file:///d:/Android/android_studio_project/notifi/server/app/queue.py), [worker.py](file:///d:/Android/android_studio_project/notifi/server/app/worker.py) | Đẩy job vào hàng đợi, thực thi gửi FCM nền và điều phối lịch thử lại `[5, 10]` giây. |
| **FCM Integration** | `firebase-admin` SDK | [fcm.py](file:///d:/Android/android_studio_project/notifi/server/app/fcm.py) | Gửi bản tin `data-only` tới FCM, phân loại ngoại lệ (`classify_fcm_error`) và ẩn thông tin nhạy cảm. |
| **Web Điều Khiển** | HTML5, CSS3, Vanilla JS | [index.html](file:///d:/Android/android_studio_project/notifi/server/static/index.html), [app.js](file:///d:/Android/android_studio_project/notifi/server/static/app.js), [style.css](file:///d:/Android/android_studio_project/notifi/server/static/style.css) | Tạo yêu cầu gửi theo 3 kịch bản demo, tự động làm mới bảng trạng thái mỗi 2 giây và vẽ timeline. |
| **Android App** | Kotlin, Jetpack Compose, Retrofit, DataStore, FCM | [MainActivity.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/MainActivity.kt), [NotifiViewModel.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/ui/NotifiViewModel.kt), [DeviceRepository.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DeviceRepository.kt), [NotifiMessagingService.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotifiMessagingService.kt), [NotificationHelper.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotificationHelper.kt) | Tự động đăng ký/đồng bộ `fcm_token`, nhận push hệ thống chống trùng lặp và hiển thị danh sách/chi tiết timeline. |
| **Hạ tầng chạy** | Docker Compose / PowerShell / WSL2 | [docker-compose.yml](file:///d:/Android/android_studio_project/notifi/docker-compose.yml), [setup-net.ps1](file:///d:/Android/android_studio_project/notifi/setup-net.ps1), [setup-wsl.sh](file:///d:/Android/android_studio_project/notifi/setup-wsl.sh) | Đóng gói `redis`, `api`, `worker` và cấu hình mạng LAN/Firewall cho thiết bị Android. |

---

## 3. Mô Hình Dữ Liệu & Các Bất Biến Trong SQLite

### 3.1. Sơ đồ quan hệ thực thể (ERD)

Cơ sở dữ liệu SQLite được định nghĩa tại [schema.sql](file:///d:/Android/android_studio_project/notifi/server/app/schema.sql#L1-L46) gồm đúng 3 bảng với các ràng buộc `CHECK` và `FOREIGN KEY` nghiêm ngặt:

```mermaid
erDiagram
    devices ||--o{ notifications : "nhận (device_id)"
    notifications ||--o{ attempts : "có các lần thử (notification_id)"

    devices {
        TEXT id PK "UUID4 do server sinh"
        TEXT installation_id UK "UUID4 do Android App sinh & lưu bền"
        TEXT fcm_token "Token Firebase Cloud Messaging"
        INTEGER is_active "1 = đang hoạt động, 0 = vô hiệu hóa"
        TEXT updated_at "UTC ISO-8601 (kèm Z)"
    }

    notifications {
        TEXT id PK "UUID4 (Job ID)"
        TEXT device_id FK "Tham chiếu devices(id)"
        TEXT title "Tiêu đề (1..100 ký tự sau trim)"
        TEXT body "Nội dung (1..500 ký tự sau trim)"
        TEXT mode "NORMAL | FAIL_FIRST_TWO | ALWAYS_FAIL"
        TEXT status "CREATED | QUEUED | PROCESSING | RETRY_WAIT | ACCEPTED_BY_FCM | FAILED | UNKNOWN"
        INTEGER attempt_count "Số lần thử đã bắt đầu (0..3)"
        TEXT next_retry_at "Chỉ khác NULL khi status = RETRY_WAIT"
        TEXT error_code "RETRIES_EXHAUSTED | PERMANENT_ERROR | RATE_LIMITED | UNRECOGNIZED_ERROR | ENQUEUE_FAILED"
        TEXT error "Mô tả lỗi kỹ thuật (đã ẩn token)"
        TEXT created_at "UTC ISO-8601"
        TEXT updated_at "UTC ISO-8601"
        TEXT accepted_at "Thời điểm FCM chấp nhận"
    }

    attempts {
        TEXT id PK "UUID4"
        TEXT notification_id FK "Tham chiếu notifications(id)"
        INTEGER number "Thứ tự lần thử (1, 2, 3) - UNIQUE cùng notification_id"
        TEXT started_at "Thời điểm bắt đầu lần thử"
        TEXT finished_at "Thời điểm kết thúc (NULL = chưa rõ kết quả)"
        TEXT result "ACCEPTED | FAILED_TEMP | FAILED_PERMANENT"
        TEXT error_source "MOCK | FCM | INTERNAL"
        TEXT error_message "Chi tiết lỗi của lần thử đó"
    }
```

### 3.2. Cơ chế đồng시 (Concurrency) với SQLite WAL

Vì cả **FastAPI** (`notifi-api`) và **RQ Worker** (`notifi-worker`) đều cùng đọc/ghi vào một tệp `/app/data/notifi.db`, mô-đun [db.py](file:///d:/Android/android_studio_project/notifi/server/app/db.py#L24-L54) áp dụng các cơ chế sau:
- **`PRAGMA journal_mode = WAL;`**: Cho phép việc đọc (từ Web polling mỗi 2s hoặc từ App Android) diễn ra đồng thời với việc ghi của Worker mà không chặn lẫn nhau.
- **`PRAGMA busy_timeout = 5000;`** và `timeout=10.0`: Khi có hai tiến trình cùng muốn ghi, SQLite tự động chờ tối đa 5–10 giây thay vì lập tức báo lỗi `database is locked`.
- **Context Manager `transaction(conn)` dùng `BEGIN IMMEDIATE`**: Mọi giao dịch ghi đều bắt đầu bằng `BEGIN IMMEDIATE` ([db.py](file:///d:/Android/android_studio_project/notifi/server/app/db.py#L45-L53)), giành quyền ghi ngay từ đầu khối `with` và tự động `COMMIT` (hoặc `ROLLBACK` nếu có ngoại lệ).

### 3.3. Năm bất biến dữ liệu (Data Invariants)

Hệ thống duy trì 5 bất biến ở tầng cơ sở dữ liệu và tầng trạng thái:
1. **Bất biến lỗi**: Cột `error_code` và `error` của bảng `notifications` **chỉ được phép có giá trị** khi `status = 'FAILED'`. Ở mọi trạng thái khác, chúng bắt buộc là `NULL`.
2. **Bất biến lịch thử lại**: Cột `next_retry_at` **chỉ được phép khác `NULL`** khi `status = 'RETRY_WAIT'`. Khi bắt đầu lần thử mới (`PROCESSING`) hoặc khi kết thúc (`ACCEPTED_BY_FCM`, `FAILED`), `next_retry_at` tự động bị xóa về `NULL`.
3. **Bất biến bộ đếm lần thử**: `notifications.attempt_count` luôn bằng số lượng bản ghi trong bảng `attempts` của thông báo đó, và được tăng lên trong **cùng một transaction** khi chèn bản ghi `attempts` mới (trước khi gọi FCM).
4. **Bất biến không giữ khóa khi gọi I/O ngoài**: Tuyệt đối không mở transaction SQLite trong lúc đang gọi `redis.ping()`, `queue.enqueue()` hay `messaging.send()` tới FCM.
5. **Bất biến trạng thái kết thúc**: Một khi thông báo đã vào `ACCEPTED_BY_FCM` hoặc `FAILED`, không có bất kỳ tiến trình nào được phép chuyển sang trạng thái khác.

---

## 4. Máy Trạng Thái (State Machine) & Chuyển Trạng Thái Nguyên Tử

### 4.1. Sơ đồ máy trạng thái của một thông báo (`Notification`)

```mermaid
stateDiagram-v2
    [*] --> CREATED : POST /notifications (Lưu DB trước)

    CREATED --> QUEUED : Enqueue Redis thành công (HTTP 202)
    CREATED --> FAILED : Lỗi kết nối/ping Redis (error_code = ENQUEUE_FAILED, HTTP 503)
    CREATED --> UNKNOWN : Ping OK nhưng Enqueue Timeout (HTTP 503)

    CREATED --> PROCESSING : Worker lấy job cực nhanh trước khi API kịp đặt QUEUED (attempt_count = 0)
    QUEUED --> PROCESSING : Worker bắt đầu lần thử 1 (attempt_count = 0)
    UNKNOWN --> PROCESSING : Thực tế job đã vào Redis, Worker lấy xử lý lần 1 (attempt_count = 0)

    PROCESSING --> ACCEPTED_BY_FCM : Gửi FCM thành công (nhận message_id)
    PROCESSING --> RETRY_WAIT : Lỗi tạm thời (RETRY_SHORT / MOCK) & attempt_count < 3
    RETRY_WAIT --> PROCESSING : RQ Scheduler đánh thức sau 5s (lần 2) hoặc 10s (lần 3)

    PROCESSING --> FAILED : Lỗi tạm thời ở lần thử thứ 3 (RETRIES_EXHAUSTED)<br/>hoặc lỗi PERMANENT / RATE_LIMITED / UNRECOGNIZED

    ACCEPTED_BY_FCM --> [*]
    FAILED --> [*]
```

### 4.2. Cơ chế kiểm soát chuyển trạng thái nguyên tử (`transition()`)

Thay vì dùng câu lệnh `UPDATE notifications SET status = ... WHERE id = ?` thông thường dễ gây ghi đè sai khi xảy ra tranh chấp (race condition), mọi thay đổi trạng thái đều bắt buộc đi qua hàm `transition()` tại [state.py](file:///d:/Android/android_studio_project/notifi/server/app/state.py#L49-L116):

- **Kiểm tra ma trận `ALLOWED_TRANSITIONS`**: Chỉ cho phép các cặp chuyển đổi hợp lệ theo đúng thiết kế ([state.py](file:///d:/Android/android_studio_project/notifi/server/app/state.py#L33-L41)).
- **Tự động cưỡng chế bất biến**:
  - Nếu `to_state != "RETRY_WAIT"`, hàm tự gán `fields["next_retry_at"] = None`.
  - Nếu `to_state != "FAILED"`, hàm tự gán `fields["error_code"] = None` và `fields["error"] = None`.
- **Cơ chế Compare-And-Swap (CAS) bằng điều kiện `WHERE`**:
  ```sql
  UPDATE notifications
  SET status = ?, updated_at = ?, ...
  WHERE id = ? AND status IN (...) AND attempt_count = ?
  ```
  Hàm trả về `cur.rowcount == 1`.
  - **Xử lý Race Condition giữa API và Worker**: Ngay sau khi `POST /notifications` đẩy job vào Redis (lúc bản ghi trong DB vẫn đang là `CREATED`), nếu `notifi-worker` lấy job ngay lập tức và chuyển trạng thái `CREATED -> PROCESSING` (thậm chí `-> ACCEPTED_BY_FCM`) trước khi dòng lệnh tiếp theo của API kịp chạy `transition(CREATED -> QUEUED)`, câu lệnh `UPDATE` của API sẽ thấy `status` không còn là `CREATED` nữa (`rowcount == 0`). Khi đó, API không báo lỗi mà đọc lại trạng thái thực tế hiện tại từ DB để trả về cho client ([notifications.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/notifications.py#L116-L126)).
  - **Chặn chạy lặp lần đầu**: Khi chuyển từ `CREATED`, `QUEUED` hoặc `UNKNOWN` sang `PROCESSING`, hàm bắt buộc điều kiện `attempt_count = 0`. Nếu job đã từng chạy (`attempt_count > 0`), chỉ trạng thái `RETRY_WAIT` mới được phép chuyển vào `PROCESSING`.

---

## 5. Cơ Chế Hoạt Động Chi Tiết Theo Từng Luồng Nghiệp Vụ

### 5.1. Luồng đăng ký & tự phục hồi thiết bị (Device Lifecycle)

1. **Sinh định danh cài đặt (`installation_id`)**:
   - Khi mở ứng dụng Android lần đầu, [DevicePrefs.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DevicePrefs.kt) kiểm tra Jetpack DataStore; nếu chưa có sẽ sinh một mã `UUID.randomUUID()` và lưu bền vững.
   - `AndroidManifest.xml` đặt `android:allowBackup="false"`, đảm bảo khi gỡ ứng dụng cài lại, `installation_id` mới sẽ được tạo như một thiết bị mới.
2. **Đăng ký Upsert (`POST /devices/register`)**:
   - App lấy `fcm_token` từ `FirebaseMessaging.getInstance().token` và gửi cặp `(installation_id, fcm_token)` lên server ([DeviceRepository.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DeviceRepository.kt#L95-L116)).
   - Server thực hiện câu lệnh `INSERT INTO devices ... ON CONFLICT(installation_id) DO UPDATE SET fcm_token = excluded.fcm_token, is_active = 1, updated_at = excluded.updated_at` ([devices.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/devices.py#L32-L42)).
   - Nếu thiết bị trước đó có `is_active = 0` hoặc đổi token mới, server ghi log `device reactivated` (không log giá trị `fcm_token`) và trả về `device_id` (`id`).
3. **Cơ chế tự kiểm tra và kích hoạt lại khi mở màn hình**:
   - Mỗi khi người dùng quay lại ứng dụng (`onResume` -> `NotifiViewModel.onScreenResume()`), `DeviceRepository.syncDevice(forceRegister = false)` gọi `GET /devices/{device_id}` ([DeviceRepository.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DeviceRepository.kt#L72-L93)).
   - Nếu server trả về `is_active = false` (ví dụ do token cũ bị FCM báo `UnregisteredError`) hoặc `404 Not Found`, ứng dụng tự động lấy lại `fcm_token` hiện tại và gọi `POST /devices/register` để khôi phục trạng thái hoạt động ngay lập tức trước khi tải danh sách thông báo.

---

### 5.2. Luồng tiếp nhận thông báo & Đẩy vào hàng đợi (`POST /notifications`)

```mermaid
sequenceDiagram
    autonumber
    actor User as Người dùng (Web)
    participant API as FastAPI (/notifications)
    participant DB as SQLite (WAL)
    participant Redis as Redis Queue (notifi)

    User->>API: POST /notifications {device_id, title, body, mode}
    Note over API: Validate Unicode code points<br/>title.strip() [1..100], body.strip() [1..500]
    API->>DB: BEGIN IMMEDIATE<br/>Kiểm tra device tồn tại (404) & is_active=1 (409)<br/>INSERT notifications (status='CREATED', attempt_count=0)<br/>COMMIT
    API->>Redis: ping() (timeout = 2.0s, NoBackoff)
    alt Ping lỗi hoặc mất kết nối Redis
        Redis-->>API: RedisError / OSError (EnqueueFailedError)
        API->>DB: transition(CREATED -> FAILED, error_code='ENQUEUE_FAILED')
        API-->>User: HTTP 503 {"detail": "Không đưa được vào hàng đợi", "notification_id": jid}
    else Ping OK
        Redis-->>API: PONG
        API->>Redis: queue.enqueue(process_notification, jid, job_timeout=60, Retry(max=2, [5,10]))
        alt Timeout khi chờ phản hồi enqueue
            Redis-->>API: TimeoutError (EnqueueTimeoutError)
            API->>DB: transition(CREATED -> UNKNOWN)
            API-->>User: HTTP 503 {"detail": "Chưa rõ yêu cầu đã được tiếp nhận", "notification_id": jid}
        else Enqueue thành công
            Redis-->>API: Job(id=jid)
            API->>DB: transition(CREATED -> QUEUED)
            API-->>User: HTTP 202 {"id": jid, "status": "QUEUED", "created_at": ...}
        end
    end
```

**Điểm cốt lõi trong cơ chế Enqueue ([queue.py](file:///d:/Android/android_studio_project/notifi/server/app/queue.py#L52-L84)):**
- Vì SQLite và Redis không có giao dịch phân tán (distributed transaction 2PC), hệ thống **luôn lưu bản ghi `CREATED` vào SQLite trước** rồi mới gọi Redis.
- Hàm `enqueue_notification()` tách kết nối Redis thành 2 bước với `retry_on_timeout=False` và `NoBackoff()`:
  1. **Bước `ping()`**: Kiểm tra nhanh kết nối tới Redis trong tối đa `2.0s`. Nếu bước này thất bại, hệ thống **chắc chắn 100%** công việc chưa từng được đẩy vào Redis → an toàn chuyển sang `FAILED` (`ENQUEUE_FAILED`).
  2. **Bước `queue.enqueue()`**: Nếu `ping()` thành công nhưng lệnh `enqueue()` bị `TimeoutError`, hệ thống rơi vào vùng bất định (không biết gói tin mạng đã tới Redis hay chưa). Thay vì tự động gọi `enqueue()` lại (có thể gây gửi trùng thông báo) hoặc báo `FAILED` sai sự thật (trong khi job thực chất đã vào Redis và sắp được Worker chạy), hệ thống chuyển trạng thái sang `UNKNOWN` và trả về `notification_id` để người dùng theo dõi trên bảng lịch sử. Nếu thực tế job đã vào được Redis, Worker vẫn được phép chuyển từ `UNKNOWN -> PROCESSING` để xử lý bình thường!

---

### 5.3. Cơ chế xử lý công việc của RQ Worker (`process_notification`)

Container `notifi-worker` khởi chạy với lệnh:
```bash
rq worker notifi --with-scheduler --url redis://redis:6379/0 --worker-class rq.worker.SimpleWorker
```
- **`SimpleWorker`**: Thực thi công việc ngay trong tiến trình chính (không `fork()` tiến trình con và không prefetch nhiều job cùng lúc), đảm bảo tại mỗi thời điểm chỉ có đúng 1 attempt được thực thi tuần tự.
- **`--with-scheduler`**: Kích hoạt bộ lập lịch nội bộ của RQ (`RQScheduler`) để theo dõi các job đang nằm trong tập hợp chờ retry (scheduled registry) và tự động đẩy chúng trở lại hàng đợi `notifi` khi đến mốc thời gian hẹn (`5s`, `10s`).

```mermaid
flowchart TD
    Start(["Worker nhận job: process_notification(jid)"]) --> Step1["Transaction 1 (Ngắn):<br/>Đọc notifications từ SQLite"]
    Step1 --> CheckEligible{"Trạng thái hợp lệ?<br/>1. CREATED/QUEUED/UNKNOWN & count=0<br/>2. RETRY_WAIT & 0 < count < 3"}
    CheckEligible -- "Không hợp lệ / Không tìm thấy" --> EndSkip(["Ghi log & Return bình thường<br/>(Không ném exception)"])

    CheckEligible -- "Hợp lệ (n = count + 1)" --> TransProc["Trong cùng Transaction 1:<br/>- transition(-> PROCESSING, attempt_count=n)<br/>- INSERT attempts(number=n, started_at=now, finished_at=NULL)"]
    TransProc --> ReadDevice["Ngoài Transaction:<br/>Đọc fcm_token từ bảng devices"]
    ReadDevice --> CheckMode{"Kiểm tra kịch bản Demo<br/>(_should_mock_failure)"}

    CheckMode -- "ALWAYS_FAIL hoặc<br/>(FAIL_FIRST_TWO & n < 3)" --> RaiseMock["Ném MockTemporaryError"]
    CheckMode -- "NORMAL hoặc<br/>(FAIL_FIRST_TWO & n == 3)" --> CallFCM["Gọi send_fcm_message()<br/>(Ngoài transaction, timeout 20s)"]

    CallFCM -- "Thành công (message_id)" --> StepSuccess["Transaction 2 (Ngắn):<br/>- UPDATE attempts(result='ACCEPTED', source='FCM', finished_at=now)<br/>- transition(PROCESSING -> ACCEPTED_BY_FCM, accepted_at=now)"]
    StepSuccess --> EndOK(["Return bình thường (Hoàn tất)"])

    RaiseMock --> CatchExc["Bắt Exception & Phân loại:<br/>outcome = classify_fcm_error(exc, secret=fcm_token)"]
    CallFCM -- "Ném Exception" --> CatchExc

    CatchExc --> IsRetryable{"outcome.retryable == True?"}

    IsRetryable -- "Có & n < 3 (Còn lượt retry)" --> StepRetryWait["Transaction 2 (Ngắn):<br/>- UPDATE attempts(result='FAILED_TEMP', source=...)<br/>- transition(PROCESSING -> RETRY_WAIT, next_retry_at = now + 5s/10s)"]
    StepRetryWait --> Reraise1(["Raise Exception cho RQ<br/>(RQ lên lịch chạy lại sau 5s / 10s)"])

    IsRetryable -- "Có & n == 3 (Hết lượt retry)" --> StepExhausted["Transaction 2 (Ngắn):<br/>- UPDATE attempts(result='FAILED_TEMP', source=...)<br/>- transition(PROCESSING -> FAILED, error_code='RETRIES_EXHAUSTED')"]
    StepExhausted --> Reraise2(["Raise Exception cho RQ<br/>(RQ hết max=2, kết thúc job)"])

    IsRetryable -- "Không (Lỗi vĩnh viễn / Rate limit / Lạ)" --> StepPerm["Transaction 2 (Ngắn):<br/>- UPDATE attempts(result='FAILED_PERMANENT', source=...)<br/>- transition(PROCESSING -> FAILED, error_code=outcome.error_code)<br/>- Nếu UnregisteredError: UPDATE devices SET is_active=0"]
    StepPerm --> EndNoRetry(["Return bình thường<br/>(Không raise -> RQ dừng ngay, không retry)"])
```

> [!TIP]
> **Tại sao Worker tách thành 2 Transaction ngắn (Bước 1–2 và Bước 4) thay vì 1 Transaction lớn?**
> Nếu giữ transaction từ lúc bắt đầu cho tới khi gọi FCM xong (có thể mất tới 20 giây khi mạng chập chờn), toàn bộ các thao tác ghi khác trên SQLite sẽ bị khóa (`database is locked`), và giao diện Web/App cũng không thể nhìn thấy trạng thái `PROCESSING` hay bản ghi `attempts` đang chạy (`finished_at = NULL`).

---

## 6. Cơ Chế Phân Loại Lỗi FCM & Chiến Lược Retry

Hàm trung tâm `classify_fcm_error(exc, secret)` trong [fcm.py](file:///d:/Android/android_studio_project/notifi/server/app/fcm.py#L213-L302) duyệt qua cả ngoại lệ gốc lẫn chuỗi nguyên nhân (`cause` / `__cause__`) thông qua `_iter_exception_chain()` để phân loại chính xác mọi lỗi thành 4 nhóm:

| Nhóm lỗi (`category`) | Điều kiện nhận dạng trong `fcm.py` | Giá trị `attempts` (`result` / `error_source`) | Trạng thái & `error_code` của `notifications` | Hành vi trả về cho RQ Worker |
| :--- | :--- | :--- | :--- | :--- |
| **`RETRY_SHORT`** *(Lỗi tạm thời)* | - `MockTemporaryError` (chế độ giả lập)<br/>- Firebase `UnavailableError`, `InternalError`, `DeadlineExceededError` (không kèm `Retry-After`)<br/>- Lỗi mạng/timeout tầng transport: `TimeoutError`, `ConnectionError`, `socket.gaierror`, `httpx.TimeoutException`, `requests.exceptions.Timeout`/`ConnectionError`, `google.auth.exceptions.TransportError` / `RefreshError(retryable=True)` | `FAILED_TEMP` / `MOCK` hoặc `FCM` | - Nếu `n < 3`: `RETRY_WAIT` (`next_retry_at = +5s` hoặc `+10s`)<br/>- Nếu `n == 3`: `FAILED` (`RETRIES_EXHAUSTED`) | **Raise Exception** (`_reraise_for_rq_retry`) để kích hoạt bộ đếm `Retry(max=2, interval=[5, 10])` của RQ. |
| **`RATE_LIMITED`** *(Vượt hạn mức)* | - Phản hồi HTTP đính kèm header `Retry-After` (dạng số giây hoặc HTTP-date)<br/>- Mã trạng thái HTTP `429`<br/>- Firebase `QuotaExceededError`, `ResourceExhaustedError` | `FAILED_PERMANENT` / `FCM` | `FAILED` (`RATE_LIMITED`), ghi kèm `retry_after=<n>s` vào cột `error` | **Return bình thường** (không raise exception) → RQ kết thúc job ngay, không thử lại tự động. |
| **`PERMANENT`** *(Lỗi vĩnh viễn)* | - `messaging.UnregisteredError` *(kèm cờ `deactivate_device=True`)*<br/>- `messaging.SenderIdMismatchError`<br/>- `exceptions.InvalidArgumentError` | `FAILED_PERMANENT` / `FCM` | `FAILED` (`PERMANENT_ERROR`). Riêng `UnregisteredError` tự động cập nhật `devices.is_active = 0`. | **Return bình thường** → không thử lại. |
| **`UNRECOGNIZED`** *(Lỗi cấu hình / chưa rõ)* | - `ThirdPartyAuthError`, `InvalidApnsCredentialError`, `UnauthenticatedError`, `PermissionDeniedError`<br/>- `ValueError` (thiếu/sai tệp credential Firebase)<br/>- Mọi ngoại lệ khác chưa nhận diện | `FAILED_PERMANENT` / `FCM` *(hoặc `INTERNAL` nếu lỗi đọc DB)* | `FAILED` (`UNRECOGNIZED_ERROR`) | **Return bình thường** → không thử lại để tránh vòng lặp lỗi vô ích. |

### Cơ chế bảo vệ bí mật khi xử lý lỗi (`sanitize_error_message` & `_reraise_for_rq_retry`)
- Trước khi lưu thông báo lỗi vào SQLite hoặc ghi ra log, hàm `sanitize_error_message(exc, secret=fcm_token)` ([fcm.py](file:///d:/Android/android_studio_project/notifi/server/app/fcm.py#L59-L65)) tự động thay thế mọi sự xuất hiện của `fcm_token` bằng chuỗi `[redacted]` và cắt giới hạn tối đa 500 ký tự.
- Khi Worker cần ném lại ngoại lệ cho RQ để kích hoạt retry (`_reraise_for_rq_retry` tại [worker.py](file:///d:/Android/android_studio_project/notifi/server/app/worker.py#L62-L67)), nếu nội dung ngoại lệ gốc có chứa `fcm_token`, Worker sẽ bọc thông báo đã làm sạch vào `FcmTemporaryError(safe_msg) from None` để đảm bảo cả traceback lưu trong Redis của RQ cũng không bị rò rỉ token.

---

## 7. Cơ Chế 4 Kịch Bản Kiểm Chứng (D01 – D04)

Hệ thống tích hợp sẵn 3 chế độ gửi (`mode`) trong từng thông báo kết hợp với thao tác điều khiển Worker để kiểm chứng trực quan:

| Kịch bản | Chế độ (`mode`) | Diễn biến từng bước trong hệ thống | Kết quả cuối cùng trên SQLite & UI |
| :--- | :--- | :--- | :--- |
| **D01 — Gửi bình thường** | `NORMAL` | `POST /notifications` → `QUEUED` → Worker lấy job → **Lần 1** gọi FCM thật thành công. | `status = ACCEPTED_BY_FCM`, `attempt_count = 1`. Điện thoại Android nổi thông báo hệ thống. |
| **D02 — Worker dừng & Phục hồi** | `NORMAL` *(dừng `notifi-worker` trước khi gửi)* | Dừng Worker (`docker compose stop worker`) → Gửi 5 thông báo liên tiếp → API vẫn trả `202` tức thì, cả 5 nằm ở `QUEUED` (`attempt_count = 0`) → Bật lại Worker (`docker compose start worker`) → Worker xử lý tuần tự từng job một. | Cả 5 thông báo chuyển từ `QUEUED` → `PROCESSING` → `ACCEPTED_BY_FCM` theo thứ tự FIFO; điện thoại nhận đủ 5 push. |
| **D03 — Lỗi tạm thời 2 lần đầu** | `FAIL_FIRST_TWO` | - **Lần 1**: Worker ném `MockTemporaryError` → ghi `A#1 = FAILED_TEMP (MOCK)` → chuyển `RETRY_WAIT` (+5s).<br/>- Sau ~5s, **Lần 2**: Worker ném `MockTemporaryError` → ghi `A#2 = FAILED_TEMP (MOCK)` → chuyển `RETRY_WAIT` (+10s).<br/>- Sau ~10s, **Lần 3**: Worker gọi **FCM thật** → thành công (`A#3 = ACCEPTED (FCM)`). | `status = ACCEPTED_BY_FCM`, `attempt_count = 3`. Timeline hiển thị: *Lần 1 lỗi → Chờ 5s → Lần 2 lỗi → Chờ 10s → Lần 3 FCM chấp nhận*. |
| **D04 — Lỗi kéo dài quá số lần** | `ALWAYS_FAIL` | - **Lần 1**: Lỗi `MOCK` → `RETRY_WAIT` (+5s).<br/>- **Lần 2**: Lỗi `MOCK` → `RETRY_WAIT` (+10s).<br/>- **Lần 3**: Lỗi `MOCK` → hết lượt thử (`MAX_ATTEMPTS = 3`). | `status = FAILED`, `error_code = RETRIES_EXHAUSTED`, `attempt_count = 3`. Không còn job thử lại trong RQ. |

---

## 8. Cơ Chế Hoạt Động Phía Client (Web & Android)

### 8.1. Trang Web Điều Khiển (`server/static/`)

1. **Nhúng cấu hình thiết bị động (`WEB_DEVICE_ID`)**:
   - Khi trình duyệt truy cập `/` hoặc `/static/index.html`, hàm `_render_web_index()` trong [main.py](file:///d:/Android/android_studio_project/notifi/server/app/main.py#L68-L72) đọc tệp HTML, thay thế biến mẫu `{{WEB_DEVICE_ID}}` bằng giá trị `WEB_DEVICE_ID` từ biến môi trường (đã escape HTML) và trả về kèm header `Cache-Control: no-store`.
2. **Kiểm tra độ dài đồng nhất theo Unicode Code Point**:
   - Phía Javascript ([app.js](file:///d:/Android/android_studio_project/notifi/server/static/app.js#L96-L98)) đếm độ dài chuỗi bằng `Array.from((value || "").trim()).length` thay vì `.length` (vốn đếm theo UTF-16 code unit). Nhờ vậy, các ký tự Emoji hoặc chữ tổ hợp có độ dài khớp tuyệt đối với hàm `len(value.strip())` của Python ở [models.py](file:///d:/Android/android_studio_project/notifi/server/app/models.py#L53-L68).
3. **Cơ chế Polling thông minh theo trạng thái hiển thị của Tab**:
   - Web tự động tải lại trạng thái thiết bị (`GET /devices/{id}`) và danh sách thông báo (`GET /notifications?device_id=...`) mỗi **2000 ms** ([app.js](file:///d:/Android/android_studio_project/notifi/server/static/app.js#L765-L792)).
   - Lắng nghe sự kiện `document.addEventListener("visibilitychange", ...)`: khi người dùng ẩn tab hoặc thu nhỏ trình duyệt (`document.visibilityState !== "visible"`), bộ đếm `setInterval` bị hủy ngay để tiết kiệm tài nguyên; khi quay lại tab, trang lập tức tải mới và bật lại chu kỳ 2 giây.
   - Cờ `isPollingList` ngăn chặn việc gửi chồng chéo nhiều request `GET` nếu mạng phản hồi chậm hơn 2 giây.
4. **An toàn XSS & Xử lý bất định khi mạng đứt lúc POST**:
   - Toàn bộ dữ liệu từ server được dựng bằng `document.createElement` và gán qua `.textContent`, tuyệt đối không dùng `innerHTML`.
   - Khi bấm **Gửi thông báo**, nút gửi bị khóa (`Đang gửi…`). Nếu request `POST /notifications` bị timeout (15s) hoặc rớt mạng giữa chừng, Web **không tự động gửi lại** mà hiển thị cảnh báo hướng dẫn người dùng kiểm tra bảng lịch sử kèm mã công việc gần nhất lưu trong `sessionStorage["notifi.lastJobId"]`.

---

### 8.2. Ứng Dụng Android (`android/`)

1. **Chiến lược gửi bản tin `Data-only` từ Server để thống nhất xử lý Foreground & Background**:
   - Trong [fcm.py](file:///d:/Android/android_studio_project/notifi/server/app/fcm.py#L325-L337), server khởi tạo `messaging.Message(data={"job_id": job_id, "title": title, "body": body}, android=AndroidConfig(priority="high"))` mà **không** sử dụng trường `notification` của FCM.
   - **Lý do cơ chế**: Nếu dùng trường `notification`, khi app đang ở *Background*, hệ điều hành Android tự hiển thị thông báo trên khay hệ thống mà không gọi vào code xử lý tùy chỉnh; còn khi ở *Foreground* thì lại đẩy vào `onMessageReceived`. Việc dùng bản tin **Data-only** với `priority="high"` giúp mọi bản tin đều đi qua một đường duy nhất là `NotifiMessagingService.onMessageReceived()` ([NotifiMessagingService.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotifiMessagingService.kt#L20-L38)) bất kể ứng dụng đang mở hay đóng.
2. **Cơ chế chống trùng thông báo trên thanh trạng thái (`tag = job_id`)**:
   - Vì cơ chế retry của hệ thống là **At-least-once** (trong trường hợp hiếm gặp khi FCM đã nhận lệnh gửi nhưng kết nối trả phản hồi về Worker bị đứt, Worker sẽ retry và gửi lần 2 cho cùng một `job_id`), [NotificationHelper.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotificationHelper.kt#L65-L95) đăng thông báo hệ thống bằng lệnh:
     ```kotlin
     val stableTag = jobId?.takeIf { it.isNotBlank() } ?: "notifi_fallback_..."
     val notificationId = stableTag.hashCode()
     manager.notify(stableTag, notificationId, notification)
     ```
   - Khi hai push có cùng `job_id` đến thiết bị, Android `NotificationManager` sẽ dùng `stableTag` để **ghi đè (update)** lên thông báo hiện có thay vì tạo thành 2 thông báo rác trên màn hình người dùng.
3. **Điều hướng Deep-link từ thông báo hệ thống vào màn hình Chi Tiết**:
   - Mỗi thông báo hệ thống gắn một `PendingIntent` trỏ về `MainActivity` (`launchMode="singleTop"`) kèm extra `EXTRA_JOB_ID = jobId` ([NotificationHelper.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotificationHelper.kt#L69-L81)).
   - Khi người dùng chạm vào thông báo:
     - Nếu app đang tắt: `MainActivity.onCreate()` đọc `extractJobId(intent)` và gọi `viewModel.onAppStart(initialJobId)` → mở thẳng `NotificationDetailScreen` đồng thời đồng bộ thiết bị ở nền ([MainActivity.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/MainActivity.kt#L56-L61)).
     - Nếu app đang mở: `MainActivity.onNewIntent()` bắt lấy `jobId` và gọi `viewModel.openDetail(jobId)` để chuyển ngay sang màn chi tiết của công việc đó ([MainActivity.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/MainActivity.kt#L149-L156)).
4. **Quyền mạng nội bộ trên Android 17 (API 37)**:
   - Bên cạnh quyền `POST_NOTIFICATIONS` (Android 13+), ứng dụng tự động kiểm tra và yêu cầu quyền runtime `android.permission.ACCESS_LOCAL_NETWORK` trên Android API 37+ ([MainActivity.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/MainActivity.kt#L76-L94)). Ngay khi người dùng cấp quyền, `viewModel.onPermissionGrantedForLocalNetwork()` lập tức kích hoạt đồng bộ lại thiết bị và tải danh sách thông báo.

---

## 9. Cơ Chế Bảo Mật & Các Giới Hạn Thiết Kế Đã Chủ Đích

### 9.1. Các lớp bảo vệ an toàn thông tin
- **Tách biệt khóa bí mật khỏi mã nguồn**: Tệp `firebase-service-account.json` được đặt ngoài thư mục Git (`%USERPROFILE%\.notifi\firebase-service-account.json`) và được gắn vào container `api` / `worker` ở chế độ chỉ đọc (`/run/secrets/firebase-service-account.json:ro` trong [docker-compose.yml](file:///d:/Android/android_studio_project/notifi/docker-compose.yml#L37)).
- **Cô lập mạng cho Redis**: Dịch vụ `notifi-redis` chỉ lắng nghe trong mạng nội bộ Docker (`redis://redis:6379/0`), hoàn toàn không publish cổng `6379` ra máy host Windows hay mạng LAN ([docker-compose.yml](file:///d:/Android/android_studio_project/notifi/docker-compose.yml#L5-L6)).
- **Không rò rỉ `fcm_token` và Stack Trace**:
  - Các API `GET /devices/{id}`, `GET /notifications` và `GET /notifications/{id}` chỉ sử dụng Pydantic model không chứa trường `fcm_token` hay `installation_id`.
  - Bộ bắt lỗi toàn cục `global_exception_handler` trong [main.py](file:///d:/Android/android_studio_project/notifi/server/app/main.py#L59-L65) ghi stack trace vào log nội bộ của server và chỉ trả về `{"detail": "Lỗi hệ thống"}` (HTTP 500) cho client.

### 9.2. Các giới hạn thiết kế trong phạm vi dự án
1. **Ngữ nghĩa trạng thái `ACCEPTED_BY_FCM`**: Trạng thái `ACCEPTED_BY_FCM` xác nhận máy chủ Google FCM đã tiếp nhận yêu cầu gửi (trả về `message_id`), **không đồng nghĩa** với việc điện thoại đã nhận được thông báo (ví dụ máy đang tắt nguồn hoặc mất mạng) hay người dùng đã đọc. Cả Web và App đều hiển thị ghi chú giải thích rõ điểm này.
2. **Mô hình gửi At-least-once**: Hệ thống không cài đặt cơ chế chống trùng phức tạp phía server; việc giảm trùng lặp hiển thị trên thiết bị được giải quyết gọn nhẹ bằng `tag = job_id` ở tầng `NotificationManager` của Android.
3. **Chu kỳ thử lại ngắn (5s / 10s)**: Khoảng chờ `[5, 10]` giây được thiết kế chuyên biệt để quan sát trực tiếp trong buổi trình diễn (demo). Trong môi trường sản xuất thực tế, cần dùng thuật toán *Exponential Backoff + Jitter* và lập lịch lại theo giá trị `Retry-After` của FCM.
4. **Trạng thái `UNKNOWN`**: Được thiết kế để minh họa cách hệ thống nhận diện vùng bất định khi `enqueue` bị timeout mà không đoán mò hay tự động gửi lặp; việc đối soát thu hồi các bản ghi `UNKNOWN` được giữ ở mức quan sát thay vì xây dựng trình quét phục hồi tự động.

---

## 10. Cơ Chế Gửi 1 Người (Unicast) vs. Nhiều Người (Multicast / Broadcast)

### 10.1. Cơ chế gửi cho 1 người (Thiết kế hiện tại của Notifi)

Trong phạm vi hiện tại của dự án, mỗi yêu cầu `POST /notifications` hoạt động theo mô hình **1-1 (Unicast)** gắn với một `device_id` cụ thể:

1. **Cô lập hoàn toàn theo đơn vị công việc (`1 Notification = 1 Device = 1 RQ Job`)**:
   - Bảng `notifications` lưu trực tiếp khóa ngoại `device_id` ([schema.sql](file:///d:/Android/android_studio_project/notifi/server/app/schema.sql#L14)).
   - Mỗi lần gọi API chỉ tạo **1 bản ghi `notifications`** và đẩy **1 job** vào Redis ([notifications.py](file:///d:/Android/android_studio_project/notifi/server/app/routers/notifications.py#L68-L79)).
2. **Xử lý và thử lại độc lập**:
   - `SimpleWorker` lấy job ra, tra cứu `fcm_token` của đúng `device_id` đó và gọi `messaging.send()` đơn lẻ ([fcm.py](file:///d:/Android/android_studio_project/notifi/server/app/fcm.py#L325-L337)).
   - Nếu gặp lỗi tạm thời, RQ chỉ thử lại cho riêng thiết bị đó (`5s` → `10s`).
   - Nếu token của người đó bị hủy (`UnregisteredError`), chỉ bản ghi `devices` của người đó bị chuyển `is_active = 0` ([worker.py](file:///d:/Android/android_studio_project/notifi/server/app/worker.py#L272-L276)).
3. **Chống hiển thị trùng ở phía thiết bị**:
   - Nếu lần gửi trước thực chất đã tới FCM nhưng mất kết nối lúc trả kết quả khiến Worker retry lần 2, Android dùng `tag = job_id` trong `NotificationManager.notify()` ([NotificationHelper.kt](file:///d:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotificationHelper.kt#L65-L95)) để ghi đè lên thông báo cũ thay vì hiện 2 thông báo.

---

### 10.2. Điều gì xảy ra nếu gửi cho NHIỀU NGƯỜI mà không thay đổi cơ chế?

Nếu mở rộng sang gửi cho hàng trăm/nghìn người cùng lúc mà giữ nguyên cách làm ngây thơ, hệ thống sẽ gặp **4 lỗi nghiêm trọng**:

1. **Bẫy "Gửi trùng hàng loạt" khi gộp nhiều người vào chung 1 Job (All-or-Nothing Retry Trap)**:
   - Giả sử nhét vòng lặp `for token in 100_tokens: messaging.send(...)` vào chung **1 RQ Job**. Nếu 99 người đầu gửi thành công nhưng người thứ 100 bị timeout mạng → Worker ném exception để RQ retry → 5 giây sau job chạy lại từ đầu và **bắn trùng thông báo thêm lần nữa cho 99 người đầu**.
   - Ngược lại, nếu người thứ 2 có token chết (`UnregisteredError`) làm dừng job thì 98 người phía sau không bao giờ nhận được thông báo.
2. **Nghẽn cổ chai hàng đợi (Head-of-Line Blocking)**:
   - Hiện tại `notifi-worker` dùng `SimpleWorker` (xử lý tuần tự 1 job/lần) với `FCM_CALL_TIMEOUT = 20s`. Nếu đẩy 500 job đơn lẻ vào cùng 1 queue mà 5 job đầu gặp sự cố mạng treo mất 20s/job, 495 người phía sau phải chờ hàng phút mới tới lượt.
3. **Lỗi khóa cơ sở dữ liệu SQLite (`database is locked`)**:
   - SQLite (kể cả khi bật `WAL`) chỉ cho phép **1 tiến trình ghi (writer) tại một thời điểm**. Nếu bật 10–20 Worker chạy song song để gửi cho nhiều người, việc cập nhật `notifications` và `attempts` liên tục sẽ vượt quá `busy_timeout = 5000ms` ([db.py](file:///d:/Android/android_studio_project/notifi/server/app/db.py#L31)) và gây lỗi `sqlite3.OperationalError: database is locked`.
4. **Chạm ngưỡng giới hạn tần suất của FCM (`RATE_LIMITED` / HTTP 429) & Bão Retry (Thundering Herd)**:
   - Bắn hàng nghìn HTTP request riêng lẻ cùng lúc tới FCM dễ bị chặn bởi `QuotaExceededError` hoặc `429 Too Many Requests`. Nếu hàng trăm job cùng thất bại ở một thời điểm và cùng hẹn retry đúng sau `5s`, chúng sẽ tạo ra "bão request" đồng loạt sau 5 giây.

---

### 10.3. Giải pháp kiến trúc để gửi cho NHIỀU NGƯỜI an toàn, tránh lỗi

Tùy theo quy mô và tính chất thông báo, cần áp dụng 4 cơ chế sau:

#### Cơ chế A — Tách bảng & Fan-out thành các Job độc lập (Cho nhóm nhỏ / thông báo cá nhân hóa)
- **Tách Schema**:
  - Bảng `campaigns` (hoặc `messages`): lưu nội dung gốc (`id`, `title`, `body`, `created_at`).
  - Bảng `notification_deliveries`: lưu trạng thái gửi của từng thiết bị (`id`, `campaign_id`, `device_id`, `status`, `attempt_count`, ...), có ràng buộc `UNIQUE(campaign_id, device_id)`.
- **Luồng Fan-out bất đồng bộ**:
  1. API `POST /campaigns` chỉ lưu 1 bản ghi `campaigns`, đẩy 1 `fanout_campaign_job` vào Redis rồi trả `202` ngay (không duyệt danh sách thiết bị trong request của API).
  2. `fanout_campaign_job` truy vấn các thiết bị `is_active = 1`, tạo các bản ghi `notification_deliveries` và đẩy từng `process_delivery(delivery_id)` vào hàng đợi.
- **Lợi ích chống lỗi**: Cô lập hoàn toàn lỗi giữa từng người nhận. Người A bị retry 5s/10s hay bị `UnregisteredError` không ảnh hưởng tới người B. Ở phía Android, `tag = delivery_id` (hoặc `campaign_id`) vẫn chống trùng hiệu quả.

#### Cơ chế B — Gửi theo lô bằng `send_each_for_multicast` & Chỉ Retry phần lỗi (Cho hàng nghìn người)
- Thay vì gọi `messaging.send()` từng người, gom thành từng lô tối đa **500 thiết bị** và gọi `messaging.send_each_for_multicast()` của Firebase Admin SDK.
- **Xử lý kết quả từng phần (Partial Failure Handling)**:
  - Kết quả trả về là mảng `responses` tương ứng 1-1 với danh sách 500 token đầu vào.
  - Các vị trí `resp.success == True` → cập nhật `ACCEPTED_BY_FCM`.
  - Các vị trí lỗi vĩnh viễn (`UnregisteredError`) → cập nhật `FAILED (PERMANENT_ERROR)` và đặt `is_active = 0` cho đúng các thiết bị đó.
  - **Quan trọng nhất**: Chỉ lọc ra các `device_id` bị lỗi tạm thời (`UnavailableError`, `InternalError`) để tạo job retry cho **riêng nhóm bị lỗi tạm thời đó**, tuyệt đối không retry lại các thiết bị đã gửi thành công.

#### Cơ chế C — Sử dụng FCM Topics (Cho thông báo quảng bá giống nhau tới toàn bộ người dùng)
- Nếu nội dung gửi cho mọi người là giống hệt nhau (ví dụ: thông báo bảo trì, tin tức chung):
  - Phía Android App đăng ký nhận theo chủ đề: `FirebaseMessaging.getInstance().subscribeToTopic("general_announcements")`.
  - Phía Backend chỉ cần chạy **1 job duy nhất** gửi tới `topic="general_announcements"` thay vì gửi theo `token`.
  - Hạ tầng Google FCM sẽ tự động fan-out tới hàng chục nghìn thiết bị mà Server không tốn tài nguyên lặp qua từng người.

#### Cơ chế D — Tối ưu Hàng đợi, Lịch Retry & Cơ sở dữ liệu khi tải cao
1. **Tách hàng đợi theo độ ưu tiên (Priority Queues)**:
   - Tạo 2 queue riêng: `notifi_high` (dành cho thông báo 1 người cần nhận ngay) và `notifi_bulk` (dành cho gửi hàng loạt). Cấu hình Worker: `rq worker notifi_high notifi_bulk --with-scheduler` để Worker luôn ưu tiên xử lý hết `notifi_high` trước.
2. **Exponential Backoff kèm Jitter & Tôn trọng `Retry-After`**:
   - Thay vì lịch cố định `[5, 10]` giây (chỉ dùng cho demo), cộng thêm độ trễ ngẫu nhiên (*Jitter*, ví dụ `interval + random(1..5)s`) để các job không thức dậy cùng một mili-giây.
   - Khi FCM trả header `Retry-After: <seconds>`, dùng `queue.enqueue_in(timedelta(seconds=retry_after), ...)` thay vì retry ngắn hoặc hủy ngay.
3. **Chuyển từ SQLite sang PostgreSQL (hoặc Gom Batch Write)**:
   - Khi cần chạy nhiều Worker song song (`docker compose up --scale worker=4`), chuyển DB sang **PostgreSQL** để tận dụng cơ chế khóa mức dòng (`Row-level locking`) thay vì khóa toàn file như SQLite. Nếu vẫn dùng SQLite, phải gom kết quả của cả lô 500 thiết bị vào **1 câu `executemany` trong 1 transaction ngắn duy nhất**.

---

## 11. Hoàn thiện 3 vấn đề còn thiếu ở quy mô ~1.000 (`002-notifi-1k-completion`)

Dựa trên nền tảng `Scale Foundation` (PostgreSQL 16 + Connection Pool, Redis AOF + Priority Queues `notifi:high | notifi:default | notifi:bulk`, Exponential Backoff + Jitter, Sweeper), hệ thống đã triển khai hoàn chỉnh 3 mảnh còn thiếu:

### 11.1. Idempotency-Key (TTL 24h) & Multi-Producer API Key (`AUTH_MODE=on|off`)
- **Bảng dữ liệu**: `api_clients` (lưu `key_hash` SHA-256 và `allowed_priorities` dạng JSON array) và `idempotency_keys` (`PRIMARY KEY (service_id, endpoint, idem_key)` kèm `expires_at`).
- **Xác thực (`server/app/auth.py`)**:
  - Khi `AUTH_MODE=off` (mặc định LAN demo): bỏ qua kiểm tra key và gán `source_service='anonymous'`.
  - Khi `AUTH_MODE=on`: yêu cầu header `X-API-Key` hợp lệ (thiếu/sai/bị tắt → `401`), đồng thời kiểm tra `priority` có thuộc `allowed_priorities` hay không (không đủ quyền → `403`).
  - Tạo hoặc xoay key qua CLI `scripts/create_api_client.py`.
- **Chống gửi trùng (`server/app/idempotency.py`)**:
  - Áp dụng cho cả `POST /notifications` và `POST /campaigns` qua header `Idempotency-Key` (≤ 128 ký tự).
  - Băm payload chuẩn hóa bằng SHA-256 (`request_hash`). Gửi trùng key + cùng payload trong 24h trả lại đúng bản ghi cũ (`202`, không enqueue job mới); trùng key + khác payload trả `409 Conflict`; key hết hạn TTL sẽ được xóa và cho phép tạo mới.

### 11.2. Campaign Batch 1K (`messaging.send_each`) & FCM Topic
- **API (`server/app/routers/campaigns.py`)**: `POST /campaigns` (`202`), `GET /campaigns`, `GET /campaigns/{id}` (kèm `counts` theo trạng thái và `event_counts` theo phễu sự kiện), và `POST /campaigns/{id}/cancel`.
- **Hỗ trợ 3 kiểu mục tiêu**:
  - `topic`: gửi đúng 1 lệnh `messaging.send(Message(topic=...))` qua `send_fcm_topic()` (Android tự động subscribe topic mặc định `notifi_all` khi khởi động).
  - `devices` (≤ `CAMPAIGN_MAX_TARGETS=1000`, tự khử trùng UUID) và `all_active` (≤ `1000`, vượt ngưỡng trả `422` gợi ý dùng `topic`).
- **Fan-out an toàn (`fanout_campaign` trong `server/app/worker.py`)**:
  - Chia lô tối đa `CAMPAIGN_BATCH_SIZE=500` thiết bị; chèn `notifications` (`CREATED → QUEUED → PROCESSING` qua `transition()`) trong transaction ngắn rồi **đóng transaction trước khi gọi** `send_fcm_batch()` (`firebase_admin.messaging.send_each()`).
  - Xử lý kết quả từng phần (Partial Success): thành công → `ACCEPTED_BY_FCM`; `UnregisteredError` → `FAILED (PERMANENT_ERROR, error_source='DEVICE')` + tắt `devices.is_active = false` riêng thiết bị hỏng; lỗi tạm thời / `RATE_LIMITED` → `RETRY_WAIT` và gọi `schedule_retry_notification()` ngoài transaction.
  - Có nhịp nghỉ `BATCH_STAGGER_SEC` giữa các lô và kiểm tra `campaigns.status == 'CANCELLED'` trước mỗi lô để dừng fan-out ngay khi hủy.

### 11.3. Event Tracking khép kín vòng đời (Server + Android + Sweeper)
- **Backend (`server/app/routers/events.py`)**:
  - `POST /events` nhận batch `1..50` sự kiện (`0` → `422`, `> 50` → `413`), kiểm tra quyền sở hữu `notification_id` thuộc `device_id` và chưa xóa mềm (sai → `rejected` với `FOREIGN_NOTIFICATION`), ghi append-only vào `notification_events` với `ON CONFLICT (notification_id, device_id, event_type) DO NOTHING` (khử trùng 100% ở DB).
  - `GET /notifications/{id}/events` trả về trình tự sự kiện để Web Console vẽ phễu ngay dưới timeline các lần thử.
- **Android (`EventQueue.kt`, `EventUploadWorker.kt`, `NotificationDismissReceiver.kt`)**:
  - Lưu bền hàng đợi JSON cục bộ trong `filesDir` (khử trùng cục bộ theo `(notificationId, deviceId, eventType)`), bắt đủ 5 mốc `DELIVERED` (`NotifiMessagingService`), `DISPLAYED` / `DISPLAY_BLOCKED` (`PERMISSION_DENIED` / `CHANNEL_BLOCKED` trong `NotificationHelper`), `OPENED` (`MainActivity`), `DISMISSED` (`NotificationDismissReceiver`).
  - `EventUploadWorker` (WorkManager) đồng bộ lô ≤ 50 kèm random jitter `1–5s` cho `DELIVERED`/`DISPLAYED`/`DISPLAY_BLOCKED` để tránh dội tải khi 1.000 máy cùng nhận push, và chạy ngay (`ExistingWorkPolicy.REPLACE`) khi có `OPENED`/`DISMISSED`.
- **Sweeper (`server/app/sweeper.py`)**: bổ sung dọn `idempotency_keys` hết `expires_at` và `notification_events` quá `RETENTION_DAYS` theo lô (đồng thời dọn khóa ngoại `notification_events` trước khi xóa `notifications` cũ).

### 11.4. Hàng đợi lỗi (Dead-Letter Queue — `dead_letters`) & Gửi thử lại (Replay)
- **Tự động lưu DLQ (`server/app/dlq.py`, `server/app/state.py`)**: mọi thông báo chuyển sang `FAILED` sau khi hết 3 lần retry (`RETRIES_EXHAUSTED`), hết lượt `RATE_LIMITED`, `ENQUEUE_FAILED`, `JOB_LOST`, `PERMANENT_ERROR` hoặc `UNRECOGNIZED_ERROR` (trừ `CANCELLED`) đều được tự động ghi nhận vào bảng `dead_letters` (`status='PENDING'`) mà vẫn giữ trạng thái `FAILED` của bản ghi gốc bất biến.
- **API gửi thử lại & quản trị DLQ**:
  - `POST /notifications/{id}/retry` (`202 Accepted`, hỗ trợ `Idempotency-Key`): tạo một bản ghi thông báo mới gắn `retried_from_id`, đẩy lại vào Redis (mặc định `mode='NORMAL'`) và cập nhật bản ghi DLQ sang `REPLAYED` (`replay_count += 1`, `last_replayed_notification_id`).
  - `GET /dlq`: danh sách tin lỗi kèm `pending_count` (ẩn các tin đã xóa mềm).
  - `POST /dlq/replay`: gửi lại hàng loạt các tin `PENDING` đủ điều kiện (tự bỏ qua thiết bị `is_active=false` và `PERMANENT_ERROR` trừ khi chỉ định rõ).
  - `POST /dlq/{notification_id}/discard`: đánh dấu bỏ qua (`DISCARDED`) khỏi hàng đợi lỗi.
- **Web Console**: hiển thị nút **Gửi thử lại** ngay trong khung **Diễn biến** cho tin `FAILED` và thẻ **Hàng đợi lỗi (DLQ)** hỗ trợ gửi lại từng tin, gửi lại tất cả hoặc bỏ qua.


