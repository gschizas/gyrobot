"""Replace the Slack member ids in the permission rules and groups with LDAP logins.

Every user entry that looks like a Slack member id (``U75GJ52G1``) is looked up in Slack for its sign-in email, then
that email in the LDAP directory; the entry becomes the person's login. An id that cannot be converted is kept and
listed with what is known about it (Slack name and email, whether the member is deactivated, the people named for it in
the rule): the id is unknown to Slack, has no email, or the email matches no or several people in LDAP. Entries that
are not Slack ids (logins, ``*``, ``@groups``, API client ids) are never touched, so the script can be run again.

Changes to rules go through the same code as the web UI, so they are recorded in the rule history. Run
``permissions reload`` in the chat bot afterwards.

Run from the repo root:

    uv run scripts/convert_permission_slack_ids.py <env-name>           # preview only
    uv run scripts/convert_permission_slack_ids.py <env-name> --apply   # write to the database
"""
import pathlib
import re
import sys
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


def convert_entries(entries: list[str], resolve) -> tuple[list[str], dict[str, Resolution]]:
    """``entries`` with each Slack id replaced by its login (``resolve(id) -> Resolution``), without duplicates.
    The second value holds the resolution of every Slack id found."""
    seen: dict[str, Resolution] = {}
    result: list[str] = []
    for entry in entries:
        if MEMBER_ID_RE.fullmatch(entry):
            if entry not in seen:
                seen[entry] = resolve(entry)
            entry = seen[entry].login or entry
        if entry not in result:
            result.append(entry)
    return result, seen


class Resolver:
    def __init__(self, slack, ldap, names: dict[str, str]):
        self.slack, self.ldap, self.names = slack, ldap, names
        self._cache: dict[str, Resolution] = {}

    def __call__(self, member_id: str) -> Resolution:
        if member_id not in self._cache:
            self._cache[member_id] = self._resolve(member_id)
        return self._cache[member_id]

    def _resolve(self, member_id: str) -> Resolution:
        recorded = f", recorded as {self.names[member_id]!r}" if member_id in self.names else ''
        user = self.slack.get_user(member_id)
        if user is None:
            return Resolution(None, f"not a member of the Slack workspace{recorded}")
        who = f"{user.name!r} <{user.email or 'no email'}>" + (' (deactivated)' if user.deleted else '')
        if not user.email:
            return Resolution(None, f"{who}: Slack has no email for this member")
        people = self.ldap.find_people(user.email)
        if len(people) != 1:
            return Resolution(None, f"{who}: " + ("no match in LDAP" if not people else
                                                  f"{len(people)} matches in LDAP ("
                                                  + ', '.join(p.username for p in people) + ")"))
        return Resolution(people[0].username, f"{who} -> {people[0].username}")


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

    resolver = Resolver(SlackDirectory(), LdapDirectory(), rule_names())
    converted = unresolved = 0

    rules = permission_admin.list_rules()
    for rule in tqdm(rules, desc='Rules', unit='rule'):
        users, found = convert_entries(rule['users'], resolver)
        label = f"{rule['function_name']} [{rule['environment'] or 'global'}, {rule['access']}]"
        for member_id, resolution in found.items():
            if resolution.login:
                click.echo(f"convert   {member_id} in {label}: {resolution.info}")
                converted += 1
            else:
                click.echo(f"KEPT      {member_id} in {label}: {resolution.info}")
                unresolved += 1
        if apply and users != rule['users']:
            permission_admin.update_rule(
                rule['id'], rule['function_name'], rule['environment'], rule['access'], users, rule['channels'],
                rule['extra'], CHANGED_BY)

    for group in permission_admin.list_groups():
        members, found = convert_entries(group['members'], resolver)
        for member_id, resolution in found.items():
            if resolution.login:
                click.echo(f"convert   {member_id} in group @{group['name']}: {resolution.info}")
                converted += 1
            else:
                click.echo(f"KEPT      {member_id} in group @{group['name']}: {resolution.info}")
                unresolved += 1
        if apply and members != group['members']:
            permission_admin.save_group(group['name'], members)

    click.echo(f"\n{converted} {'converted' if apply else 'to convert'}, {unresolved} kept as Slack ids"
               + ('' if apply else "  -- preview only, rerun with --apply to write"))


if __name__ == '__main__':
    main()
