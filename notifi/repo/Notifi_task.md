# NOTIFI — DANH SÁCH CÔNG VIỆC

> Tham chiếu: `Notifi_Mo_ta_yeu_cau.md` (bản chốt 3.1), `Notifi_Ke_hoach_thuc_hien.md`, `Notifi_spec.md`.
> Ký hiệu: `[ ]` chưa làm · `[x]` xong · `[~]` đang làm · `[!]` bị chặn.
> Cột **ID** dùng để tham chiếu khi báo tiến độ. Cột **Phụ thuộc** ghi ID phải xong trước.

---

## Tổng quan theo giai đoạn

| Giai đoạn | Số task | Mục tiêu | Cổng ra (exit gate) |
|---|---|---|---|
| M0 — Môi trường | T01–T08 | Mạng, Redis, Firebase, Android Studio sẵn sàng | `/docs` mở được trên trình duyệt điện thoại |
| M1 — Push end-to-end | T09–T17 | App nhận 1 push thật; device đã đăng ký | Push thật hiện trên điện thoại |
| M2 — Queue & worker | T18–T28 | SQLite, API, Redis/RQ, worker, D02 thô | Worker dừng → 5 job chờ → bật lại → xử lý hết |
| M3 — Retry & lỗi | T29–T39 | Retry RQ, phân loại lỗi, 3 mode demo | D03, D04 pass |
| M4 — UI & README | T40–T53 | App 2 màn, Web, README | UI đủ theo spec §11–§12 |
| M5 — Kiểm thử & trình bày | T54–T63 | Checklist, tập bấm giờ, slide | Bàn giao đủ §11 yêu cầu gốc |

---

## M0 — Chuẩn bị môi trường

| ID | Task | Phụ thuộc | Ghi chú / Định nghĩa xong |
|---|---|---|---|
> Cột trạng thái trong bảng M0: `[x]` = script/sản phẩm đã chuẩn bị xong, `[ ]` = cần chạy/kiểm chứng
> trên máy. Các bước thủ công liệt kê ở `docs/env-notes.md` mục 8.

| ID | Task | Phụ thuộc | Ghi chú / Định nghĩa xong | Trạng thái |
|---|---|---|---|---|
| T01 | Cài WSL2 (Ubuntu) + Python 3.11+ + `venv` (hoặc Docker Desktop theo lựa chọn người dùng) | — | Python 3.11+ chạy được | [x] ✔ 15/11 — dùng Docker Desktop (`python:3.12-slim` → Python 3.12.16); `Ubuntu-24.04` & `setup-wsl.sh` giữ dự phòng |
| T02 | Cài và cấu hình Redis, bind nội bộ | T01 | `redis-cli ping` → PONG; không mở ra ngoài | [x] ✔ 15/11 — `notifi-redis` (`redis:7-alpine` 7.4.12) `PONG`, không publish cổng 6379 (`127.0.0.1:6379` → `False`) |
| T03 | Cài `rq` và kiểm tra `rq worker --with-scheduler` chạy | T02 | Worker khởi động không lỗi | [x] ✔ 15/11 — `rq 3.0.0`, `notifi-worker` (`SimpleWorker --with-scheduler`) `Listening on notifi...` |
| T04 | Tạo project Firebase; tải `google-services.json` (Android) và service account JSON (server) | — | Cả hai file có, service account để **ngoài** repo | [x] ✔ 16/11 — project `app-thongbao-10418`: đã đặt `NOTIFICATION_SYSTEM/app/google-services.json` (`:app:assembleDebug` pass) và `%USERPROFILE%\.notifi\firebase-service-account.json` (ngoài repo, mount `/run/secrets` chỉ đọc vào Docker) |
| T05 | Cài Android Studio, ADB, thiết bị/emulator có Play services | — | `adb devices` thấy máy khi bật | [x] ✔ 16/11 — `adb devices` thấy `emulator-5554` (`Medium_Phone`, `google_apis_playstore`) |
| T06 | Viết FastAPI tối thiểu có `/docs` (không cần business logic) | T01 | `uvicorn` chạy được | [x] ✔ 15/11 — `server/app/main.py` chạy trong `notifi-api`; `/health` (`ok`) và `/docs` (`200`) OK |
| T07 | Cấu hình cho Android gọi được backend + mở `/docs` trên trình duyệt thiết bị/emulator | T06 | **Mở `/docs` trên trình duyệt Android.** Nếu fail → xử lý ngay, không đi tiếp | [x] ✔ 16/11 — đã mở `http://10.0.2.2:8000/docs` trên Chrome của `emulator-5554` (hiển thị Swagger UI + `GET /docs`, `GET /openapi.json` `200 OK`); `setup-net.ps1` sẵn sàng nếu dùng điện thoại thật |
| T08 | Ghi chú IP laptop, cổng backend, cách chạy trong `docs/env-notes.md` | T07 | Tài liệu ngắn, áp dụng lại khi khởi động lại máy | [x] ✔ 15/11 — `docs/env-notes.md` đã điền cấu hình Docker, IP `192.168.1.8`, URL emulator `10.0.2.2:8000`, phiên bản thực tế |

**Cổng M0:** T07 xong — nếu không thì **dừng**, không làm App.

---

## M1 — Push end-to-end tối thiểu

| ID | Task | Phụ thuộc | Định nghĩa xong | Trạng thái |
|---|---|---|---|---|
| T09 | Tạo project Android Studio (Kotlin, Compose, Material 3, minSdk phù hợp), thêm Firebase | T04, T05 | App build & chạy trên điện thoại | [x] ✔ 16/11 — chuyển `NOTIFICATION_SYSTEM/` → `android/`, thêm `BuildConfig.BASE_URL`, cleartext chỉ debug, xin `ACCESS_LOCAL_NETWORK` (Android 37), build & chạy trên `emulator-5554` |
| T10 | `FirebaseMessagingService`: log token, log message; không render UI | T09 | Logcat thấy token & message | [x] ✔ 16/11 — `NotifiMessagingService` log `onNewToken` (debug) và `onMessageReceived`, không render UI trực tiếp |
| T11 | Xin quyền `POST_NOTIFICATIONS` (Android 13+); tạo notification channel `notifi_default` | T09 | App hiện dialog xin quyền | [x] ✔ 16/11 — hiện dialog xin quyền hệ thống, tạo channel `notifi_default` (`IMPORTANCE_HIGH`) |
| T12 | Hiển thị push bằng thông báo hệ thống (`tag` = `job_id`), PendingIntent mở MainActivity kèm `EXTRA_JOB_ID` | T10, T11 | Push hiện khi app foreground và background | [x] ✔ 16/11 — xác minh trên `emulator-5554`: foreground, thay thế bản trùng cùng `tag = job_id`, background và chạm mở kèm `EXTRA_JOB_ID` |
| T13 | Xác minh push bằng Firebase Console gửi thử; sau đó bằng Admin SDK | T12, T04 | Điện thoại nổi push | [x] ✔ 16/11 — xác minh push FCM thật qua Firebase Admin SDK (`firebase-admin 7.8.0`, endpoint tạm `POST /dev/test-push`); gửi thủ công qua web Firebase Console chưa test riêng |
| T14 | Server: khung FastAPI + config (env), cấu trúc thư mục theo spec §3 | T06 | `GET /docs` OK, `config.py` đọc biến môi trường | [x] ✔ 16/11 — `server/app/config.py`, `models.py`, `fcm.py`, `routers/devices.py`, `main.py` |
| T15 | Server: SQLite kết nối (WAL), `schema.sql` với bảng `devices`, hàm khởi tạo DB | T14 | File DB tạo ra khi khởi động | [x] ✔ 16/11 — `server/app/schema.sql` + `db.py` (`WAL`, `foreign_keys=ON`), tự tạo `/app/data/notifi.db` khi khởi động |
| T16 | Server: `POST /devices/register` (upsert `installation_id`) + `GET /devices/{id}` | T15 | Test bằng curl; không trả token | [x] ✔ 16/11 — pass cả test 200/upsert/404/422/400 và log `device reactivated`, không lộ `fcm_token` |
| T17 | Android: sinh/lưu `installation_id` (DataStore), lấy token, gọi register khi start & `onNewToken`; kiểm tra lại khi mở màn hình | T12, T16 | Device ID in ra từ app; `GET /devices/{id}` trả active=true | [x] ✔ 16/11 — `DevicePrefs` + `DeviceRepository`, đã test cả tự đăng ký lại khi `is_active=0` trong SQLite |

**Cổng M1:** Push thật hiện trên điện thoại; device đã đăng ký trong SQLite.

---

## M2 — SQLite đầy đủ + Redis/RQ + worker

| ID | Task | Phụ thuộc | Định nghĩa xong | Trạng thái |
|---|---|---|---|---|
| T18 | Hoàn thiện `schema.sql`: thêm `notifications`, `attempts`, index, CHECK constraints theo spec §5 | T15 | Migrate sạch trên DB mới | [x] ✔ 17/11 — `server/app/schema.sql` đủ 3 bảng + index + CHECK constraints; test migrate từ M1 DB và DB mới pass |
| T19 | `state.py`: hàm `transition()` có điều kiện trạng thái & rowcount; helper `set_next_retry_at`, `clear_next_retry_at` | T18 | Unit test T31 pass | [x] ✔ 17/11 — `server/app/state.py` kiểm tra bảng chuyển trạng thái §6.2 & bất biến `next_retry_at`/`error*`; `test_transitions.py` pass |
| T20 | `queue.py`: kết nối Redis, `enqueue(process_notification, job_timeout=60, retry=...)` (retry để sẵn cho M3) | T03, T18 | Enqueue thủ công được | [x] ✔ 17/11 — `server/app/queue.py` với `job_timeout=60`, `Retry(max=2, interval=[5, 10])`, `NoBackoff` |
| T21 | `POST /notifications`: validate §7.4 (title 1–100, body 1–500, mode), INSERT `CREATED`, enqueue, `CREATED→QUEUED`, trả 202 | T19, T20, T16 | Curl thành công → 202 + J `QUEUED` | [x] ✔ 17/11 — `server/app/routers/notifications.py` + `models.py` (code point UTF-8, giữ nguyên chuỗi gốc); gỡ endpoint tạm M1 `/dev/test-push` |
| T22 | Nhánh enqueue lỗi: `redis.ping` trước → `FAILED/ENQUEUE_FAILED` + 503; timeout enqueue → `UNKNOWN` + 503 kèm ID | T21 | Tắt Redis gửi → 503, job FAILED đúng mã | [x] ✔ 17/11 — test thật khi dừng `notifi-redis` → 503 + `FAILED/ENQUEUE_FAILED`; unit test cả nhánh timeout → 503 + `UNKNOWN` |
| T23 | `GET /notifications?device_id=` (limit 50, giới hạn UUID, 404 device) | T21 | Trả danh sách đúng thứ tự | [x] ✔ 17/11 — trả tối đa 50 bản ghi `created_at DESC, rowid DESC`, không lộ `device_id`/`fcm_token` |
| T24 | `GET /notifications/{id}` kèm `attempts` sắp theo `number` | T23 | Chi tiết đúng | [x] ✔ 17/11 — trả chi tiết J + `attempts` sắp theo `number ASC` |
| T25 | `worker.py`: `process_notification` — đọc J, xác định eligible, `→PROCESSING`, tạo A#1, gọi FCM, `→ACCEPTED_BY_FCM`, xử lý `accepted_at` | T21, T04 | D01 thô chạy được | [x] ✔ 17/11 — `server/app/worker.py` (không giữ transaction khi gọi FCM); đã chạy D01 thô + push thật tới `emulator-5554` |
| T26 | `fcm.py`: gọi Admin SDK, timeout `FCM_CALL_TIMEOUT` 20s; payload `data.job_id`, title, body | T25 | Message đến điện thoại đúng nội dung | [x] ✔ 17/11 — `httpTimeout=20s` (xác minh trong `firebase-admin 7.8.0`), logcat Android nhận đúng `job_id`, `title`, `body` |
| T27 | Cấu hình worker `rq worker notifi --with-scheduler`, `SimpleWorker` | T25 | Worker log hiện attempt tuần tự | [x] ✔ 17/11 — `notifi-worker` chạy `SimpleWorker --with-scheduler`; log hiện tuần tự từng attempt |
| T28 | **Kiểm tra D02 thô:** dừng worker êm → gửi 5 yêu cầu riêng qua curl → tất cả `QUEUED`, API 202 → bật worker → xử lý hết | T27, T23 | 5 J lần lượt `ACCEPTED_BY_FCM` | [x] ✔ 17/11 — dừng `notifi-worker`, gửi 5 job riêng đều trả 202 `QUEUED` (`rq info` = 5 jobs), bật lại worker → cả 5 thành `ACCEPTED_BY_FCM` và hiện trên `emulator-5554` |

**Cổng M2:** D02 chạy được. Không có retry/mock vẫn ở M3.

---

## M3 — Retry, phân loại lỗi, chế độ demo

| ID | Task | Phụ thuộc | Định nghĩa xong |
|---|---|---|---|
| T29 | `fcm.py`: `classify_fcm_error()` trả `RETRY_SHORT / RATE_LIMITED / PERMANENT / UNRECOGNIZED` theo spec §9.2; xử lý `Retry-After` | T26 | T31 test pass; đối chiếu tên lớp với version `firebase-admin` đã khóa |
| T30 | Ghi chú version `firebase-admin` / `rq` thực tế đã kiểm tra + tên lớp lỗi | T29 | Ghi vào `docs/env-notes.md` và README |
| T31 | Unit test: `test_classify.py`, `test_length.py`, `test_transitions.py` | T29, T19 | `pytest` xanh |
| T32 | Worker nhánh lỗi tạm thời: `A=FAILED_TEMP`, `PROCESSING→RETRY_WAIT(next_retry_at=+interval[n])`, **raise exception** để RQ retry | T29, T25 | Log RQ có "Retrying" |
| T33 | Worker nhánh lần 3 lỗi tạm thời: `A=FAILED_TEMP`, `PROCESSING→FAILED(RETRIES_EXHAUSTED)`, raise (RQ đã hết lượt) | T32 | D04 chạy đúng 3 lần |
| T34 | Worker nhánh lỗi vĩnh viễn / không nhận diện / rate-limited: `A=FAILED_PERMANENT`, `PROCESSING→FAILED(...)`, **return bình thường** | T29, T25 | Không có retry; job RQ không failed |
| T35 | `UnregisteredError` → `UPDATE devices SET is_active=0` | T34 | `GET /devices/{id}` trả inactive |
| T36 | Lưu ý "bắt đầu lần thử": xóa `next_retry_at`, xóa `error_code/error` (chỉ có khi FAILED) | T32 | UI hết hiện "thử lại sớm nhất" sau kết thúc |
| T37 | Mode `FAIL_FIRST_TWO`: attempt 1–2 dựng `MockTemporaryError`, attempt 3 gọi FCM | T32 | D03 = 2 FAILED_TEMP/MOCK → ACCEPTED/FCM |
| T38 | Mode `ALWAYS_FAIL`: cả 3 lần MOCK → `FAILED/RETRIES_EXHAUSTED` | T33, T37 | D04 = 3 FAILED_TEMP/MOCK → FAILED |
| T39 | Đảm bảo `attempt_count` tăng khi bắt đầu attempt (transaction ngắn trước khi gọi FCM) | T25 | Count đúng ngay cả khi timeout giữa chừng |

**Cổng M3:** D03 (≥15s), D04 (≥15s) chạy đúng theo log và SQLite.

---

## M4 — App, Web, README

### 4a. App Android

| ID | Task | Phụ thuộc | Định nghĩa xong |
|---|---|---|---|
| T40 | Theme màu spec §6.1 (trắng/xám/lam), Material 3; không dark mode | T09 | App có màu và font nhất quán |
| T41 | Retrofit + DTO: devices, notifications list, detail | T16, T24 | Dữ liệu vào được |
| T42 | Màn Danh sách: header, dòng quyền/kết nối, list item (chữ + icon trạng thái), nút refresh, pull-to-refresh | T41, T23 | Hiển thị đúng |
| T43 | Màn Danh sách: trạng thái loading / trống / lỗi mạng; nút "Mở cài đặt" khi quyền tắt | Cả ba trạng thái đều thấy được |
| T44 | Mở Danh sách: `GET /devices/{id}` → nếu inactive ⇒ tự register lại ⇒ reload | T17, T42 | Tắt active trong DB → mở màn hình → active lại |
| T45 | Màn Chi tiết: nội dung đầy đủ, chip trạng thái, số lần thử, **timeline** attempt, dòng "thử lại sớm nhất lúc", mã lỗi bên dưới | T24 | Timeline đúng D03/D04 |
| T46 | Chạm push (foreground/background) mở đúng chi tiết theo `EXTRA_JOB_ID` | T12, T45 | Cả hai trường hợp mở đúng |
| T47 | Ghi chú "FCM chấp nhận ≠ điện thoại đã nhận" trong chi tiết | T45 | Chữ hiển thị |
| T48 | `BuildConfig.BASE_URL` theo IP laptop; cleartext **chỉ** debug | T07 | App gọi được backend qua mạng |

### 4b. Web

| ID | Task | Phụ thuộc | Định nghĩa xong |
|---|---|---|---|
| T49 | `index.html` / `style.css` / `app.js`; phục vụ qua FastAPI; nhúng `WEB_DEVICE_ID` | T14 | Mở trên trình duyệt laptop OK |
| T50 | Dòng thiết bị demo: ID + trạng thái active (từ `GET /devices/{id}`) + nút làm mới | T16, T49 | Hiển thị đúng |
| T51 | Form: title/body/mode, validate client theo cùng quy tắc, lỗi cạnh ô, nút khóa khi gửi, xử lý 422/409/503/timeout + banner hướng dẫn | T21, T49 | Tất cả lỗi hiển thị đúng §11.3 |
| T52 | Bảng + chi tiết (timeline), auto-reload 2s khi tab active, dừng khi ẩn, render bằng `textContent` | T23, T24, T49 | Bảng tự cập nhật khi chạy D03 |
| T53 | README: Firebase, cách chạy Redis/API/worker trong WSL2, kết nối điện thoại (WSL2/firewall), bảng phân loại lỗi + version, bảng trạng thái, hướng dẫn D01–D04, giới hạn | T30, T52 | Đọc theo README có thể chạy lại được |

**Cổng M4:** UI đủ spec §11–§12; README đủ.

---

## M5 — Kiểm thử, tập trình bày, bàn giao

| ID | Task | Phụ thuộc | Định nghĩa xong |
|---|---|---|---|
| T54 | D01 (NORMAL): app nhận push thật | T48 | Pass |
| T55 | D02 (worker dừng → 5 job → bật lại) qua web | T52 | Pass, API 202 khi worker tắt |
| T56 | D03 (FAIL_FIRST_TWO) | T37, T52 | Pass |
| T57 | D04 (ALWAYS_FAIL) | T38, T52 | Pass |
| T58 | Lỗi form, tắt quyền, mất mạng | T51, T43 | Pass |
| T59 | Enqueue thất bại (Redis tắt → 503) | T22, T51 | Pass |
| T60 | Xác nhận lỗi tạm thời phát sinh exception để RQ retry; lỗi vĩnh viễn không lặp | T32, T34 | Log RQ đối chiếu |
| T61 | Reopen app/backend với cùng SQLite → lịch sử còn | T53 | Pass |
| T62 | Quét bảo mật: response/log không có token/credential/stack trace | T53 | Grep code + kiểm tra response |
| T63 | Tập demo bấm giờ 5–6 phút; chuẩn bị video dự phòng (ghi rõ "quay trước"); slide giới hạn 5 mục | T54–T57 | Kịch bản bấm giờ pass |

**Cổng M5 = Bàn giao:** checklist §10 kế hoạch xong; slide có 5 mục giới hạn.

---

## Backlog kỹ thuật (làm xen khi cần, không phải phạm vi mở rộng)

| ID | Task | Khi nào |
|---|---|---|
| T64 | Log structured (JSON) cho worker: `jid`, `attempt`, `result` — không log token | Bất kỳ |
| T65 | Script `scripts/dev.sh`: khởi động Redis + API + worker | Phục vụ demo |
| T66 | Script `scripts/reset-demo.sh`: xóa DB + flush Redis khi cần reset demo | Phục vụ demo |
| T67 | Test `test_api.py` (422/404/409/503) dùng `httpx`/`TestClient` | Trước T54 |

---

## Ngoài phạm vi — **KHÔNG LÀM**

Đánh dấu để nhắc mình không bị kéo:

- [ ] Đăng nhập / Firebase Auth / Firestore
- [ ] Nhiều người dùng, nhiều thiết bị, quản lý thiết bị
- [ ] Hẹn giờ (`NotBeforeOptions`), email, SMS
- [ ] Batch API, nút gửi hàng loạt
- [ ] Idempotency key, chống trùng phía server
- [ ] Celery, scheduler riêng, Docker bắt buộc
- [ ] Biểu đồ thống kê, dashboard, filter
- [ ] Tự động phục hồi sự cố, UI phục hồi `UNKNOWN`
- [ ] Nút gửi lại yêu cầu cũ
- [ ] Giám sát worker / chỉ báo worker
- [ ] Dark mode / đổi theme
- [ ] Hosting / public Internet

---

## Quy trình báo tiến độ

- Cập nhật `[x]` vào file này khi xong; ghi ngày (`✔ 15/11`).
- Task `[!]` (bị chặn): ghi rõ lý do và ID task đang chờ vào cùng dòng.
- Không bắt đầu M(n+1) khi cổng M(n) chưa pass.
- Không thêm task ngoài phạm vi; nếu cần, ghi vào phần "Ngoài phạm vi" và bàn lại với người đặt yêu cầu.

---

## Ma trận truy vết (yêu cầu gốc → task)

| Yêu cầu (mục) | Task |
|---|---|
| App nhận push, token, quyền (§4, §6.2) | T10, T11, T12, T17 |
| Trang web một trang (§6.3) | T49, T50, T51, T52 |
| API kiểm tra/lưu/enqueue (§4, §7.2) | T21, T22, T23, T24 |
| Worker gửi + retry (§5) | T25, T32, T33, T34, T39 |
| Ba chế độ demo (§5.3) | T37, T38 (+ NORMAL sẵn ở T25) |
| Bốn trạng thái kết thúc / chuỗi trạng thái (§5.4) | T19, T32–T36 |
| Xử lý sự cố tối thiểu (§5.5) | T22, T39, T60 |
| Bảng phân loại lỗi (§5.2) | T29, T30, T31 |
| Schema + API (§7) | T18, T16, T21, T23, T24 |
| Cấu hình mạng/Firebase (§8) | T01–T08, T48 |
| Thứ tự thực hiện (§9) | Toàn bộ cổng M0–M5 |
| Bốn demo + kiểm tra bổ sung (§10) | T54–T61 |
| Tiêu chí bàn giao (§11) | T53, T63, T62 |
