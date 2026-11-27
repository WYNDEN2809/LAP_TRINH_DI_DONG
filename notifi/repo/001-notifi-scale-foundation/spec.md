# Feature Specification: Nền tảng mở rộng cho Notifi (Scale Foundation)

**Feature Branch**: `001-notifi-scale-foundation`

**Created**: 2026-11-18

**Status**: Draft

**Input**: User description: "Sửa project hiện tại theo `docs/phan-tich-van-de-va-mo-rong.md` — xử lý 4 nhóm hạn chế (hiệu năng, độ tin cậy, kiến trúc nghiệp vụ, bảo mật/observability) và chuẩn bị lộ trình Bước 1 → Bước 3 (tối ưu 1 codebase → scale ngang → tách service)."

**Bối cảnh**: Spec này **không mở rộng phạm vi sản phẩm demo** (D01–D04 vẫn phải chạy nguyên vẹn); nó ghi nhận các yêu cầu cần thiết để Notifi đi từ "1 node demo" sang "dịch vụ thông báo dùng được ở quy mô thực", theo đúng lộ trình 3 bước đã phân tích. Đối chiếu mã nguồn: `server/app/{db,queue,worker,fcm,state,config,main}.py`, `server/app/routers/*`, `server/app/schema.sql`, `docker-compose.yml`, `android/.../fcm/*.kt`.

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Nhiều worker/API chạy song song không giẫm khóa ghi (Priority: P1)

Người vận hành hệ thống cần nhân bản container `api` và `worker` theo tải (scale ngang) mà không gặp lỗi `database is locked`, không mất job, không xử lý trùng một thông báo.

Hôm nay, cả `api` và `worker` ghi vào cùng file `notifi.db` qua `BEGIN IMMEDIATE` (SQLite chỉ cho 1 writer). Chiều ghi đơn trị này chặn toàn bộ khả năng scale — theo phân tích mục 4, "thêm server vô tác dụng nếu vẫn tranh 1 khóa ghi".

**Why this priority**: Là điều kiện tiên quyết cho mọi bước sau (Bước 2 scale ngang chỉ có nghĩa khi ghi DB không còn là điểm nghẽn đơn trị). Không có US1 thì các US khác chỉ tối ưu cục bộ trên 1 node.

**Independent Test**: Dựng 3 worker + 2 API cùng trỏ một DB; nạp 5.000 thông báo; không xuất hiện lỗi `database is locked`, mỗi thông báo được xử lý đúng 1 lần, khớp trạng thái cuối với DB.

**Acceptance Scenarios**:

1. **Given** DB chuyển sang PostgreSQL và các kết nối dùng pool, **When** 3 worker cùng dequeue job trong 1 giây, **Then** mỗi job chỉ có 1 worker chuyển được sang `PROCESSING` (Compare-And-Swap vẫn đúng) và không worker nào báo lỗi khóa.
2. **Given** API nhận 200 req/s tạo thông báo trong 60 giây, **When** đo p99 latency tạo thông báo, **Then** p99 < 300 ms và không request nào trả 5xx vì DB.
3. **Given** dữ liệu hiện có (`server/data/notifi.db`), **When** chạy lệnh migration, **Then** toàn bộ `devices`, `notifications`, `attempts` được chuyển nguyên vẹn, ràng buộc `CHECK`/`FOREIGN KEY` được thay bằng `CHECK`/`FK` tương đương trên PostgreSQL.

---

### User Story 2 - Job không bao giờ kẹt vĩnh viễn; retry có backoff & tôn trọng Rate Limit (Priority: P2)

Người dùng và người vận hành cần tin rằng mỗi thông báo luôn đi tới một trạng thái cuối (`ACCEPTED_BY_FCM` / `FAILED`) trong thời gian hữu hạn, kể cả khi Redis mất dữ liệu, worker bị kill, hay FCM trả 429.

**Why this priority**: Hôm nay job có thể kẹt mãi ở `PROCESSING`/`UNKNOWN`; Redis tắt AOF làm mất job `QUEUED`/`RETRY_WAIT`; `retry_after_seconds` bị bỏ qua; backoff là `(5, 10)` cố định, không jitter.

**Independent Test**: Mô phỏng các tình huống lỗi (kill worker giữa attempt, xóa queue Redis, FCM trả 429 kèm `Retry-After`) và xác nhận mọi thông báo đạt trạng thái cuối trong ngân sách thời gian đã cam kết.

**Acceptance Scenarios**:

1. **Given** worker bị kill khi thông báo đang `PROCESSING` và `attempts.finished_at IS NULL`, **When** sweeper chạy (chu kỳ ≤ 60 giây), **Then** thông báo được đưa về `RETRY_WAIT` (hoặc `FAILED` nếu hết lượt) và có ghi chú lỗi phù hợp, không mất attempt.
2. **Given** thông báo ở `UNKNOWN` quá `UNKNOWN_RECOVERY_SEC`, **When** sweeper chạy, **Then** thông báo được kiểm tra RQ: nếu job còn trong Redis thì đưa về `QUEUED`; nếu không còn thì enqueue lại hoặc `FAILED` với mã rõ ràng.
3. **Given** Redis khởi động lại, **When** container khởi động lại, **Then** AOF được bật và các job đã enqueue trước đó vẫn còn trong queue.
4. **Given** FCM trả `RATE_LIMITED` kèm `Retry-After: 30`, **When** worker xử lý lỗi, **Then** thông báo chuyển `RETRY_WAIT` với `next_retry_at ≈ now + 30s` (không `FAILED` ngay), trừ khi đã hết lượt.
5. **Given** lỗi tạm thời liên tiếp, **When** tính lịch thử lại, **Then** delay theo exponential backoff + jitter (bị chặn bởi cấu hình max delay) và có giới hạn số lần.
6. **Given** người dùng xóa thông báo trong khi worker đang gọi FCM, **When** lệnh xóa hoàn tất, **Then** không còn push nào tới thiết bị cho thông báo đó sau thời điểm xóa trả về (hoặc push đó bị chặn bởi kiểm tra trạng thái ngay trước khi gửi).

---

### User Story 3 - Gửi theo lô / Topics cho campaign lớn, có phân trang & priority queue (Priority: P3)

Người tạo chiến dịch cần gửi một nội dung tới hàng trăm nghìn → 1 triệu thiết bị trong thời gian chấp nhận được, mà không làm tắc tin khẩn cấp (OTP, bảo mật) và không đánh sập backend khi người dùng mở app ồ ạt.

**Why this priority**: Là mục tiêu của "Bước 1 tối ưu" trong phân tích nhưng phụ thuộc US1 (DB) và US2 (delivery tin cậy) để có nền đúng.

**Independent Test**: Nạp 100.000 delivery giả (mock FCM) và xác nhận: thời gian hoàn tất, throughput, tin priority cao không bị trễ quá ngưỡng, và Web Console phân trang được.

**Acceptance Scenarios**:

1. **Given** tải 100.000 delivery mock, **When** chạy 3 worker, **Then** toàn bộ hoàn tất trong ngân sách thời gian (SC-002) và FCM client dùng HTTP/2 multiplexing (không mở kết nối mới mỗi lần gửi).
2. **Given** một campaign nội dung giống nhau cho toàn bộ subscriber đăng ký Topic, **When** phát sóng, **Then** server chỉ phát 1 lệnh gọi FCM topic thay vì N lệnh unicast.
3. **Given** 1 triệu tin marketing đang xả, **When** OTP được tạo, **Then** OTP vẫn được xử lý trong p95 < 5 giây (priority queue tách khỏi marketing).
4. **Given** 1.000 thông báo của một thiết bị, **When** mở Web Console, **Then** danh sách phân trang bằng cursor (không hard-code `LIMIT 50`), và UI không poll 2 giây liên tục khi dữ liệu không đổi (SSE hoặc tăng giãn poll).

---

### User Story 4 - Đóng phễu trạng thái: biết tin đã DELIVERED / DISPLAYED / CLICKED / DISMISSED (Priority: P4)

Người gửi cần biết ngoài "Google đã nhận" thì máy có thực sự hiển thị và người dùng có bấm/vuốt bỏ hay không, phục vụ báo cáo chiến dịch.

**Why this priority**: Giá trị nghiệp vụ cao nhưng phụ thuộc US1/US2 về luồng ghi ổn định; cũng là mảng cần tách service riêng khi tải lớn.

**Independent Test**: Gửi một thông báo, tương tác trên Android; xác nhận sự kiện `DELIVERED`, `DISPLAYED`, `OPENED`, `DISMISSED` xuất hiện đúng thứ tự, được khử trùng, và không làm chậm endpoint chính.

**Acceptance Scenarios**:

1. **Given** app nhận data message ở foreground/background, **When** notification hiển thị thành công, **Then** app ghi nhận `DELIVERED` → `DISPLAYED`; nếu quyền bị chặn thì chỉ ghi `DELIVERED` kèm lý do.
2. **Given** người dùng vuốt bỏ qua, **When** `deleteIntent` chạy, **Then** `DISMISSED` được ghi nhận.
3. **Given** cùng sự kiện bị gửi lại (retry mạng, FCM giao trùng), **When** server nhận, **Then** thống kê không bị đếm 2 lần theo khóa `(delivery_id, event_type, occurred_at bucket)`.
4. **Given** 1.000 thiết bị nhận push cùng lúc, **When** app ACK, **Then** các ACK được gom theo batch + jitter (không mỗi máy gọi ngay), và server nhận bằng đường ghi append-only tách khảng chính.

---

### User Story 5 - Đa kênh: tầng phân phối (Adapter) + kênh Android theo payload (Priority: P5)

Đội sản phẩm cần thêm kênh mới (Email/SMS/InApp sau này) mà không đụng logic nghiệp vụ, đồng thời phân loại thông báo trên máy Android (orders/chat/promotions/system) với cài đặt từng loại.

**Why this priority**: Là nền tảng cho mục tiêu mở rộng, có thể làm sau khi lõi ổn định.

**Independent Test**: Đăng ký một `EmailAdapter` giả trong test; gửi thông báo `channel=email`; xác nhận orchestrator chọn adapter, không thay đổi phần push. Trên Android, gửi payload có `channel_id=orders` và xác nhận hiển thị vào kênh tương ứng.

**Acceptance Scenarios**:

1. **Given** payload FCM data chứa `channel_id=orders`, **When** app nhận, **Then** hiển thị ở kênh `orders`; nếu `channel_id` không hợp lệ hoặc thiếu, **Then** fallback `notifi_default`.
2. **Given** người dùng đã tắt riêng kênh `promotions` (importance = NONE), **When** tin promotions tới, **Then** app ghi nhận `DISPLAYED` không xảy ra và lý do `CHANNEL_BLOCKED`.
3. **Given** thêm một adapter kênh mới, **When** hệ thống khởi động, **Then** orchestrator chọn adapter theo cấu hình kênh mà không sửa router `/notifications`.
4. **Given** nhiều service nghiệp vụ cùng gọi vào, **When** phân luồng, **Then** mỗi kênh/độ ưu tiên có queue riêng (`queue:otp`, `queue:transactional`, `queue:marketing`, `queue:email`).

---

### User Story 6 - API có xác thực, idempotency, rate limit và metrics (Priority: P6)

Người vận hành bảo mật cần kiểm soát ai được gọi API, chống gửi trùng khi caller retry, bảo vệ khỏi lạm dụng, và quan sát sức khỏe hệ thống theo thời gian thực.

**Independent Test**: Gọi API không có key ⇒ 401; gọi cùng `Idempotency-Key` 2 lần ⇒ chỉ tạo 1 thông báo; vượt quota ⇒ 429; dashboard metrics hiển thị độ dài queue, tỷ lệ lỗi.

**Acceptance Scenarios**:

1. **Given** caller không gửi API key hợp lệ, **When** gọi `/devices/*` hoặc `/notifications/*`, **Then** trả 401; key sai quyền (service A gọi loại tin của service B) thì 403.
2. **Given** caller gửi trùng `POST /notifications` với cùng `Idempotency-Key` trong 24h, **When** nhận request thứ 2, **Then** trả lại đúng thông báo đã tạo (không tạo mới).
3. **Given** một caller vượt hạn mức đã cấu hình, **When** tiếp tục gọi, **Then** trả 429 kèm `Retry-After` và bộ đếm rate-limit-rejected tăng.
4. **Given** hệ thống đang chạy, **When** truy cập endpoint metrics, **Then** có số đo: độ dài queue theo kênh, tốc độ xử lý, tỷ lệ thành công/thất bại/lỗi theo `error_source`, tuổi job lâu nhất ở `RETRY_WAIT`/`UNKNOWN`.
5. **Given** dữ liệu cũ vượt TTL, **When** job retention chạy, **Then** `notifications`/`attempts` quá hạn được xóa/archived theo chính sách cấu hình, không ảnh hưởng truy vấn hiện tại.
6. **Given** `WEB_DEVICE_ID` nhúng trong HTML, **When** triển khai ngoài LAN demo, **Then** không còn lộ định danh qua HTML công khai; Web Console lấy theo cấu hình server-side hoặc gắn session.

---

### Edge Cases

- Đổi DB sang PostgreSQL khi `api` và `worker` đang chạy dở (cutover) — cần cửa sổ dừng ngắn hoặc dual-write tạm thời; `server/data/notifi.db` phải được giữ nguyên làm snapshot.
- Redis bị mất toàn bộ AOF và DB ghi nhận `QUEUED` — sweeper phải enqueue lại thay vì kẹt.
- Worker bị OOM khi đang batch gửi 1.000 token — attempt chỉ được ghi khi cả batch kết thúc hay từng phần; kết quả từng token phải phản ánh đúng (partial success).
- Thiết bị bị `UnregisteredError` giữa campaign → tự set `is_active = 0`, nhưng thông báo đang thuộc batch đó không được bị đánh `FAILED` sai (lỗi thiết bị ≠ lỗi hệ thống) — phải có `error_source = DEVICE`.
- Caller gửi `Idempotency-Key` nhưng payload khác → 409 Conflict.
- Client gửi event `DELIVERED` không thuộc thông báo của device đang xác thực → 403.
- Topic campaign khi user vừa unsubscribe → hành vi phụ thuộc FCM; server chỉ ghi nhận theo `ACCEPTED_BY_FCM`.
- App Android đổi `channel_id` khi kênh cũ đã tồn tại → không thể đổi importance/sound; phải phát hành kênh mới + xóa kênh cũ (migration versioned `notifi_default_v2`).
- Timezone của `next_retry_at` và sweeper khi container chạy UTC khác host — phải giữ chuẩn UTC ISO-8601 hiện có.

---

## Requirements *(mandatory)*

### Functional Requirements

**Nhóm 1 — Hiệu năng & khả năng mở rộng (US1, US3)**

- **FR-001**: Hệ thống MUST cho phép ≥ 2 tiến trình `api` và ≥ 3 `worker` ghi đồng thời vào DB mà không gặp lỗi khóa đơn trị (thay SQLite single-writer bằng DB hỗ trợ concurrent writers, PostgreSQL).
- **FR-002**: Hệ thống MUST cung cấp script migration tự động và tái lập được từ schema SQLite hiện tại sang schema mới, giữ nguyên toàn bộ ràng buộc `CHECK`/`FOREIGN KEY` (ví dụ `next_retry_at` chỉ có khi `RETRY_WAIT`).
- **FR-003**: Client Redis MUST dùng connection pool dùng chung, KHÔNG tạo/đóng kết nối mới cho mỗi lần enqueue.
- **FR-004**: Redis MUST bật AOF (`appendonly yes`, `appendfsync everysec`) và có chính sách persistence phù hợp để job `QUEUED`/`RETRY_WAIT` không mất khi restart.
- **FR-005**: Worker MUST hỗ trợ xử lý song song (concurrency > 1 hoặc async worker) và gửi FCM theo lô (multicast/batch ≤ 500–1.000 token/lần) với HTTP/2 multiplexing.
- **FR-006**: Hệ thống MUST hỗ trợ gửi campaign theo Topic (broadcast nội dung chung) bên cạnh unicast và batch.
- **FR-007**: Hệ thống MUST có ≥ 2 mức ưu tiên queue (ít nhất: `high` cho OTP/transactional, `default`, `bulk` cho marketing) để tin ưu tiên cao luôn được xử lý khi có tải bulk.
- **FR-008**: `GET /notifications` MUST hỗ trợ phân trang cursor (`limit` + `cursor`/`before`) với kích thước trang cấu hình được; bỏ hard-code `LIMIT 50`.
- **FR-009**: Web Console MUST giảm polling (chuyển sang Server-Sent Events hoặc poll có backoff) để không tạo tải cố định.
- **FR-010**: API tạo thông báo MUST hỗ trợ nhận danh sách nhiều `device_id` hoặc một target (topic/segment) thay vì chỉ 1 thiết bị — nhưng giữ endpoint unicast hiện có để không phá vỡ client (backward compatible).

**Nhóm 2 — Độ tin cậy & phục hồi (US2)**

- **FR-011**: Hệ thống MUST có sweeper định kỳ (≤ 60 giây) phát hiện thông báo kẹt ở `PROCESSING` quá ngưỡng và chuyển `RETRY_WAIT`/`FAILED` theo số lần thử còn lại.
- **FR-012**: Sweeper MUST xử lý thông báo `UNKNOWN` quá ngưỡng: kiểm tra job còn trong Redis; nếu mất thì enqueue lại (job id vẫn CAS bảo vệ) hoặc `FAILED` với mã `JOB_LOST`.
- **FR-013**: Lịch retry MUST dùng exponential backoff + jitter với cấu hình (base, max, max attempts) thay vì cố định `(5, 10)`; giá trị mặc định phải giữ được hành vi demo `FAIL_FIRST_TWO` (3 lần) trừ khi cấu hình khác.
- **FR-014**: Khi gặp `RATE_LIMITED` có `Retry-After`, worker MUST dời lịch tới đúng thời điểm đó (trong giới hạn max backoff), chỉ `FAILED` khi hết lượt.
- **FR-015**: Thứ tự xóa thông báo MUST loại trừ race: worker MUST kiểm tra trạng thái còn tồn tại ngay trước khi caller thực sự gửi push (hoặc đánh dấu tombstone) để không gửi cho bản ghi đã xóa.
- **FR-016**: Trạng thái nghiệp vụ trong DB vẫn là nguồn sự thật; trạng thái RQ phải được xem như cache và có đối soát.

**Nhóm 3 — Kiến trúc nghiệp vụ (US4, US5)**

- **FR-017**: Hệ thống MUST hỗ trợ ghi nhận sự kiện vòng đời `DELIVERED`, `DISPLAYED`, `OPENED`, `DISMISSED`, `CONVERTED` (và lý do không hiển thị: `PERMISSION_DENIED`, `CHANNEL_BLOCKED`) gắn với thông báo/thiết bị.
- **FR-018**: Endpoint nhận sự kiện MUST khử trùng theo `(notification_id, device_id, event_type, dedup bucket)` và ghi append-only; việc tổng hợp thống kê phải tách khỏi bảng chính.
- **FR-019**: App Android MUST gửi sự kiện theo cơ chế gom batch + jitter; chỉ sự kiện tần suất thấp (`OPENED`, `DISMISSED`/`CONVERTED`) được gửi realtime.
- **FR-020**: Server MUST hỗ trợ `channel_id` trong payload; Android MUST định tuyến theo `channel_id` (fallback mặc định), tạo kênh theo danh mục cố định và xử lý việc không thể đổi cấu hình kênh đã tồn tại.
- **FR-021**: Hệ thống MUST tách tầng **orchestrator** (quyết định người nhận, lịch gửi, template) khỏi **channel adapter** (push/email/sms/inapp), để thêm kênh mới không sửa router.
- **FR-022**: Hệ thống MUST tách queue theo kênh và mức ưu tiên; worker chọn queue theo cấu hình kênh.
- **FR-023**: Hệ thống MUST hỗ trợ cấu hình preference (bật/tắt theo kênh và danh mục) và frequency capping ở mức tối thiểu (mỗi device/loại trong cửa sổ thời gian).
- **FR-024**: Hệ thống MUST hỗ trợ `idempotency_key` trên `POST /notifications`, lưu 24 giờ, trả lại bản ghi đã tạo khi trùng; payload khác mà trùng key ⇒ `409`.
- **FR-025**: Hệ thống MUST có chính sách retention cấu hình được (ví dụ `notifications`/`attempts`/events có TTL) và job dọn định kỳ.

**Nhóm 4 — Bảo mật & observability (US6)**

- **FR-026**: Mọi endpoint nghiệp vụ MUST yêu cầu xác thực service-to-service (API key/JWT). Demo LAN có thể chuyển đường bỏ qua qua biến môi trường tường minh (`AUTH_MODE=off`), mặc định là `on`.
- **FR-027**: Hệ thống MUST phân quyền theo service: mỗi caller được phép gửi danh mục/kênh nhất định.
- **FR-028**: Hệ thống MUST áp rate limit theo caller và theo endpoint (cấu hình được) và trả `429` + `Retry-After`.
- **FR-029**: Hệ thống MUST xuất metrics (Prometheus hoặc tương đương) cho: queue depth/latency, số attempt theo kết quả, lỗi theo `error_source`, job tuổi max, rate-limit rejections.
- **FR-030**: Mọi log/error vẫn MUST ẩn token/secret (giữ `sanitize_error_message`); sự kiện/attempts phải gắn `correlation_id` để truy vết xuyên suốt.
- **FR-031**: Endpoint metrics và admin MUST tách khỏi cổng public dùng cho thiết bị.

### Key Entities *(dữ liệu)*

- **Device**: giữ nguyên `installation_id`/`fcm_token`/`is_active`; thêm tham chiếu `user` (tuỳ chọn) để hỗ trợ 1 user nhiều endpoint.
- **Notification (campaign/delivery)**: tách **Campaign** (nội dung gốc: title/body/template/channel/priority/idempotency_key) khỏi **Delivery** (một lượt gửi cho một device; giữ máy trạng thái và `attempts` hiện tại).
- **Delivery Attempt**: giữ nguyên ngữ nghĩa hiện tại; thêm `error_source` giá trị `DEVICE` cho token chết.
- **Notification Event**: `(delivery_id, device_id, event_type, occurred_at, dedup_key, meta)` append-only.
- **Idempotency Key**: `(service_id, key, request_hash, notification_id, expires_at)`.
- **Channel Preference / Frequency Cap**: theo device/channel/category + cửa sổ thời gian.
- **Sweeper Run**: bản ghi lần quét (thời điểm, số job được giải cứu) để quan sát.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Với 3 worker + PostgreSQL, hệ thống xử lý 1.000 thông báo/giây (mock FCM, batch 500) trên phần cứng 4 CPU; zero lỗi `database is locked`/deadlock unhandled.
- **SC-002**: Campaign 100.000 delivery mock hoàn tất ≤ 10 phút; campaign 1 triệu delivery mock hoàn tất ≤ 2 giờ (mock), với throughput ổn định.
- **SC-003**: Thông báo priority `high` (OTP) có p95 từ lúc tạo đến `ACCEPTED_BY_FCM` < 5 giây ngay cả khi `bulk` queue đang có 1 triệu job.
- **SC-004**: 100% thông báo đạt trạng thái cuối trong ≤ 15 phút kể từ lần thử cuối, kể cả khi worker bị kill giữa batch hoặc Redis bị restart.
- **SC-005**: Tỷ lệ thông báo bị kẹt > 15 phút giảm từ hiện trạng (chưa đo) xuống 0 trong bài test kịch bản sự cố.
- **SC-006**: Event `DELIVERED`/`DISPLAYED`/`OPENED`/`DISMISSED` ghi nhận ≥ 99% cho thông báo hiển thị thành công trong test thiết bị thật; tỷ lệ trùng sự kiện đã khử = 100%.
- **SC-007**: API tạo thông báo p99 < 300 ms ở 200 req/s (SC-001 setup).
- **SC-008**: Có ít nhất 1 dashboard/truy vấn metrics trả lời được trong ≤ 1 phút: "hàng đợi còn bao nhiêu, job cũ nhất bao lâu, tỷ lệ lỗi theo nguồn là bao nhiêu".
- **SC-009**: 100% request không có credential hợp lệ bị 401/403 (test tự động); gửi trùng idempotency key không tạo bản ghi thứ 2 (test tự động).
- **SC-010**: Demo D01–D04 vẫn chạy đúng như mô tả trong `repo/Notifi_Ke_hoach_thuc_hien.md` sau mọi thay đổi.

## Assumptions

- PostgreSQL (≥ 15) và Redis (≥ 7) sẵn có trên máy dev/test; có Docker Compose để dựng cả hai cục bộ.
- Backend giữ Python/FastAPI; không chuyển sang ngôn ngữ khác trong phạm vi này.
- Android app vẫn là Kotlin/Compose và vẫn là ứng dụng demo nhận push; các thay đổi Android bám phạm vi trên.
- FCM là kênh đầu tiên; Email/SMS/InApp chỉ cần **adapter + interface** ở giai đoạn này, chưa cần tích hợp nhà cung cấp thật.
- Không triển khai Kafka/ClickHouse trong phạm vi này: đường ghi event dùng PostgreSQL append-only + aggregation job (đủ cho quy mô mục tiêu); broker được ghi nhận như bước tách service sau (Bước 3).
- Microservice hoá thật (DB riêng, Transactional Outbox, CDC) KHÔNG nằm trong feature này — chỉ chuẩn bị ranh giới module để tách về sau.
- Môi trường demo hiện tại (WSL2 + điện thoại thật + Docker 1 node) vẫn phải tiếp tục chạy được để bảo vệ kết quả D01–D04.
