# Phân Tích Hệ Thống Notifi: Hiện Trạng & Các Vấn Đề Khi Mở Rộng

> Tài liệu ghi lại toàn bộ nội dung trao đổi về đánh giá kiến trúc hiện tại của **Notifi** và các bài toán kỹ thuật khi mở rộng quy mô (gửi 1 triệu người dùng, điểm nghẽn cổ chai, event tracking, đa kênh, đa service).

---

## 1. Hệ thống Notifi hiện tại đang có gì & Ưu điểm

Dù đang ở quy mô nhỏ–vừa (chạy trên 1 node Docker), **Notifi** đã hoàn thiện một luồng **end-to-end** (Web Console + FastAPI + SQLite WAL + Redis/RQ + Firebase Admin SDK + Android App) với nhiều điểm kỹ thuật làm rất chặt chẽ:

1. **Quản lý vòng đời thiết bị & Token (`server/app/routers/devices.py`, `DeviceRepository.kt`):**
   - App Android tự sinh `installation_id` bền vững và lấy `fcm_token` để đăng ký qua `POST /devices/register` (`ON CONFLICT(installation_id) DO UPDATE`).
   - Tự đồng bộ lại khi Firebase cấp token mới (`onNewToken` trong `NotifiMessagingService.kt`) và tự kích hoạt lại thiết bị (`is_active = 1`) khi người dùng mở lại app nếu trước đó thiết bị bị vô hiệu hóa.
2. **Máy trạng thái nguyên tử & Kiểm soát bất biến (`server/app/state.py`, `server/app/schema.sql`):**
   - Kiểm soát 7 trạng thái (`CREATED`, `QUEUED`, `PROCESSING`, `RETRY_WAIT`, `ACCEPTED_BY_FCM`, `FAILED`, `UNKNOWN`) qua bảng chuyển hợp lệ `ALLOWED_TRANSITIONS`.
   - Hàm `transition(...)` dùng điều kiện cũ (`status IN (...) AND attempt_count = ?`) kết hợp kiểm tra `cur.rowcount == 1` (Compare-And-Swap) để tránh 2 worker xử lý trùng một job.
   - Các ràng buộc `CHECK` và `FOREIGN KEY` trong `schema.sql` đảm bảo toàn vẹn dữ liệu ngay ở tầng DB (ví dụ `next_retry_at` chỉ có khi ở `RETRY_WAIT`, `error_code`/`error` chỉ có khi `FAILED`).
3. **Kỷ luật giữ Transaction ngắn, không khóa DB khi gọi mạng (`notifications.py`, `worker.py`):**
   - **API:** Mở transaction lưu `CREATED` → đóng transaction → gọi Redis `enqueue_notification` → mở transaction ngắn chuyển `QUEUED`.
   - **Worker:** Mở transaction ngắn chuyển `PROCESSING` và tạo bản ghi `attempts` → đóng transaction → đọc token và gọi `send_fcm_message` (timeout 20s) hoàn toàn bên ngoài khóa ghi SQLite.
4. **Phân loại lỗi FCM & Xử lý tình huống biên (`fcm.py`, `queue.py`, `worker.py`):**
   - Tắt `retry_on_timeout=False` ở Redis client và tách rõ `EnqueueFailedError` (`FAILED`) khỏi `EnqueueTimeoutError` (`UNKNOWN`) để tránh gửi trùng ngầm khi timeout.
   - `classify_fcm_error` tách rõ: lỗi tạm thời (`RETRY_SHORT`), giới hạn tần suất (`RATE_LIMITED`), lỗi vĩnh viễn (`PERMANENT` → tự đặt `is_active = 0` cho thiết bị khi gặp `UnregisteredError`), và lỗi chưa nhận diện (`UNRECOGNIZED`).
   - Chủ động ẩn `fcm_token` (`[redacted]`) qua `sanitize_error_message` trước khi ghi vào DB hoặc log.
5. **Web Console, Android App & Hạ tầng kiểm thử (`server/static/index.html`, `NotificationHelper.kt`, `MainActivity.kt`):**
   - Backend gửi **data-only message** kèm `priority="high"` để đi qua một đường duy nhất `onMessageReceived` cả khi app foreground lẫn background, dùng `stableTag = jobId` để chống hiển thị trùng.
   - Giao diện Web hỗ trợ chọn chế độ demo (`NORMAL`, `FAIL_FIRST_TWO`, `ALWAYS_FAIL`, `RANDOM`), gửi `1–50` tin, tự làm mới mỗi 2 giây và xem timeline từng lần thử (`attempts`).
   - App Android (Jetpack Compose) xin quyền `POST_NOTIFICATIONS` (Android 13+), mở thẳng chi tiết thông báo theo `EXTRA_JOB_ID`, đồng bộ danh sách & lịch sử retry.

---

## 2. Các vấn đề đang tồn tại trong cấu trúc hiện tại

Khi đối chiếu mã nguồn hiện tại với yêu cầu vận hành thực tế hoặc quy mô lớn, có **4 nhóm hạn chế** sau:

### 2.1. Hiệu năng & Khả năng mở rộng (Scalability)
- **Single-writer lock ở SQLite (`server/app/db.py`):** Cả `api` và `worker` ghi chung vào `notifi.db` với `BEGIN IMMEDIATE` (chỉ 1 tiến trình ghi tại một thời điểm). Thêm worker sẽ gây tranh chấp khóa ghi (`database is locked`).
- **Worker đồng bộ tuần tự (`docker-compose.yml`, `fcm.py`):** Chỉ có 1 `rq.worker.SimpleWorker` chạy tuần tự từng job; mỗi lần gọi `messaging.send(...)` cho 1 token (timeout 20s), không dùng async I/O và chưa gửi theo lô (`send_each` / Topics).
- **Lãng phí kết nối Redis (`server/app/queue.py`):** Mỗi lần `enqueue_notification` đều tạo mới 1 kết nối `ping_conn` rồi đóng, mở thêm 1 kết nối `enqueue_conn` để đẩy job rồi `disconnect()` toàn bộ pool, không tái sử dụng connection pool.
- **Unicast 1-1 & Thiếu phân trang:** `NotificationCreateRequest` (`server/app/models.py`) chỉ nhận 1 `device_id`; `GET /notifications` hard-code `LIMIT 50` không có pagination; Web UI poll mỗi 2 giây (`POLL_INTERVAL_MS = 2000` trong `server/static/app.js`).

### 2.2. Độ tin cậy & Phục hồi sự cố (Reliability)
- **Job có thể kẹt vĩnh viễn ở `UNKNOWN` hoặc `PROCESSING`:**
  - Khi enqueue bị timeout, bản ghi ở trạng thái `UNKNOWN`; nếu job chưa vào Redis thì không có cron job/sweeper quét lại để giải cứu.
  - Nếu worker bị kill/OOM/restart giữa lúc đang gọi FCM (`PROCESSING`), bản ghi `attempts` còn `finished_at = NULL` và thông báo bị kẹt ở `PROCESSING` mãi mãi vì chưa có cơ chế timeout recovery.
- **Redis tắt AOF (`docker-compose.yml`):** Redis chạy với `--save 900 1 --appendonly no`. Nếu Redis crash trước mốc snapshot 15 phút, các job `QUEUED` và lịch `RETRY_WAIT` trong RAM Redis sẽ mất sạch, gây lệch trạng thái với DB.
- **Xử lý `RATE_LIMITED` và lịch Retry chưa tối ưu:** `classify_fcm_error` đã trích xuất `retry_after_seconds` từ header `Retry-After`, nhưng `worker.py` chưa dùng giá trị này để dời lịch chạy lại mà đánh `FAILED` luôn. Các lỗi tạm thời retry cố định `(5, 10)` giây, chưa có exponential backoff + jitter.
- **Race nhẹ khi xóa (`server/app/routers/notifications.py`):** `delete_notification` / `delete_all_notifications` xóa DB trước rồi mới gọi `cancel_notification_jobs`. Nếu worker đang chạy dở ngoài transaction thì vẫn có thể đẩy push tới thiết bị dù bản ghi trên server đã bị xóa.

### 2.3. Kiến trúc nghiệp vụ mở rộng
- **Thiếu Event Tracking sau `ACCEPTED_BY_FCM`:** Hệ thống chỉ biết Google đã tiếp nhận yêu cầu, chưa biết máy Android có thực sự nhận được, có hiển thị được hay bị chặn quyền (`hasNotificationPermission` trong `NotificationHelper.kt`), hay người dùng đã bấm/vuốt bỏ.
- **Đơn kênh (Single-channel):** Server gắn cứng `fcm_token` và `send_fcm_message`; toàn bộ tin dùng chung 1 queue FIFO `notifi` (không tách độ ưu tiên). Trên Android, `NotificationHelper.kt` tạo cứng 1 kênh `CHANNEL_ID = "notifi_default"`.
- **Thiếu `idempotency_key`:** Caller gọi trùng `POST /notifications` do timeout mạng sẽ tạo 2 thông báo giống nhau.
- **Thiếu Data Retention / TTL:** Chưa có cơ chế dọn hoặc lưu trữ dữ liệu `notifications` / `attempts` cũ.

### 2.4. Bảo mật & Quan sát hệ thống (Security & Ops)
- **Thiếu AuthN / AuthZ & Rate Limit trên API:** Các endpoint `/devices/*` và `/notifications/*` hiện chưa yêu cầu xác thực (ai biết `device_id` UUID đều đọc/gửi/xóa được); `main.py` nhúng sẵn `WEB_DEVICE_ID` vào HTML (chỉ phù hợp môi trường LAN/demo).
- **Thiếu Metrics:** Chưa có bộ đếm quan sát độ dài hàng đợi, độ trễ xử lý, tỷ lệ thành công/thất bại theo thời gian thực.

---

## 3. Phân tích chi tiết các bài toán khi mở rộng

### 3.1. Bài toán gửi đến 1 triệu (1M) người dùng & 3 vùng nghẽn cổ chai

Khi bắn thông báo tới 1M người, nghẽn không chỉ xảy ra ở bên trong Notification Server mà tạo thành **3 vùng nghẽn nối tiếp nhau**:

1. **Nghẽn BÊN TRONG Notification Server:**
   - Tạo 1M bản ghi và 1M job rời rạc làm nghẽn khóa ghi DB và phình RAM Redis.
   - Worker tuần tự (1 HTTP request/người, ~50–150 ms/lượt) mất khoảng **14–40 giờ** để xử lý hết 1M người, đồng thời làm tắc các thông báo khẩn cấp khác (OTP, bảo mật) nếu đi chung queue.
2. **Nghẽn ĐẦU RA tới nhà cung cấp (FCM / APNs / SMS / Email):**
   - Bắn dồn dập vượt quota gây lỗi `429 Too Many Requests` → job bị đẩy vào vòng lặp retry → dội ngược lại làm nghẽn Worker & Queue (**Retry Storm**).
   - Thực tế thường có 10–30% token chết (đã gỡ app/hết hạn), gây lãng phí lớn băng thông nếu không lọc/dọn định kỳ.
3. **Nghẽn QUAY NGƯỢC LẠI từ 1M thiết bị (Thundering Herd):**
   - Khi 1M máy nhận push cùng lúc, nếu app tự gọi API báo "đã nhận" hoặc chỉ cần 5–10% người dùng (50.000–100.000 người) bấm mở app trong vài chục giây, lưu lượng đột biến sẽ làm quá tải toàn bộ **API chính và Database của ứng dụng**.

**Hướng giải quyết:**
- Tách **Campaign** (1 bản ghi nội dung gốc) khỏi **Delivery** (lượt gửi từng máy).
- Nếu nội dung giống nhau: dùng **FCM Topics** (1 lệnh gọi cho 1M subscriber, Google tự fan-out).
- Nếu cần cá nhân hóa/tracking từng người: dùng **Batch/Chunk Fan-out** (500–1.000 token/job) + `send_each` / HTTP/2 multiplexing + Async Worker.
- Áp dụng **Rate Shaping / Staggered Rollout** (xả theo nhịp đều đặn) để không vượt quota FCM và tránh đánh sập backend chính khi user mở app.

---

### 3.2. Event Tracking (Theo dõi hành vi & trạng thái thực tế)

- **Phễu trạng thái đầy đủ:**
  `CREATED` → `QUEUED` → `ACCEPTED_BY_FCM` (Server) → `DELIVERED` (App nhận ở `onMessageReceived`) → `DISPLAYED` (Gọi `notify()` thành công, không bị chặn quyền) → `CLICKED / OPENED` (Mở app) → `DISMISSED` (Vuốt bỏ qua `deleteIntent`) → `CONVERTED` (Hành động mục tiêu).
- **3 nguyên tắc kỹ thuật ở quy mô lớn:**
  1. **Tránh tự DDoS bằng `DELIVERED` ACK:** Không để 1M app gọi `POST /events` ngay lập tức khi nhận push. Chỉ gửi realtime với event tỷ lệ thấp (`CLICKED`, thường 1–5%); còn `DELIVERED`/`DISPLAYED` dùng **FCM Delivery Data Export (BigQuery)** hoặc gom batch phía client kèm **jitter ngẫu nhiên**.
  2. **Tách luồng ghi (Write Path Separation):** Endpoint nhận event đẩy append-only vào **Kafka / Redis Stream / ClickHouse** thay vì `UPDATE` trực tiếp vào bảng `notifications` chính; dùng job tổng hợp (aggregator) cập nhật số liệu theo phút/chiến dịch.
  3. **Idempotency & Deduplication:** Khử trùng theo `(notification_id, device_id, event_type)` để tránh client retry hoặc FCM giao trùng làm sai lệch thống kê.

---

### 3.3. Tạo nhiều kênh (Multi-channel)

Khái niệm "nhiều kênh" gồm **2 tầng độc lập**:

#### Tầng A: Đa kênh phân phối (Push FCM, APNs iOS, Email, SMS, In-App, Zalo...)
- **Provider / Adapter Pattern:** Tách **Notification Orchestrator** (logic chọn người nhận, lịch gửi, template) khỏi **Channel Adapters** (`FcmAdapter`, `ApnsAdapter`, `EmailAdapter`, `SmsAdapter`, `InAppInbox`). Tách bảng `users` khỏi `user_endpoints` (1 user có nhiều địa chỉ nhận).
- **Cô lập hàng đợi (Queue Isolation):** Tách riêng theo kênh và độ ưu tiên (`queue:otp`, `queue:transactional`, `queue:marketing_push`, `queue:email`) để 1M tin quảng cáo không làm trễ tin OTP.
- **Routing, Fallback & Preference:** Hỗ trợ fallback (ví dụ gửi Push trước, sau 10s chưa `DELIVERED` thì gửi SMS), tôn trọng cài đặt tắt/bật từng kênh của người dùng và giới hạn tần suất chống spam (Frequency Capping).

#### Tầng B: Đa Notification Channel trên Android (Android 8.0+)
- **Định tuyến động qua payload:** Server gửi kèm `channel_id` (ví dụ `orders`, `chat`, `promotions`, `system`) trong FCM `data`; app Android đọc `message.data["channel_id"]` và fallback về `notifi_default` nếu không khớp.
- **Lưu ý đặc thù Android:** Sau khi app đã gọi `createNotificationChannel(...)`, code không thể tự đổi lại `importance`, âm thanh hay rung của `channel_id` đó (chỉ người dùng đổi được trong Settings). Muốn đổi cấu hình mặc định phải phát hành `channel_id` mới và xóa channel cũ.
- **Kiểm tra trạng thái từng kênh:** Cần kiểm tra `channel.importance != IMPORTANCE_NONE` (ngoài quyền tổng thể của app) để biết user có tắt riêng một loại thông báo hay không.

---

### 3.4. Đa service (Multi-service)

Chia làm **2 góc nhìn**:

#### Góc nhìn 1: Nhiều service nghiệp vụ gọi vào Notification Server (Multi-Producer)
- **Noisy Neighbor:** `Marketing Service` xả 1M tin làm nghẽn `Auth/OTP Service` → cần priority queue và quota theo từng service gọi vào.
- **Idempotency:** Caller retry khi timeout có thể gây gửi trùng → bắt buộc hỗ trợ `idempotency_key` / `(source_service, event_id)`.
- **Template tập trung & Đa ngôn ngữ:** Service gọi vào chỉ gửi `template_id` + `variables`, Notification Server tự render nội dung theo kênh và ngôn ngữ.
- **Service AuthN/AuthZ:** Phân quyền service nào được gửi loại thông báo nào qua API Key / JWT / mTLS.

#### Góc nhìn 2: Tách nội bộ Notification Server thành nhiều Microservice
Kiến trúc hiện tại của **Notifi** mới tách container (`api` + `worker`) nhưng dùng chung mã nguồn và chung DB SQLite (*Modular Monolith / Shared-DB*). Khi tách thành các microservice độc lập (DB riêng), sẽ phát sinh:
1. **Mất Transaction ACID cục bộ & Lỗi Dual Write:** Worker không được sửa thẳng DB của `Device Service` khi gặp `UnregisteredError`; ghi DB xong mà đẩy event sang broker bị lỗi sẽ gây lệch dữ liệu → cần **Transactional Outbox Pattern** hoặc **CDC**.
2. **Độ trễ mạng & Lỗi dây chuyền (Cascading Failure):** Phải gọi mạng sang `Device Service`, `Preference Service`, `Template Service` → cần Cache (Redis), Timeout chặt, Circuit Breaker hoặc đóng gói **Fat Event**.
3. **Nhất quán cuối cùng (Eventual Consistency):** User vừa tắt thông báo hoặc đổi token nhưng các job đã vào queue trước đó vài giây vẫn giữ dữ liệu cũ.
4. **Khó debug & Truy vết:** Cần gắn xuyên suốt `trace_id` / `correlation_id` (OpenTelemetry), centralized logging và **Dead Letter Queue (DLQ)** ở từng chặng.
5. **Chi phí vận hành & Tương thích schema:** Quản lý version contract (JSON Schema / Protobuf / Avro) và CI/CD độc lập cho từng service.

---

## 4. Tóm tắt chiến lược: Sửa kiến trúc vs. Thêm Server vs. Tách Service

| Biện pháp | Tác dụng thật sự | Ghi chú quan trọng |
| :--- | :--- | :--- |
| **Sửa thiết kế / thuật toán** | Quyết định hệ thống **có chạy nổi quy mô 1M hay không** | Đổi SQLite sang PostgreSQL, dùng Batch/Topics, Async Worker, Priority Queue, Rate Limiter, Backoff + Jitter. |
| **Thêm Server (Scale ngang)** | **Tăng công suất / tốc độ xử lý** (nhiều worker/API chạy song song) | Vô tác dụng (hoặc nghẽn hơn) nếu các server vẫn tranh 1 khóa ghi SQLite hoặc bắn vượt quota gây 429 & Thundering Herd. |
| **Tách Service (Microservices)** | **Cô lập rủi ro & scale lệch phần tải nặng** (ví dụ tách `Tracking` khỏi `OTP`, tách `Push`/`Email`/`SMS`) | Bản thân việc tách service *không làm nhanh hơn*; chỉ nên tách khi tải hoặc vòng đời các mảng khác hẳn nhau. |

**Lộ trình hợp lý nếu nâng cấp từ Notifi hiện tại:**
1. **Bước 1 (Tối ưu trong 1 codebase):** Chuyển SQLite sang PostgreSQL + connection pool Redis + bật Redis AOF + Async Worker + gửi Batch/Topics + Priority Queue + Rate Limiter + Sweeper xử lý job kẹt `UNKNOWN`/`PROCESSING`.
2. **Bước 2 (Scale ngang):** Nhân bản số container `api` và `worker` theo tải thực tế.
3. **Bước 3 (Tách Service khi cần):** Tách riêng `Event Tracking Ingestion`, `Campaign Fan-out` và từng `Channel Worker` (`Push`, `Email`, `SMS`).
