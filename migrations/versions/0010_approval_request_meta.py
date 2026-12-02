"""add a meta column to the approval requests

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-02 20:00:00

``meta`` holds facts about the request that are not parameters of the command, e.g. the requester's email (to copy
them on the notification emails).
"""
from alembic import op

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ADD COLUMN IF NOT EXISTS needs PostgreSQL 9.6; the production server is 9.5
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                           WHERE table_name = 'approval_requests' AND column_name = 'meta'
                           AND table_schema = current_schema()) THEN
                ALTER TABLE approval_requests ADD COLUMN meta JSONB NOT NULL DEFAULT '{}'::jsonb;
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE approval_requests DROP COLUMN IF EXISTS meta")
