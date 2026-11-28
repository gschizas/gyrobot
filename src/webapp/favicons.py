"""Favicons of email domains, kept in ``data/favicons`` so the browser never contacts the domains.

Put a file named ``<domain>.png`` (or ``.ico``, ``.svg``, ``.gif``, ``.jpg``) in that folder to supply one by hand.
Otherwise the icon is fetched once, server side, from ``FAVICON_SERVICE`` (a URL template with ``{domain}``;
default DuckDuckGo's icon service, so the domain is sent to that service but not the browser's address). Set
``FAVICON_SERVICE`` to an empty value to only use the local files. Fetched icons are saved as ``<domain>.ico``.
"""
import logging
import os
import pathlib
import re

import requests

logger = logging.getLogger('webapp.favicons')

FAVICON_DIR = pathlib.Path('data/favicons')
DEFAULT_SERVICE = 'https://icons.duckduckgo.com/ip3/{domain}.ico'
EXTENSIONS = {'.png': 'image/png', '.ico': 'image/x-icon', '.svg': 'image/svg+xml',
              '.gif': 'image/gif', '.jpg': 'image/jpeg'}
_DOMAIN = re.compile(r'(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}')
MAX_BYTES = 200_000

_missing: set[str] = set()  # domains that failed this process, so a broken service is not hit on every row


def valid_domain(domain: str) -> bool:
    return bool(_DOMAIN.fullmatch(domain))


def _local(domain: str) -> tuple[bytes, str] | None:
    for extension, media_type in EXTENSIONS.items():
        path = FAVICON_DIR / f'{domain}{extension}'
        if path.is_file():
            return path.read_bytes(), media_type
    return None


def _fetch(domain: str) -> tuple[bytes, str] | None:
    service = os.environ.get('FAVICON_SERVICE', DEFAULT_SERVICE)
    if not service or domain in _missing:
        return None
    try:
        response = requests.get(service.format(domain=domain), timeout=5)
        media_type = response.headers.get('content-type', '').split(';')[0].strip().lower()
        if response.status_code != 200 or not media_type.startswith('image/') or not response.content \
                or len(response.content) > MAX_BYTES:
            raise ValueError(f'HTTP {response.status_code}, {media_type or "no content type"}')
    except Exception as ex:
        logger.warning(f"No favicon for {domain}: {ex!r}")
        _missing.add(domain)
        return None
    FAVICON_DIR.mkdir(parents=True, exist_ok=True)
    (FAVICON_DIR / f'{domain}.ico').write_bytes(response.content)
    return response.content, 'image/x-icon'


def get_favicon(domain: str) -> tuple[bytes, str] | None:
    """``(content, media type)`` of the domain's icon, or None. ``domain`` must pass ``valid_domain``."""
    domain = domain.lower()
    if not valid_domain(domain):
        return None
    return _local(domain) or _fetch(domain)
