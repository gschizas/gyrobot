"""Texts for the notification emails that depend on the installation: the display names of the systems
(``config/email_texts.yml``, git-ignored, so organisation names stay out of the repository) and the greeting.

    names:
      github: Example GitHub enterprise
      crowd: Example Crowd
      slack: Example Slack workspace
      jetbrains: the JetBrains license console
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


def greeting(now: datetime.datetime | None = None) -> dict[str, str]:
    """Greek and English greeting for the time of day (local time): morning until noon, else evening."""
    morning = (now or datetime.datetime.now()).hour < 12
    return {'el': 'Καλημέρα.' if morning else 'Καλησπέρα.', 'en': 'Good morning.' if morning else 'Good afternoon.'}
