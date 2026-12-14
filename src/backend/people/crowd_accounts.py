"""Linking existing Crowd users to gyrobot accounts (the ``crowd`` provision), without creating anything in Crowd.

Most Crowd usernames are the part of the email before the ``@``, but some differ, so a link records the username
explicitly. The Crowd user's own email is kept as another address of the account when it differs from the account's.
"""
import datetime

from backend.accounts.storage import (
    add_additional_email, find_account_by_any_email, get_all_accounts, get_or_create_account, get_provisions,
    set_provision_status
)


def link(email: str, username: str, crowd_user: dict, *, by: str = '', name: str | None = None):
    """Record an active ``crowd`` provision of ``username`` on the account with ``email`` (created if needed).

    ``crowd_user`` is the user as Crowd returns it (``email``, ``display-name``). Returns the account.
    """
    crowd_email = (crowd_user.get('email') or '').strip().lower()
    account = find_account_by_any_email(email) or get_or_create_account(
        primary_email=email, name=name or crowd_user.get('display-name') or username)
    data = {'username': crowd_user.get('name') or username, 'email': crowd_email or account.primary_email,
            'linked_by': by, 'linked_at': datetime.datetime.now(tz=datetime.timezone.utc).isoformat()}
    if crowd_email and crowd_email != account.primary_email.lower():
        add_additional_email(account.id, crowd_email)
    set_provision_status(account.id, 'crowd', 'active', data)
    return account


def _logins(account) -> set[str]:
    emails = [account.primary_email, *account.metadata.get('additional_emails', [])]
    return {e.split('@')[0].lower() for e in emails if '@' in e}


def unlinked_users(crowd_users: list[dict]) -> list[dict]:
    """Crowd users (``name``, ``email``, ...) that no ``crowd`` provision holds, each with a suggested account.

    The suggestion is the account that has the user's email, else the one with an email whose part before the ``@``
    equals the username (``suggestion`` is its primary email, ``None`` when neither matches).
    """
    linked = {(p.data.get('username') or '').lower() for p in get_provisions('crowd')}
    by_login: dict[str, list] = {}
    by_email = {}
    for account in get_all_accounts():
        by_email[account.primary_email.lower()] = account
        for email in account.metadata.get('additional_emails', []):
            by_email.setdefault(email.lower(), account)
        for login in _logins(account):
            by_login.setdefault(login, []).append(account)
    result = []
    for user in crowd_users:
        username = (user.get('name') or '').lower()
        if not username or username in linked:
            continue
        account = by_email.get((user.get('email') or '').strip().lower())
        by = 'email' if account else None
        if not account and len(candidates := by_login.get(username, [])) == 1:
            account, by = candidates[0], 'username'
        result.append({**user, 'suggestion': account.primary_email if account else None, 'matched_by': by})
    return result
