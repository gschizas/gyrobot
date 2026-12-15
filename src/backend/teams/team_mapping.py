"""Mapping of the canonical team (the GitHub enterprise team slug) to each resource's own team.

``config/team_mapping.yml`` (the old, hand-edited form) held one section per resource, each mapping canonical
teams to that resource's team::

    jetbrains:
      payments: payments-licenses       # applies to payments and everything below it (payments-backend, ...)
    crowd:
      payments-backend: [dev-payments, ext-payments]   # a list gives several Crowd groups

Canonical teams are dash-separated hierarchies. A lookup tries the team itself, then each parent
(``payments-backend-api`` -> ``payments-backend`` -> ``payments``), so a resource with coarser teams
needs only one entry. ``github`` needs no entry: the canonical team is already its team.

The mapping lives in the ``team_mappings`` table (edited on the web UI's canonical teams page); while the table is
empty the file is used instead. Changes reach other processes within ``CACHE_SECONDS``.
"""
import logging
import os
import pathlib
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_engine
from backend.models.team_mapping import TeamMapping
from bot_framework.yaml_wrapper import yaml

logger = logging.getLogger(__name__)

MAPPING_FILE = pathlib.Path('config') / 'team_mapping.yml'
CACHE_SECONDS = 30  # how long another process may keep using a mapping edited through the web UI

# Resources whose team is the canonical team itself unless the mapping says otherwise
IDENTITY_RESOURCES = ('github',)

_cache: tuple[float, dict] | None = None
_cache_lock = threading.Lock()


def _load_file() -> dict:
    if not MAPPING_FILE.exists():
        return {}
    with MAPPING_FILE.open(encoding='utf-8') as f:
        return yaml.load(f) or {}


def load_database() -> dict | None:
    """The mapping stored in ``team_mappings`` as ``{resource: {canonical team: value}}``, or ``None`` when the
    table is empty or unavailable (the file is used then). A single name is stored as a plain string."""
    if not os.environ.get('DATABASE_URL'):
        return None
    try:
        with Session(get_engine()) as session:
            rows = session.scalars(select(TeamMapping).order_by(TeamMapping.resource, TeamMapping.canonical_team)).all()
    except Exception as ex:
        logger.warning(f"Could not read the team mapping from the database, using the file: {ex!r}")
        return None
    mapping: dict = {}
    for row in rows:
        teams = row.teams
        mapping.setdefault(row.resource, {})[row.canonical_team] = teams[0] if len(teams) == 1 else teams
    return mapping or None


def _load() -> dict:
    global _cache
    with _cache_lock:
        if _cache is None or time.monotonic() - _cache[0] > CACHE_SECONDS:
            database = load_database()
            _cache = (time.monotonic(), database if database is not None else _load_file())
        return _cache[1]


def invalidate_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = None


def normalize(team: str) -> str:
    return team.strip().lower().removeprefix('ent:')


def is_under(team: str, prefix: str | None) -> bool:
    """Whether ``team`` is the canonical team ``prefix`` or below it; an empty ``prefix`` covers every team."""
    if not prefix:
        return True
    team, prefix = normalize(team), normalize(prefix)
    return team == prefix or team.startswith(prefix + '-')


def _lookup(resource: str, canonical_team: str):
    mapping = {normalize(str(k)): v for k, v in (_load().get(resource) or {}).items()}
    parts = normalize(canonical_team).split('-')
    for length in range(len(parts), 0, -1):
        candidate = '-'.join(parts[:length])
        if candidate in mapping:
            return mapping[candidate]
    return None


def _as_list(value) -> list[str]:
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


def mapped_teams(resource: str) -> list[str]:
    """The resource's own teams that some canonical team is mapped to (a many-to-one mapping repeats values)."""
    return list(dict.fromkeys(v for value in (_load().get(resource) or {}).values() for v in _as_list(value)))


def resolve_teams(resource: str, canonical_team: str) -> list[str]:
    """All teams of ``resource`` for ``canonical_team`` (a mapping value may be a list, e.g. several Crowd groups)."""
    value = _lookup(resource, canonical_team)
    if value is not None:
        return _as_list(value)
    return [normalize(canonical_team)] if resource in IDENTITY_RESOURCES else []


def resolve_team(resource: str, canonical_team: str) -> str | None:
    """The team of ``resource`` that corresponds to ``canonical_team``, or None if there is none."""
    teams = resolve_teams(resource, canonical_team)
    return teams[0] if teams else None
