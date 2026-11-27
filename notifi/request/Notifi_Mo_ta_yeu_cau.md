# REQUEST — NOTIFI: PROJECT NHỎ VỀ HÀNG ĐỢI VÀ RETRY

> Bản chốt 3.1 — 15/11/2026. Tài liệu này thay thế bản 3.0. Phạm vi không mở rộng; bản này chỉ làm rõ quy tắc còn thiếu.
> Android: Kotlin + Jetpack Compose. Giao diện: trắng chủ đạo, xám và lam.

## 1. Đề tài và mục tiêu

**Tên đề tài:** Thiết kế hệ thống gửi thông báo bất đồng bộ bằng hàng đợi và cơ chế thử lại, minh họa bằng app Android Notifi.

Dựa trên *System Design Interview — Chapter 10: Design a Notification System*, chọn phần **hàng đợi và retry** để trình bày. Các cấu hình demo dưới đây là lựa chọn của project, không phải trích dẫn nguyên văn từ sách.

Điểm hay cần chứng minh:

| Vấn đề | Giải pháp và giá trị |
|---|---|
| API phải chờ quá trình gửi | Đưa công việc vào queue rồi phản hồi; worker xử lý phía sau |
| Worker tạm dừng | Công việc vẫn chờ trong queue khi Redis còn hoạt động |
| Gửi gặp lỗi tạm thời | Thử lại sau khoảng chờ |
| Lỗi liên tục | Dừng sau số lần thử giới hạn, lưu kết quả |

Ví dụ minh họa: gửi thông báo “Có bài tập mới”. Khi lỗi tạm thời, hệ thống thử lại và ghi rõ diễn biến để người xem quan sát.

## 2. Phạm vi chốt

**Một laptop chạy hệ thống và một điện thoại nhận push.** Mỗi yêu cầu tạo một công việc gửi đến điện thoại đó. Năm công việc trong demo là năm thông báo tới cùng một điện thoại, không phải năm thiết bị.

Bắt buộc làm:

- App Android nhận push, xem danh sách và chi tiết lần gửi.
- Một trang web đơn giản để nhập nội dung, chọn chế độ demo và theo dõi kết quả.
- Backend, queue và một worker.
- Ba chế độ gửi: bình thường, lỗi hai lần đầu, lỗi liên tục.
- Bốn kịch bản demo tại mục 10.

**Không làm:** đăng nhập, admin đầy đủ, nhiều người dùng/thiết bị, hẹn giờ, email/SMS, batch API, idempotency key, chống trùng ở phía server, biểu đồ thống kê, tự động phục hồi sự cố, nút gửi lại yêu cầu cũ hoặc hệ thống giám sát worker.

## 3. Công nghệ và kiến trúc

| Thành phần | Công nghệ chốt |
|---|---|
| Android | Kotlin, Jetpack Compose, Material 3, ViewModel, Retrofit |
| API | Python + FastAPI |
| Database | SQLite |
| Queue và worker | Redis + RQ; retry có sẵn của RQ |
| Push | Firebase Cloud Messaging; backend dùng Firebase Admin SDK |
| Trang điều khiển | HTML/CSS/JavaScript, phục vụ cùng FastAPI |

Luồng gửi: **Trang web → API → Redis/RQ → worker → FCM → Android.** API và worker ghi trạng thái, nhật ký vào SQLite. App đọc danh sách từ API.

Giữ Redis/RQ vì queue và retry là nội dung chính của đề tài. Không thêm Celery hoặc một dịch vụ scheduler riêng. Worker bật thành phần scheduler tích hợp của RQ.

Firebase được cấu hình ở cả Android và backend; không cần Firebase Authentication hay Firestore. Trên Windows, chọn WSL2 làm môi trường chạy backend, Redis và worker; Docker không bắt buộc.

## 4. Chức năng

| Thành phần | Chức năng tối thiểu |
|---|---|
| App | Đăng ký token thiết bị; xin quyền; nhận push; xem danh sách; xem chi tiết và lịch sử thử |
| Trang web | Nhập tiêu đề/nội dung; chọn chế độ; gửi một yêu cầu; xem bảng và chi tiết; xem thiết bị demo đang dùng |
| API | Kiểm tra dữ liệu; lưu công việc; enqueue; trả kết quả tiếp nhận |
| Worker | Thực hiện gửi, ghi mỗi lần thử, xử lý retry |

Tiêu đề 1–100 ký tự, nội dung 1–500 ký tự sau khi bỏ khoảng trắng hai đầu. Lỗi nhập liệu hiển thị cạnh ô. Nút gửi bị khóa khi request đang chạy; không tự động gửi lại POST khi timeout. Nếu chưa rõ request đã được tiếp nhận hay chưa, hướng dẫn xem danh sách trước khi gửi mới. Bản nhỏ chưa chống trùng yêu cầu ở cấp API.

## 5. Cơ chế xử lý và retry

### 5.1. Quy tắc chốt

- **Dùng duy nhất retry có sẵn của RQ:** `Retry(max=2, interval=[5, 10])`.
- `max=2` là hai lần thử lại, tức tối đa **ba lần thực hiện** gồm lần đầu.
- Chạy worker với scheduler tích hợp, ví dụ `rq worker notifi --with-scheduler` trong môi trường WSL2 đã cấu hình Redis.
- Không dùng `sleep`, không tự enqueue thêm công việc retry.
- SQLite tăng `attempt_count` khi task thực sự bắt đầu. Đây là số hiển thị trên giao diện; không lấy bộ đếm retry còn lại của RQ làm số attempt.
- Lỗi tạm thời: ghi attempt và `RETRY_WAIT`, sau đó phát sinh exception để RQ retry. Lần thứ ba lỗi thì ghi `FAILED` (mã `RETRIES_EXHAUSTED`).
- Lỗi vĩnh viễn hoặc không nhận diện được: ghi `FAILED` rồi **kết thúc task bình thường, không ném exception**, để RQ không retry. Vì vậy trạng thái đúng của công việc là trạng thái trong SQLite, không phải trạng thái job trong RQ.
- Lỗi token không còn hợp lệ: vô hiệu hóa thiết bị (`is_active = false`).
- Các khoảng 5 và 10 giây là thời gian chờ tối thiểu; lần thử có thể bắt đầu muộn hơn. Giao diện ghi “thử lại sớm nhất lúc …”.
- Khoảng 5 và 10 giây chỉ dành cho lỗi tạm thời ngắn (timeout, mất mạng, lỗi nội bộ của dịch vụ). Khi FCM yêu cầu chờ lâu hơn (lỗi vượt hạn mức, hoặc phản hồi có `Retry-After`), **không thử lại theo lịch cố định**: ghi `FAILED`, mã `RATE_LIMITED`, lưu thời gian chờ FCM yêu cầu (nếu có) vào `error`.
- Khi lần thử mới bắt đầu hoặc job kết thúc (`ACCEPTED_BY_FCM`, `FAILED`), xóa `next_retry_at`, để giao diện không còn hiện “thử lại sớm nhất lúc …” sau khi đã xong. Thông tin lỗi của từng lần nằm trong `attempts`; `error_code` và `error` của job chỉ đặt khi `FAILED`.

Tài liệu tham khảo cơ chế RQ: https://python-rq.org/docs/exceptions/ và https://python-rq.org/docs/scheduling/. Khóa phiên bản dependency sau khi kiểm tra chạy thực tế.

### 5.2. Phân loại lỗi khi gọi FCM

Ghi bảng này vào README. Tên lớp lỗi lấy theo Firebase Admin SDK, đối chiếu lại với phiên bản đã khóa.

| Nhóm | Ví dụ | Xử lý |
|---|---|---|
| Tạm thời, chờ ngắn | Dịch vụ không sẵn sàng hoặc lỗi nội bộ (không có `Retry-After`), timeout hoặc mất mạng khi gọi FCM | Ghi `FAILED_TEMP`, retry theo 5 và 10 giây |
| Cần chờ lâu hơn | Vượt hạn mức; bất kỳ phản hồi có `Retry-After` | Ghi `FAILED`, mã `RATE_LIMITED`, không retry (tránh gửi lại sớm hơn thời gian FCM yêu cầu) |
| Vĩnh viễn | Token không còn đăng ký, sai sender, tham số không hợp lệ | Ghi `FAILED`, mã `PERMANENT_ERROR`, không retry |
| Không nhận diện hoặc lỗi cấu hình | Sai credential, lỗi chưa gặp | Ghi `FAILED`, mã `UNRECOGNIZED_ERROR` kèm nội dung lỗi để kiểm tra, không retry |

Giá trị 5 và 10 giây chỉ để demo. Hệ thống thật dùng backoff tăng dần và tôn trọng `Retry-After` do dịch vụ trả về.

### 5.3. Chế độ demo

| Giá trị | Hành vi |
|---|---|
| `NORMAL` | Gọi FCM thật ngay lần đầu |
| `FAIL_FIRST_TWO` | Hai lần đầu tạo lỗi tạm thời trước khi gọi FCM; lần ba gọi FCM thật |
| `ALWAYS_FAIL` | Tạo lỗi tạm thời ở cả ba lần, sau đó dừng |

Chế độ lưu theo từng job. Ghi nguồn lỗi `MOCK` hoặc `FCM` trong nhật ký. UI dùng nhãn “Kịch bản: lỗi 2 lần đầu”, không ghi “đang lỗi” trên job đã thành công.

### 5.4. Trạng thái

| Trạng thái | Nhãn hiển thị | Ý nghĩa |
|---|---|---|
| `CREATED` | Đã tạo | Đã lưu, chưa xác nhận enqueue |
| `QUEUED` | Đang chờ | Đang chờ worker |
| `PROCESSING` | Đang xử lý | Đang thực hiện một lần thử |
| `RETRY_WAIT` | Chờ thử lại | Chờ RQ thực hiện lần thử tiếp theo |
| `ACCEPTED_BY_FCM` | FCM đã chấp nhận | FCM chấp nhận yêu cầu gửi |
| `FAILED` | Thất bại | Lỗi xác định, đã dừng; `error_code` và `error` giải thích nguyên nhân |
| `UNKNOWN` | Chưa rõ kết quả | Chưa xác định được kết quả sau gián đoạn |

Các chuyển trạng thái hợp lệ (mỗi lần cập nhật phải kiểm tra trạng thái hiện tại trong câu lệnh `UPDATE`):

| Từ | Sang | Do |
|---|---|---|
| `CREATED` | `QUEUED` | API, sau khi enqueue thành công |
| `CREATED` | `FAILED` | API, khi chắc chắn enqueue thất bại |
| `CREATED` | `UNKNOWN` | API, khi enqueue timeout chưa rõ kết quả |
| `CREATED`, `QUEUED`, `UNKNOWN` (chưa có attempt) | `PROCESSING` | Worker, bắt đầu lần thử đầu |
| `RETRY_WAIT` | `PROCESSING` | Worker, bắt đầu lần thử tiếp theo |
| `PROCESSING` | `ACCEPTED_BY_FCM`, `RETRY_WAIT`, `FAILED` | Worker, theo kết quả lần thử |

`ACCEPTED_BY_FCM` và `FAILED` là trạng thái kết thúc, không tự chuyển tiếp.

**FCM chấp nhận không có nghĩa điện thoại đã nhận hoặc người dùng đã đọc.** Danh sách app là lịch sử công việc gửi tới thiết bị này, có cả công việc đang chờ hoặc thất bại; không phải bằng chứng mọi push đã tới điện thoại.

**Retry là “ít nhất một lần”.** Nếu FCM đã nhận yêu cầu nhưng phản hồi bị timeout, lần thử lại có thể khiến điện thoại nhận hai push. Giảm nhẹ: dùng job ID làm `tag` của thông báo Android (hoặc làm notification ID khi app tự hiển thị) để bản trùng thay thế bản cũ. Cách này không đảm bảo triệt để; kiểm tra khi chạy thực tế. Project không chống trùng ở phía server.

### 5.5. Xử lý sự cố ở mức tối thiểu

- SQLite và Redis không có chung transaction; bản nhỏ không giải quyết đầy đủ khoảng hở này.
- Lưu job trước enqueue. Nếu chắc chắn enqueue thất bại: chuyển `FAILED` (mã `ENQUEUE_FAILED`), ghi lỗi enqueue và trả HTTP 503.
- Nếu enqueue timeout và chưa rõ kết quả: chuyển `CREATED → UNKNOWN`; trả lỗi kèm ID. Không tự enqueue lại. Nếu task thực sự đã vào queue, worker vẫn xử lý bản ghi `UNKNOWN` chưa có attempt.
- Job `CREATED` quá 30 giây hoặc `PROCESSING` quá 120 giây được coi là nghi ngờ gián đoạn. Người phát triển dừng worker và đối chiếu log/RQ trước khi đánh dấu thủ công `UNKNOWN`; không tự kết luận thành công/thất bại dựa vào thời gian. Giao diện không có chỉ báo riêng cho trường hợp này; ghi vào phần giới hạn khi trình bày.
- Giới hạn thời gian task là 60 giây và timeout gọi FCM ngắn hơn giới hạn task. Kiểm tra cấu hình timeout thực tế khi triển khai. Nếu một lần thử bị ngắt giữa chừng, attempt đó có thể không có `finished_at`; timeline hiển thị “không rõ kết quả”.
- `UNKNOWN` chỉ phục vụ ghi nhận giới hạn và kiểm tra thủ công. Không xây màn hình hay cơ chế phục hồi cho nó, và không cần demo riêng. Giữ bản ghi chưa rõ kết quả để kiểm tra. Khi demo chỉ dừng worker êm trước khi tạo yêu cầu, không kill giữa lần gửi.
- Job đã `ACCEPTED_BY_FCM` hoặc `FAILED` không tự gửi lại. Không cam kết gửi đúng một lần khi xảy ra sự cố.

## 6. Giao diện tối giản

### 6.1. Màu sắc

| Vai trò | Màu |
|---|---|
| Nền chính | Trắng `#FFFFFF` |
| Nền phụ / viền | `#F5F7FA` / `#E2E8F0` |
| Chữ chính / chữ phụ | `#0F172A` / `#475569` |
| Nút chính / nền lam nhạt | `#2563EB` / `#EFF6FF` |

Ít đổ bóng, bo góc vừa phải, chữ nội dung dễ đọc; trạng thái có chữ và icon, không chỉ dùng màu. Không làm dark mode hoặc đổi theme.

### 6.2. App: hai màn hình

**Danh sách:** tên Notifi; một dòng kết nối/quyền thông báo; danh sách tiêu đề, nội dung ngắn, giờ và trạng thái; nút làm mới. Có loading, trống và lỗi mạng. Khi quyền tắt, hiển thị nút mở cài đặt. Không làm màn hình kết nối riêng.

**Chi tiết:** nội dung đầy đủ, trạng thái, số lần thử và timeline: “Lần 1 lỗi → chờ 5 giây → lần 2 lỗi → chờ 10 giây → lần 3 FCM chấp nhận”. Thông tin mã lỗi nằm bên dưới, không lấn át timeline.

App lấy token, gửi lại khi token thay đổi, tạo notification channel và xử lý quyền Android. Mỗi lần mở màn hình danh sách và sau khi token đổi, app gọi `GET /devices/{id}`; nếu `is_active = false` thì tự đăng ký lại. Kiểm tra cả foreground/background; chạm push mở đúng chi tiết bằng job ID. Không hiển thị trùng do đồng thời dùng thông báo hệ thống và tự tạo thêm ở cùng một đường xử lý.

### 6.3. Web: một trang

- Dòng thiết bị demo: hiển thị device ID đang dùng và trạng thái hoạt động, để đối chiếu với app (gỡ cài lại app sẽ tạo thiết bị mới).
- Form: tiêu đề, nội dung, chế độ demo và nút “Gửi thông báo”. Dùng thiết bị demo đã đăng ký, không cần bộ quản lý thiết bị.
- Bảng: tiêu đề, trạng thái, số lần thử, thời điểm thử tiếp theo, nút xem chi tiết.
- Chi tiết mở ngay bên dưới hoặc trong hộp thoại, gồm timeline attempt.
- Bảng và chi tiết tự tải lại khoảng 2 giây khi tab hoạt động; dừng khi tab ẩn. App chỉ cần làm mới thủ công hoặc tải lại khi mở màn hình.
- Tiêu đề và nội dung hiển thị dạng văn bản thuần, không chèn trực tiếp vào HTML.
- Không cần thống kê, filter batch, biểu đồ hay chỉ báo worker. Dừng/bật worker bằng terminal.

D02 tạo năm job bằng cách gửi năm yêu cầu riêng trên web. Không cần nút gửi hàng loạt.

## 7. Dữ liệu và API

### 7.1. Ba bảng SQLite

| Bảng | Trường tối thiểu |
|---|---|
| `devices` | `id` (UUID ngẫu nhiên), `installation_id` unique, `fcm_token`, `is_active`, `updated_at` |
| `notifications` | `id`, `device_id`, `title`, `body`, `mode`, `status`, `attempt_count`, `next_retry_at`, `error_code`, `error`, `created_at`, `updated_at`, `accepted_at` |
| `attempts` | `id`, `notification_id`, `number`, `started_at`, `finished_at`, `result`, `error_source`, `error_message` |

Giá trị cố định:

- `attempts.result`: `ACCEPTED`, `FAILED_TEMP`, `FAILED_PERMANENT`.
- `attempts.error_source`: `MOCK`, `FCM`, `INTERNAL`.
- `notifications.error_code` (khi `FAILED`): `RETRIES_EXHAUSTED`, `PERMANENT_ERROR`, `RATE_LIMITED`, `UNRECOGNIZED_ERROR`, `ENQUEUE_FAILED`. UI chuyển mã này thành câu tiếng Việt.

Unique `(notification_id, number)`. Thời gian lưu UTC, UI hiển thị giờ địa phương. Không giữ transaction ghi SQLite trong lúc gọi FCM.

### 7.2. API

| Method | Đường dẫn | Mục đích |
|---|---|---|
| POST | `/devices/register` | Upsert theo installation ID, cập nhật token, đặt `is_active = true`; trả device ID |
| GET | `/devices/{id}` | Trả ID, active và updated_at cho app và web; không trả token |
| POST | `/notifications` | Nhận device ID, title, body, mode; tạo một job; trả 202 sau enqueue thành công |
| GET | `/notifications?device_id=...` | Danh sách mới nhất của thiết bị, tối đa 50 bản ghi |
| GET | `/notifications/{id}` | Chi tiết và các attempt |

Trang web dùng một device ID cấu hình cho buổi demo, lấy sau khi app đăng ký lần đầu. Không cần `GET /devices`, batch endpoint hay health dashboard. Quyền thông báo do Android kiểm tra, không hỏi backend.

Đầu vào sai trả 422, ID không có trả 404, thiết bị không hoạt động trả 409 (web hiển thị “Thiết bị chưa sẵn sàng, hãy mở app để đăng ký lại”), enqueue lỗi trả 503. Không cho client tự đặt trạng thái hoặc số lần thử. API truy vấn không trả `fcm_token`, credential hoặc stack trace; log cũng không in token.

## 8. Cấu hình và điều kiện chạy

- Có project Firebase, cấu hình Android và credential server; khóa server nằm ngoài Git/app/web.
- Ưu tiên điện thoại Android thật có Google Play services và Internet. Nếu dùng emulator, chọn image có Google Play services.
- Laptop và điện thoại truy cập được nhau; cấu hình backend URL theo địa chỉ mạng của laptop. `localhost` trên điện thoại không chỉ laptop.
- Backend chạy trong WSL2 có thể không truy cập được từ điện thoại theo mặc định. Bật chế độ mạng phản chiếu của WSL2 hoặc chuyển cổng từ Windows vào WSL2, và cho phép cổng qua Windows Firewall. Kiểm tra sớm bằng cách mở trang `/docs` của FastAPI trên trình duyệt điện thoại, trước khi làm tiếp app.
- Backend chỉ mở cho mạng thử nghiệm; firewall giới hạn nguồn truy cập, không public Internet. Redis chỉ cho backend/worker truy cập. Project không có đăng nhập nên device ID không phải cơ chế bảo mật.
- Nếu cần HTTP nội bộ, chỉ cho phép ở build debug. Không cần triển khai hosting.
- Giữ file SQLite khi restart. Redis còn chạy trong D02; mất Redis và phục hồi toàn hệ thống ngoài phạm vi demo.

## 9. Thứ tự thực hiện

1. App nhận được một push Firebase thật.
2. Backend đăng ký thiết bị và gửi FCM; điện thoại gọi được backend qua mạng (mục 8).
3. Thêm SQLite, queue và worker; chứng minh worker dừng thì job chờ.
4. Thêm retry RQ, hai chế độ lỗi và nhật ký.
5. Hoàn thiện hai màn app, một trang web và README.

Không thêm công nghệ hoặc chức năng ngoài phạm vi trước khi hoàn tất bốn demo.

## 10. Bốn kịch bản demo bắt buộc

| Mã | Thao tác | Điều cần quan sát |
|---|---|---|
| D01 | Gửi một thông báo NORMAL | Worker gọi FCM; điện thoại nhận push thật |
| D02 | Dừng worker êm, gửi năm yêu cầu riêng; bật lại worker | Năm job chờ rồi được xử lý, API vẫn tiếp nhận khi worker dừng |
| D03 | Gửi FAIL_FIRST_TWO | Hai attempt lỗi MOCK, sau đó attempt ba gọi FCM thật và thành công nếu dịch vụ chấp nhận |
| D04 | Gửi ALWAYS_FAIL | Đúng ba attempt lỗi, kết thúc FAILED, không thử tiếp |

D03 và D04 mỗi kịch bản cần ít nhất khoảng 15 giây chờ, chưa tính xử lý. Dành khoảng 5–6 phút cho demo và chạy thử có bấm giờ trước buổi trình bày. Có thể quay video dự phòng, ghi rõ là bản quay trước.

Kiểm tra tối thiểu trước bàn giao: bốn demo trên; lỗi form; tắt quyền; mất mạng; enqueue thất bại (tắt Redis rồi gửi, kỳ vọng 503). Kiểm tra rằng lỗi tạm thời thực sự phát sinh exception để RQ retry, còn lỗi vĩnh viễn không lặp. Không bắt buộc demo riêng các kiểm tra bổ sung. Không xây dry-run thành tính năng sản phẩm.

## 11. Tiêu chí hoàn thành và bàn giao

- [ ] Có app Kotlin/Compose đúng màu trắng–xám–lam và một trang web điều khiển.
- [ ] Chạy được D01–D04; retry tối đa ba lần và có timeline đối chiếu.
- [ ] Bảng web tự cập nhật; loading, trống, lỗi và lỗi nhập liệu được thể hiện.
- [ ] Lịch sử SQLite còn sau khi mở lại app/backend với cùng dữ liệu.
- [ ] UI phân biệt FCM chấp nhận với thiết bị nhận; không hiển thị token/khóa server.
- [ ] Đã thử một lần các kiểm tra bổ sung ở mục 10 (lỗi form, tắt quyền, mất mạng, enqueue thất bại).
- [ ] Có README cấu hình Firebase, chạy API/Redis/worker, kết nối điện thoại (gồm bước WSL2), bảng phân loại lỗi và trình bày bốn demo.

Bàn giao: mã nguồn Android, backend kèm trang web, SQLite schema, README và tài liệu yêu cầu này. Bài trình bày chỉ cần: vấn đề → queue/worker → retry → bốn demo → giới hạn. Slide giới hạn nêu: không xây toàn bộ hệ thống trong sách (nhiều kênh, mẫu thông báo, cài đặt người dùng, giới hạn tần suất), retry là “ít nhất một lần” nên có thể trùng, FCM chấp nhận chưa phải đã nhận, khoảng chờ 5 và 10 giây chỉ để demo (thực tế dùng backoff tăng dần và tôn trọng `Retry-After`), và chưa có xác thực.

## Thay đổi so với bản 3.0

- Thêm bảng phân loại lỗi FCM (5.2) và bảng chuyển trạng thái hợp lệ (5.4); nhãn hiển thị cho 7 trạng thái.
- Nói rõ retry là “ít nhất một lần” và cách giảm trùng; nói rõ task kết thúc bình thường với lỗi vĩnh viễn nên SQLite là nguồn trạng thái.
- Thêm `error_code`, giá trị cố định cho `result` và `error_source`; device ID dùng UUID.
- Thiết bị không hoạt động trả 409; app kiểm tra `GET /devices/{id}` và tự đăng ký lại; web hiển thị thiết bị demo đang dùng.
- Thêm bước kiểm tra mạng WSL2, quy định hiển thị văn bản thuần trên web, nhãn “thử lại sớm nhất lúc”, và nội dung slide giới hạn.
- Sau rà soát: lỗi vượt hạn mức hoặc có `Retry-After` không retry theo lịch cố định (mã `RATE_LIMITED`); xóa `next_retry_at` khi lần thử mới bắt đầu hoặc job kết thúc; làm rõ `UNKNOWN` chỉ để ghi nhận.
