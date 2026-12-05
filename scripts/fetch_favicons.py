#!/usr/bin/env python3
"""Download the favicons of the email domains in the database into data/favicons.

The web UI shows these icons next to email domains (see ``src/webapp/favicons.py``). Icons rarely change, so
fetching them once with this script is simpler than having the web process do it, and it works where the web
process cannot (for example behind a corporate proxy that re-signs TLS certificates). Usage, from the repository
root (reads the database from .env.d/<env-name>.env):

    uv run python scripts/fetch_favicons.py <env-name>
    uv run python scripts/fetch_favicons.py <env-name> --slack          # also the domains of the Slack members
    uv run python scripts/fetch_favicons.py <env-name> --domain accenture.com --domain gmail.com
    uv run python scripts/fetch_favicons.py <env-name> --insecure       # do not verify TLS certificates
    uv run python scripts/fetch_favicons.py <env-name> --ca-bundle corp-ca.pem

Domains come from the primary and additional emails of every account. Each icon is requested from the
from the FAVICON_SERVICE URL template (``{domain}`` is replaced; default DuckDuckGo's icon service) and, when that fails,
from ``https://<domain>/favicon.ico``; each is also tried with a ``www.`` prefix, as some domains only receive
email. Domains that already have a file in data/favicons are skipped unless --force
is given. Domains that cannot be fetched are listed at the end: save an image for them by hand as
``data/favicons/<domain>.png`` (or .ico, .svg, .gif, .jpg).

--insecure turns certificate verification off for these requests only, and only sends public domain names.
"""
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / 'src'))

import click
import requests
import urllib3
from tqdm import tqdm

from backend.cli import gyrobot_env  # noqa: E402


def collect_domains(include_slack: bool) -> set[str]:
    from backend.accounts.storage import get_all_accounts
    from backend.people.email_domains import email_domain

    emails: list[str] = []
    for account in get_all_accounts():
        emails.append(account.primary_email)
        emails.extend((account.metadata or {}).get('additional_emails') or [])
    if include_slack:
        from backend.people.slack_directory import SlackDirectory
        emails.extend(user.email for user in SlackDirectory().list_users() if user.email)
    return {email_domain(email).lower() for email in emails if email and '@' in email}


def download(session: requests.Session, url: str, verify) -> bytes:
    response = session.get(url, timeout=10, verify=verify)
    media_type = response.headers.get('content-type', '').split(';')[0].strip().lower()
    if response.status_code != 200 or not media_type.startswith('image/') or not response.content \
            or len(response.content) > 200_000:
        raise ValueError(f'HTTP {response.status_code}, {media_type or "no content type"}')
    return response.content


@click.command(help=__doc__.split('\n\n', 1)[0])
@click.option('--slack', 'include_slack', is_flag=True, help='also use the emails of the Slack members')
@click.option('--domain', 'extra', multiple=True, help='a domain to fetch as well (repeatable)')
@click.option('--force', is_flag=True, help='fetch again even if the domain already has a file')
@click.option('--insecure', is_flag=True, help='do not verify TLS certificates')
@click.option('--ca-bundle', type=click.Path(exists=True, dir_okay=False), help='PEM file of trusted CAs')
@gyrobot_env
def main(include_slack: bool, extra: tuple[str, ...], force: bool, insecure: bool, ca_bundle: str | None) -> None:
    from webapp.favicons import EXTENSIONS, FAVICON_DIR, valid_domain

    domains = sorted(d for d in collect_domains(include_slack) | {e.lower() for e in extra} if valid_domain(d))
    FAVICON_DIR.mkdir(parents=True, exist_ok=True)
    verify = False if insecure else (ca_bundle or True)
    if insecure:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    service = os.environ.get('FAVICON_SERVICE', 'https://icons.duckduckgo.com/ip3/{domain}.ico')
    session = requests.Session()
    saved, skipped, failed = 0, 0, []
    for domain in tqdm(domains, desc='Favicons', unit='domain'):
        if not force and any((FAVICON_DIR / f'{domain}{ext}').is_file() for ext in EXTENSIONS):
            skipped += 1
            continue
        hosts = [domain, f'www.{domain}']  # some domains only receive email, their website is at www.
        urls = [service.format(domain=host) for host in hosts if service] + [f'https://{host}/favicon.ico' for host in hosts]
        reasons = []
        for url in urls:
            try:
                (FAVICON_DIR / f'{domain}.ico').write_bytes(download(session, url, verify))
                saved += 1
                break
            except Exception as ex:
                reasons.append(f'{url}: {ex!r}'[:200])
        else:
            failed.append((domain, reasons))
    print(f"{len(domains)} domain(s): {saved} saved, {skipped} already present, {len(failed)} failed")
    for domain, reasons in failed:
        print(f"  {domain}")
        for reason in reasons:
            print(f"      {reason}")


if __name__ == '__main__':
    main()
