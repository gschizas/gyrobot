"""collapse the permission roles into run and approve

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-30 17:00:00

``default`` and ``requester`` become ``run`` (who may run a command, directly or by requesting it); ``approver``
becomes ``approve``. A ``requester`` row that would collide with an existing ``run`` rule for the same function and
environment is left as it is, and no longer matches anything.
"""
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    for old in ('default', 'requester'):
        op.execute(f"""
            UPDATE permission_rules p SET role = 'run'
            WHERE p.role = '{old}' AND NOT EXISTS (
                SELECT 1 FROM permission_rules q
                WHERE q.function_name = p.function_name AND q.environment = p.environment AND q.role = 'run')
        """)
    op.execute("UPDATE permission_rules SET role = 'approve' WHERE role = 'approver'")
    op.execute("UPDATE permission_rules_history SET role = 'run' WHERE role IN ('default', 'requester')")
    op.execute("UPDATE permission_rules_history SET role = 'approve' WHERE role = 'approver'")
    op.execute("ALTER TABLE permission_rules ALTER COLUMN role SET DEFAULT 'run'")


def downgrade() -> None:
    op.execute("ALTER TABLE permission_rules ALTER COLUMN role SET DEFAULT 'default'")
    op.execute("UPDATE permission_rules SET role = 'approver' WHERE role = 'approve'")
    op.execute("UPDATE permission_rules SET role = 'default' WHERE role = 'run'")
    op.execute("UPDATE permission_rules_history SET role = 'approver' WHERE role = 'approve'")
    op.execute("UPDATE permission_rules_history SET role = 'default' WHERE role = 'run'")
