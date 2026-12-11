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


def compare(accounts, people_by_email: dict[str, list[Person]]) -> dict:
    """Split ``accounts`` by what the directory says about their primary email.

    ``differs`` rows are ``{id, email, current, proposed}``; ``missing`` (not in the directory), ``ambiguous``
    (several people have the address) and ``same`` are counted/listed by email only.
    """
    differs, missing, ambiguous, same = [], [], [], 0
    for account in accounts:
        email = (account.primary_email or '').lower()
        people = people_by_email.get(email, [])
        if not people:
            missing.append({'id': account.id, 'email': email, 'current': _clean(account.name)})
        elif len(people) > 1:
            ambiguous.append({'id': account.id, 'email': email, 'current': _clean(account.name)})
        else:
            proposed = _clean(directory_name(people[0]))
            if proposed and proposed != _clean(account.name):
                differs.append({'id': account.id, 'email': email, 'current': _clean(account.name),
                                'proposed': proposed})
            elif proposed:
                same += 1
    return {'differs': differs, 'missing': missing, 'ambiguous': ambiguous, 'same': same}


def build_report(ldap: LdapDirectory | None = None, only_unspaced: bool = False) -> dict:
    """The comparison of the accounts with the directory; ``only_unspaced`` keeps the accounts whose name has no
    space (a login or a single word, so most likely never filled in), which also saves directory lookups."""
    ldap = ldap or LdapDirectory()
    try:
        accounts = storage.list_accounts()
        if only_unspaced:
            accounts = [a for a in accounts if ' ' not in _clean(a.name)]
        return compare(accounts, ldap.find_people_by_emails([a.primary_email for a in accounts]))
    finally:
        ldap.close()


def apply_names(account_ids: list[UUID], ldap: LdapDirectory | None = None) -> tuple[list[dict], list[str]]:
    """Rename the given accounts to the directory's current name (looked up again, never taken from the caller).

    Returns the ``(renamed, skipped)``: renamed rows are ``{email, old, new}``, skipped are explanations.
    """
    ldap = ldap or LdapDirectory()
    renamed, skipped = [], []
    try:
        accounts = [a for a in (storage.get_account(i) for i in dict.fromkeys(account_ids)) if a]
        people = ldap.find_people_by_emails([a.primary_email for a in accounts])
    finally:
        ldap.close()
    for row in compare(accounts, people)['differs']:
        storage.update_account(row['id'], name=row['proposed'])
        renamed.append({'email': row['email'], 'old': row['current'], 'new': row['proposed']})
    done = {r['email'] for r in renamed}
    skipped = [f"{a.primary_email}: no longer differs or not unique in the directory" for a in accounts
               if (a.primary_email or '').lower() not in done]
    return renamed, skipped
