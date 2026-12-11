"""Sibling groups: canonical teams whose leaf children are peers (the ``team_sibling_groups`` table).

The admin of a leaf team directly under a group may also request for the other leaf teams directly under it; see
``backend.team_admin``. Nothing is a group until it is marked here (web UI page ``/onboarding/teams/siblings``).
"""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_engine
from backend.models.team_mapping import TeamSiblingGroup
from backend.teams.team_mapping import normalize

TEAM_RE = re.compile(r'[a-z0-9_.-]+')


class SiblingGroupError(ValueError):
    """A change was rejected (bad team name)."""


def parent_of(team: str) -> str:
    """The canonical team directly above ``team`` ('' for a top-level team)."""
    return normalize(team).rpartition('-')[0]


def is_leaf(team: str, all_teams: set[str]) -> bool:
    """Whether no other team of ``all_teams`` is below ``team``."""
    prefix = normalize(team) + '-'
    return not any(other.startswith(prefix) for other in all_teams)


def list_groups() -> list[dict]:
    with Session(get_engine()) as session:
        return [{'team': row.team, 'created_by': row.created_by, 'created_at': row.created_at}
                for row in session.scalars(select(TeamSiblingGroup).order_by(TeamSiblingGroup.team))]


def group_names() -> set[str]:
    return {group['team'] for group in list_groups()}


def add_groups(teams: list[str], user: str) -> int:
    """Mark the teams as groups; returns how many were new."""
    names = list(dict.fromkeys(normalize(t) for t in teams if t.strip()))
    if not names:
        raise SiblingGroupError("Give at least one team.")
    for name in names:
        if not TEAM_RE.fullmatch(name):
            raise SiblingGroupError(f"'{name}' is not a canonical team (letters, digits, '.', '_' or '-').")
    with Session(get_engine()) as session, session.begin():
        existing = set(session.scalars(select(TeamSiblingGroup.team)))
        new = [name for name in names if name not in existing]
        session.add_all(TeamSiblingGroup(team=name, created_by=user) for name in new)
    return len(new)


def remove_group(team: str) -> bool:
    with Session(get_engine()) as session, session.begin():
        row = session.get(TeamSiblingGroup, normalize(team))
        if row:
            session.delete(row)
        return row is not None
