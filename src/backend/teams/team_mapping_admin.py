"""Editing of the ``team_mappings`` table (used by the web UI's canonical teams page).

Runtime lookups stay in :mod:`backend.teams.team_mapping`. Every change is recorded in ``team_mappings_history`` in the
same transaction and invalidates this process's mapping cache (other processes catch up within
``team_mapping.CACHE_SECONDS``).
"""
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.teams import team_mapping
from backend.database import get_engine
from backend.models.team_mapping import TeamMapping, TeamMappingHistory, TeamMappingHistoryTarget, TeamMappingTarget

RESOURCE_RE = re.compile(r'[a-z0-9_.-]+')
TEAM_RE = re.compile(r'[a-z0-9_.-]+')  # canonical teams are dash-separated hierarchies


class MappingError(ValueError):
    """A mapping change was rejected (bad name, unknown entry, ...)."""


def _as_dict(row: TeamMapping) -> dict:
    return {'id': row.id, 'resource': row.resource, 'canonical_team': row.canonical_team,
            'teams': row.teams, 'updated_at': row.updated_at}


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


def _targets(teams: list[str]) -> list[TeamMappingTarget]:
    return [TeamMappingTarget(team=team, position=i) for i, team in enumerate(teams)]


def _history(resource: str, canonical_team: str, action: str, changed_by: str,
             before: list[str] | None, after: list[str] | None) -> TeamMappingHistory:
    entry = TeamMappingHistory(resource=resource, canonical_team=canonical_team, action=action,
                               changed_by=changed_by)
    for side, teams in (('before', before), ('after', after)):
        entry.targets.extend(TeamMappingHistoryTarget(side=side, team=team, position=i)
                             for i, team in enumerate(teams or []))
    return entry


def save_entry(resource: str, canonical_team: str, teams: list[str], changed_by: str) -> str | None:
    """Creates or updates the entry. Returns ``'create'``, ``'update'``, or ``None`` when nothing changed."""
    resource, canonical_team, teams = _clean(resource, canonical_team, teams)
    with Session(get_engine()) as session, session.begin():
        row = session.scalar(select(TeamMapping).where(
            TeamMapping.resource == resource, TeamMapping.canonical_team == canonical_team))
        if row is None:
            session.add(TeamMapping(resource=resource, canonical_team=canonical_team, targets=_targets(teams)))
            action, before = 'create', None
        elif row.teams == teams:
            return None
        else:
            action, before = 'update', row.teams
            row.targets.clear()
            session.flush()  # the old rows go first: a team may be kept (same key)
            row.targets.extend(_targets(teams))
            row.updated_at = func.now()
        session.add(_history(resource, canonical_team, action, changed_by, before, teams))
    team_mapping.invalidate_cache()
    return action


def delete_entry(resource: str, canonical_team: str, changed_by: str) -> None:
    resource, canonical_team = resource.strip().lower(), team_mapping.normalize(canonical_team)
    with Session(get_engine()) as session, session.begin():
        row = session.scalar(select(TeamMapping).where(
            TeamMapping.resource == resource, TeamMapping.canonical_team == canonical_team))
        if row is None:
            raise MappingError(f"There is no {resource} mapping for {canonical_team!r} (any more).")
        before = row.teams
        session.delete(row)
        session.add(_history(resource, canonical_team, 'delete', changed_by, before, None))
    team_mapping.invalidate_cache()


def list_history(limit: int = 200) -> list[dict]:
    with Session(get_engine()) as session:
        return [{'resource': h.resource, 'canonical_team': h.canonical_team, 'action': h.action,
                 'changed_by': h.changed_by, 'changed_at': h.changed_at,
                 'before': {'teams': h.teams('before')} if h.action != 'create' else None,
                 'after': {'teams': h.teams('after')} if h.action != 'delete' else None}
                for h in session.scalars(
                    select(TeamMappingHistory).order_by(TeamMappingHistory.id.desc()).limit(limit))]


def flatten_tree(tree: dict) -> list[dict]:
    """The team tree (``GitHubApi.build_team_tree``) in display order as ``{'value', 'depth', 'virtual'}`` dicts.

    Unlike ``GitHubApi.flatten_team_tree`` this keeps the intermediate nodes that are not teams of their own
    (``virtual``), so each team sits visibly under its real parent path. The synthetic ``GitHub`` node that
    groups several top-level nodes is left out.
    """
    rows: list[dict] = []

    def visit(node: dict, depth: int) -> None:
        rows.append({'value': node['label'], 'depth': depth, 'virtual': not node.get('value')})
        for child in node.get('children', []):
            visit(child, depth + 1)

    if not tree.get('value') and tree.get('label') == 'GitHub':
        for child in tree.get('children', []):
            visit(child, 0)
    else:
        visit(tree, 0)
    return rows


def build_overview(teams: list[dict], entries: list[dict]) -> dict:
    """What every canonical team resolves to, for the overview page.

    ``teams`` are ``{'value', 'depth', 'virtual'}`` dicts in tree order (see :func:`flatten_tree`; empty when the team
    list is unavailable, then only the teams named by mappings are shown); ``entries`` come from
    :func:`list_entries`. Returns ``{'resources': [...], 'rows': [{'team', 'depth', 'virtual', 'cells': {resource:
    {'teams', 'source', 'from_team'}}}], 'stale': [...]}``, where ``source`` is ``direct``, ``inherited`` (from the
    parent ``from_team``) or ``none``, and ``stale`` lists entries for a canonical team that is not in ``teams``.
    The lookup is the one of :mod:`backend.teams.team_mapping`.
    """
    by_resource: dict[str, dict[str, list[str]]] = {}
    for e in entries:
        by_resource.setdefault(e['resource'], {})[e['canonical_team']] = e['teams']
    resources = sorted(by_resource) or ['crowd', 'jetbrains']
    known = {team_mapping.normalize(t['value']) for t in teams}
    rows_source = teams or [{'value': t, 'depth': t.count('-')}
                            for t in sorted({e['canonical_team'] for e in entries})]
    rows = []
    for t in rows_source:
        team = team_mapping.normalize(t['value'])
        parts = team.split('-')
        cells = {}
        for resource in resources:
            cell = {'teams': [], 'source': 'none', 'from_team': None}
            for length in range(len(parts), 0, -1):
                candidate = '-'.join(parts[:length])
                if candidate in by_resource.get(resource, {}):
                    cell = {'teams': by_resource[resource][candidate], 'from_team': candidate,
                            'source': 'direct' if length == len(parts) else 'inherited'}
                    break
            cells[resource] = cell
        rows.append({'team': team, 'depth': t['depth'], 'virtual': t.get('virtual', False), 'cells': cells})
    stale = [e for e in entries if teams and e['canonical_team'] not in known]
    return {'resources': resources, 'rows': rows, 'stale': stale}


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

