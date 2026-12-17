"""Which email domains belong to the organisation.

``allowed_email_domains`` is read from ``config/organization.yml`` so that every resource uses the same list. For
installations that predate that file, ``config/github.yml`` (where the key used to live) is read when the new file
has no such key. An empty or absent list means "no restriction".
"""
import pathlib

from bot_framework.yaml_wrapper import yaml

CONFIG_FILE = pathlib.Path('config/organization.yml')
LEGACY_CONFIG_FILE = pathlib.Path('config/github.yml')


def _read(path: pathlib.Path) -> list[str] | None:
    if not path.exists():
        return None
    with path.open(encoding='utf8') as f:
        config = yaml.load(f) or {}
    domains = config.get('allowed_email_domains')
    return None if domains is None else list(domains)


def allowed_email_domains() -> list[str]:
    """The configured domains (empty when none are configured)."""
    for path in (CONFIG_FILE, LEGACY_CONFIG_FILE):
        domains = _read(path)
        if domains is not None:
            return domains
    return []


def email_domain(email: str) -> str:
    return email.rsplit('@', 1)[-1].strip().casefold()


def domain_in(email: str, domains: list[str]) -> bool:
    """True if the email's domain is one of ``domains``, ignoring case."""
    return email_domain(email) in {d.casefold() for d in domains}


def is_allowed_email(email: str, domains: list[str] | None = None) -> bool:
    """True if the email's domain is allowed (or no domains are configured)."""
    if domains is None:
        domains = allowed_email_domains()
    return not domains or domain_in(email, domains)
