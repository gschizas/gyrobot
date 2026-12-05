"""Settings of the directory (Active Directory over LDAP), read from ``config/ldap.yml`` (kept out of git: it holds
site details). See ``config-examples/ldap.example.yml``. Example::

    server: ldap://ad.example.com
    search_base: DC=example,DC=com
    mail_domain: example.com                         # login -> login@mail_domain when matching by mail
    authentication: NTLM                             # or SIMPLE
    username_attribute: samaccountname               # Crowd user name taken from this attribute (or: name)
    greek_name_attribute: extensionAttribute10       # holds the Greek name, GIVEN|SURNAME (empty: no Greek name)
    greek_name_separator: "|"
    email_prefixes: [v-, a-, sql-]                   # login prefixes of special accounts (none by default)
    suggest_min_chars: 2                             # characters typed (after a prefix) before the typeahead searches
    suggest_search: [login, mail, prefixed]          # kinds searched: login mail given_name surname name prefixed greek
    suggest_separate: false                          # true: one query per kind (each timed in the log)

Older installations kept this as the ``ldap:`` block of ``config/crowd.yml``; that block is still read when
``config/ldap.yml`` does not exist. The bind account is a secret (``backend.secret_store``): ``LDAP_BIND_USERNAME``
and ``LDAP_BIND_PASSWORD``.
"""
import pathlib
from dataclasses import dataclass

from bot_framework.yaml_wrapper import yaml

CONFIG_PATH = pathlib.Path('config/ldap.yml')
LEGACY_PATH = pathlib.Path('config/crowd.yml')
USERNAME_ATTRIBUTES = ('samaccountname', 'name')
# The kinds of typeahead search: login, mail, given name, surname and CN starting with the text; the same with an
# account prefix added (jd finds v-jd); the Greek name attribute (given name starting, or surname starting).
SUGGEST_KINDS = ('login', 'mail', 'given_name', 'surname', 'name', 'prefixed', 'greek')
DEFAULT_SUGGEST_SEARCH = ('login', 'mail', 'prefixed')


@dataclass(frozen=True)
class LdapSettings:
    server: str
    search_base: str
    mail_domain: str
    authentication: str = 'NTLM'
    username_attribute: str = 'samaccountname'
    greek_name_attribute: str = 'extensionAttribute10'
    greek_name_separator: str = '|'
    email_prefixes: tuple[str, ...] = ()
    suggest_min_chars: int = 2
    suggest_search: tuple[str, ...] = DEFAULT_SUGGEST_SEARCH
    suggest_separate: bool = False


def _read(path: pathlib.Path) -> dict:
    with open(path, encoding='utf-8') as f:
        return dict(yaml.load(f) or {})


def parse_settings(raw: dict, source: pathlib.Path) -> LdapSettings:
    try:
        settings = LdapSettings(
            server=raw['server'], search_base=raw['search_base'], mail_domain=raw['mail_domain'],
            authentication=str(raw.get('authentication', 'NTLM')).upper(),
            username_attribute=str(raw.get('username_attribute', 'samaccountname')).lower(),
            greek_name_attribute=str(raw.get('greek_name_attribute', 'extensionAttribute10') or ''),
            greek_name_separator=str(raw.get('greek_name_separator', '|')),
            email_prefixes=tuple(str(p).lower() for p in raw.get('email_prefixes') or ()),
            suggest_min_chars=int(raw.get('suggest_min_chars', 2)),
            suggest_search=tuple(str(k).lower() for k in raw.get('suggest_search') or DEFAULT_SUGGEST_SEARCH),
            suggest_separate=bool(raw.get('suggest_separate', False)))
    except KeyError as e:
        raise RuntimeError(f"{source}: missing setting {e}") from e
    if unknown := [k for k in settings.suggest_search if k not in SUGGEST_KINDS]:
        raise RuntimeError(f"{source}: unknown suggest_search kind(s) {', '.join(unknown)}; "
                           f"use any of {', '.join(SUGGEST_KINDS)}")
    if settings.username_attribute not in USERNAME_ATTRIBUTES:
        raise RuntimeError(f"{source}: username_attribute must be one of {', '.join(USERNAME_ATTRIBUTES)}")
    if settings.authentication not in ('NTLM', 'SIMPLE'):
        raise RuntimeError(f"{source}: authentication must be NTLM or SIMPLE")
    if settings.suggest_min_chars < 1:
        raise RuntimeError(f"{source}: suggest_min_chars must be at least 1")
    return settings


def load_ldap_settings(path: pathlib.Path = CONFIG_PATH, legacy_path: pathlib.Path = LEGACY_PATH) -> LdapSettings:
    """The directory settings from ``path``, or from the ``ldap:`` block of ``legacy_path`` when ``path`` is absent."""
    if path.exists():
        try:
            return parse_settings(_read(path), path)
        except OSError as e:
            raise RuntimeError(f"Cannot read {path}: {e}") from e
    try:
        legacy = _read(legacy_path).get('ldap')
    except OSError as e:
        raise RuntimeError(f"Cannot read {path} (or {legacy_path}): {e}") from e
    if not legacy:
        raise RuntimeError(f"{path} does not exist and {legacy_path} has no ldap: block")
    return parse_settings(dict(legacy), legacy_path)
