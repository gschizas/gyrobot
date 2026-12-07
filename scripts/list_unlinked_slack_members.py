#!/usr/bin/env python3
"""List the Slack members that no account knows (the script version of /onboarding/slack/unlinked).

Usage (from the repository root; reads SLACK_BOT_TOKEN and DATABASE_URL from .env.d/<env-name>.env):

    uv run python scripts/list_unlinked_slack_members.py <env-name>                 # unlinked_slack_members.csv
    uv run python scripts/list_unlinked_slack_members.py <env-name> -o members.csv
    uv run python scripts/list_unlinked_slack_members.py <env-name> --active-only     # skip deactivated members

A member is unlinked when its id is in no account's ``slack`` provision and its sign-in email is no account's
(primary or additional) email. Bots and Slackbot are left out. The file is ``;``-separated, with the columns

    id, name, email, deleted (yes/no), domain, own_domain (yes when the domain is in ``allowed_email_domains``)

``own_domain`` members can be linked with a new account from /onboarding/slack/unlinked or with
``onboard slack <email> <member_id>``.
"""
import csv
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

import click

from backend.cli import gyrobot_env  # noqa: E402

COLUMNS = ['id', 'name', 'email', 'deleted', 'domain', 'own_domain']


@click.command(help=__doc__.split('\n\n', 1)[0])
@click.option('-o', '--output', default='unlinked_slack_members.csv', show_default=True, help='CSV file to write')
@click.option('--active-only', is_flag=True, help='Leave out deactivated members')
@gyrobot_env
def main(output: str, active_only: bool) -> None:
    from backend.people.email_domains import allowed_email_domains, email_domain, is_allowed_email
    from backend.people.slack_accounts import unlinked_members
    from backend.people.slack_directory import SlackDirectory

    print('Fetching the Slack members...', file=sys.stderr)
    members = sorted(
        ({'id': u.id, 'name': u.name, 'email': u.email or '', 'deleted': u.deleted}
         for u in SlackDirectory().list_users() if not u.is_bot and u.id != 'USLACKBOT'),
        key=lambda m: (m['deleted'], m['name'].lower()))
    unlinked = unlinked_members(members)
    if active_only:
        unlinked = [m for m in unlinked if not m['deleted']]

    domains = allowed_email_domains()
    with open(output, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(COLUMNS)
        for m in unlinked:
            has_email = '@' in m['email']
            writer.writerow([
                m['id'], m['name'], m['email'], 'yes' if m['deleted'] else 'no',
                email_domain(m['email']) if has_email else '',
                'yes' if has_email and is_allowed_email(m['email'], domains) else 'no',
            ])
    print(f'Wrote {len(unlinked)} of {len(members)} Slack members to {output}.', file=sys.stderr)


if __name__ == '__main__':
    main()
