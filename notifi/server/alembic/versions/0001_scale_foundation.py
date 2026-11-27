"""Initial PostgreSQL schema for Notifi Scale Foundation (US1 + US2).

Revision ID: 0001_scale_foundation
Revises:
Create Date: 2026-11-18
"""

from pathlib import Path

from alembic import op

revision = "0001_scale_foundation"
down_revision = None
branch_labels = None
depends_on = None

_SCHEMA_PG = Path(__file__).resolve().parents[2] / "app" / "db" / "schema_pg.sql"


def upgrade() -> None:
    op.execute(_SCHEMA_PG.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS sweeper_runs;
        DROP TABLE IF EXISTS attempts;
        DROP TABLE IF EXISTS notifications;
        DROP TABLE IF EXISTS devices;
        """
    )
