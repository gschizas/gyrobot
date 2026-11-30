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


def can(request: Request, key: str) -> bool:
    """Template helper: :func:`can_user` for the request's user, evaluated once per request and key."""
    cache = request.scope.setdefault('capabilities', {})
    if key not in cache:
        cache[key] = can_user(session_user(request), FORM_CAPABILITIES.get(key, key))
    return cache[key]
