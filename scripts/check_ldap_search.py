"""Try the directory searches planned for the email typeahead, and report what each finds and how long it takes.

Read-only. Run from the repo root (it uses the project environment, since it imports the bot's backend):

    uv run scripts/check_ldap_search.py <env-name> -t <text> [-t <text> ...] [--prefix v-]... [--limit 5] [--show-mail]

For every text it runs one search per variant (login, mail, first name, surname, common name, Greek name, the AD
``anr`` shortcut, the prefixed forms of login and mail) and prints the number of matches, the time taken and the
first few people. A variant that errors out is reported and the next one still runs, so you can see which
attributes the server accepts. Email addresses are masked unless --show-mail is given.
"""
import pathlib
import sys
import time

import click
from ldap3.utils.conv import escape_filter_chars

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

from backend.cli import gyrobot_env  # noqa: E402
from backend.people.ldap_directory import LdapDirectory  # noqa: E402

PERSON = '(objectclass=person)'


def mask(mail: str) -> str:
    local, _, domain = mail.partition('@')
    return f"{local[:2]}***@{domain}" if domain else mail


def variants(text: str, prefixes: tuple[str, ...], greek_attribute: str, separator: str) -> list[tuple[str, str]]:
    """(label, filter) for each search to try."""
    t = escape_filter_chars(text)
    found = [
        ('login starts with', f"(samaccountname={t}*)"),
        ('mail starts with', f"(mail={t}*)"),
        ('first name starts with', f"(givenName={t}*)"),
        ('surname starts with', f"(sn={t}*)"),
        ('common name starts with', f"(name={t}*)"),
        ('anr (AD ambiguous name resolution)', f"(anr={t})"),
    ]
    for prefix in prefixes:
        p = escape_filter_chars(prefix)
        found.append((f"login with prefix {prefix}", f"(samaccountname={p}{t}*)"))
        found.append((f"mail with prefix {prefix}", f"(mail={p}{t}*)"))
    if greek_attribute:
        sep = escape_filter_chars(separator)
        found.append((f"Greek given name starts with ({greek_attribute})", f"({greek_attribute}={t}*)"))
        found.append((f"Greek surname starts with ({greek_attribute})", f"({greek_attribute}=*{sep}{t}*)"))
    return [(label, f"(&{PERSON}{ldap_filter})") for label, ldap_filter in found]


@click.command()
@click.option('--text', '-t', 'texts', multiple=True, required=True, help='What to search for (repeatable).')
@click.option('--prefix', 'prefixes', multiple=True, help='A login prefix to try in front of the text (repeatable).')
@click.option('--limit', default=5, show_default=True, help='How many people to list per search.')
@click.option('--show-mail', is_flag=True, help='Show full email addresses instead of masking them.')
@gyrobot_env
def main(texts, prefixes, limit, show_mail):
    directory = LdapDirectory()
    ldap = directory.settings.ldap
    try:
        for text in texts:
            click.echo(f"\n=== {text!r}")
            for label, ldap_filter in variants(text, prefixes, ldap.greek_name_attribute, ldap.greek_name_separator):
                started = time.perf_counter()
                try:
                    people = directory._search(ldap_filter)
                except Exception as e:
                    click.echo(f"- {label}: FAILED ({e!r})")
                    continue
                elapsed = time.perf_counter() - started
                click.echo(f"- {label}: {len(people)} match(es) in {elapsed:.2f}s   {ldap_filter}")
                for person in people[:limit]:
                    mail = person.mail if show_mail else mask(person.mail)
                    greek = f"{person.greek_first_name} {person.greek_last_name}".strip()
                    click.echo(f"    {person.login:<16} {person.display_name:<28} {greek:<28} {mail}")
                    if person.name_mismatch and greek:
                        click.echo(f"      (Greek name suggests {person.expected_first_name} "
                                   f"{person.expected_last_name})")
    finally:
        directory.close()


if __name__ == '__main__':
    main()
