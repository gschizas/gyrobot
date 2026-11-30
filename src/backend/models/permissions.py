from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, PrimaryKeyConstraint, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class PermissionRule(Base):
    __tablename__ = 'permission_rules'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='permission_rules_pkey'),
        UniqueConstraint('function_name', 'environment', 'access', name='permission_rules_function_name_environment_access_key'),
    )

    id: Mapped[int] = mapped_column(Integer)
    function_name: Mapped[str] = mapped_column(Text)
    environment: Mapped[str] = mapped_column(Text, server_default=text("''"))
    access: Mapped[str] = mapped_column(Text, server_default=text("'run'"))
    users: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    channels: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    extra: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PermissionGroup(Base):
    """A named group of people; rules list it as ``@name`` in their users."""
    __tablename__ = 'permission_groups'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='permission_groups_pkey'),
        UniqueConstraint('name', name='permission_groups_name_key'),
    )

    id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    members: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PermissionRuleHistory(Base):
    """Audit trail of edits made through the web UI (``before``/``after`` are NULL for create/delete respectively)."""
    __tablename__ = 'permission_rules_history'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='permission_rules_history_pkey'),
    )

    id: Mapped[int] = mapped_column(Integer)
    function_name: Mapped[str] = mapped_column(Text)
    environment: Mapped[str] = mapped_column(Text)
    access: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    before: Mapped[Any] = mapped_column(JSONB, nullable=True)
    after: Mapped[Any] = mapped_column(JSONB, nullable=True)
