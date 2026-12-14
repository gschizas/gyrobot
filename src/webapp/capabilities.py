"""What the logged-in user may do, for showing or disabling links in the templates.

This only mirrors the real checks (``requires_approval`` requester rules and the permission-management rules),
using the same ``permission_rules`` and the web UI pseudo-channel; it never replaces them: the commands and routes
still enforce on every request. Used from templates as ``can(request, '<function name>')``, where the function is
one that looks up a permission rule (registered by the decorators in ``permissions.KNOWN_RULES``).
"""
import logging
from typing import Optional

from fastapi import Request

from backend import permissions
from backend.configuration import user_allowed
from webapp import config
from webapp.auth import session_user

logger = logging.getLogger('webapp.capabilities')

MANAGE_FUNCTION = 'webapp.routers.permissions:manage'
permissions.register_known(MANAGE_FUNCTION)

# The action pages of ``web.FORMS`` that are named differently from their command
FORM_CAPABILITIES = {'github': 'onboard_github', 'crowd': 'onboard_crowd', 'jetbrains': 'onboard_jetbrains',
                     'slack': 'onboard_slack', 'offboard': 'offboard'}


def resolve(key: str) -> tuple[str, str]:
    """The ``(function name, access)`` registered in ``permissions.KNOWN_RULES`` for ``key``: a full function name
    (``module:function``) or just the function name when that is unique. Raises ``LookupError`` otherwise."""
    matches = [(name, access) for name, access in permissions.KNOWN_RULES
               if name == key or (':' not in key and name.endswith(':' + key))]
    if len(matches) != 1:
        raise LookupError(f"{key!r} matches {len(matches)} functions that look up permission rules")
    return matches[0]


def rule_allows(rule: Optional[dict], user: str) -> bool:
    """Whether ``rule`` lets ``user`` act from the web UI channel. A missing rule denies."""
    if rule is None:
        return False
    if not permissions.channel_allowed(rule['channels'], config.web_channel_name()):
        return False
    return user_allowed(config.web_team_name(), user, rule['users'])


def can_user(user: Optional[str], key: str, strict: bool = False) -> bool:
    """Whether ``user`` may use ``key`` (see :func:`resolve`). A failure to evaluate means no, unless ``strict`` (then it raises)."""
    try:
        function_name, access = resolve(key)
        return bool(user) and rule_allows(permissions.get_rule(function_name, permissions.GLOBAL_ENVIRONMENT, access), user)
    except Exception as ex:
        if strict:
            raise
        logger.warning(f"Could not evaluate {key}: {ex!r}")
        return False


def required_permission(key: str) -> str:
    """Template helper: the rule a user needs for ``key``, for the hover text of a disabled link."""
    try:
        function_name, access = resolve(FORM_CAPABILITIES.get(key, key))
    except LookupError:
        return "You don't have permission for this"
    return f"Requires the permission rule {function_name} (access {access})"


def effective_user(request: Request) -> str | None:
    """The user the pages are shown for: the one an admin is viewing as (display only), else the logged-in one."""
    return request.session.get('view_as') or session_user(request)


def can(request: Request, key: str) -> bool:
    """Template helper: :func:`can_user` for the request's effective user, evaluated once per request and key."""
    cache = request.scope.setdefault('capabilities', {})
    if key not in cache:
        key_name = FORM_CAPABILITIES.get(key, key)
        user = effective_user(request)
        cache[key] = can_user(user, key_name) or _team_admin_can(user, key_name)
    return cache[key]


def _web_ctx(user: str):
    from types import SimpleNamespace
    from backend.accounts.requester import WEB_CHANNEL
    return SimpleNamespace(chat=SimpleNamespace(user_id=user, channel_name=WEB_CHANNEL))


def web_admin_teams(user: Optional[str]) -> list[str]:
    """The canonical teams ``user`` administers (empty when none or unknown), as seen from the web UI."""
    from backend import team_admin
    return team_admin.admin_teams(_web_ctx(user)) if user else []


def _team_admin_can(user: Optional[str], key: str) -> bool:
    """Whether ``user`` is a team admin and ``key`` is a team-scoped command whose rule exists and allows the
    web UI channel: the runtime then lets them request it for their own teams, even when the rule does not list them."""
    from backend import approval, team_admin
    try:
        function_name, access = resolve(key)
        if not user or (function_name, access) not in approval.TEAM_SCOPED:
            return False
        rule = permissions.get_rule(function_name, permissions.GLOBAL_ENVIRONMENT, access)
        return rule is not None and permissions.channel_allowed(rule['channels'], config.web_channel_name()) \
            and bool(team_admin.admin_teams(_web_ctx(user)))
    except Exception as ex:
        logger.warning(f"Could not evaluate team admin access to {key}: {ex!r}")
        return False


def rule_match(rule: Optional[dict], user: str) -> str:
    """Why ``rule`` lets ``user`` act from the web UI, or what is missing: the matching entry (``*``, the user's
    id or ``@group``), or 'no rule' / 'channel not allowed' / 'not listed'."""
    if rule is None:
        return 'no rule'
    if not permissions.channel_allowed(rule['channels'], config.web_channel_name()):
        return 'channel not allowed'
    for entry in rule['users']:
        if user_allowed(config.web_team_name(), user, [entry]):
            return entry
    return 'not listed'


def user_rules(user: str) -> list[dict]:
    """For every function that looks up a rule: whether ``user`` may use it from the web UI and why."""
    rows = []
    for function_name, access in sorted(permissions.KNOWN_RULES):
        rule = permissions.get_rule(function_name, permissions.GLOBAL_ENVIRONMENT, access)
        match = rule_match(rule, user)
        allowed = match not in ('no rule', 'channel not allowed', 'not listed')
        if not allowed and match == 'not listed' and _team_admin_can(user, function_name):
            allowed, match = True, 'team admin (own teams only)'
        rows.append({'function': function_name, 'access': access, 'allowed': allowed, 'why': match})
    return rows
