"""permission_groups table

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30 10:00:00

Named groups of people (Slack ids, LDAP usernames, API client ids) that permission rules refer to as ``@name``.
"""
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS permission_groups (
            id         SERIAL NOT NULL,
            name       TEXT NOT NULL,
            members    JSONB NOT NULL DEFAULT '[]'::jsonb,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT permission_groups_pkey PRIMARY KEY (id),
            CONSTRAINT permission_groups_name_key UNIQUE (name)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS permission_groups")
