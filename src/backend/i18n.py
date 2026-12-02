"""Translations (gettext) for the notification emails.

The message ids are English; the catalogs live in ``locales/<language>/LC_MESSAGES/messages.po`` and are compiled
to ``messages.mo`` (see ``docs/LOCALIZATION.md``). A missing catalog or message falls back to the English text.
"""
import gettext
import pathlib
from collections.abc import Callable

from bot_framework.yaml_wrapper import yaml

LOCALES_DIR = pathlib.Path(__file__).resolve().parent.parent.parent / 'locales'
CONFIG_FILE = pathlib.Path('config/email_texts.yml')
DEFAULT_LANGUAGE = 'el'


def N_(message: str) -> str:
    """Mark a message for extraction without translating it yet."""
    return message


def configured_language() -> str:
    """``language`` from ``config/email_texts.yml`` (default ``el``)."""
    if CONFIG_FILE.exists():
        with CONFIG_FILE.open(encoding='utf-8') as f:
            language = (yaml.load(f) or {}).get('language')
            if language:
                return str(language)
    return DEFAULT_LANGUAGE


def translator(language: str | None = None) -> Callable[[str], str]:
    """The ``gettext`` function for ``language`` (the configured one by default)."""
    catalog = gettext.translation('messages', localedir=LOCALES_DIR, languages=[language or configured_language()],
                                  fallback=True)
    return catalog.gettext
