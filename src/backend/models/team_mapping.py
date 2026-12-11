from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


class TeamMapping(Base):
    """What a canonical team (or everything below it) maps to in a resource; the names are in ``targets``."""
    __tablename__ = 'team_mappings'
    __table_args__ = (
        PrimaryKeyConstraint('id', name='team_mappings_pkey'),
        UniqueConstraint('resource', 'canonical_team', name='team_mappings_resource_canonical_team_key'),
    )

    id: Mapped[int] = mapped_column(Integer)
    resource: Mapped[str] = mapped_column(Text)
    canonical_team: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    targets: Mapped[list['TeamMappingTarget']] = relationship(
        order_by='TeamMappingTarget.position', cascade='all, delete-orphan', lazy='selectin')

    @property
    def teams(self) -> list[str]:
        return [t.team for t in self.targets]


class TeamMappingTarget(Base):
    """One resource team a mapping points to; ``position`` keeps the order they were entered in."""
    __tablename__ = 'team_mapping_targets'
    __table_args__ = (
        PrimaryKeyConstraint('mapping_id', 'team', name='team_mapping_targets_pkey'),
    )

    mapping_id: Mapped[int] = mapped_column(
        Integer, ForeignKey('team_mappings.id', name='team_mapping_targets_mapping_id_fkey', ondelete='CASCADE'))
    team: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)


class TeamSiblingGroup(Base):
    """A canonical team whose leaf children are peers: the admin of one may request for the others
    (see ``backend.team_admin``)."""
    __tablename__ = 'team_sibling_groups'
    __table_args__ = (
        PrimaryKeyConstraint('team', name='team_sibling_groups_pkey'),
    )

    team: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TeamMappingHistory(Base):
    """Audit trail of edits made through the web UI. The teams before and after are in ``targets`` (none before
    for a create, none after for a delete)."""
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
    targets: Mapped[list['TeamMappingHistoryTarget']] = relationship(
        order_by='TeamMappingHistoryTarget.position', cascade='all, delete-orphan', lazy='selectin')

    def teams(self, side: str) -> list[str]:
        return [t.team for t in self.targets if t.side == side]


class TeamMappingHistoryTarget(Base):
    """A team of a history entry; ``side`` is ``before`` or ``after`` the change."""
    __tablename__ = 'team_mappings_history_targets'
    __table_args__ = (
        PrimaryKeyConstraint('history_id', 'side', 'team', name='team_mappings_history_targets_pkey'),
        CheckConstraint("side IN ('before', 'after')", name='team_mappings_history_targets_side_check'),
    )

    history_id: Mapped[int] = mapped_column(
        Integer, ForeignKey('team_mappings_history.id', name='team_mappings_history_targets_history_id_fkey',
                            ondelete='CASCADE'))
    side: Mapped[str] = mapped_column(Text)
    team: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
