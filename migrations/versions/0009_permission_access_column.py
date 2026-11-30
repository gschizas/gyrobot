"""rename the permission rule role column to access

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30 21:10:00

Permission rules and the roles people hold in a team are different things, so the ``role`` column of the rules (and
of their history) becomes ``access`` (``run`` or ``approve``).
"""
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE permission_rules RENAME COLUMN role TO access")
    op.execute("ALTER TABLE permission_rules_history RENAME COLUMN role TO access")
    op.execute("ALTER TABLE permission_rules RENAME CONSTRAINT permission_rules_function_name_environment_role_key "
               "TO permission_rules_function_name_environment_access_key")


def downgrade() -> None:
    op.execute("ALTER TABLE permission_rules RENAME CONSTRAINT permission_rules_function_name_environment_access_key "
               "TO permission_rules_function_name_environment_role_key")
    op.execute("ALTER TABLE permission_rules_history RENAME COLUMN access TO role")
    op.execute("ALTER TABLE permission_rules RENAME COLUMN access TO role")
