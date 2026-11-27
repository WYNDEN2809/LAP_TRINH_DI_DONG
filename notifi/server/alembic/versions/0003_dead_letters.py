"""Add dead_letters table (DLQ) and notifications.retried_from_id for manual/batch retry replay.

Revision ID: 0003_dead_letters
Revises: 0002_1k_completion
Create Date: 2026-11-24
"""

from alembic import op

revision = "0003_dead_letters"
down_revision = "0002_1k_completion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE notifications
            ADD COLUMN IF NOT EXISTS retried_from_id UUID REFERENCES notifications(id);

        CREATE TABLE IF NOT EXISTS dead_letters (
            id                            UUID PRIMARY KEY,
            notification_id               UUID NOT NULL UNIQUE REFERENCES notifications(id),
            device_id                     UUID NOT NULL REFERENCES devices(id),
            campaign_id                   UUID REFERENCES campaigns(id),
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
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS dead_letters;
        ALTER TABLE notifications DROP COLUMN IF EXISTS retried_from_id;
        """
    )
