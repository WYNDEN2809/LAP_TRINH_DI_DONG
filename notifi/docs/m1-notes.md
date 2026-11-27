# Ghi chú thực hiện — M1 (Push end-to-end tối thiểu)

> Tài liệu tóm tắt những gì đã làm, các file đã thêm/thay đổi và cách luồng M1 (T09–T17) hoạt động.
> Tham chiếu: `repo/Notifi_spec.md`, `repo/Notifi_task.md`.

---

## 1. Phạm vi và mục tiêu M1

- Dựng luồng **push Firebase thật** từ backend (`Firebase Admin SDK`) tới app Android (`FCM`), chưa qua Redis/RQ worker (để ở M2).
- Lưu thông tin thiết bị vào SQLite (`devices`) qua `POST /devices/register` và kiểm tra trạng thái qua `GET /devices/{id}`.

---

## 2. Các thay đổi chính

### Chung & cấu hình repo
- Đổi thư mục Android từ `NOTIFICATION_SYSTEM/` sang `android/`.
- `.gitignore`: đổi `android/` + `NOTIFICATION_SYSTEM/local.properties` thành `android/local.properties` (giữ mã nguồn Android trong repo, vẫn chặn `google-services.json`, `local.properties`, secret).
- `docs/env-notes.md`: cập nhật đường dẫn `android/`, `firebase-admin` (`7.8.0`), và lưu ý quyền `ACCESS_LOCAL_NETWORK` trên Android 17.
- `repo/Notifi_task.md`: đánh dấu hoàn thành T09–T17.

### Backend (`server/`)
- `server/requirements.txt`: thêm `firebase-admin` (phiên bản chạy trong Docker: `7.8.0`).
- `server/app/config.py`: đọc biến môi trường (`DATABASE_PATH`/`DATABASE_URL`, `REDIS_URL`, `REDIS_QUEUE_NAME`, `QUEUE_TIMEOUT_SEC`, `FCM_CREDENTIALS_PATH`/`GOOGLE_APPLICATION_CREDENTIALS`, `FCM_CALL_TIMEOUT`, `WEB_DEVICE_ID`).
- `server/app/schema.sql` & `server/app/db.py`: bật SQLite `WAL` và `foreign_keys = ON`, tạo bảng `devices`, hàm `init_db()` lúc khởi động, `now_utc()` (UTC ISO-8601 `Z`) và context `transaction()`.
- `server/app/models.py` & `server/app/routers/devices.py`:
  - `POST /devices/register`: validate `installation_id` (UUID) + `fcm_token` (không rỗng), upsert theo `installation_id` (`is_active = 1`), log `device reactivated` khi đổi token hoặc kích hoạt lại (không log token).
  - `GET /devices/{device_id}`: trả `id`, `is_active`, `updated_at` (404 nếu không có; không trả `fcm_token` hay `installation_id`).
- `server/app/fcm.py`: khởi tạo Firebase App một lần từ service account ngoài repo (`/run/secrets/firebase-service-account.json`, `httpTimeout = FCM_CALL_TIMEOUT`), gửi **data-only** message (`data: {job_id, title, body}`, `AndroidConfig(priority="high")`).
- `server/app/main.py`: gắn `init_db()` vào `lifespan`, chuẩn hóa lỗi `400` (JSON không hợp lệ) / `422` / `500` (`Lỗi hệ thống`, ẩn stack trace), mount router `/devices` và endpoint tạm `POST /dev/test-push` phục vụ kiểm thử M1 (sẽ gỡ ở M2).

### Android (`android/`)
- Cấu hình build & mạng:
  - `settings.gradle.kts`, `app/src/main/res/values/strings.xml`: đổi tên app/project thành `Notifi`.
  - `gradle/libs.versions.toml`, `app/build.gradle.kts`: thêm DataStore Preferences, Retrofit + Gson; tạo `BuildConfig.BASE_URL` đọc `NOTIFI_BASE_URL` trong `local.properties` (mặc định `http://10.0.2.2:8000/`).
  - `app/src/debug/AndroidManifest.xml`: bật `android:usesCleartextTraffic="true"` **chỉ** cho build `debug`.
  - `app/src/main/AndroidManifest.xml`: thêm quyền `INTERNET`, `POST_NOTIFICATIONS`, `ACCESS_LOCAL_NETWORK`; đặt `allowBackup="false"` (gỡ cài lại sẽ tạo thiết bị mới), `launchMode="singleTop"`, khai báo `NotifiApplication`, `NotifiMessagingService` và channel mặc định `notifi_default`.
- Đăng ký thiết bị & lưu bền:
  - `data/DevicePrefs.kt`: sinh/lưu `installation_id` (UUID4) và `device_id` bằng DataStore.
  - `network/ApiModels.kt`, `network/NotifiApiService.kt`: client Retrofit cho `POST /devices/register` và `GET /devices/{id}` (timeout 10s).
  - `data/DeviceRepository.kt`, `NotifiApplication.kt`: đồng bộ bằng `Mutex`, đăng ký khi mở app (`syncOnStartAsync`) và khi đổi token (`handleNewTokenAsync`), kiểm tra `GET /devices/{id}` khi quay lại màn hình (`verifyOrRegisterOnScreenOpenAsync`) và tự đăng ký lại nếu `is_active = false` hoặc `404`.
- Nhận & hiển thị push:
  - `fcm/NotificationHelper.kt`, `res/drawable/ic_notification.xml`: tạo channel `notifi_default` (`IMPORTANCE_HIGH`), hiển thị **một đường thông báo hệ thống duy nhất** với `tag = job_id` và `id = job_id.hashCode()` để bản trùng ghi đè bản cũ; gắn `PendingIntent` mang `EXTRA_JOB_ID`.
  - `fcm/NotifiMessagingService.kt`: log `onNewToken` (chỉ ở `BuildConfig.DEBUG`, có `TODO(M5-T62)` xóa trước bàn giao) và `onMessageReceived`, gọi `NotificationHelper.showNotification(...)`, không render UI trực tiếp.
- Giao diện tối giản M1:
  - `ui/theme/Color.kt`, `ui/theme/Theme.kt`: bảng màu trắng–xám–lam theo spec §6.1, không dark mode.
  - `MainActivity.kt`: xin quyền runtime (`POST_NOTIFICATIONS` trên Android 13+, `ACCESS_LOCAL_NETWORK` trên Android 17 / API 37), hiện trạng thái quyền/kết nối/`device_id`, và hiển thị `EXTRA_JOB_ID` khi mở app từ thông báo.

---

## 3. Cách hoạt động

1. **Đăng ký & duy trì thiết bị:**
   - Mở app lần đầu → đọc/tạo `installation_id` trong DataStore → lấy FCM token → `POST /devices/register` → lưu `device_id`.
   - Khi quay lại app (`onResume`) hoặc sau `onNewToken` → gọi `GET /devices/{id}` → nếu `is_active = false` (hoặc `404`) thì tự gọi lại `POST /devices/register`.
2. **Gửi & nhận push M1:**
   - Gọi `POST /dev/test-push` → server lấy `fcm_token` từ SQLite → `firebase_admin.messaging.send` gửi **data-only message** (`job_id`, `title`, `body`) → `NotifiMessagingService.onMessageReceived` chạy ở cả **foreground lẫn background** → `NotificationHelper` đăng thông báo hệ thống (`tag = job_id`) → chạm thông báo mở `MainActivity` kèm `EXTRA_JOB_ID`.

---

## 4. Lưu ý kỹ thuật & kết quả kiểm chứng

- **Android 17 (API 37, `targetSdk = 37`):** hệ điều hành chặn kết nối tới IP nội bộ (`10.0.2.2`, `192.168.x.x`) với lỗi timeout 10s nếu app chưa được cấp quyền runtime `android.permission.ACCESS_LOCAL_NETWORK`. Đã xử lý bằng xin quyền runtime khi khởi chạy và tự đăng ký lại ngay sau khi được cấp quyền.
- **Đã kiểm chứng thực tế:**
  - `docker compose up -d --build`: `notifi-api` tạo `/app/data/notifi.db` ở chế độ `WAL`; test `POST /devices/register` & `GET /devices/{id}` pass `200`, upsert giữ nguyên `id`, `404`, `422`, `400`.
  - Android: `./gradlew :app:assembleDebug` và `./gradlew :app:testDebugUnitTest` pass.
  - Trên `emulator-5554`: đăng ký thiết bị thành công (`device_id`: `da9d9b79-6a65-43d9-9697-78f96769c925`); gửi push qua `POST /dev/test-push` nhận thành công ở foreground, thay thế đúng thông báo trùng `tag = job_id`, nhận thành công ở background và chạm mở `MainActivity` kèm `EXTRA_JOB_ID`; đặt `is_active = 0` trong SQLite rồi mở lại app đã tự kích hoạt lại (`device reactivated`).
  - *Chưa test riêng:* gửi thử thủ công từ giao diện web Firebase Console (đã xác minh đường FCM thật qua Admin SDK).
