"""List the people who have a given manager, as read from the directory (Active Directory ``manager`` attribute).

Read-only. Run from the repo root (it uses the project environment, since it imports the bot's backend):

    uv run scripts/list_reports.py <env-name> <manager login or email> [--recursive] [--show-mail] [--csv FILE]

By default only the direct reports are listed; --recursive also lists the reports of the reports, and so on (the
Level column shows how deep each person is). Email addresses are masked unless --show-mail is given (the CSV always
has the full address).
"""
import csv
import pathlib
import sys

import click
from ldap3.utils.conv import escape_filter_chars

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

from backend.cli import gyrobot_env  # noqa: E402
from backend.people.ldap_directory import LdapDirectory, Person  # noqa: E402


def mask(mail: str) -> str:
    local, _, domain = mail.partition('@')
    return f"{local[:2]}***@{domain}" if domain else mail


def direct_reports(directory: LdapDirectory, manager: Person) -> list[Person]:
    """The people whose ``manager`` is ``manager`` (matched by distinguished name)."""
    dn = escape_filter_chars(manager.dn)
    return sorted(directory._search(f"(&(objectclass=person)(manager={dn}))"), key=lambda p: p.login.lower())


def collect(directory: LdapDirectory, manager: Person, recursive: bool) -> list[tuple[int, Person]]:
    """``(level, person)`` for the reports of ``manager``; each person is listed once, even in a management loop."""
    found: list[tuple[int, Person]] = []
    seen = {manager.dn}
    queue = [(1, manager)]
    while queue:
        level, current = queue.pop(0)
        for person in direct_reports(directory, current):
            if person.dn in seen:
                continue
            seen.add(person.dn)
            found.append((level, person))
            if recursive:
                queue.append((level + 1, person))
    return found


@click.command()
@click.argument('manager')
@click.option('--recursive', '-r', is_flag=True, help='Include the reports of the reports, and so on.')
@click.option('--show-mail', is_flag=True, help='Show full email addresses instead of masking them.')
@click.option('--csv', 'csv_file', type=click.Path(dir_okay=False, writable=True), help='Also write the list to a CSV.')
@gyrobot_env
def main(manager, recursive, show_mail, csv_file):
    directory = LdapDirectory()
    try:
        try:
            boss = directory.find_person(manager)
        except ValueError as e:
            raise click.ClickException(f"{e}; use the email address.")
        if not boss:
            raise click.ClickException(f"{manager} was not found in the directory.")
        reports = collect(directory, boss, recursive)
    finally:
        directory.close()

    click.echo(f"{boss.display_name} <{boss.mail if show_mail else mask(boss.mail)}> has {len(reports)} "
               f"{'(direct and indirect) ' if recursive else ''}report(s):")
    for level, person in reports:
        mail = person.mail if show_mail else mask(person.mail)
        click.echo(f"  {level}  {person.login:<16} {person.display_name:<28} {mail}")

    if csv_file:
        with open(csv_file, 'w', newline='', encoding='utf-8-sig') as handle:
            writer = csv.writer(handle)
            writer.writerow(['Level', 'Login', 'Name', 'Email'])
            writer.writerows((level, p.login, p.display_name, p.mail) for level, p in reports)
        click.echo(f"Wrote {csv_file}")


if __name__ == '__main__':
    main()
