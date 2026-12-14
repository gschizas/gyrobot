"""Chat notifications for backend events that have no command context.

Backend code (e.g. the background GitHub invitation check) has no ``ctx.chat``
to reply to, so it calls :func:`notify` instead. The chat platform registers
the actual sender once at startup with :func:`set_sender`. Messages go to the
approval notifications channel (see ``backend.approval._notify_channel``).

Notifications are best-effort: :func:`notify` never raises.
"""
import logging
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_sender: Optional[Callable[[str, str], None]] = None
_table_sender: Optional[Callable[[str, str, list], None]] = None


def set_sender(sender: Optional[Callable[[str, str], None]]) -> None:
    """Register ``sender(channel, text)``; pass ``None`` to disable."""
    global _sender
    _sender = sender


def set_table_sender(sender: Optional[Callable[[str, str, list], None]]) -> None:
    """Register ``sender(channel, title, rows)`` for tables; pass ``None`` to disable."""
    global _table_sender
    _table_sender = sender


def send_table(channel: str, title: str, rows: list) -> bool:
    """Send a table (a list of dicts) to an explicit chat channel. Returns False when there is no table sender, so
    the caller can fall back to text; a failure to send is logged and also returns False."""
    if _table_sender is None:
        return False
    try:
        _table_sender(channel, title, rows)
        return True
    except Exception:
        logger.exception("Failed to send notification table")
        return False


def send(channel: str, text: str) -> bool:
    """Send ``text`` to an explicit chat channel. Returns True if it was sent."""
    if _sender is None:
        logger.debug("No notification sender registered; dropping: %s", text)
        return False
    try:
        _sender(channel, text)
        return True
    except Exception:
        logger.exception("Failed to send notification")
        return False


def notify(text: str) -> bool:
    """Send ``text`` to the notifications channel. Returns True if it was sent."""
    try:
        from backend.approval import _notify_channel
        channel = _notify_channel()
        if not channel:
            logger.debug("No notification channel configured; dropping: %s", text)
            return False
        return send(channel, text)
    except Exception:
        logger.exception("Failed to send notification")
        return False
