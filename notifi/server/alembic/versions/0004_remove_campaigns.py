"""Remove campaigns table, campaign_id columns, and CANCELLED error code.

Revision ID: 0004_remove_campaigns
Revises: 0003_dead_letters
Create Date: 2026-11-28
"""

from alembic import op

revision = "0004_remove_campaigns"
down_revision = "0003_dead_letters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DROP INDEX IF EXISTS idx_notifications_campaign_status;
        ALTER TABLE dead_letters DROP COLUMN IF EXISTS campaign_id;
        ALTER TABLE notifications DROP COLUMN IF EXISTS campaign_id;
        DROP TABLE IF EXISTS campaigns;

        UPDATE notifications
        SET error_code = 'UNRECOGNIZED_ERROR'
        WHERE error_code = 'CANCELLED';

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
              AND pg_get_constraintdef(c.oid) LIKE '%CANCELLED%'
            LIMIT 1;

            IF con_name IS NOT NULL THEN
                EXECUTE format('ALTER TABLE notifications DROP CONSTRAINT %I', con_name);
                ALTER TABLE notifications
                    ADD CONSTRAINT notifications_error_code_check
                    CHECK (error_code IS NULL OR error_code IN (
                        'RETRIES_EXHAUSTED','PERMANENT_ERROR','RATE_LIMITED',
                        'UNRECOGNIZED_ERROR','ENQUEUE_FAILED','JOB_LOST'
                    ));
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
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
        ALTER TABLE dead_letters
            ADD COLUMN IF NOT EXISTS campaign_id UUID REFERENCES campaigns(id);
        CREATE INDEX IF NOT EXISTS idx_notifications_campaign_status
            ON notifications(campaign_id, status);
        """
    )
