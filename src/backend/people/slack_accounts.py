"""Linking Slack member ids to Gyrobot accounts (the ``slack`` provision).

A person can have several Slack accounts (corporate and outsourcer emails). The ids are kept in the account's
``slack`` provision (``data['member_ids']``) and each account's sign-in email in ``data['emails']`` and in the
account's ``additional_emails``, so offboarding finds every Slack account.
"""
import datetime
import logging
import re

from backend.accounts.storage import (
    add_additional_email, find_account_by_any_email, get_all_accounts, get_or_create_account, get_provision,
    get_provisions, set_provision_status
)
from backend.people.slack_directory import MEMBER_ID, SlackDirectory

logger = logging.getLogger(__name__)

_MENTION = re.compile(r'<@(?P<id>[A-Z0-9]+)(?:\|[^>]*)?>')


def parse_member_id(text: str) -> str | None:
    """The Slack member id in ``text`` (``<@U123|name>``, ``@U123`` or ``U123``), or None."""
    text = text.strip()
    if match := _MENTION.fullmatch(text):
        text = match.group('id')
    text = text.lstrip('@').upper()
    return text if MEMBER_ID.fullmatch(text) else None


def _data(account) -> dict:
    provision = get_provision(account.id, 'slack')
    data = dict(provision.data) if provision else {}
    return {'member_ids': list(data.get('member_ids', [])), 'emails': list(data.get('emails', []))}


def link(email: str, member_ids: list[str], directory: SlackDirectory | None = None,
         *, name: str | None = None) -> dict:
    """Add ``member_ids`` to the Slack provision of the account with ``email``.

    Each id is looked up in Slack; its sign-in email is recorded as another address of the account.
    A lookup failure (no token, unknown id) only skips the email part. Returns
    ``{'added': [...], 'emails': [...], 'unresolved': [...]}``.
    """
    account = get_or_create_account(primary_email=email, name=name or email)
    data = _data(account)
    directory = directory or SlackDirectory()
    added, found, unresolved = [], [], []
    for member_id in member_ids:
        if member_id not in data['member_ids']:
            data['member_ids'].append(member_id)
            added.append(member_id)
        try:
            user = directory.get_user(member_id)
        except Exception as e:
            logger.warning(f"Slack lookup of {member_id} failed: {e}")
            user = None
        if user is None or not user.email:
            unresolved.append(member_id)
            continue
        if user.email not in data['emails']:
            data['emails'].append(user.email)
        found.append(user.email)
        if user.email != account.primary_email.lower():
            add_additional_email(account.id, user.email)
    data['email'] = account.primary_email
    set_provision_status(account.id, 'slack', 'active', data)
    return {'added': added, 'emails': found, 'unresolved': unresolved}


def unlinked_members(members: list[dict]) -> list[dict]:
    """Slack members (dicts with ``id`` and ``email``) that no account knows: in no ``slack`` provision and not
    using an account's email."""
    linked: set[str] = set()
    for provision in get_provisions('slack'):
        linked.update(provision.data.get('member_ids', []))
    known_emails: set[str] = set()
    for account in get_all_accounts():
        known_emails.add(account.primary_email.lower())
        known_emails.update(account.metadata.get('additional_emails', []))
    return [m for m in members if m['id'] not in linked and not (m['email'] and m['email'].lower() in known_emails)]


def mark_pending_deactivation(provisions, by: str) -> None:
    """Remember that an administrator still has to deactivate the Slack accounts of these ``slack`` provisions
    (kept ``active`` until a later offboard sees every account deactivated)."""
    now = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
    for provision in provisions:
        data = {**provision.data}
        data.setdefault('deactivation_requested_at', now)
        data.setdefault('deactivation_requested_by', by)
        set_provision_status(provision.account_id, 'slack', 'active', data)


def pending_deactivations(directory: SlackDirectory | None = None) -> list[dict]:
    """People offboarded whose Slack accounts have not been deactivated yet, oldest request first.

    Each row has ``email``, ``name``, ``requested_at``, ``requested_by``, ``accounts`` (the ones still active, as
    ``id (email)`` text) and ``checked`` (False when Slack could not be asked, so the stored data is shown).
    A person whose accounts are all deactivated by now is closed (the provision becomes ``deprovisioned``).
    """
    from backend.accounts.storage import get_account
    from backend.providers.slack_provision import describe_accounts, find_accounts
    rows = []
    for provision in get_provisions('slack'):
        data = provision.data
        if provision.status != 'active' or not data.get('deactivation_requested_at'):
            continue
        account = get_account(provision.account_id)
        emails = sorted({*data.get('emails', []), *([account.primary_email] if account else [])})
        accounts, checked = ', '.join([*data.get('member_ids', []), *emails]), False
        try:
            users = find_accounts(directory or SlackDirectory(), emails, data.get('member_ids', []))
            active = [u for u in users if not u.deleted]
            if not active:
                set_provision_status(provision.account_id, 'slack', 'deprovisioned',
                                     {**data, 'deprovisioned_at': datetime.datetime.now(
                                         tz=datetime.timezone.utc).isoformat()})
                continue
            accounts, checked = describe_accounts(active), True
        except Exception as e:
            logger.warning(f"Could not check the Slack accounts of {emails}: {e!r}")
        rows.append({'email': account.primary_email if account else '', 'name': (account.name or '') if account else '',
                     'requested_at': data['deactivation_requested_at'],
                     'requested_by': data.get('deactivation_requested_by', ''), 'accounts': accounts,
                     'checked': checked})
    return sorted(rows, key=lambda r: r['requested_at'])


def unlink(email: str, member_ids: list[str]) -> list[str] | None:
    """Remove ``member_ids`` from the account's Slack provision. Returns the ids removed, None if no provision."""
    account = find_account_by_any_email(email)
    provision = get_provision(account.id, 'slack') if account else None
    if provision is None:
        return None
    data = _data(account)
    removed = [m for m in member_ids if m in data['member_ids']]
    data['member_ids'] = [m for m in data['member_ids'] if m not in removed]
    data['email'] = account.primary_email
    set_provision_status(account.id, 'slack', 'active' if data['member_ids'] else 'removed', data)
    return removed
