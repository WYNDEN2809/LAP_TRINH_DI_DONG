# Contract — Notification Events (mới, US4)

Prefix: `/events`.

## POST /events (batch)
Header: `X-API-Key` (app/Web demo có thể dùng `AUTH_MODE=off`). Body:
```json
{
  "events": [
    {
      "notification_id": "uuid",
      "device_id": "uuid",
      "event_type": "DELIVERED | DISPLAYED | OPENED | DISMISSED | CONVERTED",
      "occurred_at": "iso-8601",
      "dedup_key": "uuid (client-sinh)",
      "reason": "PERMISSION_DENIED | CHANNEL_BLOCKED | null",
      "meta": { "channel_id": "orders" }
    }
  ]
}
```
- Tối đa **50** sự kiện/lần; vượt → `413`.
- Response `202`:
```json
{ "accepted": 48, "duplicates": 2, "rejected": [ { "index": 3, "reason": "FOREIGN_NOTIFICATION" } ] }
```
- Quy tắc:
  - `notification_id` phải thuộc `device_id`; ngược lại `rejected` (`FOREIGN_NOTIFICATION`).
  - `event_type` phải tuân thứ tự phễu với vị trí hiện có (ví dụ `OPENED` yêu cầu đã có `DELIVERED`); vi phạm → `rejected` (`OUT_OF_ORDER`) nhưng **không** chặn batch.
  - Trùng `dedup_key` → đếm `duplicates`, không ghi.
  - Ghi append-only, không `UPDATE` bảng `deliveries`.
- Client gửi bằng batch + jitter (xem `EventQueue.kt`), KHÔNG gửi `DELIVERED` realtime.

## GET /notifications/{id}/events (mới)
```json
{ "events": [ { "event_type": "...", "occurred_at": "...", "received_at": "..." } ] }
```
