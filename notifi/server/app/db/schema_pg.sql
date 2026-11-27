-- PostgreSQL 16 schema for Notifi

CREATE TABLE IF NOT EXISTS devices (
    id              UUID PRIMARY KEY,
    installation_id UUID NOT NULL UNIQUE,
    fcm_token       TEXT NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS api_clients (
    service_id         TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    key_hash           TEXT NOT NULL UNIQUE,
    allowed_priorities TEXT NOT NULL DEFAULT '["default","bulk"]',
    is_active          BOOLEAN NOT NULL DEFAULT TRUE,
    created_at         TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    service_id   TEXT NOT NULL,
    endpoint     TEXT NOT NULL,
    idem_key     TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    resource_id  UUID NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL,
    expires_at   TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (service_id, endpoint, idem_key)
);

CREATE INDEX IF NOT EXISTS idx_idempotency_expires
    ON idempotency_keys(expires_at);

CREATE TABLE IF NOT EXISTS notifications (
    seq            BIGSERIAL NOT NULL,
    id             UUID PRIMARY KEY,
    device_id      UUID NOT NULL REFERENCES devices(id),
    retried_from_id UUID REFERENCES notifications(id),
    source_service TEXT NOT NULL DEFAULT 'anonymous',
    title          TEXT NOT NULL,
    body           TEXT NOT NULL,
    mode           TEXT NOT NULL CHECK (mode IN ('NORMAL','FAIL_FIRST_TWO','ALWAYS_FAIL')),
    status         TEXT NOT NULL CHECK (status IN
                     ('CREATED','QUEUED','PROCESSING','RETRY_WAIT',
                      'ACCEPTED_BY_FCM','FAILED','UNKNOWN')),
    priority       TEXT NOT NULL DEFAULT 'default' CHECK (priority IN ('high','default','bulk')),
    channel_id     TEXT,
    attempt_count  INTEGER NOT NULL DEFAULT 0,
    next_retry_at  TIMESTAMPTZ,
    error_code     TEXT CHECK (error_code IS NULL OR error_code IN
                     ('RETRIES_EXHAUSTED','PERMANENT_ERROR','RATE_LIMITED',
                      'UNRECOGNIZED_ERROR','ENQUEUE_FAILED','JOB_LOST')),
    error          TEXT,
    correlation_id TEXT,
    deleted_at     TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL,
    updated_at     TIMESTAMPTZ NOT NULL,
    accepted_at    TIMESTAMPTZ
);

-- Đồng bộ cột cho cơ sở dữ liệu PostgreSQL đã khởi tạo từ 0001
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS retried_from_id UUID REFERENCES notifications(id);
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS source_service TEXT NOT NULL DEFAULT 'anonymous';

CREATE INDEX IF NOT EXISTS idx_notifications_device_created_seq
    ON notifications(device_id, created_at DESC, seq DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_status_updated
    ON notifications(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_notifications_status_retry
    ON notifications(status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_notifications_deleted_at
    ON notifications(deleted_at)
    WHERE deleted_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS attempts (
    id              UUID PRIMARY KEY,
    notification_id UUID NOT NULL REFERENCES notifications(id),
    number          INTEGER NOT NULL,
    started_at      TIMESTAMPTZ NOT NULL,
    finished_at     TIMESTAMPTZ,
    result          TEXT CHECK (result IS NULL OR result IN
                     ('ACCEPTED','FAILED_TEMP','FAILED_PERMANENT','SKIPPED_DELETED')),
    error_source    TEXT CHECK (error_source IS NULL OR error_source IN
                     ('MOCK','FCM','INTERNAL','DEVICE')),
    error_message   TEXT,
    UNIQUE (notification_id, number)
);

CREATE INDEX IF NOT EXISTS idx_attempts_notification
    ON attempts(notification_id, number);

CREATE TABLE IF NOT EXISTS notification_events (
    id              BIGSERIAL PRIMARY KEY,
    notification_id UUID NOT NULL REFERENCES notifications(id),
    device_id       UUID NOT NULL REFERENCES devices(id),
    event_type      TEXT NOT NULL CHECK (event_type IN
                      ('DELIVERED','DISPLAYED','DISPLAY_BLOCKED','OPENED','DISMISSED')),
    occurred_at     TIMESTAMPTZ NOT NULL,
    received_at     TIMESTAMPTZ NOT NULL,
    dedup_key       TEXT NOT NULL,
    reason          TEXT,
    meta            TEXT,
    UNIQUE (notification_id, device_id, event_type)
);

CREATE INDEX IF NOT EXISTS idx_events_notification
    ON notification_events(notification_id, occurred_at ASC);
CREATE INDEX IF NOT EXISTS idx_events_received
    ON notification_events(received_at);

CREATE TABLE IF NOT EXISTS dead_letters (
    id                            UUID PRIMARY KEY,
    notification_id               UUID NOT NULL UNIQUE REFERENCES notifications(id),
    device_id                     UUID NOT NULL REFERENCES devices(id),
    title                         TEXT NOT NULL,
    body                          TEXT NOT NULL,
    priority                      TEXT NOT NULL DEFAULT 'default'
                                    CHECK (priority IN ('high','default','bulk')),
    channel_id                    TEXT,
    source_service                TEXT NOT NULL DEFAULT 'anonymous',
    error_code                    TEXT,
    error                         TEXT,
    attempt_count                 INTEGER NOT NULL DEFAULT 0,
    status                        TEXT NOT NULL DEFAULT 'PENDING'
                                    CHECK (status IN ('PENDING','REPLAYED','DISCARDED')),
    replay_count                  INTEGER NOT NULL DEFAULT 0,
    last_replayed_notification_id UUID REFERENCES notifications(id),
    last_replayed_at              TIMESTAMPTZ,
    created_at                    TIMESTAMPTZ NOT NULL,
    updated_at                    TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_dead_letters_status_created
    ON dead_letters(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_dead_letters_device_created
    ON dead_letters(device_id, created_at DESC);

CREATE TABLE IF NOT EXISTS sweeper_runs (
    id                   BIGSERIAL PRIMARY KEY,
    started_at           TIMESTAMPTZ NOT NULL,
    finished_at          TIMESTAMPTZ NOT NULL,
    processing_recovered INTEGER NOT NULL DEFAULT 0,
    unknown_recovered    INTEGER NOT NULL DEFAULT 0,
    retry_recovered      INTEGER NOT NULL DEFAULT 0,
    retention_deleted    INTEGER NOT NULL DEFAULT 0
);
