# Notifi hệ thống hoạt động và các cơ chế xử lý

**Ngày đối chiếu mã nguồn:** 23/11/2026.

Notifi là hệ thống gửi push Android có xử lý nền. Web hoặc dịch vụ gửi yêu cầu cho FastAPI; backend lưu công việc và đưa ID vào Redis/RQ; worker lấy công việc để gọi Firebase Cloud Messaging. Database giữ trạng thái, lịch sử thử và sự kiện do app gửi về để người sử dụng biết quá trình gửi đã đi đến đâu.

Tài liệu giải thích project làm gì, xử lý như thế nào, công nghệ nào tạo nên từng phần và giới hạn hiện có. Phần đầu đủ để hiểu tổng thể; các phần sau phục vụ đọc mã nguồn, chuẩn bị demo và trả lời câu hỏi kỹ thuật.

## 1 Phạm vi và hiện trạng

### 1.1 Chức năng cốt lõi

Người dùng mở app để đăng ký thiết bị, sau đó nhập tiêu đề và nội dung trên web. Thông báo được xử lý bất đồng bộ. Web/app cho phép tra cứu trạng thái và timeline các lần thử. Ba chế độ `NORMAL`, `FAIL_FIRST_TWO`, `ALWAYS_FAIL` giúp minh họa gửi thật, lỗi tạm thời và lỗi liên tục.

Ví dụ xuyên suốt: gửi “Có bài tập mới” đến điện thoại demo. Khi dùng `FAIL_FIRST_TWO` với cấu hình ba attempt, worker tạo hai lỗi giả lập trước khi gọi FCM thật ở lần thứ ba.

### 1.2 Phần đã mở rộng trong mã nguồn

| Nhóm | Cơ chế hiện có | Cách hiểu đúng |
|---|---|---|
| Database | PostgreSQL và lớp tương thích SQLite | Compose chọn PostgreSQL; không còn chỉ có ba bảng SQLite |
| Queue | Ba queue ưu tiên và Redis connection pool | Worker mặc định nghe `high`, `default`, `bulk`, rồi queue cũ |
| Retry | Backoff, jitter và nhánh lập lịch riêng | Không còn chỉ một cấu hình cố định 5/10 giây |
| Campaign | Topic, danh sách thiết bị, tất cả thiết bị hoạt động trong giới hạn | Nhánh topic và nhánh gửi theo thiết bị có mức quan sát khác nhau |
| Tracking | Nhận, hiển thị, bị chặn, mở, gạt bỏ | Là sự kiện app báo về, không phải xác nhận người dùng đã đọc |
| Producer | API key và idempotency key | Khả năng có trong code; xác thực đang tắt trong Compose |
| Vận hành | Sweeper, retention, health endpoint | Phục hồi có giới hạn; không phải cơ chế chống mất dữ liệu toàn diện |
| Giao diện | Gửi nhiều request, campaign, xem chi tiết, xóa lịch sử | Nút gửi nhiều thông báo đơn không đồng nghĩa một batch request |

Mô tả 3.1 định hướng phần demo ban đầu. Các câu “không làm campaign”, “chỉ dùng SQLite”, “không có idempotency” trong mô tả không được dùng làm mô tả hiện trạng của source code này.

## 2 Kiến trúc và trách nhiệm từng thành phần

```mermaid
flowchart TB
    Web[Web HTML CSS JavaScript] -->|Tạo và tra cứu| API[FastAPI]
    Producer[Dịch vụ gửi khác] -->|REST API| API
    API <--> DB[(PostgreSQL)]
    API -->|Enqueue ID| Queue[Redis và RQ]
    Queue --> Worker[RQ Worker]
    Worker <--> DB
    Worker -->|Firebase Admin SDK| FCM[Firebase Cloud Messaging]
    FCM -->|Data message| Android[Android Kotlin Compose]
    Android -->|Đăng ký và đọc lịch sử| API
    Android --> Local[Hàng đợi sự kiện trong app]
    Local --> WM[WorkManager]
    WM -->|POST events| API
    Sweeper[Sweeper định kỳ] <--> DB
    Sweeper <--> Queue
```

**Web** là nơi điều khiển demo. JavaScript kiểm tra form, gửi request và tải lại trạng thái khoảng hai giây khi tab hoạt động. Trang web do cùng FastAPI phục vụ; không cần một frontend framework riêng.

**FastAPI** tiếp nhận request, kiểm tra cấu trúc bằng Pydantic, kiểm tra thiết bị và lưu dữ liệu. API không gọi FCM trong luồng tạo thông báo đơn mà enqueue ID cho worker. Nó cũng cung cấp lịch sử, chi tiết và endpoint nhận sự kiện.

**Database** là nguồn trạng thái nghiệp vụ. Một notification có thể thất bại dù task RQ kết thúc bình thường. PostgreSQL được dùng trong Compose; SQLite vẫn được hỗ trợ thông qua lớp truy cập dữ liệu chung.

**Redis** lưu dữ liệu queue và lịch xử lý của RQ. **RQ** đưa lời gọi hàm Python vào queue, phân phối cho worker và thực hiện retry. Redis không thay thế các bảng lịch sử nghiệp vụ.

**Worker** chạy ngoài tiến trình API. Worker đọc nội dung từ DB, ghi attempt, gọi FCM rồi lưu kết quả. Có thể chạy thêm nhiều tiến trình worker; biến `WORKER_CONCURRENCY` trong cấu hình không tự làm Compose tạo nhiều container.

**FCM** là dịch vụ vận chuyển push đến app. Backend dùng Firebase Admin SDK và credential phía server. Project không cần Firestore hoặc Firebase Authentication để thực hiện luồng này.

**Android** nhận data message, kiểm tra quyền/channel, tự tạo system notification và xử lý mở chi tiết. App có luồng gửi sự kiện ngược về backend qua hàng đợi cục bộ và WorkManager.

**Sweeper** là tiến trình riêng quét các bản ghi có dấu hiệu bị kẹt, đối soát một số trường hợp với Redis và dọn dữ liệu cũ.

## 3 Công nghệ được sử dụng và lý do

| Công nghệ | Dùng để làm gì trong project | Vị trí mã nguồn chính |
|---|---|---|
| Kotlin và Jetpack Compose | Hai màn hình danh sách, chi tiết và trạng thái UI | `android/app/src/main/java/com/example/notification_system/ui` |
| Material 3 và ViewModel | Thành phần giao diện, quản lý trạng thái màn hình | `ui/screens`, `ui/NotifiViewModel.kt` |
| Retrofit và Gson | Gọi API, ánh xạ JSON | `network`, `NotifiApplication.kt` |
| DataStore Preferences | Lưu định danh cài đặt và device ID | `data/DevicePrefs.kt` |
| Firebase Messaging SDK | Token, callback nhận data message, đăng ký topic | `fcm/NotifiMessagingService.kt`, `NotifiApplication.kt` |
| WorkManager | Gửi sự kiện khi có mạng, retry tác vụ upload | `data/EventUploadWorker.kt` |
| Python và FastAPI | REST API, static web, vòng đời ứng dụng | `server/app/main.py`, `routers` |
| Pydantic | Kiểu dữ liệu và validation request/response | `server/app/models.py` |
| PostgreSQL 16 và psycopg pool | Lưu dữ liệu, kết nối DB dùng lại theo tiến trình | `server/app/db/postgres.py` |
| SQLite | Backend lưu trữ tương thích và kiểm thử | `server/app/db_legacy.py` |
| Redis 7 và RQ | Queue, ưu tiên, job và lịch retry | `server/app/queue` |
| Firebase Admin SDK | Gửi đơn, gửi topic, gửi nhiều message | `server/app/fcm.py` |
| Alembic | Các phiên bản migration schema | `server/alembic` |
| Docker Compose | Chạy PostgreSQL, Redis, API, worker, sweeper | `docker-compose.yml` |
| pytest và JUnit | Kiểm thử backend, định dạng và hàng đợi sự kiện app | `server/tests`, `android/app/src/test` |

Các đường dẫn trong bảng được tính từ thư mục project hoặc thư mục Java Android đã nêu. Danh sách liên kết đầy đủ ở cuối tài liệu giúp mở nhanh các phần quan trọng. Dependency backend hiện chưa khóa phiên bản trong `requirements.txt`; không nên gán một phiên bản RQ hoặc Firebase Admin cụ thể khi trình bày.

## 4 Luồng đăng ký thiết bị

1. Android tạo hoặc đọc `installation_id` đã lưu bền trong DataStore.
2. Firebase SDK cung cấp FCM token cho bản cài đặt app.
3. App gọi `POST /devices/register` với installation ID và token.
4. Backend upsert theo installation ID, cập nhật token và đặt thiết bị hoạt động.
5. Backend trả `device_id`; app lưu lại để đọc lịch sử và gắn sự kiện.
6. Khi token đổi, `onNewToken` yêu cầu đăng ký lại. Khi mở màn hình, app kiểm tra thiết bị và đăng ký lại nếu bị vô hiệu hóa hoặc không còn tồn tại.

Ba định danh có mục đích khác nhau:

| Định danh | Bên tạo | Mục đích |
|---|---|---|
| `installation_id` | App | Nhận diện một bản cài đặt qua nhiều lần đăng ký |
| `device_id` | Backend | Khóa dùng trong API và liên kết database |
| `fcm_token` | Firebase | Địa chỉ gửi push, có thể thay đổi |

Device ID không phải mật khẩu hay bằng chứng người gọi sở hữu thiết bị. Các API đọc thiết bị không trả token. Android hiện còn log token ở bản debug trong một số đoạn mã; cần loại bỏ các log đó trước khi chia sẻ log hoặc bàn giao rộng rãi.

## 5 Luồng gửi một thông báo

### 5.1 Tiếp nhận request

Ví dụ body cho `POST /notifications`:

```json
{
  "device_id": "<UUID của thiết bị đã đăng ký>",
  "title": "Có bài tập mới",
  "body": "Mời bạn mở ứng dụng để xem nội dung bài tập.",
  "mode": "NORMAL",
  "priority": "default"
}
```

Giá trị trong dấu ngoặc nhọn là chỗ thay thế, không phải UUID hợp lệ để gửi trực tiếp. `channel_id` là trường tùy chọn. `mode` của API gửi đơn phải là một trong ba chế độ hợp lệ.

API xác thực producer nếu được bật, kiểm tra quyền chọn priority, kiểm tra idempotency key nếu có, rồi xác nhận thiết bị tồn tại và hoạt động. Tiêu đề dài 1–100 Unicode code point và nội dung 1–500 sau khi trim để kiểm tra; code hiện giữ nguyên chuỗi gốc khi lưu.

Trong một transaction ngắn, API lưu bản ghi `CREATED` và khóa idempotency nếu có. Sau khi đóng transaction, API gọi Redis enqueue với notification ID làm job ID ban đầu. Worker sẽ đọc nội dung từ DB khi chạy, nên queue không phải nơi lưu lịch sử nghiệp vụ chính.

Sau enqueue thành công, API thử cập nhật `CREATED → QUEUED` rồi trả HTTP 202 kèm ID và trạng thái hiện tại. Worker có thể chạy rất nhanh trước bước cập nhật này. Vì vậy API chỉ đổi trạng thái khi bản ghi vẫn ở `CREATED`; nó không ghi đè một job đã `PROCESSING` hoặc hoàn tất về `QUEUED`.

### 5.2 Khi enqueue gặp lỗi

| Tình huống | Bản ghi DB | Phản hồi |
|---|---|---|
| Không kết nối được Redis hoặc enqueue báo lỗi xác định | Thử chuyển `CREATED → FAILED`, mã `ENQUEUE_FAILED` | HTTP 503 và notification ID |
| Enqueue timeout, chưa biết lệnh đã được nhận chưa | Thử chuyển `CREATED → UNKNOWN` | HTTP 503 và notification ID |
| Enqueue thành công | `QUEUED` hoặc trạng thái mới hơn nếu worker đã chạy | HTTP 202 |

Redis client tắt retry tự động cho thao tác enqueue bị timeout để tránh âm thầm gửi thêm yêu cầu. UI hướng dẫn kiểm tra danh sách khi kết quả chưa rõ. Không nên hiểu HTTP 503 là chắc chắn không có bản ghi trong DB hoặc không có job trong Redis.

### 5.3 Worker xử lý một attempt

```mermaid
sequenceDiagram
    participant W as Web
    participant A as API
    participant D as Database
    participant Q as Redis RQ
    participant K as Worker
    participant F as FCM
    participant M as Android
    W->>A: POST notifications
    A->>D: Lưu CREATED
    A->>Q: Enqueue notification ID
    A->>D: Cập nhật QUEUED có điều kiện
    A-->>W: HTTP 202 và ID
    Q->>K: Thực thi process_notification
    K->>D: Claim PROCESSING và tạo attempt
    K->>F: Gửi data message ngoài transaction DB
    F-->>K: Chấp nhận hoặc trả lỗi
    K->>D: Ghi kết quả hoặc lịch retry
    F-->>M: Phân phối push nếu có thể
    M->>A: Upload sự kiện qua WorkManager
    W->>A: GET chi tiết và timeline
```

Sơ đồ biểu diễn trình tự thông thường; không áp đặt thứ tự tuyệt đối giữa HTTP 202, worker bắt đầu và callback trên điện thoại.

Worker thực hiện ba giai đoạn:

1. **Transaction trước gửi:** kiểm tra chưa bị xóa và trạng thái hợp lệ; claim `PROCESSING`, tăng `attempt_count`, tạo attempt với `started_at`. Việc claim dùng điều kiện trạng thái và số attempt hiện có.
2. **Ngoài transaction ghi:** đọc token, kiểm tra xóa lần nữa, tạo lỗi MOCK nếu chế độ yêu cầu hoặc gọi FCM thật.
3. **Transaction sau gửi:** cập nhật attempt và trạng thái notification theo kết quả. Thành công ghi `accepted_at`; lỗi tạm thời ghi lịch retry; lỗi phải dừng ghi mã và nội dung lỗi.

Không giữ transaction ghi trong thời gian gọi mạng giúp giảm thời gian khóa DB. Nó không biến việc gửi FCM và ghi DB thành một giao dịch nguyên tử.

## 6 Queue và ưu tiên

Tên queue được tạo từ `REDIS_QUEUE_NAME`, mặc định là `notifi`:

| Queue | Vai trò |
|---|---|
| `notifi:high` | Yêu cầu ưu tiên cao |
| `notifi:default` | Thông báo thông thường |
| `notifi:bulk` | Campaign hoặc công việc số lượng lớn |
| `notifi` | Queue cũ mà worker vẫn nghe để tương thích |

Lệnh worker trong Compose nghe queue theo thứ tự trên và bật `--with-scheduler`. Một worker đang thực hiện job dài không bị ngắt giữa chừng chỉ vì có job `high` đến. Nếu cần độ trễ ưu tiên cao ổn định, có thể tách worker cho queue đó và đo tải thực tế.

Mặc định `docker compose up` tạo một container cho service worker. Muốn bốn container phải scale rõ ràng, chẳng hạn `docker compose up -d --scale worker=4`; số `4` trong biến cấu hình không phải bằng chứng đang có bốn worker chạy.

Redis dùng AOF `everysec` và volume trong Compose để tăng khả năng giữ queue khi restart. Cấu hình này vẫn có cửa sổ mất dữ liệu khi sự cố và chưa phải Redis có tính sẵn sàng cao.

## 7 Retry và phân loại lỗi

### 7.1 Attempt và retry

`attempt_count` đếm số lần thực sự bắt đầu. Ba attempt nghĩa là một lần đầu và hai lần thử lại. Số này do database lưu, không lấy từ bộ đếm retry còn lại của RQ.

| Cấu hình | Mặc định trong Compose hoặc Settings | Ý nghĩa |
|---|---|---|
| `RETRY_MAX_ATTEMPTS` | 3 | Tổng số attempt tối đa |
| `RETRY_BASE_SEC` | 5 giây | Khoảng cơ sở cho backoff |
| `RETRY_MAX_SEC` | 120 giây | Trần khoảng chờ của hàm tính delay hiện tại |
| `RETRY_JITTER` | on | Thêm biến thiên ngẫu nhiên |
| Timeout job gửi đơn | 60 giây | Timeout được truyền khi enqueue |
| `FCM_CALL_TIMEOUT` | 20 giây | Cấu hình timeout SDK khi khởi tạo Firebase app |

Không có jitter, khoảng cơ sở sau attempt thứ `n` là `min(RETRY_MAX_SEC, RETRY_BASE_SEC × 2^(n−1))`. Khi bật jitter, code nhân với hệ số ngẫu nhiên từ 0,5 đến 1,5, giới hạn và làm tròn. Vì vậy không nên đặt đồng hồ đếm ngược và hứa đúng 5 giây, đúng 10 giây.

Lịch chờ của các job đơn được truyền cho `rq.Retry`. Worker ghi `RETRY_WAIT` rồi ném exception đối với lỗi tạm thời để RQ xử lý retry. Scheduler phải hoạt động để đưa job đến hạn về queue. Thời điểm thực thi còn phụ thuộc lịch scheduler và worker rảnh. Xem [RQ Exceptions and Retries](https://python-rq.org/docs/exceptions/) và [RQ Scheduling](https://python-rq.org/docs/scheduling/).

### 7.2 Xử lý theo nhóm lỗi

| Nhóm | Ví dụ | Hành vi hiện tại |
|---|---|---|
| `RETRY_SHORT` | Timeout, lỗi kết nối, lỗi dịch vụ tạm thời phù hợp bộ phân loại | Ghi `FAILED_TEMP`; còn lượt thì `RETRY_WAIT` và ném exception |
| Hết lượt lỗi tạm thời | Attempt cuối vẫn lỗi | Ghi `FAILED`, `RETRIES_EXHAUSTED`; giữ lỗi từng lần trong attempts |
| `RATE_LIMITED` | Quota, HTTP 429 hoặc có `Retry-After` | Còn lượt thì lập lịch job retry riêng; hết lượt thì dừng |
| `PERMANENT` | Token không còn đăng ký, sender không khớp, tham số không hợp lệ | Ghi `FAILED`, `PERMANENT_ERROR`; không ném lại để RQ retry |
| `UNRECOGNIZED` | Credential/configuration hoặc lỗi chưa phân loại | Ghi `FAILED`, `UNRECOGNIZED_ERROR`; dừng để kiểm tra |

Khi xác định token không còn đăng ký, backend vô hiệu hóa thiết bị. Không phải mọi lỗi vĩnh viễn đều dẫn đến vô hiệu hóa.

**Giới hạn cần nói đúng:** nhánh `Retry-After` hiện bị hàm `next_retry_delay` chặn ở `RETRY_MAX_SEC`. Nếu FCM yêu cầu chờ 300 giây nhưng trần là 120 giây, code có thể lên lịch sớm hơn yêu cầu. Quota không có header cũng có thể dùng backoff ngắn. Vì vậy không khẳng định đã tuân thủ đầy đủ chính sách retry của FCM. Tài liệu FCM yêu cầu tôn trọng `Retry-After` và có hướng dẫn backoff riêng cho lỗi quota: [FCM Error Codes](https://firebase.google.com/docs/cloud-messaging/error-codes).

### 7.3 Ba chế độ demo

| Chế độ | Với cấu hình ba attempt | Gọi FCM thật |
|---|---|---|
| `NORMAL` | Không tạo lỗi giả lập | Ngay attempt đầu; các lần sau phụ thuộc lỗi thực tế |
| `FAIL_FIRST_TWO` | Hai attempt đầu lỗi MOCK | Attempt thứ ba |
| `ALWAYS_FAIL` | Mọi attempt đều lỗi MOCK | Không |

`FAIL_FIRST_TWO` hiện được cài bằng điều kiện `attempt_number < max_attempts`, nên chỉ đúng tên khi giữ tối đa ba attempt. Trên web có lựa chọn `RANDOM`, nhưng JavaScript đổi nó thành một trong ba chế độ trước khi gọi API; `RANDOM` không phải giá trị mode của backend.

Ở nhánh lỗi ngắn của job đơn, worker không ngủ chờ rồi tự gửi lại. RQ đảm nhận lịch retry. Tuy nhiên bản mở rộng có lập lịch riêng cho rate limit, lỗi từng phần của campaign và recovery; nhánh campaign cũng có `sleep` để giãn các batch. Không dùng câu “toàn bộ project tuyệt đối không dùng sleep hoặc enqueue retry riêng” để mô tả source hiện tại.

## 8 Máy trạng thái và tính nhất quán

| Trạng thái | Ý nghĩa |
|---|---|
| `CREATED` | Đã lưu DB, chưa xác nhận enqueue |
| `QUEUED` | Đang chờ worker |
| `PROCESSING` | Đã bắt đầu một attempt |
| `RETRY_WAIT` | Đang chờ lần thử tiếp theo |
| `ACCEPTED_BY_FCM` | FCM đã chấp nhận yêu cầu gửi |
| `FAILED` | Công việc đã dừng với lỗi nghiệp vụ |
| `UNKNOWN` | Chưa rõ kết quả enqueue |

Các chuyển trạng thái mà `state.py` cho phép:

| Từ | Sang |
|---|---|
| `CREATED` | `QUEUED`, `PROCESSING`, `UNKNOWN`, `FAILED` |
| `QUEUED` | `PROCESSING`, `FAILED` |
| `UNKNOWN` | `PROCESSING`, `QUEUED`, `FAILED` |
| `PROCESSING` | `ACCEPTED_BY_FCM`, `RETRY_WAIT`, `FAILED` |
| `RETRY_WAIT` | `PROCESSING`, `FAILED` |
| `ACCEPTED_BY_FCM`, `FAILED` | Không tự chuyển tiếp |

Worker chỉ bắt đầu lần đầu từ `CREATED`, `QUEUED`, `UNKNOWN` khi attempt count bằng 0; các lần sau bắt đầu từ `RETRY_WAIT` nếu còn lượt. Hàm transition thực hiện `UPDATE ... WHERE status ... AND attempt_count ...` và kiểm tra đúng một dòng được cập nhật. Cách này giúp hai worker không đồng thời claim cùng một trạng thái hợp lệ.

Khi rời `RETRY_WAIT`, hàm chuyển trạng thái xóa `next_retry_at`. `error_code` và `error` ở notification chỉ được giữ khi `FAILED`; lỗi tạm thời của từng lần nằm trong attempts. `accepted_at` ghi thời điểm backend ghi nhận FCM chấp nhận.

Claim có điều kiện giúp kiểm soát đồng thời trong database. Nó không bảo đảm exactly once khi lời gọi ra FCM đã thành công nhưng việc ghi kết quả thất bại.

## 9 Android nhận và hiển thị push

Backend gửi **data-only message**, với các trường `job_id`, `title`, `body` và tùy chọn `channel_id`. Android priority trong payload hiện được đặt `high`; đây là cấu hình FCM, khác với ba mức ưu tiên queue của backend.

Khi FCM phân phối thông điệp, `NotifiMessagingService.onMessageReceived` đọc dữ liệu và ghi sự kiện `DELIVERED` vào hàng đợi cục bộ nếu có job ID. Sau đó `NotificationHelper` kiểm tra quyền thông báo và channel. Nếu bị chặn, app ghi `DISPLAY_BLOCKED`; nếu được phép, app tạo notification, gọi `notify` và ghi `DISPLAYED`.

Tag ổn định theo job ID cùng notification ID tương ứng giúp một push lặp thay thế notification đang hiển thị. Cơ chế này không ngăn FCM gửi lặp và không chứng minh người dùng chỉ nghe hoặc nhìn thấy một lần.

`PendingIntent` mang job ID để mở chi tiết. Khi app xử lý thao tác mở gắn với notification, nó ghi `OPENED`. `NotificationDismissReceiver` ghi `DISMISSED` khi nhận sự kiện gạt bỏ. Danh sách và chi tiết vẫn được tải từ API, nên một notification xuất hiện trong danh sách không chứng minh điện thoại đã nhận push.

App còn đăng ký topic mặc định `notifi_all`. Payload topic dùng campaign ID thay vì job ID; đường topic hiện không tạo notification riêng cho từng thiết bị, nên không có đầy đủ timeline/chi tiết theo job như gửi trực tiếp.

Data message có cách xử lý khác notification message do hệ thống tự hiển thị. Hành vi thực tế còn phụ thuộc trạng thái app và giới hạn Android; xem [tài liệu nhận FCM trên Android](https://firebase.google.com/docs/cloud-messaging/android/receive-messages).

## 10 Cơ chế tracking sự kiện

Tracking là luồng ngược từ Android về backend, tách khỏi trạng thái gửi FCM.

| Sự kiện | Điểm ghi nhận | Không nên suy ra |
|---|---|---|
| `DELIVERED` | Callback nhận message của app chạy | Người dùng đã thấy thông báo |
| `DISPLAYED` | App đã gọi `notify` sau kiểm tra quyền/channel | Người dùng đã đọc nội dung |
| `DISPLAY_BLOCKED` | App nhận thấy quyền/channel chặn hiển thị | Backend gửi thất bại |
| `OPENED` | App ghi nhận thao tác mở liên quan notification | Người dùng đã đọc hết |
| `DISMISSED` | Receiver nhận thao tác gạt thông báo | Người dùng không quan tâm hoặc chưa đọc |

`EventQueue` lưu sự kiện xuống file JSON trong vùng dữ liệu app. Hàng đợi tối đa 500 mục; khi vượt giới hạn, mục cũ nhất bị loại. App tránh lưu trùng cùng bộ `(notificationId, deviceId, eventType)` trong queue hiện có.

WorkManager chờ có mạng và upload tối đa 50 sự kiện mỗi request đến `POST /events`. Sự kiện thường có độ trễ ban đầu ngẫu nhiên 1–5 giây; thao tác mở/gạt có thể yêu cầu chạy sớm hơn. Lỗi mạng hoặc lỗi có thể thử lại dùng backoff của WorkManager. Đây là retry upload event, khác retry gửi push của RQ.

Backend kiểm tra notification thuộc device ID được gửi, sau đó dùng ràng buộc unique `(notification_id, device_id, event_type)` để bỏ trùng. Mỗi loại sự kiện chỉ có một bản ghi cho một notification và thiết bị, nên không dùng dữ liệu này để đếm mọi lần người dùng mở lặp lại. `occurred_at` là thời điểm app báo; `received_at` là lúc server nhận.

Hàng đợi cục bộ có giới hạn và upload không bảo đảm giữ mọi sự kiện trong mọi lỗi. Một số lỗi 4xx bị coi là vĩnh viễn; batch trả thành công cũng được gỡ khỏi queue, kể cả mục bị server từ chối. Không có event chưa đủ để kết luận push chưa đến.

## 11 Campaign và gửi nhiều thiết bị

### 11.1 Campaign theo danh sách hoặc thiết bị hoạt động

API nhận một campaign và enqueue `fanout_campaign`. Worker claim `CREATED → FANOUT`, xác định thiết bị đích rồi chia thành các batch. Mặc định giới hạn mục tiêu 1.000 và batch 500, có thể cấu hình trong giới hạn của code.

Với mỗi batch, worker tạo notification/attempt cho từng thiết bị, đóng transaction rồi gọi `messaging.send_each`. Kết quả được ánh xạ theo từng message: bản thành công được ghi nhận; bản lỗi được phân loại. Lỗi có thể thử lại được lên lịch thành các job notification riêng, không gửi lại toàn bộ lô đã có các mục thành công.

Code giãn giữa các batch bằng `BATCH_STAGGER_SEC`, mặc định 1 giây. `send_each` là một lời gọi SDK nhận danh sách message; không diễn giải thành một request mạng duy nhất hoặc một lần gửi multicast cho mọi thiết bị.

Khi vòng phân phối ban đầu kết thúc, campaign chuyển `DONE` dù notification con có thể đang `RETRY_WAIT`. Kết quả cuối của từng người nhận phải đọc từ notification và các bộ đếm, không chỉ nhìn trạng thái campaign.

### 11.2 Campaign theo topic

Worker gọi `messaging.send` một lần với tên topic; FCM chịu trách nhiệm phân phối tới các app đăng ký topic đó. Nhánh này không tạo notification cho từng thiết bị trong DB. `total_targets=1` ở code nghĩa là một đích topic, không có nghĩa topic có đúng một thuê bao.

Lỗi gửi topic hiện làm campaign thất bại, không đi qua đầy đủ chu trình ba attempt như gửi đơn. D03/D04 nên thực hiện trên form gửi đơn, không dùng topic để chứng minh retry.

### 11.3 Hủy và xóa

API cho phép hủy campaign và xóa mềm thông báo. Worker kiểm tra trạng thái hủy trước các batch tiếp theo; gửi đơn kiểm tra `deleted_at` trước khi gọi FCM. Việc hủy/xóa job trong Redis là best effort.

Nếu FCM đã nhận hoặc lời gọi gửi đang thực hiện, thao tác hủy/xóa không thu hồi được push trên thiết bị. Nó chủ yếu ngăn các công việc còn đủ sớm để dừng.

## 12 Idempotency và xác thực producer

### 12.1 Idempotency của yêu cầu tạo

Client có thể gửi header `Idempotency-Key` khi tạo notification/campaign. Backend băm payload chuẩn hóa bằng SHA-256 và lưu khóa theo `(service_id, endpoint, idem_key)`, với TTL mặc định 24 giờ.

| Gửi lại trong TTL | Kết quả |
|---|---|
| Cùng key, cùng payload | Trả resource cũ, không tạo lại yêu cầu tương ứng |
| Cùng key, payload khác | HTTP 409 |
| Không có key, key mới hoặc key đã hết hạn | Xử lý như yêu cầu mới |

Trả resource cũ cũng có thể trả trạng thái cũ đã thất bại hoặc chưa rõ; đây không phải nút “gửi lại”. Idempotency ở API không bảo đảm exactly once giữa worker và FCM.

Form gửi đơn hiện không gửi idempotency key. Form campaign có tạo key cho mỗi lần submit, nhưng một lần submit mới tạo key mới. Vì vậy không nói “mọi lần người dùng bấm lại đều được chống trùng”.

### 12.2 Xác thực dịch vụ gửi

Khi `AUTH_MODE=on`, dependency `resolve_api_client` kiểm tra `X-API-Key` với bản băm lưu trong `api_clients`, xác nhận client hoạt động và kiểm tra các priority được phép. Thiếu/sai key trả 401; không được dùng priority trả 403.

Compose hiện đặt `AUTH_MODE=off`, nên request tạo được gán producer `anonymous`. Xác thực này chưa bao phủ toàn bộ API đọc, xóa, hủy, đăng ký và sự kiện. Nó cũng không phải hệ thống đăng nhập/phân quyền người dùng Android. Web hiện không có luồng cung cấp API key đầy đủ; muốn bật xác thực phải chuẩn bị client gửi phù hợp.

## 13 Sweeper và phục hồi có giới hạn

Sweeper chạy định kỳ, mặc định 30 giây mỗi vòng, ghi kết quả vào `sweeper_runs`.

| Nhóm bản ghi | Điều kiện chính mặc định | Xử lý |
|---|---|---|
| `PROCESSING` cũ | Không cập nhật quá 120 giây | Đóng attempt dang dở bằng lỗi INTERNAL; còn lượt thì lập lịch lại, hết lượt thì FAILED |
| `UNKNOWN` cũ | Không cập nhật quá 60 giây | Kiểm tra job Redis; còn hoạt động thì đưa về QUEUED, thiếu thì thử enqueue lại |
| `RETRY_WAIT` quá hạn | Mốc retry đã cũ hơn ngưỡng 60 giây | Kiểm tra job gốc/retry; không còn job hoạt động thì lập lịch lại |
| Dữ liệu cũ | Thông báo kết thúc hoặc xóa mềm vượt 30 ngày | Dọn events, attempts, notification theo batch |
| Idempotency hết TTL | `expires_at` đã qua | Xóa khóa cũ |

Nhánh `UNKNOWN` phân biệt Redis lỗi với job không tồn tại; khi không kiểm tra được Redis, nó không kết luận ngay rằng job mất. Nhưng nhánh `PROCESSING` chủ yếu dựa ngưỡng thời gian, không xác minh FCM đã chấp nhận hay chưa, nên recovery vẫn có khả năng gửi trùng.

Sweeper hiện không quét mọi `CREATED` bị kẹt, mọi `QUEUED` mất job hoặc campaign `FANOUT` bị ngắt. Chưa có transactional outbox nối việc lưu DB với enqueue. Vì vậy “có sweeper” không đồng nghĩa “tự phục hồi mọi sự cố”.

## 14 Dữ liệu và API để tra cứu

### 14.1 Các bảng chính trong PostgreSQL

```mermaid
erDiagram
    devices ||--o{ notifications : receives
    campaigns o|--o{ notifications : groups
    notifications ||--o{ attempts : has
    notifications ||--o{ notification_events : tracks
    devices ||--o{ notification_events : reports
```

| Bảng | Dữ liệu đáng chú ý | Vai trò |
|---|---|---|
| `devices` | installation ID, token, active | Địa chỉ gửi và vòng đời thiết bị |
| `notifications` | nội dung, device, campaign, status, priority, attempt count, retry time, error, deleted time | Một công việc gửi tới một thiết bị |
| `attempts` | number, started/finished, result, error source/message | Từng lần thực hiện; unique theo notification và number |
| `campaigns` | target type/value, status, total targets | Nhóm yêu cầu gửi |
| `notification_events` | event type, device, occurred/received time, reason | Bằng chứng app báo về |
| `api_clients` | service ID, key hash, priorities | Nhận diện và quyền của producer |
| `idempotency_keys` | key, request hash, resource ID, expiry | Tránh tạo lại cùng yêu cầu trong TTL |
| `sweeper_runs` | thời gian và các số đếm phục hồi/dọn | Lịch sử chạy sweeper |

Thời gian phía server lưu theo UTC; giao diện chuyển sang giờ hiển thị. Các ràng buộc unique và kiểm tra trạng thái ứng dụng đảm nhận những vai trò khác nhau; không mặc định mọi bất biến của SQLite đều đã được áp thành constraint trong schema PostgreSQL.

### 14.2 Các endpoint chính

| Method | Đường dẫn | Mục đích |
|---|---|---|
| POST | `/devices/register` | Đăng ký hoặc cập nhật thiết bị |
| GET | `/devices/{id}` | Trạng thái thiết bị, không trả token |
| POST | `/notifications` | Tạo yêu cầu gửi đơn |
| GET | `/notifications?device_id=...&limit=...&before=...` | Danh sách có cursor |
| GET | `/notifications/{id}` | Chi tiết và attempts |
| DELETE | `/notifications/{id}` | Xóa mềm một thông báo |
| DELETE | `/notifications?device_id=...` | Xóa mềm thông báo của thiết bị |
| POST | `/campaigns` | Tạo campaign |
| GET | `/campaigns` và `/campaigns/{id}` | Danh sách/chi tiết và bộ đếm |
| POST | `/campaigns/{id}/cancel` | Hủy campaign trong phạm vi có thể dừng |
| POST | `/events` | Nhận tối đa 50 sự kiện một request |
| GET | `/notifications/{id}/events` | Sự kiện của notification |
| GET | `/health` | Kiểm tra đơn giản API đang trả lời |
| GET | `/ops/health` | Kiểm tra DB, Redis, backend DB và lần chạy sweeper gần nhất |

Danh sách notifications mặc định 50 mục, tối đa 200 theo Settings, dùng cursor để lấy trang tiếp. `/ops/health` không xác nhận credential FCM đúng, điện thoại online hoặc mọi worker hoạt động bình thường.

Lỗi phổ biến gồm 400 cho JSON không hợp lệ, 422 cho dữ liệu không hợp lệ, 404 cho ID không có, 409 cho thiết bị không hoạt động hoặc xung đột idempotency, 503 cho enqueue lỗi/chưa rõ. Mỗi trường hợp phải xem nội dung phản hồi thay vì chỉ nhìn mã HTTP.

## 15 Triển khai và chuẩn bị demo

### 15.1 Những thành phần cần có

Máy demo cần Docker Compose hoặc môi trường tương ứng để chạy các service; Firebase project có app Android và service account cho backend; điện thoại/emulator có Google Play services cùng kết nối Internet. Android và backend phải sử dụng cấu hình Firebase tương thích.

Trong Compose, credential được mount chỉ đọc từ thư mục `.notifi` của người dùng vào `/run/secrets`. Không đưa private key vào source Android hoặc trang web. PostgreSQL và Redis dùng volume riêng. API publish cổng 8000; Redis không publish cổng 6379 ra LAN.

Các lệnh tham khảo sau giả định đã chuẩn bị cấu hình và credential; chúng không được thực thi như một phần soạn tài liệu:

```powershell
docker compose up -d --build
docker compose ps
docker compose logs --tail 100 worker
```

Base URL Android được cấu hình qua `NOTIFI_BASE_URL` trong local properties. Mặc định trong code là `http://10.0.2.2:8000/`, phù hợp một số tình huống Android emulator; điện thoại thật cần địa chỉ LAN truy cập được của laptop. `localhost` trên điện thoại trỏ về điện thoại. Build debug cho phép HTTP nội bộ.

Kiểm tra từ trình duyệt điện thoại rằng `/docs` hoặc `/health` truy cập được. Nếu backend đi qua WSL2, kiểm tra đường chuyển cổng/mạng phản chiếu và Windows Firewall. App mở được API không thay thế điều kiện Internet cần cho FCM.

### 15.2 Bốn demo cốt lõi

| Mã | Chuẩn bị và thao tác | Bằng chứng mong đợi |
|---|---|---|
| D01 | `NORMAL`, một thông báo, worker hoạt động | Một attempt được FCM chấp nhận, push thật trên máy |
| D02 | Đợi worker rảnh; dừng service worker; gửi năm request riêng; bật lại | Khi dừng: QUEUED và attempt 0. Khi bật: bắt đầu xử lý |
| D03 | `FAIL_FIRST_TWO`, max attempt 3 | Hai attempt lỗi MOCK, lần ba gọi FCM thật |
| D04 | `ALWAYS_FAIL`, max attempt 3 | Ba attempt lỗi MOCK, FAILED và RETRIES_EXHAUSTED |

Lệnh dùng cho D02 sau khi đã xác nhận không có job đang chạy:

```powershell
docker compose stop worker
docker compose start worker
```

Không dừng Redis/API/database trong D02. Nếu worker đã được scale, xác nhận mọi worker của demo đã dừng. D02 kiểm chứng worker tạm dừng, không kiểm chứng khôi phục khi toàn bộ Redis mất dữ liệu.

Muốn timeline dùng các mốc cơ sở 5/10 giây, cần cấu hình `RETRY_JITTER=off`, base 5, max attempt 3 nhất quán ở API/worker/sweeper rồi tạo job mới. Compose có khai báo environment trực tiếp; chỉ sửa `.env` có thể không ghi đè được các giá trị này. Vẫn phải dành thêm thời gian cho scheduler, queue và mạng.

Để chứng minh mất quyền hiển thị, giữ app trong trạng thái có thể nhận callback, tắt quyền/channel rồi gửi. Đối chiếu FCM acceptance với `DISPLAY_BLOCKED`; đây là minh họa phân biệt gửi và hiển thị, không thay thế D01–D04.

## 16 Giới hạn và hướng hoàn thiện

### 16.1 Độ tin cậy

DB và Redis không có transaction chung. API có thể dừng sau khi commit DB nhưng trước enqueue. Worker có thể gửi thành công rồi dừng trước khi lưu kết quả. Retry và recovery có thể tạo push lặp; số attempt tối đa cũng có nghĩa không bảo đảm mọi yêu cầu cuối cùng đều đến máy.

Hướng hoàn thiện phù hợp là transactional outbox cho việc tạo công việc, quy trình đối soát rõ ràng hơn cho các trạng thái bị kẹt, và sửa chính sách delay để không rút ngắn `Retry-After`. Không khẳng định đã có exactly once hay bảo đảm giao ít nhất một lần tới thiết bị.

### 16.2 Bảo mật và vận hành

Xác thực producer hiện bị tắt trong Compose và chưa bảo vệ mọi endpoint. Event endpoint kiểm tra quan hệ device/notification, nhưng chưa chứng minh danh tính thiết bị gửi event. Debug Android còn log token. Đây là các giới hạn cụ thể cần xử lý khi mở hệ thống ngoài môi trường demo.

Backend dependency chưa khóa phiên bản. Redis và PostgreSQL trong Compose là các instance đơn; volume và AOF không thay thế backup, replication hay giám sát production. Chưa có bằng chứng ở tài liệu này cho cam kết độ trễ hoặc tính sẵn sàng.

### 16.3 Quy mô và bằng chứng kiểm thử

Repo có các bài pytest cho API, state transitions, phân loại lỗi, worker, campaign, idempotency/auth, events và migration; Android có test hàng đợi sự kiện và formatter. Sự tồn tại của test không đồng nghĩa mọi test đang pass trên cấu hình đang chạy.

`scripts/loadtest_1k.py` tạo mục tiêu mô phỏng, patch enqueue, patch lời gọi FCM và gọi đường xử lý worker trong bài kiểm thử. Các ngưỡng 15 giây cho campaign và 3 giây cho ưu tiên cao là tiêu chí của script; chúng không phải kết quả được xác nhận cho 1.000 điện thoại thật hoặc một cụm RQ thật.

Khi báo cáo hiệu năng, cần ghi rõ số thiết bị thật/giả lập, database, số worker, mạng, cấu hình retry, điểm bắt đầu/kết thúc phép đo và tỷ lệ lỗi. Tài liệu này đối chiếu source, không thay thế biên bản chạy D01–D04 hoặc báo cáo benchmark.

## 17 Liên hệ với Chapter 10

Chương *Design a Notification System* trong *System Design Interview* được dùng như khung tư duy của đề tài. Phần phù hợp với Notifi là phân tách tiếp nhận và gửi, dùng hàng đợi/worker, xử lý lỗi có retry, và quan sát quá trình thông báo. Không cần đưa toàn bộ hệ thống đa kênh, tùy chọn người dùng, email/SMS hay quy mô lớn vào bài trình bày.

| Ý cần giải thích | Cách minh họa bằng Notifi |
|---|---|
| Phân tách trách nhiệm | Web/API tạo yêu cầu; worker gọi FCM; Android hiển thị |
| Hàng đợi | D02: worker dừng, yêu cầu vẫn được tiếp nhận |
| Retry | D03 và D04: lỗi tạm thời, giới hạn số lần thử |
| Quan sát kết quả | Status, attempts, log theo ID và events từ app |
| Đánh đổi độ tin cậy | Timeout, gửi trùng, khoảng hở DB/Redis và recovery |

Các lựa chọn FastAPI, PostgreSQL, Redis/RQ, số attempt và cách đặt tên trạng thái là thiết kế của project. Không gán chúng thành quy định của sách. Trang chương chính thức hiện yêu cầu đăng nhập; tài liệu không trích nguyên văn hoặc tuyên bố đã đối chiếu toàn văn chương.

## 18 Chỉ mục mã nguồn và tài liệu tham khảo

### Mã nguồn chính

- [Cấu hình triển khai](D:/Android/android_studio_project/notifi/docker-compose.yml) và [Settings](D:/Android/android_studio_project/notifi/server/app/config.py).
- [FastAPI entrypoint](D:/Android/android_studio_project/notifi/server/app/main.py), [models](D:/Android/android_studio_project/notifi/server/app/models.py), [API notifications](D:/Android/android_studio_project/notifi/server/app/routers/notifications.py).
- [Worker gửi đơn và campaign](D:/Android/android_studio_project/notifi/server/app/worker.py), [FCM adapter và phân loại lỗi](D:/Android/android_studio_project/notifi/server/app/fcm.py).
- [Queue và lịch retry](D:/Android/android_studio_project/notifi/server/app/queue/scheduler.py), [tên queue](D:/Android/android_studio_project/notifi/server/app/queue/rq_setup.py), [Redis pool](D:/Android/android_studio_project/notifi/server/app/queue/client.py).
- [Máy trạng thái](D:/Android/android_studio_project/notifi/server/app/state.py), [sweeper](D:/Android/android_studio_project/notifi/server/app/sweeper.py), [schema PostgreSQL](D:/Android/android_studio_project/notifi/server/app/db/schema_pg.sql).
- [Idempotency](D:/Android/android_studio_project/notifi/server/app/idempotency.py), [xác thực producer](D:/Android/android_studio_project/notifi/server/app/auth.py), [API sự kiện](D:/Android/android_studio_project/notifi/server/app/routers/events.py), [API campaign](D:/Android/android_studio_project/notifi/server/app/routers/campaigns.py).
- [Web JavaScript](D:/Android/android_studio_project/notifi/server/static/app.js).
- [Đăng ký thiết bị Android](D:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/DeviceRepository.kt), [nhận FCM](D:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotifiMessagingService.kt), [hiển thị thông báo](D:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/fcm/NotificationHelper.kt).
- [Hàng đợi sự kiện Android](D:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/EventQueue.kt), [upload bằng WorkManager](D:/Android/android_studio_project/notifi/android/app/src/main/java/com/example/notification_system/data/EventUploadWorker.kt).
- [Script kiểm thử mô phỏng 1.000 mục tiêu](D:/Android/android_studio_project/notifi/scripts/loadtest_1k.py).

### Tài liệu nền

- [Mô tả yêu cầu người dùng cung cấp](<C:/Users/NGUYEN HOANG KHANG/Downloads/Notifi_Mo_ta_yeu_cau.md>), bản 3.1 ngày 15/11/2026.
- Alex Xu, *System Design Interview — An Insider’s Guide*, Chapter 10, *Design a Notification System*: [trang ByteByteGo](https://bytebytego.com/courses/system-design-interview/design-a-notification-system).
- [RQ Exceptions and Retries](https://python-rq.org/docs/exceptions/) và [RQ Scheduling](https://python-rq.org/docs/scheduling/): cơ chế retry theo interval và yêu cầu scheduler.
- [Firebase nhận thông điệp trên Android](https://firebase.google.com/docs/cloud-messaging/android/receive-messages): callback và cách xử lý message.
- [Firebase FCM Error Codes](https://firebase.google.com/docs/cloud-messaging/error-codes): phân loại lỗi, quota và chính sách chờ.
- [Nội dung làm slide đi kèm](D:/Android/android_studio_project/notifi/docs/Notifi_Noi_dung_lam_slide.md).
