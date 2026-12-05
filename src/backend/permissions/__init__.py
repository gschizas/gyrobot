# -*- coding: utf-8 -*-
"""Runtime permission resolution, backed by the ``permission_rules`` table.

Consolidates the per-command permission data migrated from the legacy
``config/*.permissions.yml`` files (see ``scripts/migrate_permissions.py``)
into a single Postgres-backed source of truth, keyed by fully-qualified
function name (``func.__module__ + ':' + func.__name__``), environment (or
``GLOBAL_ENVIRONMENT`` for commands with no per-namespace axis, e.g. the
approval queue) and access (``'run'`` for who may run a command, directly or by requesting it;
``'approve'`` for who may approve requests).

All rows are loaded into an in-process cache on first use and kept until
explicitly invalidated - there is no automatic TTL/expiry, so a cache reload
is required after editing the table for changes to take effect. Invalidate via
:func:`invalidate_cache`, exposed to chat users through the
``permissions reload`` command (see ``commands/permissions.py``).
"""
import os
import threading
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_engine
from backend.models.permissions import PermissionGroup, PermissionRule
# Sentinel used for the `environment` column/key when a function has no
# per-environment/namespace axis (e.g. approval-queue commands). Deliberately
# NOT NULL: Postgres treats NULL <> NULL, so a NULL environment would break
# the UNIQUE(function_name, environment, access) upsert used by the migration
# script (every re-run would insert new rows instead of updating).
GLOBAL_ENVIRONMENT = ''
ACCESS_RUN = 'run'
ACCESS_APPROVE = 'approve'
DEFAULT_ACCESS = ACCESS_RUN

# (function_name, access) of every function that looks up a permission rule, filled in by the decorators when the
# command modules are imported; the web UI lists the ones that have no rule yet
KNOWN_RULES: set[tuple[str, str]] = set()


def register_known(function_name: str, access: str = DEFAULT_ACCESS) -> None:
    KNOWN_RULES.add((function_name, access))
_lock = threading.Lock()
# (function_name, environment, access) -> {'users': [...], 'channels': [...], 'extra': {...}}
_cache: Optional[dict] = None
# group name -> set of member identifiers (Slack id, LDAP username, API client id)
_groups_cache: Optional[dict] = None


def web_channel_name() -> str:
    return os.environ.get('WEBAPP_WEB_CHANNEL_NAME', '$webui')


def api_channel_name() -> str:
    return os.environ.get('WEBAPP_API_CHANNEL_NAME', '$api')


def channel_allowed(channels: list, channel_name: str) -> bool:
    """Whether a rule's ``channels`` admit ``channel_name``. The web UI and API pseudo-channels are implied: who
    may act there is decided by the rule's users alone, so only chat rules need to list channels."""
    return '*' in channels or channel_name in channels or channel_name in (web_channel_name(), api_channel_name())


def function_full_name(func) -> str:
    """The fully-qualified name used as the `function_name` key everywhere:
    ``func.__module__ + ':' + func.__name__``."""
    return f'{func.__module__}:{func.__name__}'


def _engine():
    if 'DATABASE_URL' not in os.environ:
        raise RuntimeError(
            "DATABASE_URL not set - required to resolve permissions "
            "from the permission_rules table. See scripts/migrate_permissions.py "
            "--to-db to populate it.")
    return get_engine()


def _load_all() -> dict:
    with Session(_engine()) as session:
        return {(r.function_name, r.environment, r.access): {
            'users': r.users or [],
            'channels': r.channels or [],
            'extra': r.extra or {},
        } for r in session.scalars(select(PermissionRule))}


def _ensure_cache() -> dict:
    global _cache
    if _cache is None:
        with _lock:
            if _cache is None:  # re-check inside the lock (another thread may have loaded it)
                _cache = _load_all()
    return _cache


def _ensure_groups() -> dict:
    global _groups_cache
    if _groups_cache is None:
        with _lock:
            if _groups_cache is None:
                with Session(_engine()) as session:
                    _groups_cache = {g.name: {str(m).lower() for m in g.members or []}
                                     for g in session.scalars(select(PermissionGroup))}
    return _groups_cache


def user_in_groups(user_id: str, group_names) -> bool:
    """True if ``user_id`` (compared case-insensitively) is a member of any of the named groups."""
    groups = _ensure_groups()
    return any(user_id.lower() in groups.get(name, ()) for name in group_names)


def invalidate_cache() -> None:
    """Force the next :func:`get_rule` call to reload every row from the database."""
    global _cache, _groups_cache
    from backend.accounts import identities  # imported here: identities pulls in the account storage
    identities.invalidate_cache()
    with _lock:
        _cache = None
        _groups_cache = None


def get_rule(function_name: str, environment: str = GLOBAL_ENVIRONMENT,
            access: str = DEFAULT_ACCESS) -> Optional[dict]:
    """Return ``{'users': [...], 'channels': [...], 'extra': {...}}`` for the
    given ``(function_name, environment, access)``, or ``None`` if no such rule
    is configured (callers should fail closed - deny by default - in that case)."""
    cache = _ensure_cache()
    rule = cache.get((function_name, environment, access))
    if rule is not None:
        return rule
    return _wildcard_rule(cache, function_name, environment, access)


def wildcard_covers(pattern: str, function_name: str) -> bool:
    """``pattern`` ends in ``*`` and ``function_name`` starts with what precedes it."""
    return pattern.endswith('*') and function_name.startswith(pattern[:-1])


def _wildcard_rule(cache: dict, function_name: str, environment: str, access: str) -> Optional[dict]:
    """The rule of the longest wildcard name (``commands.onboarding.*``) covering ``function_name``."""
    best = None
    for (name, env, rule_access), rule in cache.items():
        if (env, rule_access) == (environment, access) and wildcard_covers(name, function_name) \
                and (best is None or len(name) > len(best[0])):
            best = (name, rule)
    return best[1] if best else None
