# Contract — Notifications (mở rộng, backward compatible)

Prefix: `/notifications`. Header chung (khi `AUTH_MODE=on`): `X-API-Key: <key>` → thiếu/sai: `401 {"detail":"Unauthorized"}`; sai quyền kênh/priority: `403`.

## POST /notifications
Không đổi schema bắt buộc; **thêm trường optional**.

```json
{
  "device_id": "uuid",
  "title": "string 1..100",
  "body": "string 1..500",
  "mode": "NORMAL | FAIL_FIRST_TWO | ALWAYS_FAIL",
  "priority": "high | default | bulk",     // mới, default = "default"
  "channel_id": "orders",                  // mới, optional (Android channel)
  "idempotency_key": "uuid"                // mới, optional (24h)
}
```

- `202` → `{ "id": uuid, "status": "QUEUED|PROCESSING|...", "created_at": iso, "deduplicated": false }`
- Trùng `idempotency_key`, payload giống → `202` cùng `id`, `deduplicated: true`.
- Trùng key, payload khác → `409 {"detail":"Idempotency key đã dùng với payload khác"}`.
- Giữ mã lỗi hiện có: `404` device không tồn tại, `409` device inactive, `503` enqueue fail/timeout (có `notification_id`).

## GET /notifications
```
GET /notifications?device_id=<uuid>&limit=50&before=<cursor>
```
- `limit`: 1..200, mặc định 50 (giữ hành vi cũ khi không truyền).
- `before`: cursor opaque trả về ở `next_cursor`.
- Response:
```json
{ "items": [NotificationItem...], "next_cursor": "string|null" }
```
- `NotificationItem` giữ nguyên các trường hiện có; thêm `priority`, `channel_id`, `campaign_id`.

## GET /notifications/{id}
Không đổi. `attempts[].error_source` có thể thêm giá trị `"DEVICE"`.

## GET /notifications/stream (SSE, mới)
`text/event-stream`; mỗi khi thông báo của `WEB_DEVICE_ID` thay đổi, đẩy `event: update` với `data: {NotificationItem}`. Dùng cho Web Console thay poll 2s.

## DELETE /notifications/{id} · DELETE /notifications?device_id=
Không đổi response. Hành vi mới: thông báo bị đánh `deleted_at` trước khi hủy job; worker kiểm tra trạng thái trước khi gọi FCM.
