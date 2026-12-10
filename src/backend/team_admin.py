"""Team admins may request the commands that concern their own teams.

Anyone holding a role flagged ``is_team_admin`` (see ``onboard role-save --team-admin``) passes the requester check of
a gated command when every team the request concerns is one of their admin teams or below it, even if the command's
permission rule does not list them (the rule's channels still apply). A command opts in with ``team_scope=`` on
``requires_approval``: a function from the request parameters to the teams it concerns, or ``None`` when it does not
concern teams (those stay with the permission rules).
"""
import logging
from collections.abc import Callable

from backend.accounts import storage
from backend.accounts.requester import requester_email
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


def covers(admin: list[str], teams: list[str] | None) -> bool:
    """Whether every one of ``teams`` is an admin team or below one (false for no teams at all)."""
    return bool(admin and teams) and all(any(is_under(team, root) for root in admin) for team in teams)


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
