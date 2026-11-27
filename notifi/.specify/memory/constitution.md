# Notifi Constitution

## Core Principles

### I. Nguồn sự thật là trạng thái nghiệp vụ trong DB
SQLite/PostgreSQL (bảng `notifications`, `attempts`, `devices`) là nguồn sự thật duy nhất về trạng thái công việc. Trạng thái job trong Redis/RQ chỉ là thông tin phụ trợ và phải luôn đối soát được. Mọi thay đổi trạng thái đi qua `transition()` với kiểm tra Compare-And-Swap (`cur.rowcount == 1`), không có `UPDATE status` trực tiếp ngoài state machine.

### II. Không giữ transaction DB khi gọi mạng
Không mở transaction ghi DB trong lúc gọi FCM, Redis, I/O mạng hay `sleep`. Transaction phải ngắn, đóng trước khi thực hiện I/O ngoài. Khi cần tạo bản ghi trước/sau, dùng nhiều transaction ngắn riêng biệt.

### III. Bảo toàn bằng chứng demo (D01–D04)
Mọi thay đổi kiến trúc phải giữ nguyên hành vi chứng minh của dự án: D01 (NORMAL), D02 (dừng worker → job giữ trong queue), D03 (FAIL_FIRST_TWO), D04 (ALWAYS_FAIL). Regression trong bất kỳ kịch bản nào là lỗi chặn phát hành, không phải thay đổi hành vi.

### IV. Mặc định an toàn, không gửi trùng
API công khai phải có xác thực và rate limit; trừ khi bật rõ ràng chế độ demo. Retry/backoff phải tránh gây gửi trùng (idempotency key) và tránh retry storm (tôn trọng `Retry-After`, backoff + jitter). Lỗi không rõ trạng thái (`UNKNOWN`) phải có cơ chế giải cứu, không bao giờ kẹt vĩnh viễn.

### V. Backward compatible với client hiện có
Thay đổi API/schema phải không phá vỡ Android app và Web Console hiện tại mà không có giai đoạn chuyển tiếp (ví dụ thêm trường, không đổi kiểu, giữ endpoint unicast).

### VI. Quan sát được trước khi mở rộng
Mỗi thành phần thêm mới (worker, queue, sweeper, event ingestion) phải có metrics/log có `correlation_id` để trả lời "bao nhiêu, chậm bao nhiêu, lỗi ở đâu". Không scale ngang khi không có metrics.

## Additional Constraints

- **Stack**: Backend Python 3.12 + FastAPI; DB PostgreSQL 15+ (SQLite chỉ dùng để snapshot/khôi phục dữ liệu demo cũ); Redis 7+ với AOF; Android Kotlin/Jetpack Compose; Web Console HTML/JS thuần trong `server/static`.
- **Bí mật**: không commit credential; `fcm_token` và secret luôn bị ẩn trong log/DB error. FCM credentials mount qua `/run/secrets`.
- **Thời gian**: mọi mốc thời gian lưu DB ở UTC ISO-8601 hậu tố `Z`; sweeper so sánh bằng UTC.
- **Giới hạn payload**: giữ nguyên quy định hiện tại (title 1–100 ký tự, body 1–500 ký tự) cho endpoint unicast; endpoint campaign có thể có giới hạn riêng nhưng không rộng hơn FCM.
- **Tài liệu**: nguồn yêu cầu gốc là `request/Notifi_Mo_ta_yeu_cau.md`, spec kỹ thuật `repo/Notifi_spec.md`, phân tích mở rộng `docs/phan-tich-van-de-va-mo-rong.md`. Feature spec mới phải truy vết được tới ít nhất một mục trong các tài liệu này.

## Development Workflow

1. Tính năng đi theo Spec Kit: `spec.md` → `plan.md` (+ `research.md`, `data-model.md`, `contracts/`) → `tasks.md` → triển khai theo task.
2. Mỗi task triển khai đi kèm test (pytest cho backend, JUnit cho Android) và phải PASS `pytest` hiện có (`server/tests/`).
3. PR/bản sửa phải kiểm tra "Constitution Check" trong `plan.md`; vi phạm phải được ghi trong `Complexity Tracking` và có lý do.
4. Trước khi chuyển phase (ví dụ đổi DB), phải có script migration + kịch bản rollback.

## Governance

Constitution này thay thế mọi quy ước khác khi xung đột. Sửa đổi cần: cập nhật file này + ghi lại lý do + đánh giá ảnh hưởng lên `tasks.md` đang mở. Mọi kế hoạch triển khai phải kiểm tra tuân thủ tại thời điểm lập và sau thiết kế (Phase 1).

**Version**: 1.0.0 | **Ratified**: 2026-11-18 | **Last Amended**: 2026-11-18
