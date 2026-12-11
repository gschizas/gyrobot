"""team_sibling_groups table (teams whose leaf children are peers)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-11 14:40:00

The admin of a leaf team under one of these teams may also request for the other leaf teams directly under it.
Written for PostgreSQL 9.5.
"""
from alembic import op

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS team_sibling_groups (
            team       TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT team_sibling_groups_pkey PRIMARY KEY (team)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS team_sibling_groups")
