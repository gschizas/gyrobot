"""Settings for the Crowd integration, read from ``config/crowd.yml`` (kept out of git: it holds site details).

Example::

    crowd_url: https://crowd.example.com/crowd       # without /rest
    bitbucket_url: https://bitbucket.example.com     # optional: lists the repositories in the welcome email
    group_prefixes: [team-, ext-]                    # which groups can be assigned
    welcome:                                         # optional, used by the welcome email
      portal_url: https://crowd.example.com/crowd/   # where users change their password
      hosts_note: If crowd.example.com does not resolve, use 10.0.0.1
      help_links:
        - {title: Common git push errors, url: https://wiki.example.com/push-errors}

The directory (LDAP) settings live in ``config/ldap.yml`` (see ``backend/people/ldap_config.py``); the ``ldap:`` block of
this file is only read when that file is missing.

The credentials are secrets (``backend.secret_store``): ``CROWD_USERNAME``/``CROWD_PASSWORD``,
``LDAP_BIND_USERNAME``/``LDAP_BIND_PASSWORD`` and, for the repository list, ``BITBUCKET_USERNAME``/
``BITBUCKET_PASSWORD`` (a service account: the Crowd application credential is refused by Bitbucket).
"""
import pathlib
from dataclasses import dataclass, field

from backend.people.ldap_config import LdapSettings, load_ldap_settings
from bot_framework.yaml_wrapper import yaml

__all__ = ['CONFIG_PATH', 'CrowdSettings', 'LdapSettings', 'WelcomeSettings', 'load_settings']

CONFIG_PATH = pathlib.Path('config/crowd.yml')


@dataclass(frozen=True)
class WelcomeSettings:
    """Site-specific values for the welcome email."""
    portal_url: str = ''
    help_links: tuple[dict, ...] = ()
    hosts_note: str = ''


@dataclass(frozen=True)
class CrowdSettings:
    crowd_url: str
    ldap: LdapSettings
    directory_id: int | None = None
    bitbucket_url: str = ''
    group_prefixes: tuple[str, ...] = field(default_factory=tuple)
    welcome: WelcomeSettings = field(default_factory=WelcomeSettings)


def load_settings(path: pathlib.Path = CONFIG_PATH) -> CrowdSettings:
    try:
        with open(path, encoding='utf-8') as f:
            raw = dict(yaml.load(f) or {})
    except OSError as e:
        raise RuntimeError(f"Cannot read {path}: {e}") from e
    ldap = load_ldap_settings(path.parent / 'ldap.yml', path)
    try:
        welcome_raw = dict(raw.get('welcome') or {})
        welcome = WelcomeSettings(
            portal_url=str(welcome_raw.get('portal_url', '')), hosts_note=str(welcome_raw.get('hosts_note', '')),
            help_links=tuple({'title': str(link['title']), 'url': str(link['url'])}
                             for link in welcome_raw.get('help_links') or ()))
        settings = CrowdSettings(
            crowd_url=str(raw['crowd_url']).rstrip('/'), ldap=ldap, welcome=welcome,
            directory_id=raw.get('directory_id'), bitbucket_url=str(raw.get('bitbucket_url') or '').rstrip('/'),
            group_prefixes=tuple(raw.get('group_prefixes') or ()))
    except KeyError as e:
        raise RuntimeError(f"{path}: missing setting {e}") from e
    return settings
