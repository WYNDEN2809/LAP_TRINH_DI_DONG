# Notifi — Hệ Thống Gửi Thông Báo Đẩy Bất Đồng Bộ

**Notifi** là hệ thống gửi thông báo đẩy (Push Notification) bất đồng bộ từ Web điều khiển tới ứng dụng Android qua **Firebase Cloud Messaging (FCM)**, xây dựng với **FastAPI**, **PostgreSQL 16**, **Redis 7 / RQ**, **Sweeper** và **Android Kotlin / Jetpack Compose**.

## Tính năng chính

- **Tiếp nhận bất đồng bộ (Non-blocking API):** `POST /notifications` lưu trạng thái `CREATED` vào PostgreSQL trước, sau đó đẩy job vào Redis/RQ rồi trả ngay `202 Accepted`.
- **Máy trạng thái nguyên tử (`transition()` CAS):** Quản lý vòng đời `CREATED → QUEUED → PROCESSING → RETRY_WAIT → ACCEPTED_BY_FCM / FAILED / UNKNOWN` với DB là nguồn sự thật duy nhất.
- **Hàng đợi ưu tiên & Tự động Retry có phân loại lỗi:**
  - Phân hàng đợi `notifi:high`, `notifi:default`, `notifi:bulk` trên Redis AOF.
  - Tự động thử lại tối đa 3 lần (exponential backoff + jitter, tôn trọng `Retry-After`) cho lỗi tạm thời/`RATE_LIMITED`; dừng ngay với lỗi vĩnh viễn (`UnregisteredError` tự vô hiệu hóa thiết bị).
- **Hàng đợi lỗi (DLQ — `dead_letters`) & Gửi thử lại:** Thông báo thất bại sau khi hết lượt retry được tự động lưu vào `dead_letters`, cho phép xem và gửi thử lại từng tin (`POST /notifications/{id}/retry`), gửi lại từ DLQ (`POST /dlq/replay`) hoặc bỏ qua (`POST /dlq/{id}/discard`) ngay trên Web Console.
- **Theo dõi vòng đời sự kiện (Event Tracking):** Ứng dụng Android bắt đủ phễu `DELIVERED → DISPLAYED / DISPLAY_BLOCKED → OPENED / DISMISSED`, lưu bền trong hàng đợi cục bộ `EventQueue` và đồng bộ qua `WorkManager` về `POST /events` (khử trùng 100%).
- **Chống gửi trùng (`Idempotency-Key`) & Phục hồi sự cố (`notifi-sweeper`):** Hỗ trợ header `Idempotency-Key` TTL 24h, tùy chọn `AUTH_MODE=on|off`, và tiến trình `sweeper` định kỳ giải cứu bản ghi kẹt & dọn dữ liệu quá hạn.

## Cấu trúc thư mục

```text
notifi/
├── android/            # Ứng dụng Android (Kotlin, Jetpack Compose, FCM, WorkManager)
├── server/             # Backend FastAPI, RQ Worker, Sweeper, Alembic & Web Console (static/)
├── scripts/            # Script demo D01–D04, migrate SQLite→PG và tạo API client
├── docs/               # Tài liệu hệ thống & hướng dẫn môi trường
└── docker-compose.yml  # Chạy PostgreSQL 16, Redis 7, API, Worker, Sweeper
```

## Chạy nhanh bằng Docker

1. Chuẩn bị Firebase credential ngoài repo tại `%USERPROFILE%\.notifi\firebase-service-account.json` và đặt `google-services.json` vào `android/app/`.
2. Tạo `server/.env` từ [server/.env.example](file:///d:/Android/android_studio_project/notifi/server/.env.example).
3. Khởi động hệ thống và áp dụng migration:

```powershell
docker compose up -d --build
docker compose exec -T api alembic upgrade head
```

4. Mở Web Điều Khiển tại `http://localhost:8000/` và Swagger UI tại `http://localhost:8000/docs`.

## Kiểm thử nhanh

```powershell
# Backend (SQLite và PostgreSQL)
docker compose exec -T api pytest -q
docker compose exec -T -e TEST_DB_BACKEND=postgres -e TEST_POSTGRES_URL=postgresql://notifi:notifi@postgres:5432/notifi api pytest -q

# Chạy 4 kịch bản demo D01–D04
powershell -ExecutionPolicy Bypass -File .\scripts\send-demo-cases.ps1 -IncludeQueuedPause

# Android build & unit tests
.\android\gradlew.bat -p android :app:assembleDebug :app:testDebugUnitTest
```

## Tài liệu chi tiết

- Tài liệu hệ thống đầy đủ: [docs/Notifi_Tai_lieu_du_an.md](file:///d:/Android/android_studio_project/notifi/docs/Notifi_Tai_lieu_du_an.md)
- Ghi chú cài đặt môi trường & mạng LAN: [docs/env-notes.md](file:///d:/Android/android_studio_project/notifi/docs/env-notes.md)
