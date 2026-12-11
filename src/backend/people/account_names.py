"""Compare the names of the accounts with the directory (LDAP) and rename the ones that were picked."""
import logging
from uuid import UUID

from backend.accounts import storage
from backend.people.ldap_directory import LdapDirectory, Person

logger = logging.getLogger('backend.people.account_names')


def directory_name(person: Person) -> str:
    """The name the directory gives a person: the romanized Greek name when the Latin one disagrees with it
    (the directory has mistakes), else the Latin name. The same rule as the Crowd import."""
    if person.name_mismatch and person.expected_first_name and person.expected_last_name:
        return f"{person.expected_first_name} {person.expected_last_name}"
    return person.display_name


def _clean(name: str | None) -> str:
    return ' '.join((name or '').split())


def compare(accounts, people_by_email: dict[str, list[Person]], select=None) -> dict:
    """Split ``accounts`` by what the directory says about their primary email.

    ``differs`` holds the rows ``{id, email, current, latin, greek, romanized, proposed}`` that ``select(row)`` keeps
    (by default the ones whose proposed name differs from the current one); ``missing`` (not in the directory),
    ``ambiguous`` (several people have the address) are listed by email only, and ``same`` counts the others.
    """
    select = select or (lambda row: row['proposed'] != row['current'])
    differs, missing, ambiguous, same = [], [], [], 0
    for account in accounts:
        email = (account.primary_email or '').lower()
        people = people_by_email.get(email, [])
        if not people:
            missing.append({'id': account.id, 'email': email, 'current': _clean(account.name)})
        elif len(people) > 1:
            ambiguous.append({'id': account.id, 'email': email, 'current': _clean(account.name)})
        else:
            person = people[0]
            proposed = _clean(directory_name(person))
            if not proposed:
                continue
            row = {'id': account.id, 'email': email, 'current': _clean(account.name),
                   'latin': _clean(person.display_name),
                   'greek': f"{person.greek_first_name} {person.greek_last_name}".strip(),
                   'romanized': f"{person.expected_first_name} {person.expected_last_name}".strip(),
                   'proposed': proposed}
            if select(row):
                differs.append(row)
            else:
                same += 1
    return {'differs': differs, 'missing': missing, 'ambiguous': ambiguous, 'same': same}


# What the account names page lists: key -> (label, only accounts without a space, row selector)
SHOWS = {
    'unspaced': ('No space', True, None),
    'differing': ('Differing', False, None),
    'everyone': ('Everyone', False, lambda row: True),
    'latin': ('Latin mismatch', False, lambda row: row['latin'] != row['current']),
    'greek': ('Greek mismatch', False, lambda row: bool(row['romanized']) and row['romanized'] != row['current']),
}
DEFAULT_SHOW = 'unspaced'


def build_report(ldap: LdapDirectory | None = None, show: str = DEFAULT_SHOW) -> dict:
    """The comparison of the accounts with the directory, for one of the :data:`SHOWS`. ``unspaced`` keeps the
    accounts whose name has no space (a login or a single word, so most likely never filled in), which also saves
    directory lookups."""
    _label, only_unspaced, select = SHOWS[show]
    ldap = ldap or LdapDirectory()
    try:
        accounts = storage.list_accounts()
        if only_unspaced:
            accounts = [a for a in accounts if ' ' not in _clean(a.name)]
        return compare(accounts, ldap.find_people_by_emails([a.primary_email for a in accounts]), select)
    finally:
        ldap.close()


MAX_NAME_LENGTH = 200


def clean_name(name: str | None) -> str | None:
    """The name without extra whitespace, or ``None`` when it is empty, too long or has control characters."""
    name = _clean(name)
    if not name or len(name) > MAX_NAME_LENGTH or any(ord(c) < 32 for c in name):
        return None
    return name


def apply_names(names: dict[UUID, str]) -> tuple[list[dict], list[str]]:
    """Rename accounts to the given final names (the directory's proposal, possibly edited by the admin).

    Returns the ``(renamed, skipped)``: renamed rows are ``{email, old, new}``, skipped are explanations.
    """
    renamed, skipped = [], []
    for account_id, wanted in names.items():
        account = storage.get_account(account_id)
        name = clean_name(wanted)
        if not account:
            skipped.append(f"{account_id}: no such account")
        elif not name:
            skipped.append(f"{account.primary_email}: invalid name")
        elif name == _clean(account.name):
            skipped.append(f"{account.primary_email}: already named {name}")
        else:
            storage.update_account(account.id, name=name)
            renamed.append({'email': account.primary_email, 'old': _clean(account.name), 'new': name})
    return renamed, skipped
