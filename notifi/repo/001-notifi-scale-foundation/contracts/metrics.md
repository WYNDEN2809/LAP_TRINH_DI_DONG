# Contract — Ops & Metrics (mới, US6)

## GET /ops/health (cổng public, không auth)
```json
{ "status": "ok | degraded", "db": "ok|down", "redis": "ok|down", "sweeper_last_run": "iso|null" }
```
- `degraded` khi DB hoặc Redis down; dùng cho healthcheck compose.

## GET /metrics (cổng riêng `:9091`, `Authorization: Bearer $METRICS_TOKEN` nếu có)
Định dạng Prometheus text.

Metric tối thiểu:

| Metric | Loại | Nhãn |
|---|---|---|
| `notifi_queue_length` | gauge | `queue` (high/default/bulk) |
| `notifi_queue_oldest_job_age_seconds` | gauge | `queue` |
| `notifi_deliveries_total` | counter | `status` |
| `notifi_attempts_total` | counter | `result`, `error_source` |
| `notifi_delivery_latency_seconds` | histogram | `priority` |
| `notifi_sweeper_recovered_total` | counter | `kind` (processing/unknown) |
| `notifi_rate_limit_rejected_total` | counter | `client` |
| `notifi_event_ingested_total` | counter | `event_type` |

## Rate limit (mọi route auth)
Vượt hạn mức → `429` kèm header `Retry-After: <giây>` và body
```json
{ "detail": "Too many requests", "retry_after": 12 }
```
