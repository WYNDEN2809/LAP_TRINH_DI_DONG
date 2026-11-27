# KẾ HOẠCH THỰC HIỆN — NOTIFI

> Lập từ *Notifi_Mo_ta_yeu_cau.md* (bản chốt 3.1 — 15/11/2026).
> Nguyên tắc xuyên suốt: **không mở rộng phạm vi**. Làm đủ, làm đúng thứ tự, hoàn tất D01–D04 trước khi nghĩ đến phần khác.

---

## 0. Tóm tắt

| Hạng mục | Nội dung |
|---|---|
| Sản phẩm | App Android + trang web điều khiển + backend FastAPI + Redis/RQ worker + FCM |
| Bằng chứng chính | Queue giữ job khi worker dừng; retry RQ 5s/10s; FAILED sau 3 lần |
| Mốc bắt buộc | D01 (NORMAL), D02 (dừng worker, 5 job), D03 (FAIL_FIRST_TWO), D04 (ALWAYS_FAIL) |
| Môi trường | Windows 11 + WSL2 chạy backend/Redis/worker; điện thoại Android thật |
| Rủi ro lớn nhất | Mạng: điện thoại → WSL2 (mục 8) và cấu hình Firebase. Xử lý sớm ở M0/M1 |

**Phân bổ thời gian gợi ý** (điều chỉnh theo thực tế):

| Giai đoạn | Nội dung | Ước lượng |
|---|---|---|
| M0 | Chuẩn bị môi trường, chốt mạng WSL2 | 0.5–1 ngày |
| M1 | Push cơ bản end-to-end (không queue) | 1–1.5 ngày |
| M2 | Backend + SQLite + Redis/RQ + worker | 1.5–2 ngày |
| M3 | Retry, phân loại lỗi, chế độ demo | 1–1.5 ngày |
| M4 | App 2 màn hình, web, README | 1.5–2 ngày |
| M5 | Kiểm thử D01–D04 + bổ sung, tập trình bày | 0.5–1 ngày |

---

## M0 — Chuẩn bị môi trường

**Mục tiêu:** mọi thứ “đường ống” thông trước khi viết code nghiệp vụ.

- [x] Tạo project Firebase (một project dùng chung Android + backend): `app-thongbao-10418`, đã có `NOTIFICATION_SYSTEM/app/google-services.json` (Gradle build pass) và `%USERPROFILE%\.notifi\firebase-service-account.json` (ngoài repo, mount `/run/secrets` chỉ đọc vào Docker).
- [x] Cài môi trường backend: Docker Desktop (`python:3.12-slim`, Python 3.12.16, Redis 7.4.12, RQ 3.0.0 — theo lựa chọn người dùng).
- [x] Redis chỉ bind nội bộ (mạng nội bộ Docker, không publish cổng 6379 ra ngoài).
- [x] Chốt cách điện thoại/emulator gọi được backend:
  - Android Studio Emulator (`Medium_Phone`): gọi trực tiếp `http://10.0.2.2:8000` (Docker đã bind `0.0.0.0:8000`).
  - Điện thoại thật qua Wi-Fi (`192.168.1.8:8000`): dùng `setup-net.ps1 -Mode Docker` bằng PowerShell Admin để mở Windows Firewall cho `LocalSubnet`.
- [x] Cài Android Studio, ADB, AVD `Medium_Phone` (có Google Play Store) / hỗ trợ điện thoại bật gỡ lỗi USB (`adb devices` thấy `emulator-5554`).
- [x] **Kiểm tra sớm:** đã mở `http://10.0.2.2:8000/docs` trên Chrome của `emulator-5554` và hiển thị đầy đủ Swagger UI (`GET /docs`, `GET /openapi.json` → `200 OK`).

**Điều kiện ra:** trình duyệt điện thoại thấy được trang `/docs` của FastAPI tạm.

**Lưu ý:** thiết kế dữ liệu/API (mục 7) chỉ đổi nếu phát hiện vướng — không thêm bảng hay endpoint.

---

## M1 — Push cơ bản end-to-end (bước 1–2 của mục 9)

**Mục tiêu:** điện thoại nhận một push Firebase thật, ít nhất qua một đường gọi thủ công.

1. **Android khung tối thiểu**
   - Firebase App + plugin `google-services`, `FirebaseMessagingService` chỉ log token & message.
   - Xin quyền `POST_NOTIFICATIONS` (Android 13+), tạo notification channel.
   - Hiển thị push bằng thông báo hệ thống, `tag` = job ID (`data.job_id`) — để bản trùng thay thế bản cũ (mục 5.4).
2. **Backend khung**
   - FastAPI, một endpoint tạm gửi FCM bằng Firebase Admin SDK (credential ngoài Git).
   - Đổi độ ưu tiên việc dùng thông báo hệ thống **hoặc** tự vẽ, không cả hai (tránh trùng).
3. **Bảng `devices` + `POST /devices/register` + `GET /devices/{id}`**
   - App gửi installation ID (UUID sinh một lần, lưu SharedPreferences/DataStore) + `fcm_token`.
   - Upsert theo `installation_id`, đặt `is_active = true`; trả device ID.
4. App gọi register lúc start, khi token đổi (`onNewToken`), và kiểm tra lại `GET /devices/{id}` khi mở danh sách / sau đổi token → nếu `is_active=false` thì tự đăng ký lại.

**Điều kiện ra:** D01 mức thô — gọi từ backend tạm / hoặc dùng Firebase Console — điện thoại thật nổi push. Device đã đăng ký trong SQLite.

---

## M2 — SQLite + Redis/RQ + worker (bước 3 của mục 9)

**Mục tiêu:** chứng minh **worker dừng thì job vẫn chờ trong queue** (nền tảng D02).

### 2.1 Schema SQLite (đúng 3 bảng, mục 7.1)

- `devices(id UUID, installation_id UNIQUE, fcm_token, is_active, updated_at)`
- `notifications(id, device_id, title, body, mode, status, attempt_count, next_retry_at, error_code, error, created_at, updated_at, accepted_at)`
- `attempts(id, notification_id, number, started_at, finished_at, result, error_source, error_message)` + UNIQUE `(notification_id, number)`
- Thời gian lưu UTC; hiển thị địa phương ở UI.
- Bật WAL cho SQLite để đọc/ghi song song API–worker; **không giữ transaction ghi trong lúc gọi FCM**.

### 2.2 API `POST /notifications`

Luồng: kiểm tra dữ liệu → lưu `CREATED` → enqueue RQ → `CREATED→QUEUED` (UPDATE có điều kiện trạng thái) → trả 202.

Các nhánh lỗi enqueue (mục 5.5):
- Chắc chắn thất bại → `CREATED→FAILED` (`ENQUEUE_FAILED`), ghi lỗi, trả **503**.
- Timeout chưa rõ → `CREATED→UNKNOWN`, trả lỗi kèm ID, **không tự enqueue lại**.

### 2.3 Worker (RQ)

- Job function đọc job theo ID trong SQLite (không tin trạng thái job trong RQ).
- Executor `SimpleWorker` để worker nhận một job mỗi lần — giúp quan sát tuần tự từng attempt.
- Job timeout 60s; timeout gọi FCM ngắn hơn (chốt số cụ thể khi chạy thực tế, ví dụ ~20s).

### 2.4 Kiểm tra cơ chế queue

- [ ] Chạy `redis-server`, `rq worker notifi` trong WSL2.
- [ ] Gửi 3 job NORMAL → quan sát: `QUEUED → PROCESSING → ACCEPTED_BY_FCM`.
- [ ] Ctrl+C worker → gửi 5 job → tất cả ở `QUEUED`, API vẫn trả 202 → bật lại worker → xử lý hết.

**Điều kiện ra:** D02 chạy được ở dạng thô (chưa có retry/mock).

---

## M3 — Retry, phân loại lỗi, chế độ demo (bước 4)

### 3.1 Cấu hình retry

- Chỉ dùng `Retry(max=2, interval=[5, 10])` của RQ; chạy worker `rq worker notifi --with-scheduler`.
- **Không** `sleep`, **không** tự enqueue job retry.
- Lỗi tạm thời: ghi attempt `FAILED_TEMP` + `RETRY_WAIT` (set `next_retry_at = now + interval`, để UI hiện “thử lại sớm nhất lúc …”) → **ném exception** để RQ retry.
- Lần thứ 3 vẫn lỗi tạm thời: ghi attempt + `FAILED` (`RETRIES_EXHAUSTED`) → ném exception để RQ kết thúc chính thức (RQ retry count hết).
- Lỗi vĩnh viễn / không nhận diện được / rate-limited: ghi `FAILED` → **kết thúc bình thường, không ném exception**.
- Khi lần thử mới bắt đầu hoặc job kết thúc: xóa `next_retry_at`.
- `attempt_count` tăng khi task thực sự bắt đầu (không dùng bộ đếm RQ).

### 3.2 Phân loại lỗi FCM (bảng 5.2 — đối chiếu tên lớp với phiên bản Firebase Admin SDK đã khóa)

| Nhóm | Xử lý |
|---|---|
| Tạm thời ngắn (Unavailable/Internal không có `Retry-After`, timeout, mất mạng) | `FAILED_TEMP` + retry 5s/10s |
| Vượt hạn mức / có `Retry-After` | `FAILED` / `RATE_LIMITED`, lưu thời gian chờ vào `error`, không retry |
| Vĩnh viễn (token hủy/sai sender/tham số sai) | `FAILED` / `PERMANENT_ERROR`; token hủy → `is_active=false`; không retry |
| Không nhận diện / lỗi cấu hình | `FAILED` / `UNRECOGNIZED_ERROR` kèm nội dung; không retry |

→ Viết một hàm `classify_fcm_error(e)` tập trung, có unit test cho từng nhánh.

### 3.3 Chế độ demo

- `NORMAL`: gọi FCM ngay.
- `FAIL_FIRST_TWO`: lần 1–2 ném exception giả lập (attempt `FAILED_TEMP`, `error_source = MOCK`); lần 3 gọi FCM thật.
- `ALWAYS_FAIL`: cả 3 lần lỗi MOCK → `FAILED` / `RETRIES_EXHAUSTED`.
- Mode lưu theo từng job; `error_source` ghi `MOCK`/`FCM`/`INTERNAL`.

### 3.4 Kiểm tra

- [ ] D03: timeline 2 attempt lỗi MOCK, chờ ≥5s/10s, attempt 3 FCM thật OK.
- [ ] D04: đúng 3 attempt, `FAILED`, không còn job trong RQ.
- [ ] Tắt Redis rồi gửi → 503, job `FAILED` / `ENQUEUE_FAILED`.
- [ ] (thủ công) Giả lập lỗi vĩnh viễn → không retry.
- [ ] Kiểm tra rằng lỗi tạm thời *thực sự* phát sinh exception (log RQ có "Retrying").

**Điều kiện ra:** retry chạy đúng số lần và đúng khoảng chờ; khóa phiên bản dependency (`pip freeze` / `requirements.txt` với version cụ thể), ghi vào README.

---

## M4 — Hoàn thiện UI: App 2 màn hình, Web 1 trang, README (bước 5)

### 4.1 Android (Kotlin + Compose + Material 3 + ViewModel + Retrofit)

**Danh sách**
- Tên “Notifi”; dòng kết nối + quyền thông báo; khi tắt quyền có nút mở cài đặt.
- Item: tiêu đề, nội dung ngắn, giờ, trạng thái (chữ + icon, không chỉ màu).
- Nút làm mới; có trạng thái loading / trống / lỗi mạng.
- Tải lại khi mở màn hình; đồng thời gọi `GET /devices/{id}` để kiểm tra active.

**Chi tiết**
- Nội dung đầy đủ, trạng thái, số lần thử.
- Timeline: “Lần 1 lỗi → ch5 giây → lần 2 lỗi → chờ 10 giây → lần 3 FCM chấp nhận”.
- Mã lỗi đặt bên dưới timeline, nhỏ hơn.
- Attempt không có `finished_at` → hiển thị “không rõ kết quả”.

**Khác**
- Chạm push (foreground/background) → mở đúng chi tiết theo `job_id`.
- Chỉ một đường hiển thị (hệ thống hoặc tự vẽ).
- Bảng màu mục 6.1; không dark mode; bo góc vừa, ít đổ bóng.

### 4.2 Web (HTML/CSS/JS thuần, phục vụ cùng FastAPI)

- Dòng thiết bị demo: device ID + trạng thái active (lấy từ `GET /devices/{id}`); ghi chú “gỡ cài lại app sẽ tạo thiết bị mới”.
- Form: tiêu đề (1–100), nội dung (1–500 sau trim — tách theo ký tự Unicode, không tách surrogate pair), chế độ demo, nút “Gửi thông báo”.
  - Lỗi hiển thị cạnh ô.
  - Nút khóa khi đang gửi; không tự gửi lại khi timeout; hướng dẫn “xem danh sách trước khi gửi mới”.
  - 409 → “Thiết bị chưa sẵn sàng, hãy mở app để đăng ký lại”.
- Bảng: tiêu đề, trạng thái, số lần thử, “thử lại sớm nhất lúc …”, nút xem chi tiết.
- Chi tiết: timeline attempt, bên dưới hoặc trong hộp thoại.
- Tự tải lại ~2s khi tab hoạt động (dùng `visibilitychange` + `setInterval`), dừng khi ẩn.
- Nội dung luôn render bằng `textContent`, không `innerHTML` với dữ liệu người dùng.
- Bảng màu chung với app.

**Sao lưu UX:** giữ job ID gần nhất trong `sessionStorage` để người dùng biết job nào cần xem danh sách nếu POST timeout.

### 4.3 README (mục 11)

- Cấu hình Firebase (Android + credential server), nơi lưu khóa ngoài Git.
- Cách chạy Redis, API, worker trong WSL2 (`rq worker notifi --with-scheduler`).
- Kết nối điện thoại (gồm bước WSL2 / firewall / port forwarding).
- Bảng phân loại lỗi FCM (5.2) đối chiếu phiên bản đã khóa.
- Bảng trạng thái + bảng chuyển trạng thái hợp lệ (5.4).
- Hướng dẫn 4 demo D01–D04.
- Phần giới hạn đã biết (xem §6 dưới).

---

## M5 — Kiểm thử bàn giao và tập trình bày

### 5.1 Checklist kiểm thử tối thiểu (mục 10)

- [ ] D01 — NORMAL: app nhận push thật.
- [ ] D02 — dừng worker êm, gửi 5 yêu cầu riêng, bật lại: 5 job chờ rồi xử lý; API vẫn nhận 202.
- [ ] D03 — FAIL_FIRST_TWO: 2 lỗi MOCK → chờ 5s/10s → lần 3 FCM OK.
- [ ] D04 — ALWAYS_FAIL: đúng 3 attempt → `FAILED`, không thử tiếp.
- [ ] Lỗi form (rỗng, quá 100/500 ký tự).
- [ ] Tắt quyền thông báo → app hiện nút mở cài đặt.
- [ ] Mất mạng khi gọi API → web/app hiện lỗi.
- [ ] Tắt Redis → gửi → 503, job `FAILED` `ENQUEUE_FAILED`.
- [ ] Tắt Redis sau khi đã queue nhưng trước khi worker chạy → job ở `QUEUED` (chấp nhận theo phạm vi), bật lại vẫn xử lý.
- [ ] Restart backend + app (giữ SQLite) → lịch sử còn nguyên.
- [ ] Không lộ `fcm_token`, credential, stack trace trong API/log/UI.
- [ ] Lỗi tạm thời phát sinh exception cho RQ; lỗi vĩnh viễn không lặp.

### 5.2 Tập trình bày

- Kịch bản: vấn đề → queue/worker → retry → D01–D04 → giới hạn.
- Bấm giờ: dành 5–6 phút, D03/D04 mỗi cái ≥15s chờ.
- Chỉ **dừng worker êm** trong demo, không kill giữa lần gửi.
- Quay video dự phòng, ghi rõ “bản quay trước”.

### 5.3 Slide giới hạn (mục 11)

1. Không làm toàn bộ hệ thống trong sách (đa kênh, mẫu thông báo, cài đặt người dùng, giới hạn tần suất).
2. Retry là “ít nhất một lần” → có thể nhận trùng push; dùng job ID làm `tag` để giảm, chưa triệt để.
3. FCM chấp nhận ≠ điện thoại đã nhận ≠ người dùng đã đọc.
4. Khoảng 5s/10s chỉ để demo; hệ thống thật dùng backoff tăng dần và tôn trọng `Retry-After`.
5. Chưa có xác thực; device ID không phải cơ chế bảo mật.
6. `UNKNOWN` chỉ để ghi nhận giới hạn, không có màn hình phục hồi.

---

## 6. Thứ tự ưu tiên khi thiếu thời gian

Cắt giảm theo đúng thứ tự này, **không** đụng đến 4 demo:

1. Phần “đẹp” UI (animation, hiệu ứng) — chỉ giữ đúng bảng màu.
2. Chi tiết timeline của web (dùng chung component tối giản với app).
3. Video dự phòng (chỉ tập bấm giờ).
4. **Không cắt:** D01–D04, retry đúng RQ, phân loại lỗi, README.

---

## 7. Rủi ro và phương án

| Rủi ro | Ảnh hưởng | Giảm thiểu |
|---|---|---|
| Điện thoại không truy cập được backend trong WSL2 | Chặn toàn bộ | Kiểm tra ở M0 bằng `/docs` trên trình duyệt điện thoại trước khi code |
| Firebase credential / sender ID sai | Push không chạy | Kiểm tra ở M1 với Firebase Console trước |
| Emulator không có Play services | Không nhận push | Ưu tiên máy thật; emulator chọn image Google Play |
| Retry RQ không kích hoạt | Không chứng minh đề tài | Test sớm với lỗi MOCK; kiểm tra log “Retrying” |
| RQ job thành công nhưng SQLite ghi lỗi (transaction) | Trạng thái lệch | SQLite là nguồn trạng thái; không giữ transaction trong lúc gọi FCM |
| Job `CREATED` > 30s hoặc `PROCESSING` > 120s | Nghi gián đoạn | Dừng worker, đối chiếu log/RQ, đánh dấu thủ công `UNKNOWN` (không tự đoán) |
| RQ không được bảo trì nổi bật | Cài đặt lỗi | Khóa version trong `requirements.txt`; ghi chú phiên bản trong README |

---

## 8. Quy ước dự án (để tránh trượt phạm vi)

- Một repository: `android/`, `server/` (FastAPI + web static), `docs/` (tài liệu yêu cầu, kế hoạch này), `README.md`.
- Khóa dependency bằng phiên bản cụ thể sau khi chạy thực tế.
- Không thêm: login, admin, multi-device, hẹn giờ, email/SMS, batch, idempotency key, chống trùng server, biểu đồ, auto-recovery, retry nút trên UI, dashboard giám sát worker.
- Mọi thay đổi trạng thái dùng `UPDATE ... WHERE status = '<trạng thái cũ>'` và kiểm tra rowcount.

---

## 9. Nguyên tắc viết code cho phần trạng thái (để tránh lỗi)

- Hàm duy nhất `transition(notification_id, from_states, to_state, **fields)` kiểm tra trạng thái cũ trong câu `UPDATE`.
- `next_retry_at` chỉ đặt khi vào `RETRY_WAIT`; xóa khi bắt đầu attempt mới hoặc kết thúc.
- `error_code`/`error` của `notifications` **chỉ** khi `FAILED`; lỗi từng lần nằm trong `attempts`.
- `attempt_count` = số attempt thực tế đã bắt đầu; attempt được tạo trong cùng transaction tăng `attempt_count` (trước khi gọi FCM để ghi nhận đúng lúc bắt đầu; lỗi bắt đầu lần thử không được tạo attempt).

---

## 10. Định nghĩa “xong”

- [ ] App Kotlin/Compose đúng màu trắng–xám–lam; một trang web điều khiển.
- [ ] Chạy được D01–D04; retry tối đa 3 lần; timeline đối chiếu.
- [ ] Bảng web tự cập nhật; loading, trống, lỗi, lỗi nhập liệu hiển thị.
- [ ] SQLite còn sau restart app/backend.
- [ ] UI phân biệt FCM chấp nhận với thiết bị đã nhận; không lộ token/khóa.
- [ ] Đã chạy các kiểm tra bổ sung mục 10.
- [ ] README đủ Firebase, chạy API/Redis/worker, kết nối điện thoại, bảng lỗi, 4 demo.
- [ ] Slide giới hạn có đủ 5 mục theo mục 11.
