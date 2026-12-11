"""Team admins may request the commands that concern their own teams.

Anyone holding a role flagged ``is_team_admin`` (see ``onboard role-save --team-admin``) passes the requester check of
a gated command when every team the request concerns is one of their admin teams or below it, even if the command's
permission rule does not list them (the rule's channels still apply). A command opts in with ``team_scope=`` on
``requires_approval``: a function from the request parameters to the teams it concerns, or ``None`` when it does not
concern teams (those stay with the permission rules).
"""
import logging
import time
from collections.abc import Callable

from backend.accounts import storage
from backend.accounts.requester import requester_email
from backend.teams import sibling_groups
from backend.teams.team_mapping import is_under, normalize

logger = logging.getLogger(__name__)

TeamScope = Callable[[dict], list[str] | None]


def admin_teams(ctx) -> list[str]:
    """The teams ``ctx.chat.user_id`` administers (empty when unknown, or on any error)."""
    try:
        email = requester_email(ctx)
        account = storage.find_account_by_any_email(email) if email else None
        return storage.get_admin_teams(account.id) if account else []
    except Exception as ex:
        logger.warning(f"Could not look up the admin teams of {ctx.chat.user_id}: {ex!r}")
        return []


_TEAM_CACHE_SECONDS = 300
_all_teams_cache: tuple[float, set[str]] | None = None


def _all_teams() -> set[str]:
    global _all_teams_cache
    if _all_teams_cache is None or time.monotonic() - _all_teams_cache[0] > _TEAM_CACHE_SECONDS:
        from backend.integrations.github_api import GitHubApi
        _all_teams_cache = (time.monotonic(), {normalize(t['slug']) for t in GitHubApi().get_ent_teams()})
    return _all_teams_cache[1]


def _sibling_scope(admin: list[str], teams: list[str]) -> list[str]:
    """The teams of ``teams`` that are leaf peers of a leaf admin team under a marked sibling group. Nothing
    when the groups or the team list cannot be read (only the own teams and below then count)."""
    try:
        groups = sibling_groups.group_names()
        if not groups:
            return []
        everything = _all_teams()
        own = {sibling_groups.parent_of(a) for a in admin
               if sibling_groups.parent_of(a) in groups and sibling_groups.is_leaf(a, everything)}
        return [t for t in teams if sibling_groups.parent_of(t) in own and normalize(t) in everything
                and sibling_groups.is_leaf(t, everything)]
    except Exception as ex:
        logger.warning(f"Could not check the sibling groups: {ex!r}")
        return []


def peer_teams(admin: list[str]) -> list[str]:
    """The leaf teams (other than their own) that a leaf admin team under a marked sibling group may also act on."""
    try:
        groups = sibling_groups.group_names()
        everything = _all_teams()
        own = {normalize(a) for a in admin
               if sibling_groups.parent_of(a) in groups and sibling_groups.is_leaf(a, everything)}
        parents = {sibling_groups.parent_of(a) for a in own}
        return sorted(t for t in everything if sibling_groups.parent_of(t) in parents and t not in own
                      and sibling_groups.is_leaf(t, everything))
    except Exception as ex:
        logger.warning(f"Could not list the sibling teams: {ex!r}")
        return []


def covers(admin: list[str], teams: list[str] | None) -> bool:
    """Whether every one of ``teams`` is an admin team or below one, or a leaf peer of a leaf admin team in a
    sibling group (false for no teams at all)."""
    if not (admin and teams):
        return False
    rest = [team for team in teams if not any(is_under(team, root) for root in admin)]
    return not rest or set(rest) <= set(_sibling_scope(admin, rest))


def teams_of(*keys: str) -> TeamScope:
    """The teams named by the given parameters (normalized); ``None`` if one of them is empty."""
    def scope(params: dict) -> list[str] | None:
        teams = [normalize(str(params.get(key) or '')) for key in keys]
        return teams if all(teams) else None
    return scope


def person_teams(key: str = 'email') -> TeamScope:
    """Every team of the person named by an email parameter; ``None`` when they have no account or no team."""
    def scope(params: dict) -> list[str] | None:
        account = storage.find_account_by_any_email(str(params.get(key) or ''))
        return (storage.get_person_teams(account.id) or None) if account else None
    return scope


def both(*scopes: TeamScope) -> TeamScope:
    """The teams of all the scopes together; ``None`` if one of them is."""
    def scope(params: dict) -> list[str] | None:
        found = [s(params) for s in scopes]
        return None if any(teams is None for teams in found) else [t for teams in found for t in teams]
    return scope
