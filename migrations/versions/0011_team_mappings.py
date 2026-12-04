"""team_mappings and team_mappings_history tables (canonical team -> resource team)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-04 22:30:00

Replaces the hand-edited config/team_mapping.yml. While the table is empty the file is still read;
``scripts/import_team_mapping.py`` loads the file into the table.
"""
from alembic import op

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS team_mappings (
            id             SERIAL NOT NULL,
            resource       TEXT NOT NULL,
            canonical_team TEXT NOT NULL,
            teams          JSONB NOT NULL DEFAULT '[]'::jsonb,
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT team_mappings_pkey PRIMARY KEY (id),
            CONSTRAINT team_mappings_resource_canonical_team_key UNIQUE (resource, canonical_team)
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS team_mappings_history (
            id             SERIAL NOT NULL,
            resource       TEXT NOT NULL,
            canonical_team TEXT NOT NULL,
            action         TEXT NOT NULL,
            changed_by     TEXT NOT NULL,
            changed_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            before         JSONB,
            after          JSONB,
            CONSTRAINT team_mappings_history_pkey PRIMARY KEY (id)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS team_mappings_history")
    op.execute("DROP TABLE IF EXISTS team_mappings")
