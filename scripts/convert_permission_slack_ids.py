"""Replace the Slack member ids in the permission rules and groups with LDAP logins.

Every user entry that looks like a Slack member id (``U75GJ52G1``) is looked up in the active ``slack`` provisions of
the accounts (their ``member_ids``); the email of that account is looked up in the LDAP directory, and the entry
becomes the person's login. The email in the Slack workspace is not trusted and is only shown as information. An id
that cannot be converted is kept and listed with what is known about it (the Slack name and email, whether the member
is deactivated, the name recorded in the rule): no active Slack provision lists it, several accounts do, or the
account email matches no or several people in LDAP. An id whose Slack member is deactivated, or that is listed only by
inactive Slack provisions (the person was offboarded), is removed from the rule or group instead. Each id is listed
once, with the number of rules and groups it
appears in. Entries that are not Slack ids (logins, ``*``,
``@groups``, API client ids) are never touched, so the script can be run again.

Changes to rules go through the same code as the web UI, so they are recorded in the rule history. Run
``permissions reload`` in the chat bot afterwards.

Run from the repo root:

    uv run scripts/convert_permission_slack_ids.py <env-name>           # preview only
    uv run scripts/convert_permission_slack_ids.py <env-name> --apply   # write to the database
"""
import pathlib
import re
import sys
from collections import Counter
from dataclasses import dataclass

import click
from tqdm import tqdm

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

from backend.cli import gyrobot_env  # noqa: E402

MEMBER_ID_RE = re.compile(r'[UW][A-Z0-9]{6,}')
CHANGED_BY = 'script:convert_permission_slack_ids'


@dataclass
class Resolution:
    login: str | None
    info: str
    remove: bool = False


def convert_entries(entries: list[str], resolve) -> tuple[list[str], dict[str, Resolution]]:
    """``entries`` with each Slack id replaced by its login (``resolve(id) -> Resolution``), or dropped when the
    resolution says so, without duplicates. The second value holds the resolution of every Slack id found."""
    seen: dict[str, Resolution] = {}
    result: list[str] = []
    for entry in entries:
        if MEMBER_ID_RE.fullmatch(entry):
            if entry not in seen:
                seen[entry] = resolve(entry)
            if seen[entry].remove:
                continue
            entry = seen[entry].login or entry
        if entry not in result:
            result.append(entry)
    return result, seen


class Resolver:
    """``owners`` maps a Slack member id to the ``(account email, provision status)`` of the Slack provisions that
    list it. The Slack workspace itself (``slack``) is only asked for a description of ids that cannot be converted:
    its email is not trusted."""

    def __init__(self, slack, ldap, names: dict[str, str], owners: dict[str, list[tuple[str, str]]]):
        self.slack, self.ldap, self.names, self.owners = slack, ldap, names, owners
        self._cache: dict[str, Resolution] = {}

    def __call__(self, member_id: str) -> Resolution:
        if member_id not in self._cache:
            self._cache[member_id] = self._resolve(member_id)
        return self._cache[member_id]

    def _describe(self, member_id: str) -> str:
        parts = []
        if member_id in self.names:
            parts.append(f"recorded as {self.names[member_id]!r}")
        user = self.slack.get_user(member_id)
        if user is None:
            parts.append('not a member of the Slack workspace')
        else:
            slack_email = user.email or 'no email'
            parts.append(f"Slack: {user.name!r} <{slack_email}>" + (' (deactivated)' if user.deleted else ''))
        return ', '.join(parts)

    def _resolve(self, member_id: str) -> Resolution:
        owners = self.owners.get(member_id, [])
        user = self.slack.get_user(member_id)
        if user is not None and user.deleted:
            return Resolution(None, f"deactivated in Slack ({self._describe(member_id)})", remove=True)
        active = sorted({email for email, status in owners if status == 'active'})
        if not owners:
            return Resolution(None, f"no Slack provision lists it ({self._describe(member_id)})")
        if not active:
            who = ', '.join(f"{email} [{status}]" for email, status in owners)
            return Resolution(None, f"only inactive Slack provisions: {who} ({self._describe(member_id)})", remove=True)
        if len(active) > 1:
            return Resolution(None, f"listed by several accounts: {', '.join(active)}")
        people = self.ldap.find_people(active[0])
        if len(people) != 1:
            return Resolution(None, f"account {active[0]}: " + (
                "no match in LDAP" if not people
                else f"{len(people)} matches in LDAP (" + ', '.join(p.username for p in people) + ")"))
        return Resolution(people[0].username, f"account {active[0]} -> {people[0].username}")


def provision_owners() -> dict[str, list[tuple[str, str]]]:
    """``{slack id: [(account email, provision status)]}`` from the ``member_ids`` of the Slack provisions."""
    from backend import account_storage
    emails = {a.id: a.primary_email for a in account_storage.get_all_accounts() if a.primary_email}
    owners: dict[str, list[tuple[str, str]]] = {}
    for provision in account_storage.get_provisions('slack'):
        email = emails.get(provision.account_id)
        if not email:
            continue
        for member_id in provision.data.get('member_ids', []):
            owners.setdefault(member_id, []).append((email, provision.status))
    return owners


def rule_names() -> dict[str, str]:
    """``{slack id: name}`` from the ``extra.meta.user_info`` that ``migrate_permissions.py`` recorded."""
    from backend import permission_admin
    names = {}
    for rule in permission_admin.list_rules():
        for user_id, info in ((rule['extra'] or {}).get('meta') or {}).get('user_info', {}).items():
            if name := (info or {}).get('name'):
                names.setdefault(user_id, name)
    return names


@click.command()
@click.option('--apply', is_flag=True, help='Write to the database (default: preview only).')
@gyrobot_env
def main(apply):
    from backend import permission_admin
    from backend.ldap_directory import LdapDirectory
    from backend.slack_directory import SlackDirectory

    resolver = Resolver(SlackDirectory(), LdapDirectory(), rule_names(), provision_owners())
    places: Counter = Counter()

    for rule in tqdm(permission_admin.list_rules(), desc='Rules', unit='rule'):
        users, found = convert_entries(rule['users'], resolver)
        places.update(found.keys())
        if apply and users != rule['users']:
            permission_admin.update_rule(
                rule['id'], rule['function_name'], rule['environment'], rule['access'], users, rule['channels'],
                rule['extra'], CHANGED_BY)

    for group in permission_admin.list_groups():
        members, found = convert_entries(group['members'], resolver)
        places.update(found.keys())
        if apply and members != group['members']:
            permission_admin.save_group(group['name'], members)

    converted = removed = unresolved = 0
    for member_id, count in sorted(places.items()):
        resolution = resolver(member_id)
        used = f"{count} place{'s' if count != 1 else ''}"
        if resolution.login:
            click.echo(f"convert   {member_id} ({used}): {resolution.info}")
            converted += 1
        elif resolution.remove:
            click.echo(f"REMOVE    {member_id} ({used}): {resolution.info}")
            removed += 1
        else:
            click.echo(f"KEPT      {member_id} ({used}): {resolution.info}")
            unresolved += 1

    click.echo(f"\n{converted} {'converted' if apply else 'to convert'}, {removed} "
               f"{'removed' if apply else 'to remove'}, {unresolved} kept as Slack ids"
               + ('' if apply else "  -- preview only, rerun with --apply to write"))


if __name__ == '__main__':
    main()
