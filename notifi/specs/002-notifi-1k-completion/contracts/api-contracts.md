# API Contracts: `002-notifi-1k-completion`

> Tất cả API giữ chuẩn JSON UTF-8 và mốc thời gian UTC ISO-8601 (`Z`).  
> Khi `AUTH_MODE=on`: yêu cầu header `X-API-Key` hợp lệ (thiếu/sai → `401`, không đủ quyền `priority` → `403`). Khi `AUTH_MODE=off` (demo LAN): bỏ qua kiểm tra key, gán `source_service='anonymous'`.

---

## 1. Bổ sung cho `POST /notifications` (Unicast hiện có)

- **Header mới (optional):**
  - `Idempotency-Key`: chuỗi ≤ 128 ký tự.
  - `X-API-Key`: bắt buộc khi `AUTH_MODE=on`.
- **Hành vi Idempotency:**
  - Chưa có key hoặc key mới → tạo notification như cũ (`202`), lưu `(service_id, 'notifications', idem_key, request_hash, jid)`.
  - Trùng key + **cùng** `request_hash` (trong 24h) → trả `202` với `{ "id": existing_id, "status": current_status, "created_at": existing_created_at }`, không tạo job mới.
  - Trùng key + **khác** `request_hash` → `409 Conflict` `{ "detail": "Idempotency-Key đã dùng cho payload khác" }`.

---

## 2. Campaigns (`/campaigns`) — US2 (Quy mô ~1.000)

### `POST /campaigns` → `202 Accepted`
Header optional: `Idempotency-Key`, `X-Correlation-ID`, `X-API-Key`.

```json
{
  "title": "Thông báo bảo trì",
  "body": "Hệ thống bảo trì lúc 23:00 hôm nay.",
  "mode": "NORMAL",
  "priority": "bulk",
  "channel_id": "system",
  "target": {
    "type": "all_active",
    "topic": null,
    "device_ids": null
  }
}
```
- `target.type`:
  - `"topic"`: yêu cầu `target.topic` không rỗng (ví dụ `"notifi_all"`).
  - `"devices"`: yêu cầu `target.device_ids` (1..1000 UUID, trùng lặp được khử trùng phía server). Vượt `CAMPAIGN_MAX_TARGETS` (1.000) → `422`.
  - `"all_active"`: chọn toàn bộ thiết bị `is_active = true`; nếu tổng thiết bị active vượt `CAMPAIGN_MAX_TARGETS` (1.000) → `422` (gợi ý dùng `topic`). Nếu 0 thiết bị active → `409` (hoặc tạo `DONE` với `total_targets=0`, ưu tiên `409` rõ ràng để người dùng biết không có máy nào).
- **Response (`202`):**
```json
{
  "id": "uuid",
  "status": "CREATED",
  "target_type": "all_active",
  "created_at": "2026-11-23T10:00:00Z"
}
```

### `GET /campaigns` → `200 OK`
Danh sách tối đa 50 chiến dịch gần nhất (`ORDER BY created_at DESC`).

### `GET /campaigns/{id}` → `200 OK`
```json
{
  "id": "uuid",
  "title": "Thông báo bảo trì",
  "body": "...",
  "priority": "bulk",
  "target_type": "all_active",
  "status": "DONE",
  "total_targets": 1000,
  "counts": {
    "CREATED": 0,
    "QUEUED": 0,
    "PROCESSING": 0,
    "RETRY_WAIT": 2,
    "ACCEPTED_BY_FCM": 995,
    "FAILED": 3,
    "UNKNOWN": 0
  },
  "event_counts": {
    "DELIVERED": 910,
    "DISPLAYED": 890,
    "DISPLAY_BLOCKED": 20,
    "OPENED": 145,
    "DISMISSED": 60
  },
  "created_at": "2026-11-23T10:00:00Z",
  "updated_at": "2026-11-23T10:00:12Z"
}
```

### `POST /campaigns/{id}/cancel` → `200 OK`
- Chuyển `campaigns.status` sang `CANCELLED` (nếu chưa `DONE`/`FAILED`/`CANCELLED`).
- Các delivery thuộc `campaign_id` còn ở `CREATED`/`QUEUED`/`RETRY_WAIT` được chuyển sang `FAILED` (`error_code='CANCELLED'`) và hủy job best-effort trong Redis.

---

## 3. Event Tracking (`/events` & `/notifications/{id}/events`) — US3

### `POST /events` → `202 Accepted`
```json
{
  "events": [
    {
      "notification_id": "uuid",
      "device_id": "uuid",
      "event_type": "DELIVERED",
      "occurred_at": "2026-11-23T10:00:02Z",
      "dedup_key": "uuid",
      "reason": null,
      "meta": { "channel_id": "notifi_default" }
    }
  ]
}
```
- **Giới hạn batch:** 1..50 phần tử (`len(events) > 50` → `413 Payload Too Large`; `len == 0` → `422`).
- **Xử lý từng item:**
  - `notification_id` không tồn tại / đã xóa mềm (`deleted_at IS NOT NULL`) hoặc không thuộc `device_id` → đưa vào `rejected` (`reason: "FOREIGN_NOTIFICATION"`).
  - Trùng `(notification_id, device_id, event_type)` → đếm vào `duplicates`, không ghi thêm.
  - Hợp lệ → `INSERT ... ON CONFLICT DO NOTHING`, đếm vào `accepted`.
- **Response (`202`):**
```json
{
  "accepted": 47,
  "duplicates": 2,
  "rejected": [
    { "index": 5, "reason": "FOREIGN_NOTIFICATION" }
  ]
}
```

### `GET /notifications/{id}/events` → `200 OK`
```json
{
  "notification_id": "uuid",
  "events": [
    {
      "event_type": "DELIVERED",
      "occurred_at": "2026-11-23T10:00:02Z",
      "received_at": "2026-11-23T10:00:04Z",
      "reason": null
    },
    {
      "event_type": "DISPLAYED",
      "occurred_at": "2026-11-23T10:00:02Z",
      "received_at": "2026-11-23T10:00:04Z",
      "reason": null
    }
  ]
}
```
