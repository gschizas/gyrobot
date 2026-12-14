"""Linking existing JetBrains license holders to gyrobot accounts (the ``jetbrains`` provision), without assigning
or changing anything in JetBrains.

JetBrains knows a holder only by the email the license was assigned to, which is not always an address the account
has (a personal or old address). A link records that email on the account as another address and stores the
holder's license in the provision, in the same shape ``onboard jetbrains`` and ``backfill_jetbrains.py`` write.
"""
import datetime

from backend.accounts.storage import (
    LIVE_STATUSES, add_additional_email, find_account_by_any_email, get_all_accounts, get_or_create_account,
    get_provisions, set_provision_status
)


def holders(licenses: list[dict]) -> list[dict]:
    """One row per person holding an assigned license: ``email``, ``name``, ``team_name``, ``team_id``,
    ``license_id`` (the first one), ``license_ids`` (all of them) and ``licenses`` (how many). Licenses not held by a
    person are skipped."""
    by_email: dict[str, dict] = {}
    for lic in licenses:
        assignee = lic.get('assignee') or {}
        email = (assignee.get('email') or '').strip().lower()
        if assignee.get('type') != 'USER' or not email or not lic.get('team'):
            continue
        row = by_email.setdefault(email, {
            'email': email, 'name': assignee.get('name') or '', 'team_name': lic['team']['name'],
            'team_id': lic['team']['id'], 'license_id': lic['licenseId'], 'license_ids': [], 'licenses': 0})
        row['licenses'] += 1
        row['license_ids'].append(lic['licenseId'])
    return sorted(by_email.values(), key=lambda row: row['email'])


def account_license_ids(account, provisions: list, holder_rows: list[dict]) -> list[str]:
    """The ids of every license held under any address of ``account`` (primary, additional and the one a
    ``jetbrains`` provision recorded), so a person holding licenses under two addresses shows more than one."""
    emails = {account.primary_email.lower(), *(e.lower() for e in account.metadata.get('additional_emails', []))}
    emails.update((p.data.get('email') or '').lower() for p in provisions if p.resource == 'jetbrains')
    emails.discard('')
    return [license_id for holder in holder_rows if holder['email'] in emails for license_id in holder['license_ids']]


def link(email: str, holder: dict, *, by: str = '', name: str | None = None):
    """Record an active ``jetbrains`` provision for ``holder`` (see ``holders``) on the account with ``email``
    (created if needed). The holder's email becomes another address of the account. Returns the account."""
    account = find_account_by_any_email(email) or get_or_create_account(
        primary_email=email, name=name or holder.get('name') or email)
    holder_email = holder['email'].strip().lower()
    if holder_email != account.primary_email.lower() and not find_account_by_any_email(holder_email):
        add_additional_email(account.id, holder_email)
    data = {'email': holder_email, 'team_name': holder['team_name'], 'team_id': holder['team_id'],
            'license_id': holder['license_id'], 'linked': True, 'linked_by': by,
            'linked_at': datetime.datetime.now(tz=datetime.timezone.utc).isoformat()}
    set_provision_status(account.id, 'jetbrains', 'active', data)
    return account


def _logins(account) -> set[str]:
    emails = [account.primary_email, *account.metadata.get('additional_emails', [])]
    return {e.split('@')[0].lower() for e in emails if '@' in e}


def unlinked_holders(holder_rows: list[dict]) -> list[dict]:
    """The holders (see ``holders``) that no ``jetbrains`` provision records, each with a suggested account.

    The suggestion is the account that has the holder's email, else the only account with the holder's name, else
    the only one with an email whose part before the ``@`` equals the holder's. Accounts that already hold a license
    are never suggested (``suggestion`` is the primary email, ``None`` when nothing fits; ``matched_by`` says how).
    """
    recorded = {(p.data.get('email') or '').lower() for p in get_provisions('jetbrains')}
    holding = {p.account_id for p in get_provisions('jetbrains') if p.status in LIVE_STATUSES}
    by_email, by_name, by_login = {}, {}, {}
    for account in get_all_accounts():
        if account.id in holding:
            continue
        by_email[account.primary_email.lower()] = account
        for email in account.metadata.get('additional_emails', []):
            by_email.setdefault(email.lower(), account)
        if account.name:
            by_name.setdefault(account.name.strip().lower(), []).append(account)
        for login in _logins(account):
            by_login.setdefault(login, []).append(account)
    result = []
    for holder in holder_rows:
        if holder['email'] in recorded:
            continue
        account, how = by_email.get(holder['email']), 'email'
        for key, candidates in (('name', by_name.get((holder.get('name') or '').strip().lower(), [])),
                                ('username', by_login.get(holder['email'].split('@')[0], []))):
            if not account and len(candidates) == 1:
                account, how = candidates[0], key
        result.append({**holder, 'suggestion': account.primary_email if account else None,
                       'matched_by': how if account else None})
    return result
