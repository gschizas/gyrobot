"""Editing of the ``team_mappings`` table (used by the web UI's canonical teams page).

Runtime lookups stay in :mod:`backend.team_mapping`. Every change is recorded in ``team_mappings_history`` in the
same transaction and invalidates this process's mapping cache (other processes catch up within
``team_mapping.CACHE_SECONDS``).
"""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import team_mapping
from backend.database import get_engine
from backend.models.team_mapping import TeamMapping, TeamMappingHistory

RESOURCE_RE = re.compile(r'[a-z0-9_.-]+')
TEAM_RE = re.compile(r'[a-z0-9_.-]+')  # canonical teams are dash-separated hierarchies


class MappingError(ValueError):
    """A mapping change was rejected (bad name, unknown entry, ...)."""


def _as_dict(row: TeamMapping) -> dict:
    return {'id': row.id, 'resource': row.resource, 'canonical_team': row.canonical_team,
            'teams': list(row.teams or []), 'updated_at': row.updated_at}


def _clean(resource: str, canonical_team: str, teams: list[str]) -> tuple[str, str, list[str]]:
    resource = resource.strip().lower()
    canonical_team = team_mapping.normalize(canonical_team)
    teams = list(dict.fromkeys(t.strip() for t in teams if t.strip()))
    if not RESOURCE_RE.fullmatch(resource):
        raise MappingError("The resource must be letters, digits, '.', '_' or '-' (e.g. crowd, jetbrains).")
    if not TEAM_RE.fullmatch(canonical_team):
        raise MappingError("The canonical team must be letters, digits, '.', '_' or '-' (the GitHub team slug).")
    if not teams:
        raise MappingError("Give at least one team name.")
    return resource, canonical_team, teams


def list_entries() -> list[dict]:
    with Session(get_engine()) as session:
        return [_as_dict(r) for r in session.scalars(
            select(TeamMapping).order_by(TeamMapping.resource, TeamMapping.canonical_team))]


def save_entry(resource: str, canonical_team: str, teams: list[str], changed_by: str) -> str | None:
    """Creates or updates the entry. Returns ``'create'``, ``'update'``, or ``None`` when nothing changed."""
    resource, canonical_team, teams = _clean(resource, canonical_team, teams)
    with Session(get_engine()) as session, session.begin():
        row = session.scalar(select(TeamMapping).where(
            TeamMapping.resource == resource, TeamMapping.canonical_team == canonical_team))
        if row is None:
            session.add(TeamMapping(resource=resource, canonical_team=canonical_team, teams=teams))
            action, before = 'create', None
        elif list(row.teams or []) == teams:
            return None
        else:
            action, before = 'update', {'teams': list(row.teams or [])}
            row.teams = teams
        session.add(TeamMappingHistory(resource=resource, canonical_team=canonical_team, action=action,
                                       changed_by=changed_by, before=before, after={'teams': teams}))
    team_mapping.invalidate_cache()
    return action


def delete_entry(resource: str, canonical_team: str, changed_by: str) -> None:
    resource, canonical_team = resource.strip().lower(), team_mapping.normalize(canonical_team)
    with Session(get_engine()) as session, session.begin():
        row = session.scalar(select(TeamMapping).where(
            TeamMapping.resource == resource, TeamMapping.canonical_team == canonical_team))
        if row is None:
            raise MappingError(f"There is no {resource} mapping for {canonical_team!r} (any more).")
        before = {'teams': list(row.teams or [])}
        session.delete(row)
        session.add(TeamMappingHistory(resource=resource, canonical_team=canonical_team, action='delete',
                                       changed_by=changed_by, before=before, after=None))
    team_mapping.invalidate_cache()


def list_history(limit: int = 200) -> list[dict]:
    with Session(get_engine()) as session:
        return [{'resource': h.resource, 'canonical_team': h.canonical_team, 'action': h.action,
                 'changed_by': h.changed_by, 'changed_at': h.changed_at, 'before': h.before, 'after': h.after}
                for h in session.scalars(
                    select(TeamMappingHistory).order_by(TeamMappingHistory.id.desc()).limit(limit))]


def import_file(changed_by: str) -> tuple[int, int]:
    """Loads ``config/team_mapping.yml`` into the table, returning ``(created, updated)`` counts."""
    created = updated = 0
    for resource, entries in team_mapping._load_file().items():
        for canonical_team, value in (entries or {}).items():
            teams = [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]
            action = save_entry(str(resource), str(canonical_team), teams, changed_by)
            created += action == 'create'
            updated += action == 'update'
    return created, updated
