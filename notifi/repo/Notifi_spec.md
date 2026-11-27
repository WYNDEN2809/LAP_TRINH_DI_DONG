# NOTIFI — SPEC KỸ THUẬT

> Phiên bản spec: 1.0 — lập từ *Notifi_Mo_ta_yeu_cau.md* (bản chốt 3.1).
> Spec này **không mở rộng phạm vi**: mọi hành vi ở đây phải suy ra được từ yêu cầu gốc. Chỗ nào yêu cầu để ngỏ, spec ghi rõ *"lựa chọn triển khai"* và lý do.
> Từ viết tắt: **J** = notification (một công việc gửi), **A** = attempt (một lần thực hiện), **D** = device.

---

## 1. Mục tiêu hệ thống

Chứng minh bằng hệ thống chạy thật rằng:

1. API **không phải chờ** quá trình gửi; chỉ đẩy công việc vào queue rồi trả 202.
2. Khi **worker chết**, công việc vẫn nằm trong Redis và được xử lý khi worker bật lại.
3. Khi gặp **lỗi tạm thời**, RQ tự thử lại theo lịch `[5, 10]` giây; tối đa **3 lần thực hiện**.
4. Khi **lỗi liên tục**, dừng sau 3 lần, trạng thái `FAILED` + mã lỗi, không thử tiếp.

Nguồn sự thật về **trạng thái nghiệp vụ** là **SQLite**, không phải trạng thái job trong RQ.

---

## 2. Kiến trúc

```
         ┌────────────── Điện thoại Android ──────────────┐
         │  App (Kotlin/Compose)  ◄── push ── FCM         │
         └───────┬────────────────────────────▲───────────┘
                 │ HTTPS (REST)               │
         ┌───────▼────────────────────────────┼───────────┐
         │  FastAPI (WSL2)                     │           │
         │   - API  /devices, /notifications   │           │
         │   - Serve web tĩnh                  │           │
         └───┬────────────────────┬────────────┼───────────┘
             │                     │ enqueue    │ Firebase Admin SDK
             ▼                     ▼            │
      SQLite (file)         Redis (queue) ─────┘
                                  ▲
                                  │  lấy job
                         RQ worker --with-scheduler
                            (SimpleWorker)
                                  │
                             gọi FCM ────────► Google FCM ──► điện thoại
```

**Bảng thành phần**

| Thành phần | Công nghệ | Chạy ở đâu |
|---|---|---|
| App | Kotlin, Jetpack Compose, Material 3, ViewModel, Retrofit | Điện thoại (ưu tiên máy thật có Play services) |
| API | Python + FastAPI | WSL2 |
| DB | SQLite (file, WAL) | WSL2 (giữ khi restart) |
| Queue | Redis + RQ | WSL2 (chỉ backend/worker truy cập) |
| Worker | `rq worker notifi --with-scheduler` | WSL2 |
| Push | Firebase Cloud Messaging (Firebase Admin SDK) | Google ↔ điện thoại |
| Web | HTML/CSS/JS thuần | Cùng FastAPI |

**Không có:** đăng nhập, Firebase Auth, Firestore, nhiều người dùng/thiết bị, Celery, scheduler riêng, Docker (không bắt buộc), hosting.

---

## 3. Cấu trúc repository

```
notifi/
├── README.md
├── server/
│   ├── requirements.txt          # khóa phiên bản cụ thể sau khi chạy thực tế
│   ├── app/
│   │   ├── main.py               # FastAPI, mount /static
│   │   ├── config.py             # đọc env: DATABASE_URL, REDIS_URL, WEB_DEVICE_ID, credentials path
│   │   ├── db.py                 # kết nối SQLite, schema, helper transaction
│   │   ├── schema.sql            # 3 bảng (xem §5)
│   │   ├── models.py             # Pydantic request/response
│   │   ├── state.py              # transition(), set_next_retry(), clear_next_retry()
│   │   ├── queue.py              # enqueue RQ + xử lý nhánh lỗi enqueue
│   │   ├── fcm.py                # gọi FCM, classify_fcm_error()
│   │   ├── worker.py             # job function process_notification(job_id)
│   │   └── routers/
│   │       ├── devices.py
│   │       └── notifications.py
│   ├── static/
│   │   ├── index.html
│   │   ├── app.js
│   │   └── style.css
│   └── tests/
│       ├── test_classify.py
│       ├── test_length.py
│       └── test_transitions.py
├── android/                      # project Android Studio
└── docs/
    ├── Notifi_Mo_ta_yeu_cau.md
    └── Notifi_spec.md
```

---

## 4. Quy ước dữ liệu

| Quy tắc | Chi tiết |
|---|---|
| ID | UUID4 dạng chuỗi có dấu gạch |
| Thời gian | Lưu **UTC ISO-8601** kèm `Z` (`2026-11-15T08:30:00Z`); UI chuyển giờ địa phương |
| Chuỗi | UTF-8; không strip `title`/`body` khi lưu (strip chỉ để đếm độ dài và validate) |
| Đếm ký tự | Đếm theo **code point Unicode** (`len(str)` của Python; Kotlin `codePointCount`), không đếm byte, không tách surrogate pair |
| Bí mật | `fcm_token`, credential, stack trace **không** xuất hiện ở response hay log |

---

## 5. Cơ sở dữ liệu

### 5.1 Schema

```sql
PRAGMA journal_mode = WAL;

CREATE TABLE devices (
    id              TEXT PRIMARY KEY,           -- UUID4
    installation_id TEXT NOT NULL UNIQUE,       -- UUID4 do app sinh, lưu bền
    fcm_token       TEXT NOT NULL,
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    updated_at      TEXT NOT NULL               -- UTC ISO-8601
);

CREATE TABLE notifications (
    id             TEXT PRIMARY KEY,
    device_id      TEXT NOT NULL REFERENCES devices(id),
    title          TEXT NOT NULL,
    body           TEXT NOT NULL,
    mode           TEXT NOT NULL CHECK (mode IN ('NORMAL','FAIL_FIRST_TWO','ALWAYS_FAIL')),
    status         TEXT NOT NULL CHECK (status IN
                     ('CREATED','QUEUED','PROCESSING','RETRY_WAIT',
                      'ACCEPTED_BY_FCM','FAILED','UNKNOWN')),
    attempt_count  INTEGER NOT NULL DEFAULT 0,
    next_retry_at  TEXT,                        -- chỉ có giá trị ở RETRY_WAIT
    error_code     TEXT CHECK (error_code IS NULL OR error_code IN
                     ('RETRIES_EXHAUSTED','PERMANENT_ERROR','RATE_LIMITED',
                      'UNRECOGNIZED_ERROR','ENQUEUE_FAILED')),
    error          TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    accepted_at    TEXT
);
CREATE INDEX idx_notifications_device_created
    ON notifications(device_id, created_at DESC);

CREATE TABLE attempts (
    id              TEXT PRIMARY KEY,
    notification_id TEXT NOT NULL REFERENCES notifications(id),
    number          INTEGER NOT NULL,           -- 1-based
    started_at      TEXT NOT NULL,
    finished_at     TEXT,                       -- NULL ⇒ không rõ kết quả
    result          TEXT CHECK (result IN ('ACCEPTED','FAILED_TEMP','FAILED_PERMANENT')),
    error_source    TEXT CHECK (error_source IN ('MOCK','FCM','INTERNAL')),
    error_message   TEXT,
    UNIQUE (notification_id, number)
);
CREATE INDEX idx_attempts_notification ON attempts(notification_id, number);
```

### 5.2 Giá trị cố định

| Trường | Giá trị | Nghĩa |
|---|---|---|
| `notifications.status` | 7 giá trị ở §6 | — |
| `notifications.mode` | `NORMAL`, `FAIL_FIRST_TWO`, `ALWAYS_FAIL` | §9.3 |
| `attempts.result` | `ACCEPTED`, `FAILED_TEMP`, `FAILED_PERMANENT` | Kết quả một lần thử |
| `attempts.error_source` | `MOCK`, `FCM`, `INTERNAL` | Nguồn lỗi |
| `notifications.error_code` (chỉ khi `FAILED`) | `RETRIES_EXHAUSTED`, `PERMANENT_ERROR`, `RATE_LIMITED`, `UNRECOGNIZED_ERROR`, `ENQUEUE_FAILED` | §10 |

### 5.3 Bất biến

1. `error_code`/`error` của `notifications` **chỉ** có khi `status = 'FAILED'`.
2. `next_retry_at` **chỉ** khác NULL khi `status = 'RETRY_WAIT'`.
3. `attempt_count = COUNT(attempts WHERE notification_id = J)`.
4. Không giữ transaction ghi SQLite trong lúc gọi FCM.
5. Trạng thái kết thúc `ACCEPTED_BY_FCM`, `FAILED` không tự chuyển tiếp.

---

## 6. Trạng thái và máy trạng thái

### 6.1 Nhãn hiển thị (dùng chung App & Web)

| `status` | Nhãn |
|---|---|
| `CREATED` | Đã tạo |
| `QUEUED` | Đang chờ |
| `PROCESSING` | Đang xử lý |
| `RETRY_WAIT` | Chờ thử lại |
| `ACCEPTED_BY_FCM` | FCM đã chấp nhận |
| `FAILED` | Thất bại |
| `UNKNOWN` | Chưa rõ kết quả |

Icon gợi ý (bắt buộc có icon + chữ, không chỉ màu): `CREATED` ○, `QUEUED` ⏳, `PROCESSING` ↻, `RETRY_WAIT` ⏱, `ACCEPTED_BY_FCM` ✓, `FAILED` ✕, `UNKNOWN` ?

### 6.2 Bảng chuyển trạng thái (nghiêm ngặt)

| Từ | Sang | Do | Điều kiện bổ sung |
|---|---|---|---|
| `CREATED` | `QUEUED` | API | sau khi enqueue thành công |
| `CREATED` | `FAILED` | API | chắc chắn enqueue thất bại → `error_code='ENQUEUE_FAILED'` |
| `CREATED` | `UNKNOWN` | API | enqueue timeout, không rõ kết quả |
| `CREATED`, `QUEUED`, `UNKNOWN` | `PROCESSING` | Worker | **chỉ** khi `attempt_count = 0` (bắt đầu lần 1) |
| `RETRY_WAIT` | `PROCESSING` | Worker | bắt đầu lần thử tiếp theo |
| `PROCESSING` | `ACCEPTED_BY_FCM` | Worker | FCM trả message ID |
| `PROCESSING` | `RETRY_WAIT` | Worker | lỗi tạm thời, còn lượt retry |
| `PROCESSING` | `FAILED` | Worker | lỗi cuối (xem §9) |

**Mọi chuyển trạng thái phải thực hiện bằng UPDATE có điều kiện và kiểm tra rowcount:**

```python
def transition(conn, jid: str, from_states: list[str], to_state: str,
               expect_attempt_count=None, **fields) -> bool:
    set_parts = ["status = ?", "updated_at = ?"] + [f"{k} = ?" for k in fields]
    where = f"id = ? AND status IN ({','.join('?'*len(from_states))})"
    args = [to_state, now_utc(), *fields.values(), jid, *from_states]
    if expect_attempt_count is not None:
        where += " AND attempt_count = ?"
        args.append(expect_attempt_count)
    cur = conn.execute(f"UPDATE notifications SET {', '.join(set_parts)} WHERE {where}", args)
    return cur.rowcount == 1
```

Nếu hàm trả `False` ⇒ worker **không** xử lý tiếp (trạng thái không như mong đợi — ví dụ đã bị đánh dấu `UNKNOWN` thủ công) và kết thúc task bình thường.

---

## 7. API

Base URL: `http://<ip-laptop>:8000`. Định dạng JSON. Không xác thực (theo phạm vi).

### 7.1 Tổng quan

| Method | Path | Mục đích | Mã thành công |
|---|---|---|---|
| `POST` | `/devices/register` | Upsert theo `installation_id` | 200 |
| `GET` | `/devices/{id}` | Trạng thái thiết bị (không trả token) | 200 |
| `POST` | `/notifications` | Tạo một J | 202 |
| `GET` | `/notifications?device_id=...` | Danh sách mới nhất của D, tối đa 50 | 200 |
| `GET` | `/notifications/{id}` | Chi tiết J + danh sách A | 200 |
| `GET` | `/static/...` | Web | 200 |

### 7.2 `POST /devices/register`

**Request**
```json
{ "installation_id": "uuid", "fcm_token": "string (1..4096)" }
```
**Xử lý (một transaction):**
- `INSERT ... ON CONFLICT(installation_id) DO UPDATE SET fcm_token=excluded.fcm_token, is_active=1, updated_at=now`.
- Nếu `fcm_token` đổi giá trị hoặc `is_active` từ 0 → 1: chỉ log mức INFO `device reactivated` (không log token).

**Response 200**
```json
{ "id": "uuid", "is_active": true, "updated_at": "2026-11-15T08:30:00Z" }
```
**Lỗi:** 422 nếu `installation_id` không phải UUID hoặc `fcm_token` rỗng.

### 7.3 `GET /devices/{id}`

**Response 200**
```json
{ "id": "uuid", "is_active": true, "updated_at": "2026-11-15T08:30:00Z" }
```
**Lỗi:** 404 nếu không tồn tại. **Không** trả `fcm_token`, `installation_id`.

### 7.4 `POST /notifications`

**Request**
```json
{ "device_id": "uuid", "title": "Có bài tập mới", "body": "Môn...", "mode": "NORMAL" }
```

**Kiểm tra dữ liệu (thứ tự):**

| # | Điều kiện | Mã lỗi |
|---|---|---|
| 1 | `device_id`, `title`, `body`, `mode` có mặt | 422 |
| 2 | `mode` ∈ {NORMAL, FAIL_FIRST_TWO, ALWAYS_FAIL} | 422 |
| 3 | `len(title.strip())` ∈ [1, 100] | 422 |
| 4 | `len(body.strip())` ∈ [1, 500] | 422 |
| 5 | `device_id` tồn tại và `is_active = 1` | 404 (không có) / 409 (inactive) |

Trả `422` theo dạng FastAPI: `{"detail":[{"loc":["body","title"],"msg":"...","type":"..."}]}` — web đọc `loc` để đặt lỗi cạnh ô.

**Luồng xử lý:**

```
1. INSERT notifications (status='CREATED', attempt_count=0, ...)   ← lưu trước enqueue
2. redis.ping(timeout ~2s)  → lỗi ping ⇒ nhánh "chắc chắn thất bại"
3. queue.enqueue(process_notification, jid, job_timeout=60, retry=Retry(max=2, interval=[5,10]))
4. transition CREATED→QUEUED
```

**Nhánh enqueue lỗi:**

| Tình huống | Phát hiện | DB | HTTP |
|---|---|---|---|
| Chắc chắn thất bại | `redis.ping()` hoặc `enqueue()` ném lỗi kết nối | `CREATED→FAILED`, `error_code=ENQUEUE_FAILED`, `error`=mô tả | **503** `{"detail":"Không đưa được vào hàng đợi","notification_id":...}` |
| Không rõ kết quả | `redis.ping()` trả OK nhưng `enqueue()` timeout | `CREATED→UNKNOWN` | **503** `{"detail":"Chưa rõ yêu cầu đã được tiếp nhận","notification_id":...}` |

Không tự enqueue lại trong mọi trường hợp.

**Response 202**
```json
{ "id": "uuid", "status": "QUEUED", "created_at": "..." }
```

### 7.5 `GET /notifications?device_id=...`

- Thiếu/sai `device_id` (không phải UUID) ⇒ 422.
- Thiết bị không tồn tại ⇒ 404.
- Sắp xếp `created_at DESC`, **giới hạn 50**.

```json
{ "items": [
  { "id": "uuid", "title": "...", "body": "...", "mode": "NORMAL",
    "status": "RETRY_WAIT", "attempt_count": 2,
    "next_retry_at": "2026-11-15T08:30:10Z",
    "error_code": null, "error": null,
    "created_at": "...", "updated_at": "...", "accepted_at": null }
] }
```
- `body` trả **đầy đủ** (app tự cắt hiển thị). Không trả `device_id` (đã biết).
- `next_retry_at` = `null` ngoài `RETRY_WAIT`.

### 7.6 `GET /notifications/{id}`

Trả J ở trên + `attempts`:

```json
{ "...J...",
  "attempts": [
    { "number": 1, "started_at": "...", "finished_at": "...",
      "result": "FAILED_TEMP", "error_source": "MOCK",
      "error_message": "Mock temporary failure" },
    { "number": 2, "started_at": "...", "finished_at": "...",
      "result": "FAILED_TEMP", "error_source": "MOCK",
      "error_message": "Mock temporary failure" },
    { "number": 3, "started_at": "...", "finished_at": "...",
      "result": "ACCEPTED", "error_source": "FCM", "error_message": null }
  ] }
```
- `attempts` sắp theo `number` tăng dần.
- `finished_at = null` ⇒ UI hiển thị "không rõ kết quả".
- Trả cả J đang `QUEUED`/`CREATED`/`UNKNOWN`/`FAILED`; không có endpoint riêng cho UNKNOWN.
- ID không tồn tại ⇒ 404.

### 7.7 Quy tắc lỗi chung

| Mã | Khi nào |
|---|---|
| 400 | body không phải JSON hợp lệ |
| 404 | ID không tồn tại |
| 409 | thiết bị `is_active = 0` → `{"detail":"Thiết bị chưa sẵn sàng, hãy mở app để đăng ký lại"}` |
| 422 | sai định dạng / độ dài |
| 503 | enqueue thất bại / không rõ |

Không trả `fcm_token`, credential, stack trace. Global exception handler trả `{"detail":"Lỗi hệ thống"}` và log `traceback` phía server.

---

## 8. Worker — xử lý một job

Hàm RQ: `process_notification(notification_id: str)`.

```
BƯỚC 0. Đọc J từ SQLite. Không tồn tại ⇒ log & return (kết thúc thường).
BƯỚC 1. Xác định số lần thử hiện tại:
          - status ∈ {CREATED, QUEUED, UNKNOWN} và attempt_count == 0 ⇒ bắt đầu lần 1
          - status == RETRY_WAIT ⇒ bắt đầu lần n = attempt_count + 1
          - khác ⇒ log "state not eligible" & return (không ném exception)
        transition(..., →PROCESSING, clear next_retry_at, accepted_at=NULL)
          - nếu attempt_count==0: thêm điều kiện attempt_count=0
          - rowcount==0 ⇒ return
BƯỚC 2. (transaction ngắn) INSERT attempts(number=n, started_at=now, finished_at=NULL,
                  result=NULL) và UPDATE attempt_count = n.
BƯỚC 3. Cộng đồng: nếu mode sinh lỗi MOCK cho lần n ⇒ dựng ngoại lệ MockTemporaryError.
          Ngược lại: gọi FCM (ngoài transaction).
BƯỚC 4. Phân nhánh kết quả:
          ACCEPTED          → UPDATE attempts(result=ACCEPTED, error_source=FCM,
                                             finished_at, error_message=NULL)
                              transition PROCESSING→ACCEPTED_BY_FCM(accepted_at=now)
          LỖI TẠM THỜI + n<3 → UPDATE attempts(FAILED_TEMP, error_source, msg, finished_at)
                              transition PROCESSING→RETRY_WAIT(next_retry_at=now+interval[n-1])
                              raise MockTemporaryError / FcmTemporaryError   ← để RQ retry
          LỖI TẠM THỜI + n=3  → UPDATE attempts(FAILED_TEMP, error_source, msg, finished_at)
                              transition PROCESSING→FAILED(RETRIES_EXHAUSTED, error=msg)
                              raise ...       ← để RQ kết thúc job ở trạng thái failed (không retry nữa)
          LỖI VĨNH VIỄN       → UPDATE attempts(FAILED_PERMANENT, error_source, msg, finished_at)
                              transition PROCESSING→FAILED(PERMANENT_ERROR | UNRECOGNIZED_ERROR)
                              return          ← kết thúc BÌNH THƯỜNG, không ném
          RATE_LIMITED        → UPDATE attempts(FAILED_PERMANENT, error_source, msg, finished_at)
                              transition PROCESSING→FAILED(RATE_LIMITED, error=...)
                              return          ← kết thúc BÌNH THƯỜNG
```

**"Lỗi tạm thời + n=3 ném exception"** — spec lựa chọn ném exception để RQ ghi job là failed (khớp thực thi `Retry` của RQ). Trạng thái nghiệp vụ **vẫn là SQLite = `FAILED`**; RQ không retry thêm vì đã hết `max=2`.

**Cấu hình job RQ** (lúc `enqueue`):
```python
queue.enqueue(
    "app.worker.process_notification",
    jid,
    job_timeout=60,
    retry=Retry(max=2, interval=[5, 10]),
)
```

**Cấu hình worker**
```bash
rq worker notifi --with-scheduler
```
- Python: `WORKER_NAME=notifi`, `worker_class=rq.worker.SimpleWorker` (nhận một job/lần, không prefetch → quan sát attempt tuần tự).
- Không dùng `sleep`, không tự enqueue job retry ở bất kỳ đâu.
- Timeout gọi FCM (`FCM_CALL_TIMEOUT`, mặc định **20 giây**) < `job_timeout` (60s). Kiểm tra thực tế khi triển khai và chỉnh trong `config.py`.

**Khi worker bị dừng êm (Ctrl+C):** job đang chạy được RQ trả về queue (SimpleWorker) hoặc bị chuyển sang failed theo RQ — spec không cài đặt xử lý thêm; worker bật lại sẽ tiếp tục xử lý. Đây là điểm cần quan sát trong D02.

---

## 9. Phân loại lỗi và retry

### 9.1 Lịch retry

| Attempt | Nếu lỗi tạm thời | Hành vi |
|---|---|---|
| 1 | chờ 5 giây | `RETRY_WAIT`, `next_retry_at = t1 + 5s` |
| 2 | chờ 10 giây | `RETRY_WAIT`, `next_retry_at = t2 + 10s` |
| 3 | — | `FAILED`, `RETRIES_EXHAUSTED` |

Khoảng 5/10 giây là **thời gian chờ tối thiểu**, RQ scheduler có thể khởi động muộn hơn.
UI hiển thị "thử lại sớm nhất lúc {giờ địa phương}".

### 9.2 `classify_fcm_error(exc) -> FcmOutcome`

Tập trung trong `app/fcm.py`; đối chiếu tên lớp với phiên bản `firebase-admin` đã khóa trong `requirements.txt` và ghi lại trong README.

| Nhóm | Điều kiện nhận dạng | Kết quả | Ghi vào attempts | Ghi vào notifications | RQ |
|---|---|---|---|---|---|
| **RETRY_SHORT** | `UnavailableError`, `InternalError` (không có `Retry-After`), timeout/mất mạng khi gọi (`requests`/`httpx` Timeout, ConnectionError, `google.auth` transient) | lỗi tạm thời | `FAILED_TEMP` / `FCM` | `RETRY_WAIT` hoặc `FAILED(RETRIES_EXHAUSTED)` | ném exception để retry |
| **RATE_LIMITED** | `QuotaExceededError`/`ResourceExhaustedError`, hoặc bất kỳ phản hồi HTTP nào có header `Retry-After` | không retry | `FAILED_PERMANENT` / `FCM` | `FAILED` / `RATE_LIMITED`; `error` ghi `retry_after=<n>s` nếu có | return thường |
| **PERMANENT** | `UnregisteredError`, `SenderIdMismatchError`, `InvalidArgumentError` | không retry | `FAILED_PERMANENT` / `FCM` | `FAILED` / `PERMANENT_ERROR` | return thường |
| **UNRECOGNIZED** | `ThirdPartyAuthError`, `InvalidApnsCredentialError`, lỗi cấu hình (`ValueError` do credential), lỗi khác chưa nhận diện | không retry | `FAILED_PERMANENT` / `FCM` | `FAILED` / `UNRECOGNIZED_ERROR`, `error` = `{class}: {message}` | return thường |

**Token không hợp lệ** (`UnregisteredError`): hoàn tất ghi attempt/J, sau đó `UPDATE devices SET is_active=0 WHERE id=?`. Web đọc trạng thái này bằng `GET /devices/{id}` (bảng ngoài auto-reload không cần).

Lỗi nội bộ của **worker** (ví dụ SQLite lỗi) → `error_source = INTERNAL`; nếu xảy ra trong bước gọi FCM não bộ → vẫn coi là `UNRECOGNIZED_ERROR` để tránh retry vô hạn.

### 9.3 Chế độ demo

| Mode | Attempt 1 | Attempt 2 | Attempt 3 |
|---|---|---|---|
| `NORMAL` | FCM thật | — | — |
| `FAIL_FIRST_TWO` | MOCK temporary (raise `MockTemporaryError`) | MOCK temporary | FCM thật |
| `ALWAYS_FAIL` | MOCK temporary | MOCK temporary | MOCK temporary → `FAILED / RETRIES_EXHAUSTED` |

- `MockTemporaryError` là lớp con **không** của lỗi FCM; phân loại của mode MOCK đi trực tiếp nhánh `RETRY_SHORT`, `error_source = MOCK`.
- Nếu trong `FAIL_FIRST_TWO`, attempt 3 gọi FCM gặp lỗi thật → xử lý theo §9.2 (vd. tạm thời ⇒ 3 lần đã hết ⇒ `RETRIES_EXHAUSTED`).
- Mode lưu theo từng J, không đổi sau khi tạo.

### 9.4 Ví dụ timeline hiển thị

- D03: `Lần 1 lỗi → chờ 5 giây → lần 2 lỗi → chờ 10 giây → lần 3 FCM chấp nhận`
- D04: `Lần 1 lỗi → chờ 5 giây → lần 2 lỗi → chờ 10 giây → lần 3 lỗi → Đã dừng (thử lại quá số lần)`

---

## 10. Từ điển lỗi (hiển thị UI)

| `error_code` | Câu tiếng Việt |
|---|---|
| `RETRIES_EXHAUSTED` | Thử lại quá số lần cho phép (3 lần) |
| `PERMANENT_ERROR` | Lỗi vĩnh viễn từ FCM — không thử lại |
| `RATE_LIMITED` | FCM yêu cầu chờ lâu hơn — đã dừng, không thử lại tự động |
| `UNRECOGNIZED_ERROR` | Lỗi chưa nhận diện được — không thử lại |
| `ENQUEUE_FAILED` | Không đưa được vào hàng đợi |

Nội dung kỹ thuật (`error`) hiển thị **bên dưới timeline**, cỡ nhỏ hơn.

---

## 11. Web (trang điều khiển)

### 11.1 Cấu hình

- Server nhúng device ID demo vào `/static/index.html` lúc phục vụ (`{{WEB_DEVICE_ID}}` → biến JS). Nếu để trống ⇒ web hiện thông báo "Chưa cấu hình thiết bị demo".
- Session ID gần nhất lưu ở `sessionStorage["notifi.lastJobId"]`.

### 11.2 Bố cục

```
┌─ Notifi ───────────────────────────────────────────────┐
│ Thiết bị demo: 3f2a…  ● Đang hoạt động   [Làm mới]     │
├─ Gửi thông báo ─────────────────────────────────────────┤
│ Tiêu đề  [                             ]  0/100        │
│ Nội dung [                             ]  0/500        │
│ Kịch bản [Bình thường ▾]                               │
│ [Gửi thông báo]                                         │
├─ Lịch sử ───────────────────────────────────────────────┤
│ Tiêu đề | Trạng thái | Lần thử | Thử lại | [Xem]       │
└─────────────────────────────────────────────────────────┘
```

### 11.3 Hành vi

| Tình huống | Hành vi |
|---|---|
| Form | Kiểm tra phía client bằng **cùng quy tắc §7.4 #2–4** (trim + code point). Lỗi hiển thị ngay dưới ô. |
| Lỗi 422 từ server | Đọc `detail[].loc` → đặt lỗi cạnh ô tương ứng (`body.title`, `body.body`, …). |
| Đang gửi POST | Nút khoá, đổi label "Đang gửi…". **Không** tự retry POST khi timeout. |
| POST thành công (202) | Xoá form, thêm row mới (hoặc tải lại ngay), lưu `lastJobId`. |
| POST timeout / mạng lỗi | Hiện banner: "Chưa rõ yêu cầu đã được tiếp nhận. Hãy xem danh sách bên dưới trước khi gửi lại." + sau đó auto-reload bảng 1 lần. |
| 503 `ENQUEUE_FAILED` | Banner đỏ "Không gửi được, hãy thử lại sau". |
| 503 `UNKNOWN` | Banner vàng "Chưa rõ kết quả" + ID job; hướng dẫn xem danh sách. |
| 409 | Banner "Thiết bị chưa sẵn sàng, hãy mở app để đăng ký lại". |
| Thiết bị inactive (qua `GET /devices/{id}`) | Dòng thiết bị đổi thành "Chưa hoạt động" (chấm xám + chữ). |
| Bảng | Cột: tiêu đề, trạng thái, số lần thử, thử lại sớm nhất, nút "Xem". Trạng thái có icon + chữ. |
| Chi tiết | Mở/xoá dưới bảng hoặc `dialog`. Hiển thị timeline từ `attempts` + mã lỗi. |
| Auto-reload | Interval 2000 ms khi `document.visibilityState === "visible"`; sự kiện `visibilitychange` dừng/tiếp tục. Tắt khi tab ẩn. |
| Render dữ liệu | Luôn `textContent`/`createElement`; **không** `innerHTML` với dữ liệu server/user. |
| Loading / trống / lỗi | Skeleton hoặc "Đang tải…"; "Chưa có thông báo"; banner "Lỗi kết nối". |

D02: người dùng bấm gửi 5 lần riêng — không có nút gửi hàng loạt.

---

## 12. App Android

### 12.1 Màn hình 1 — Danh sách

| Phần | Nội dung |
|---|---|
| Header | "Notifi" |
| Dòng cấp quyền/kết nối | "Thông báo: Bật" / "Tắt" (kèm nút "Mở cài đặt" khi tắt); "Kết nối: OK / Lỗi" |
| List | Mỗi item: tiêu đề, nội dung (tối đa 2 dòng ellipsis), giờ (`HH:mm`) hoặc "Hôm qua", chip trạng thái (icon + nhãn §6.1) |
| Refresh | Nút làm mới + pull-to-refresh |
| Trạng thái rỗng | "Chưa có thông báo" |
| Trạng thái lỗi | "Không thể kết nối máy chủ" + "Thử lại" |

**Hành động mỗi lần mở màn hình:**
1. Gọi `GET /devices/{id}`. Nếu `is_active = false` ⇒ gọi `POST /devices/register` (dùng `installation_id` đã lưu) ⇒ cập nhật device ID mới trong DataStore.
2. Gọi `GET /notifications?device_id={id}`.

### 12.2 Màn hình 2 — Chi tiết

- Tiêu đề, nội dung đầy đủ (read-only).
- Chip trạng thái + "Số lần thử: n".
- **Timeline** (dòng chữ + mốc ↑/↓):
  ```
  ✓ Lần 1  08:30:01  lỗi — chờ 5 giây
  ✓ Lần 2  08:30:07  lỗi — chờ 10 giây
  ✓ Lần 3  08:30:18  FCM chấp nhận
  ```
  - Nếu J đang `RETRY_WAIT`: thêm dòng cuối "⏱ Thử lại sớm nhất lúc HH:mm:ss".
  - Attempt có `finished_at = null`: "không rõ kết quả".
- **Mã lỗi** (nếu `FAILED`): câu từ §10 + `error` kỹ thuật, cỡ chữ nhỏ hơn, bên dưới timeline.
- Ghi chú nhỏ: "FCM chấp nhận nghĩa là yêu cầu đã gửi tới FCM, không chắc điện thoại đã nhận."

### 12.3 Đăng ký, token, quyền

| Sự kiện | Hành động |
|---|---|
| App start | Sinh/đọc `installation_id` (UUID4, DataStore); đọc token hiện tại; gọi `POST /devices/register`. Lưu `device_id`. |
| `onNewToken` | Gọi `POST /devices/register` (kèm installation_id + token mới) → lưu `device_id`. |
| Mở Danh sách / sau token đổi | `GET /devices/{id}` → nếu inactive thì tự đăng ký lại. |
| Android 13+ | Xin `POST_NOTIFICATIONS`; nếu tắt → hiện "Mở cài đặt". |
| Notification channel | Tạo một channel `notifi_default`, importance HIGH, ID cố định. |
| Hiển thị push | `FirebaseMessagingService.onMessageReceived` — chỉ dùng thông báo hệ thống (hoặc chỉ vẽ; **không cả hai**). Notification ID = hash của `job_id`; `tag` = `job_id` (giảm trùng). |
| Chạm push | `PendingIntent` mở MainActivity với `EXTRA_JOB_ID`; MainActivity đọc và mở màn chi tiết (foreground & background). |

### 12.4 Chế độ xử lý (chọn một)

**Lựa chọn triển khai:** dùng thông báo hệ thống (`NotificationManager.notify`) từ `onMessageReceived` cho **mọi** message — đơn giản nhất và tránh trùng. `data` message luôn được xử lý kể cả foreground.

### 12.5 Cấu hình

- `BASE_URL` trong `local.properties`/`BuildConfig` theo IP laptop. Cho phép `http://` (cleartext) **chỉ** ở build `debug` (`networkSecurityConfig` giới hạn theo IP hoặc `usesCleartextTraffic` ở manifest debug).

---

## 13. Luồng end-to-end

### 13.1 NORMAL (D01)

```
Web ─POST /notifications─► FastAPI
                          ├ INSERT J (CREATED)
                          ├ redis.ping → OK
                          ├ enqueue(process_notification, retry=Retry(max=2,[5,10]))
                          └ CREATED→QUEUED  ──202──► Web
RQ worker ─ take job ─► process_notification
          ├ QUEUED→PROCESSING (attempt_count=0→1, insert A#1)
          ├ FCM send → message id
          ├ A#1 = ACCEPTED/FCM
          └ PROCESSING→ACCEPTED_BY_FCM (accepted_at)
FCM ─► điện thoại (push, tag=job_id)
```

### 13.2 FAIL_FIRST_TWO (D03)

```
Attempt 1: MOCK → A#1=FAILED_TEMP/MOCK → RETRY_WAIT (next_retry_at=+5s) → raise
   (RQ scheduler: +~5s)
Attempt 2: RETRY_WAIT→PROCESSING (count=2, A#2) → MOCK → RETRY_WAIT (+10s) → raise
   (RQ scheduler: +~10s)
Attempt 3: RETRY_WAIT→PROCESSING (count=3, A#3) → FCM thật → ACCEPTED_BY_FCM
```

### 13.3 ALWAYS_FAIL (D04)

Attempts 1–2 như trên; Attempt 3: MOCK → `FAILED / RETRIES_EXHAUSTED` → raise (RQ job failed, không retry nữa).

### 13.4 Worker dừng (D02)

Redis còn chạy, queue giữ 5 job ở `QUEUED` (đã ghi SQLite `QUEUED` sau enqueue). API vẫn trả 202. Worker bật lại ⇒ lấy theo thứ tự FCFS của RQ.

---

## 14. Cấu hình (biến môi trường)

| Biến | Mặc định | Ghi chú |
|---|---|---|
| `DATABASE_PATH` | `./data/notifi.db` | Giữ khi restart |
| `REDIS_QUEUE_NAME` | `notifi` | |
| `REDIS_PORT` | `6379` | |
| `QUEUE_TIMEOUT_SEC` | 5 | timeout `enqueue()` trước khi coi `UNKNOWN` |
| `FCM_CREDENTIALS_PATH` | — | Ngoài repo, quyền chỉ user chạy |
| `FCM_CALL_TIMEOUT` | `20` | < job_timeout 60 |
| `WEB_DEVICE_ID` | — | Device ID cho web |
| `TZ_DISPLAY` | hệ thống | UI Android/web dùng timezone máy |

---

## 15. Bảo mật / giới hạn đã chấp nhận

- Không đăng nhập; `device_id` không phải cơ chế bảo mật.
- Backend chỉ mở cho mạng thử nghiệm; firewall giới hạn nguồn.
- Redis chỉ bind `127.0.0.1` (hoặc mạng WSL nội bộ).
- Không có chống trùng ở server; retry là **at-least-once** (có thể nhận 2 push).
- `UNKNOWN` chỉ để ghi nhận giới hạn; không có UI/cơ chế phục hồi.
- SQLite và Redis không có transaction chung (đã xử lý tối thiểu theo §7.4).

---

## 16. Kiểm thử và tiêu chí chấp nhận

### 16.1 Unit test (server)

| Test | Kiểm tra |
|---|---|
| `test_classify` | Mỗi lớp lỗi ⇒ mã kết quả đúng §9.2; `Retry-After` ⇒ `RATE_LIMITED` |
| `test_length` | 100/101 ký tự cho title, 500/501 cho body; emoji/zalgo không tách surrogate |
| `test_transitions` | Chuyển đúng bảng §6.2 thành công; chuyển ngoài bảng ⇒ rowcount=0 |
| `test_enqueue_failure` | Redis down ⇒ `FAILED/ENQUEUE_FAILED` + 503 |
| `test_api` | 422/404/409/503 có thể xảy ra khi test |

### 16.2 Kiểm thử thủ công (D01 bổ sung)

Xem thẻ test chi tiết trong *Notifi_Ke_hoach_thuc_hien.md §5.1*. Phải có mục:

| Mã | Kết quả kỳ vọng |
|---|---|
| D01 | `ACCEPTED_BY_FCM`, điện thoại nhận push |
| D02 | 5 J `QUEUED` khi worker dừng, API 202, bật worker → tất cả `ACCEPTED_BY_FCM` |
| D03 | 2 attempt `FAILED_TEMP/MOCK`, chờ 5/10s, attempt 3 `ACCEPTED/FCM` |
| D04 | 3 attempt `FAILED_TEMP/MOCK`, `FAILED/RETRIES_EXHAUSTED` |
| Form | 422 hiển thị cạnh ô |
| Quyền tắt | App hiện "Mở cài đặt" |
| Mất mạng | Web/App hiện lỗi |
| Redis tắt khi gửi | 503 + `FAILED/ENQUEUE_FAILED` |
| Reopen | Dữ liệu còn |

### 16.3 Tiêu chí chấp nhận (Definition of Done)

- [ ] App Kotlin/Compose đúng màu; hai màn hình; timeline đúng.
- [ ] Web một trang; form, bảng, chi tiết, auto-reload 2s khi tab active.
- [ ] D01–D04 pass.
- [ ] Retry tối đa 3; lỗi tạm thời thực sự ném exception cho RQ; lỗi vĩnh viễn không lặp.
- [ ] `GET /devices/{id}`, `GET /notifications/{id}` không lộ token.
- [ ] README đủ theo M4.3 của kế hoạch.
- [ ] Slide giới hạn đủ 5 mục theo mục 11 yêu cầu gốc.

---

## 17. Spec này để ngỏ gì (không phải phạm vi mở rộng)

| Điểm | Lựa chọn spec đưa ra |
|---|---|
| Tên/hành vi chính xác câu từ lỗi template | Theo §10; có thể chỉnh chữ trong UI, không đổi cơ chế |
| Cách xử lý job đang chạy khi tắt worker bằng Ctrl+C | Nhờ RQ; không cài thêm. Ghi nhận kết quả trong D02 |
| Số `QUEUE_TIMEOUT_SEC` cụ thể | 5s — chỉnh khi kiểm tra thực tế |
| Thứ tự hiển thị item trong danh sách App | **Mới nhất trước** (theo `created_at DESC` của API) |

Bất kỳ đề xuất vượt danh sách trên cần đối chiếu §2 "Phạm vi chốt" của yêu cầu gốc trước khi làm.
