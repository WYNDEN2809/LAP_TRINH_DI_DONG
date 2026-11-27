# Quickstart — Kiểm chứng nền tảng mở rộng Notifi

**Feature**: 001-notifi-scale-foundation

## 1. Dựng môi trường

```bash
cd server
pip install -r requirements.txt           # bổ sung psycopg[binary,pool], alembic, prometheus-client
cd ..
docker compose up -d postgres redis       # postgres:16 + redis (appendonly yes)
alembic -c server/alembic.ini upgrade head
python scripts/migrate_sqlite_to_pg.py --sqlite server/data/notifi.db --pg "$DATABASE_URL"
docker compose up -d --scale worker=2     # api + worker(s) + sweeper
```

Biến môi trường demo (giữ hành vi cũ): `AUTH_MODE=off`, `RETRY_MAX_ATTEMPTS=3`, `DB_BACKEND=postgres`.

Mở: API `http://localhost:8000/docs`, Web Console `http://localhost:8000/`, metrics `http://localhost:9091/metrics`.

## 2. Kiểm chứng hồi quy demo (BẮT BUỘC)

| Kịch bản | Cách chạy | Kỳ vọng |
|---|---|---|
| D01 NORMAL | Web Console → gửi 1 tin NORMAL | `ACCEPTED_BY_FCM`, app hiển thị |
| D02 dừng worker | `docker compose stop worker` → gửi 5 tin → `docker compose start worker` | 5 tin còn trong Redis, sau khi bật lại đều `ACCEPTED_BY_FCM` |
| D03 FAIL_FIRST_TWO | gửi 1 tin FAIL_FIRST_TWO | 3 attempt, lần 3 `ACCEPTED` |
| D04 ALWAYS_FAIL | gửi 1 tin ALWAYS_FAIL | `FAILED` + `RETRIES_EXHAUSTED`, đúng 3 attempt |

## 3. Kiểm chứng tính năng mới

```bash
pytest server/tests -q                                         # toàn bộ test cũ + mới
```

| Kiểm chứng | Lệnh / thao tác | Kỳ vọng |
|---|---|---|
| Sweeper phục hồi | `docker compose kill worker` giữa attempt → chờ ≤ 60s | notification `RETRY_WAIT`/`FAILED`, attempt được đóng |
| Redis bền vững | `docker compose restart redis` → `docker compose exec redis redis-cli LLEN rq:queue:notifi:default` | job còn nguyên |
| Rate limit 429 | vòng lặp 700 req/phút tới `/notifications` | có `429` + `Retry-After`, metric tăng |
| Idempotency | gửi 2 lần cùng `idempotency_key` | 1 bản ghi, lần 2 `deduplicated: true` |
| Auth | gọi API khi `AUTH_MODE=on`, không key | `401` |
| Campaign topic | `POST /campaigns` target `news_v1` | 1 lệnh FCM, `status=DONE` |
| Campaign 100k | `scripts/loadtest_campaign.py --count 100000` (mock) | hoàn tất ≤ 10 phút |
| Events | mở app, bấm tới thông báo, vuốt bỏ | `DELIVERED`, `DISPLAYED`, `OPENED`/`DISMISSED` trong `/notifications/{id}/events` |
| Channel Android | gửi `channel_id=orders` | hiển thị ở kênh "Đơn hàng"; tắt kênh này → `DISPLAYED` có `reason=CHANNEL_BLOCKED` |

## 4. Đo hiệu năng

```bash
python scripts/loadtest_notifications.py --rate 200 --duration 60   # p99 < 300ms
python scripts/loadtest_campaign.py --count 100000 --workers 3       # ≤ 10 phút
python scripts/loadtest_priority.py                                   # OTP p95 < 5s khi bulk đầy
```

## 5. Rollback

1. `docker compose down`; khôi phục snapshot `server/data/notifi.db.bak`.
2. Đặt `DB_BACKEND=sqlite`, bỏ override `DATABASE_URL`; build lại image → hệ thống chạy schema SQLite cũ.
