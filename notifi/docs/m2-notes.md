# Ghi chú thực hiện — M2 (SQLite đầy đủ + Redis/RQ + worker)

> Tài liệu tóm tắt những gì đã làm, các file đã thêm/thay đổi và cách luồng M2 (T18–T28) hoạt động.
> Tham chiếu: `repo/Notifi_spec.md`, `repo/Notifi_task.md`.

---

## 1. Phạm vi và mục tiêu M2

- Hoàn thiện schema SQLite (`devices`, `notifications`, `attempts`), máy trạng thái kiểm soát chuyển trạng thái nguyên tử, các endpoint `/notifications`, hàng đợi Redis/RQ và worker `SimpleWorker`.
- Chứng minh luồng **D02 thô**: API trả `202` và đẩy job vào queue; khi **worker dừng**, các job vẫn chờ trong Redis ở trạng thái `QUEUED`; khi bật lại worker, toàn bộ được xử lý tuần tự qua FCM tới thiết bị (chưa có retry/mock — để ở M3).

---

## 2. Các thay đổi chính

### Backend (`server/app/`)
- `schema.sql`: thêm bảng `notifications` (7 trạng thái, 3 mode, 5 `error_code`), bảng `attempts` (`UNIQUE (notification_id, number)`), index `idx_notifications_device_created` và `idx_attempts_notification`.
- `db.py`: bổ sung helper `utc_after(seconds)` định dạng UTC ISO-8601 (`Z`) chuẩn bị cho `next_retry_at`.
- `state.py` *(mới)*:
  - `transition(conn, jid, from_states, to_state, expect_attempt_count=None, **fields)`: đối chiếu bảng chuyển trạng thái hợp lệ (spec §6.2), cập nhật có điều kiện `WHERE ... status IN (...)` và kiểm tra `rowcount == 1`.
  - Ép bất biến: `CREATED`/`QUEUED`/`UNKNOWN -> PROCESSING` chỉ chạy khi `attempt_count = 0`; tự động xóa `next_retry_at` ngoài `RETRY_WAIT` và xóa `error_code`/`error` ngoài `FAILED`.
  - Bổ sung `set_next_retry_at()` và `clear_next_retry_at()`.
- `queue.py` *(mới)*:
  - Kết nối Redis với `NoBackoff()` và `retry_on_timeout=False` (không tự enqueue lại).
  - `enqueue_notification(notification_id)`: `redis.ping()` trước (`PING_TIMEOUT_SEC = 2.0`), rồi `queue.enqueue("app.worker.process_notification", notification_id, job_id=notification_id, job_timeout=60, retry=Retry(max=2, interval=[5, 10]))` (`QUEUE_TIMEOUT_SEC = 5`).
  - Phân tách `EnqueueFailedError` (lỗi ping / kết nối) và `EnqueueTimeoutError` (ping OK nhưng enqueue timeout).
- `models.py`: gỡ `DevTestPushRequest`/`DevTestPushResponse`; thêm `NotificationCreateRequest` (validate `len(title.strip())` 1–100, `len(body.strip())` 1–500 theo code point Unicode và giữ nguyên chuỗi gốc khi lưu), `NotificationCreateResponse`, `NotificationItemResponse`, `NotificationListResponse`, `AttemptResponse`, `NotificationDetailResponse`.
- `routers/notifications.py` *(mới)*:
  - `POST /notifications` (`202`): kiểm tra device (`404` / `409`), lưu `CREATED` trong transaction ngắn, đóng transaction trước khi gọi Redis; xử lý lỗi enqueue (`503` + `FAILED/ENQUEUE_FAILED` hoặc `UNKNOWN`); thành công thì chuyển `CREATED -> QUEUED` (nếu worker đã lấy job trước thì đọc lại trạng thái hiện tại).
  - `GET /notifications?device_id=`: kiểm tra UUID (`422`) và tồn tại device (`404`), trả tối đa 50 bản ghi theo `created_at DESC, rowid DESC`, không trả `device_id` hay `fcm_token`.
  - `GET /notifications/{notification_id}`: trả chi tiết job kèm `attempts` sắp theo `number ASC`.
- `worker.py` *(mới)*:
  - Cài đặt `process_notification(notification_id)`: đọc job, kiểm tra điều kiện hợp lệ (`CREATED`/`QUEUED`/`UNKNOWN` với `attempt_count = 0`, hoặc `RETRY_WAIT`), chuyển `PROCESSING` + tạo `attempts` + tăng `attempt_count` trong một transaction ngắn; đóng transaction trước khi gọi `send_fcm_message` (`FCM_CALL_TIMEOUT = 20s` trong `fcm.py`); xong ghi `attempts` (`ACCEPTED`/`FCM`) và chuyển `ACCEPTED_BY_FCM` kèm `accepted_at`.
  - Cấu hình `StreamHandler` mức `INFO` riêng khi chạy trong `rq worker` (vì `rq` không gắn handler cho root logger).
- `main.py`: cập nhật `version="0.2-m2"`, mount `notifications.router`, gỡ endpoint tạm M1 `/dev/test-push`.

### Kiểm thử & theo dõi tiến độ
- `server/tests/` *(mới)*: thêm `test_transitions.py`, `test_length.py`, `test_m2_api.py` (dùng `unittest`, tương thích `pytest`).
- `repo/Notifi_task.md`: đánh dấu hoàn thành `[x]` cho T18–T28.

---

## 3. Cách hoạt động

1. **Tiếp nhận yêu cầu (`POST /notifications`):**
   - Kiểm tra dữ liệu (`400`/`422`) và trạng thái thiết bị (`404`/`409`) → lưu bản ghi `CREATED` vào SQLite và commit ngay.
   - `redis.ping()` → enqueue job vào hàng đợi `notifi` với `job_timeout=60` và cấu hình sẵn `Retry(max=2, interval=[5, 10])` → chuyển `CREATED -> QUEUED` → trả `202`.
   - Nếu Redis không khả dụng: chuyển `CREATED -> FAILED` (`error_code = ENQUEUE_FAILED`) và trả `503`; nếu timeout lúc enqueue: chuyển `CREATED -> UNKNOWN` và trả `503` kèm `notification_id`.
2. **Xử lý bất đồng bộ (`notifi-worker`):**
   - `SimpleWorker --with-scheduler` lấy từng job từ Redis → mở transaction ngắn chuyển `PROCESSING`, chèn `attempts` #1 và tăng `attempt_count = 1`.
   - Đóng transaction, gọi FCM qua Admin SDK (`httpTimeout = 20s`, payload `data: {job_id, title, body}`) → mở transaction ngắn cập nhật `attempts` thành `ACCEPTED` và chuyển job sang `ACCEPTED_BY_FCM` (lưu `accepted_at`).
   - Khi worker dừng (`docker compose stop worker`), API vẫn tiếp nhận `202` và Redis giữ job; khi bật lại worker, các job `QUEUED` được xử lý lần lượt theo thứ tự FIFO.

---

## 4. Lưu ý kỹ thuật & kết quả kiểm chứng

- **Xếp thứ tự khi gửi dồn trong cùng giây:** `now_utc()` lưu độ phân giải giây (`%Y-%m-%dT%H:%M:%SZ`), nên `GET /notifications` dùng `ORDER BY created_at DESC, rowid DESC` để nhiều job tạo trong cùng một giây vẫn giữ đúng thứ tự mới nhất trước.
- **Không giữ write lock SQLite khi gọi FCM:** đã xác minh trong unit test rằng đọc/ghi SQLite đồng thời vẫn thực hiện được trong lúc `send_fcm_message` đang chạy.
- **Đã kiểm chứng thực tế:**
  - **Unit tests trong `notifi-api`** (`python -m unittest discover -s /app/tests -v`): **13/13 pass** (migrate từ DB M1, bảng chuyển trạng thái §6.2 & bất biến, đếm code point emoji/zalgo không strip khi lưu, `400`/`422`/`404`/`409`/`503` mocked enqueue/timeout, giới hạn 50 bản ghi, lock DB của worker).
  - **D01 thô + FCM thật tới `emulator-5554`:** `POST /notifications` (`NORMAL`) → `202` `QUEUED` → worker xử lý thành `ACCEPTED_BY_FCM` (`attempt_count = 1`), logcat Android hiển thị thông báo với `tag = 6d5dc179-eff5-41db-9302-d365238235bc`.
  - **D02 thô (T28):** dừng `notifi-worker`, gửi 5 request `POST /notifications` riêng → cả 5 trả `202` ở trạng thái `QUEUED` (`rq info` ghi nhận 5 job chờ); bật lại `notifi-worker` → xử lý tuần tự cả 5 job sang `ACCEPTED_BY_FCM` và logcat `emulator-5554` nhận đủ cả 5 push.
  - **Tắt Redis (T22):** `docker compose stop redis` → `POST /notifications` trả `503`, `GET /notifications/{id}` ghi nhận `FAILED` / `ENQUEUE_FAILED` (`attempt_count = 0`), sau đó đã bật lại Redis/worker bình thường.
  - **Bảo mật log/response:** kiểm tra `GET /notifications/{id}` và `docker compose logs api worker` không lộ `fcm_token` hay credential.
