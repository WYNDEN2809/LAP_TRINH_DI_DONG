"""Add api_clients, idempotency_keys, campaigns, notification_events and extend notifications.

Revision ID: 0002_1k_completion
Revises: 0001_scale_foundation
Create Date: 2026-11-23
"""

from alembic import op

revision = "0002_1k_completion"
down_revision = "0001_scale_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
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

        CREATE TABLE IF NOT EXISTS campaigns (
            id             UUID PRIMARY KEY,
            title          TEXT NOT NULL,
            body           TEXT NOT NULL,
            mode           TEXT NOT NULL DEFAULT 'NORMAL'
                             CHECK (mode IN ('NORMAL','FAIL_FIRST_TWO','ALWAYS_FAIL')),
            priority       TEXT NOT NULL DEFAULT 'bulk'
                             CHECK (priority IN ('high','default','bulk')),
            channel_id     TEXT,
            target_type    TEXT NOT NULL CHECK (target_type IN ('topic','devices','all_active')),
            target_value   TEXT,
            source_service TEXT NOT NULL DEFAULT 'anonymous',
            correlation_id TEXT,
            status         TEXT NOT NULL CHECK (status IN ('CREATED','FANOUT','DONE','FAILED','CANCELLED')),
            total_targets  INTEGER NOT NULL DEFAULT 0,
            error          TEXT,
            created_at     TIMESTAMPTZ NOT NULL,
            updated_at     TIMESTAMPTZ NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_campaigns_created
            ON campaigns(created_at DESC);

        ALTER TABLE notifications
            ADD COLUMN IF NOT EXISTS campaign_id UUID REFERENCES campaigns(id);
        ALTER TABLE notifications
            ADD COLUMN IF NOT EXISTS source_service TEXT NOT NULL DEFAULT 'anonymous';

        DO $$
        DECLARE
            con_name TEXT;
        BEGIN
            SELECT c.conname INTO con_name
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            WHERE t.relname = 'notifications'
              AND c.contype = 'c'
              AND pg_get_constraintdef(c.oid) LIKE '%error_code%'
              AND pg_get_constraintdef(c.oid) NOT LIKE '%CANCELLED%'
            LIMIT 1;

            IF con_name IS NOT NULL THEN
                EXECUTE format('ALTER TABLE notifications DROP CONSTRAINT %I', con_name);
                ALTER TABLE notifications
                    ADD CONSTRAINT notifications_error_code_check
                    CHECK (error_code IS NULL OR error_code IN (
                        'RETRIES_EXHAUSTED','PERMANENT_ERROR','RATE_LIMITED',
                        'UNRECOGNIZED_ERROR','ENQUEUE_FAILED','JOB_LOST','CANCELLED'
                    ));
            END IF;
        END $$;

        CREATE INDEX IF NOT EXISTS idx_notifications_campaign_status
            ON notifications(campaign_id, status);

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
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS notification_events;
        DROP INDEX IF EXISTS idx_notifications_campaign_status;
        ALTER TABLE notifications DROP COLUMN IF EXISTS source_service;
        ALTER TABLE notifications DROP COLUMN IF EXISTS campaign_id;
        DROP TABLE IF EXISTS campaigns;
        DROP TABLE IF EXISTS idempotency_keys;
        DROP TABLE IF EXISTS api_clients;
        """
    )
