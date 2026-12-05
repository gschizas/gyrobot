"""normalize the team mappings: one row per target team instead of JSONB lists

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-05 16:30:00

``team_mappings.teams`` becomes ``team_mapping_targets`` and the ``before``/``after`` snapshots of
``team_mappings_history`` become ``team_mappings_history_targets`` (side ``before``/``after``). Existing rows are copied
(keeping their order) before the old columns are dropped. Written for PostgreSQL 9.5 (``WITH ORDINALITY`` is 9.4+).
"""
from alembic import op

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> str:
    return (f"EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = '{table}' "
            f"AND column_name = '{column}' AND table_schema = current_schema())")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS team_mapping_targets (
            mapping_id INTEGER NOT NULL,
            team       TEXT NOT NULL,
            position   INTEGER NOT NULL,
            CONSTRAINT team_mapping_targets_pkey PRIMARY KEY (mapping_id, team),
            CONSTRAINT team_mapping_targets_mapping_id_fkey FOREIGN KEY (mapping_id)
                REFERENCES team_mappings (id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS team_mappings_history_targets (
            history_id INTEGER NOT NULL,
            side       TEXT NOT NULL,
            team       TEXT NOT NULL,
            position   INTEGER NOT NULL,
            CONSTRAINT team_mappings_history_targets_pkey PRIMARY KEY (history_id, side, team),
            CONSTRAINT team_mappings_history_targets_side_check CHECK (side IN ('before', 'after')),
            CONSTRAINT team_mappings_history_targets_history_id_fkey FOREIGN KEY (history_id)
                REFERENCES team_mappings_history (id) ON DELETE CASCADE
        )
    """)
    op.execute(f"""
        DO $$
        BEGIN
            IF {_has_column('team_mappings', 'teams')} THEN
                INSERT INTO team_mapping_targets (mapping_id, team, position)
                SELECT m.id, t.team, t.pos - 1
                FROM team_mappings m, jsonb_array_elements_text(m.teams) WITH ORDINALITY AS t(team, pos)
                ON CONFLICT DO NOTHING;
                ALTER TABLE team_mappings DROP COLUMN teams;
            END IF;
            IF {_has_column('team_mappings_history', 'before')} THEN
                INSERT INTO team_mappings_history_targets (history_id, side, team, position)
                SELECT h.id, 'before', t.team, t.pos - 1
                FROM team_mappings_history h,
                     jsonb_array_elements_text(h.before -> 'teams') WITH ORDINALITY AS t(team, pos)
                ON CONFLICT DO NOTHING;
                INSERT INTO team_mappings_history_targets (history_id, side, team, position)
                SELECT h.id, 'after', t.team, t.pos - 1
                FROM team_mappings_history h,
                     jsonb_array_elements_text(h.after -> 'teams') WITH ORDINALITY AS t(team, pos)
                ON CONFLICT DO NOTHING;
                ALTER TABLE team_mappings_history DROP COLUMN before;
                ALTER TABLE team_mappings_history DROP COLUMN after;
            END IF;
        END
        $$
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE team_mappings ADD COLUMN teams JSONB NOT NULL DEFAULT '[]'::jsonb")
    op.execute("ALTER TABLE team_mappings_history ADD COLUMN before JSONB")
    op.execute("ALTER TABLE team_mappings_history ADD COLUMN after JSONB")
    op.execute("""
        UPDATE team_mappings m SET teams = t.teams
        FROM (SELECT mapping_id, jsonb_agg(team ORDER BY position) AS teams
              FROM team_mapping_targets GROUP BY mapping_id) t
        WHERE t.mapping_id = m.id
    """)
    for side in ('before', 'after'):
        op.execute(f"""
            UPDATE team_mappings_history h SET {side} = jsonb_build_object('teams', t.teams)
            FROM (SELECT history_id, jsonb_agg(team ORDER BY position) AS teams
                  FROM team_mappings_history_targets WHERE side = '{side}' GROUP BY history_id) t
            WHERE t.history_id = h.id
        """)
    op.execute("DROP TABLE team_mappings_history_targets")
    op.execute("DROP TABLE team_mapping_targets")
