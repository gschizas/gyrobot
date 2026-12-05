"""Other identifiers of a person known by their Slack member id.

A gyrobot account with an active ``slack`` provision lists its member ids in ``data['member_ids']``. Permission rules
may name the person by their account instead (the email, or the part before the ``@``), so a chat user is also
allowed when one of those identifiers is allowed. The mapping is loaded in one query and kept for a short time.
"""
import logging
import re
import threading
import time
from typing import Optional

from backend.accounts import storage as account_storage

logger = logging.getLogger(__name__)

MEMBER_ID_RE = re.compile(r'[UW][A-Z0-9]{6,}')  # only Slack ids are translated, never web UI or API names
CACHE_SECONDS = 60

_lock = threading.Lock()
_cache: Optional[dict[str, frozenset[str]]] = None
_loaded_at = 0.0


def _load() -> dict[str, frozenset[str]]:
    emails = {a.id: a.primary_email for a in account_storage.get_all_accounts() if a.primary_email}
    mapping: dict[str, set[str]] = {}
    for provision in account_storage.get_provisions('slack'):
        email = emails.get(provision.account_id)
        if provision.status != 'active' or not email:
            continue
        aliases = {email.lower(), email.rsplit('@', 1)[0].lower()}
        for member_id in provision.data.get('member_ids', []):
            mapping.setdefault(member_id, set()).update(aliases)
    return {member_id: frozenset(aliases) for member_id, aliases in mapping.items()}


def invalidate_cache() -> None:
    global _cache
    with _lock:
        _cache = None


def slack_aliases(user_id: str) -> frozenset[str]:
    """Lowercase account identifiers (email and login) of the active account owning Slack member ``user_id``."""
    global _cache, _loaded_at
    if not MEMBER_ID_RE.fullmatch(user_id or ''):
        return frozenset()
    with _lock:
        if _cache is None or time.monotonic() - _loaded_at > CACHE_SECONDS:
            try:
                _cache = _load()
            except Exception as ex:
                logger.warning(f"Could not load the Slack member ids of the accounts: {ex!r}")
                return frozenset()
            _loaded_at = time.monotonic()
        return _cache.get(user_id, frozenset())
