from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, PrimaryKeyConstraint, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class TeamMapping(Base):
    """What a canonical team (or everything below it) maps to in a resource; ``teams`` is a list of names."""
    __tablename__ = 'team_mappings'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='team_mappings_pkey'),
        UniqueConstraint('resource', 'canonical_team', name='team_mappings_resource_canonical_team_key'),
    )

    id: Mapped[int] = mapped_column(Integer)
    resource: Mapped[str] = mapped_column(Text)
    canonical_team: Mapped[str] = mapped_column(Text)
    teams: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TeamMappingHistory(Base):
    """Audit trail of edits made through the web UI (``before``/``after`` are NULL for create/delete respectively)."""
    __tablename__ = 'team_mappings_history'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='team_mappings_history_pkey'),
    )

    id: Mapped[int] = mapped_column(Integer)
    resource: Mapped[str] = mapped_column(Text)
    canonical_team: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[str] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    before: Mapped[Any] = mapped_column(JSONB, nullable=True)
    after: Mapped[Any] = mapped_column(JSONB, nullable=True)
