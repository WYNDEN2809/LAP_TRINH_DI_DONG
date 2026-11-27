# Contract — Campaigns (mới, US3)

Prefix: `/campaigns`. Yêu cầu auth & rate limit như chung.

## POST /campaigns → 202
```json
{
  "title": "string 1..100",
  "body": "string 1..500",
  "priority": "high | default | bulk",        // mặc định "bulk"
  "channel_id": "promotions",                  // optional
  "target": {
    "type": "topic | devices",
    "topic": "news_v1",                         // khi type=topic (1 lệnh FCM topic)
    "device_ids": ["uuid", "..."]               // khi type=devices, ≤ 10 000/lần
  },
  "idempotency_key": "uuid"                    // optional
}
```
Response:
```json
{ "id": "uuid", "status": "CREATED", "created_at": "iso" }
```
- Endpoint chỉ **ghi** campaign; fan-out chạy async qua job `fanout_campaign(campaign_id, cursor)`.
- `target.type = "topic"` → 1 lệnh gọi FCM topic ngay trong job đầu; không tạo N delivery.
- `target.type = "devices"` → tạo delivery theo lô `BATCH_SIZE=500`; mỗi delivery tham chiếu `campaign_id`.

## GET /campaigns/{id}
```json
{
  "id": "uuid", "status": "FANOUT|DONE", "total_deliveries": 100000,
  "counts": { "QUEUED": 10, "ACCEPTED_BY_FCM": 99000, "FAILED": 990 },
  "created_at": "iso", "updated_at": "iso"
}
```

## POST /campaigns/{id}/cancel → 200
Chuyển sang `CANCELLED`; các delivery chưa `PROCESSING` chuyển `FAILED` mã `CANCELLED` (thêm vào `error_code` enum) và job bị hủy best-effort.
