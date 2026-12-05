"""Texts for the notification emails that depend on the installation: the display names of the systems
(``config/email_texts.yml``, git-ignored, so organisation names stay out of the repository) and the greeting.

    names:
      github: Example GitHub enterprise
      crowd: Example Crowd
      slack: Example Slack workspace
      jetbrains: the JetBrains license console
    language: el        # language of the emails (default el); see backend.messaging.i18n
"""
import datetime
import pathlib

from bot_framework.yaml_wrapper import yaml

CONFIG_FILE = pathlib.Path('config/email_texts.yml')
DEFAULT_NAMES = {'github': 'GitHub enterprise', 'crowd': 'Crowd', 'slack': 'Slack workspace',
                 'jetbrains': 'JetBrains'}


def system_names() -> dict[str, str]:
    """The display name of each system, from the configuration over the defaults."""
    names = dict(DEFAULT_NAMES)
    if CONFIG_FILE.exists():
        with CONFIG_FILE.open(encoding='utf-8') as f:
            names.update({k: str(v) for k, v in ((yaml.load(f) or {}).get('names') or {}).items() if v})
    return names


def greeting(gettext, now: datetime.datetime | None = None) -> str:
    """Greeting for the time of day (local time), translated with ``gettext``: morning until noon, else afternoon."""
    morning = (now or datetime.datetime.now()).hour < 12
    return gettext('Good morning.') if morning else gettext('Good afternoon.')
