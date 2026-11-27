# Ghi chú môi trường — Notifi (M0 / T08)

> Ghi lại cách dựng môi trường và chạy lại sau khi khởi động lại máy.
> Hạn chế thay đổi tài liệu này; nội dung đủ để tái lập trong ~5 phút.

## Tổng quan

Người dùng chọn chạy **backend + Redis + RQ worker bằng Docker Desktop** (trên Windows 11).

| Thành phần | Ở đâu | Cổng | Bind / Ghi chú |
|---|---|---|---|
| Windows 11 + Android Studio + ADB | máy thật | — | AVD `Medium_Phone` (`google_apis_playstore`, Android 37.2) |
| FastAPI (`uvicorn`, `notifi-api`) | Docker (`python:3.12-slim`) | 8000 | `0.0.0.0:8000->8000/tcp` |
| Redis (`notifi-redis`) | Docker (`redis:7-alpine`) | 6379 | **Chỉ mạng nội bộ Docker** — không publish ra host/LAN |
| RQ worker (`notifi-worker`) | Docker (`python:3.12-slim`) | — | `rq worker notifi --with-scheduler --worker-class rq.worker.SimpleWorker` |
| Android Studio Emulator | máy thật (`Medium_Phone`) | — | Gọi backend qua `http://10.0.2.2:8000` |
| Điện thoại Android thật (nếu dùng) | Wi-Fi cùng mạng laptop | — | IP laptop hiện tại: `192.168.1.8` (`Wi-Fi`), gọi `http://192.168.1.8:8000` |

**Phiên bản thực tế đã kiểm tra trong Docker (M0):**
- Python `3.12.16` · Redis `7.4.12` · `fastapi 0.163.1` · `uvicorn 0.54.0` · `redis 8.1.0` · `rq 3.0.0`

## Cấu trúc repo (theo spec §3)

```
notifi/
├── android/                # project Android Studio (đã chuyển từ NOTIFICATION_SYSTEM/ sang android/ ở T09)
├── docker-compose.yml      # T01–T03, T06: chạy redis + api + worker trong Docker
├── server/                 # FastAPI + web static
│   ├── Dockerfile          # Image Python 3.12 cho api và worker
│   ├── .dockerignore
│   ├── requirements.txt
│   ├── .env.example        # mẫu; .env thật KHÔNG commit
│   ├── data/               # SQLite mount từ container (/app/data/notifi.db)
│   └── app/main.py         # M0: chỉ /health + /docs
├── docs/                   # ghi chú môi trường này
├── repo/                   # spec, kế hoạch, danh sách task
├── setup-wsl.sh            # Phương án dự phòng nếu chuyển sang chạy trực tiếp trong WSL2
└── setup-net.ps1           # T07 (PowerShell Admin): mở Firewall TCP 8000 nếu dùng điện thoại thật qua Wi-Fi
```

## 1. Chạy backend, Redis và RQ worker bằng Docker (khuyến nghị)

1. Mở **Docker Desktop** và đợi engine sẵn sàng.
2. Tại thư mục repo (`d:\Android\android_studio_project\notifi`):

```powershell
docker compose up -d --build
```

3. Kiểm tra nhanh:

```powershell
docker compose ps
docker compose exec -T redis redis-cli ping
# Kỳ vọng: PONG
docker compose exec -T api rq info -u redis://redis:6379/0
# Kỳ vọng: thấy 1 worker đang lắng nghe queue "notifi"
Test-NetConnection 127.0.0.1 -Port 6379
# Kỳ vọng: TcpTestSucceeded = False (Redis không mở ra Windows/LAN)
Invoke-RestMethod http://localhost:8000/health
# Kỳ vọng: status = ok
```

4. Dừng/bật riêng worker (dùng cho D02 ở M2/M5):

```powershell
docker compose stop worker
docker compose start worker
```

## 2. Cho Android Emulator / điện thoại gọi được backend (T07)

- **Nếu dùng Android Studio Emulator** (`Medium_Phone`):
  - Emulator trỏ thẳng tới Windows host qua `http://10.0.2.2:8000/docs` (hoặc chạy `adb reverse tcp:8000 tcp:8000` rồi mở `http://127.0.0.1:8000/docs`).
  - Không cần chạy `setup-net.ps1` hay mở Windows Firewall.
- **Nếu dùng điện thoại thật qua Wi-Fi** (cùng mạng với laptop, tắt VPN/4G):
  - Chạy bằng **PowerShell (Run as Administrator)** tại thư mục repo:

    ```powershell
    powershell -ExecutionPolicy Bypass -File .\setup-net.ps1 -Mode Docker
    ```

  - Script sẽ bỏ qua `portproxy` (vì Docker Desktop đã bind `0.0.0.0:8000`) và mở Windows Firewall rule `Notifi API tcp/8000` chỉ cho `LocalSubnet`.
  - Mở trên trình duyệt điện thoại: `http://192.168.1.8:8000/docs` (nếu đổi mạng Wi-Fi, kiểm tra lại IP in ra từ script).

**Cổng M0 = thấy Swagger UI (`/docs`) trên trình duyệt điện thoại hoặc Android Emulator.** Nếu không → xử lý ngay, **không đi tiếp** sang M1.

## 3. Chẩn đoán `/docs` không mở trên Android

Đi lần lượt từng lớp:

| # | Kiểm tra | Nếu sai |
|---|---|---|
| 1 | `Invoke-RestMethod http://localhost:8000/health` trên Windows | Container `notifi-api` chưa chạy (`docker compose ps`, `docker compose logs api`) |
| 2 | Từ Android Emulator mở `http://10.0.2.2:8000/docs` | Kiểm tra emulator có mạng / thử `adb reverse tcp:8000 tcp:8000` và mở `http://127.0.0.1:8000/docs` |
| 3 | Từ điện thoại thật mở `http://192.168.1.8:8000/health` | Chạy `setup-net.ps1 -Mode Docker` bằng Admin; kiểm tra rule `Notifi API tcp/8000` và Wi-Fi profile |
| 4 | Điện thoại: tắt VPN, tắt "Private DNS", kiểm tra không dùng 4G | Khác subnet với `LocalSubnet` — chuyển sang cùng Wi-Fi hoặc dùng hotspot |

> Firewall `LocalSubnet` chỉ cho phép máy cùng subnet. Nếu router tách 2.4/5 GHz thành hai subnet, đổi về cùng dải hoặc dùng hotspot.

## 4. Phương án dự phòng WSL2 (nếu không dùng Docker)

Đã có sẵn distro `Ubuntu-24.04` trong WSL2 và script `setup-wsl.sh` + `setup-net.ps1 -Mode WSL2`. Khi chuyển sang WSL2 thuần: chạy `bash setup-wsl.sh` trong Ubuntu và chạy `setup-net.ps1 -Mode WSL2` bằng PowerShell Admin.

## 5. Firebase (T04) — credential ngoài Git

- Tạo **một** project Firebase dùng chung cho Android và backend.
- **Android:** thêm app với `applicationId` = `com.example.notification_system`, tải `google-services.json`, đặt vào `android/app/`. File này bị `.gitignore` chặn (`google-services.json`) → **không commit**.
- **Backend:** Project settings → Service accounts → *Generate new private key* → JSON.
  Đã lưu **ngoài repo** tại `%USERPROFILE%\.notifi\firebase-service-account.json` và mount chỉ đọc vào `api` + `worker` trong `docker-compose.yml` tại `/run/secrets/firebase-service-account.json` (biến môi trường `GOOGLE_APPLICATION_CREDENTIALS` & `FCM_CREDENTIALS_PATH`).
  `.gitignore` đã chặn `secrets/`, `*service-account*.json`, `*firebase-adminsdk*.json`, `.env`.
- Đã thêm `firebase-admin` (`7.8.0`) vào `server/requirements.txt` ở M1 và rebuild image (`docker compose up -d --build`).

## 6. Android (T05 / M1)

Android Studio, ADB (`D:\Android_SDK\platform-tools\adb.exe`), AVD `Medium_Phone` (`emulator-5554`) đã dùng image `google_apis_playstore` (hỗ trợ Google Play services cho FCM). Nếu dùng máy thật: bật gỡ lỗi USB và kiểm tra `adb devices` thấy `device`.

> **Lưu ý Android 17 (API 37, `targetSdk = 37`):** kết nối tới `10.0.2.2` hoặc IP LAN (`192.168.x.x`) yêu cầu quyền runtime `android.permission.ACCESS_LOCAL_NETWORK` — app đã khai báo và tự xin quyền này khi mở app.

## 7. Trạng thái kiểm chứng M0

- [x] `docker compose up -d --build` chạy `notifi-redis` (`healthy`), `notifi-api`, `notifi-worker` (`SimpleWorker` + `--with-scheduler`).
- [x] `redis-cli ping` trong Docker trả `PONG`; `Test-NetConnection 127.0.0.1 -Port 6379` trả `False` (không lộ Redis ra ngoài).
- [x] `http://localhost:8000/health` (`{"status":"ok"}`) và `http://localhost:8000/docs` (`200 OK`) hoạt động trên Windows.
- [x] Đã mở `http://10.0.2.2:8000/docs` trên trình duyệt Chrome của Android Emulator (`emulator-5554`) và xác nhận hiển thị Swagger UI (`200 OK`). *(Nếu dùng điện thoại thật qua Wi-Fi `192.168.1.8:8000/docs`, chạy thêm `setup-net.ps1 -Mode Docker` bằng Admin.)*
- [x] Project Firebase `app-thongbao-10418`: đã đặt `google-services.json` vào `NOTIFICATION_SYSTEM/app/` (`com.example.notification_system`) và build `./gradlew :app:processDebugGoogleServices :app:assembleDebug` thành công.
- [x] Đã lưu service account JSON ngoài repo tại `%USERPROFILE%\.notifi\firebase-service-account.json` và mount chỉ đọc vào Docker (`/run/secrets/firebase-service-account.json`).
- [ ] Đối chiếu phiên bản `rq`, `firebase-admin` thực tế vào tài liệu + README ở cuối M3 (T30).

## Biến môi trường

Xem `server/.env.example` và `docker-compose.yml`. Không commit `.env`.

## 8. Cập nhật Scale Foundation (cơ bản)

- **PostgreSQL (`notifi-postgres`, `postgres:16-alpine`)**: chạy mặc định trong `docker-compose.yml` (`DB_BACKEND=postgres`, `DATABASE_URL=postgresql://notifi:notifi@postgres:5432/notifi`, lưu dữ liệu ở volume `pgdata`). Để rollback về SQLite cũ, đặt `DB_BACKEND=sqlite`.
- **Migrate dữ liệu SQLite cũ sang PostgreSQL**:
  ```powershell
  docker compose up -d postgres redis
  docker compose run --rm api alembic upgrade head
  python scripts/migrate_sqlite_to_pg.py --sqlite server/data/notifi.db --pg postgresql://notifi:notifi@localhost:5432/notifi
  ```
- **Redis AOF**: bật `--appendonly yes --appendfsync everysec` kèm volume `redisdata`.
- **Scale nhiều worker & Priority queues**:
  - Worker lắng nghe theo thứ tự ưu tiên: `notifi:high` → `notifi:default` → `notifi:bulk` → `notifi`.
  - Chạy nhiều worker song song: `docker compose up -d --scale worker=3`.
- **Sweeper (`notifi-sweeper`)**: chạy `python -m app.sweeper` mỗi `SWEEP_INTERVAL_SEC=30` giây để giải cứu job kẹt `PROCESSING`/`UNKNOWN`/`RETRY_WAIT` và dọn dữ liệu quá `RETENTION_DAYS=30`. Kiểm tra sức khỏe tại `GET /ops/health`.

## 9. Auth Multi-Producer, Idempotency, Event Tracking & DLQ

- **Biến môi trường** (khai báo trong `server/.env.example` và `docker-compose.yml`):
  - `AUTH_MODE=off|on` (mặc định `off` cho demo LAN; bật `on` để bắt buộc `X-API-Key` và kiểm soát `allowed_priorities` theo bảng `api_clients`).
  - `IDEMPOTENCY_TTL_HOURS=24` (TTL chống gửi trùng theo header `Idempotency-Key` cho `POST /notifications` và `POST /notifications/{id}/retry`).
- **Migration PostgreSQL (`alembic upgrade head`)**:
  ```powershell
  docker compose run --rm api alembic upgrade head
  ```
- **Tạo API Key cho service nghiệp vụ (khi bật `AUTH_MODE=on`)**:
  ```powershell
  docker compose exec -T api python /app/scripts/create_api_client.py --service-id auth --name "Auth Service" --priorities high,default
  docker compose exec -T api python /app/scripts/create_api_client.py --service-id marketing --name "Marketing" --priorities default,bulk
  ```
- **Chạy kiểm thử backend**:
  ```powershell
  docker compose exec -T api pytest -q
  ```
