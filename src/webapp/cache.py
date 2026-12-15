"""A per-process cache for what the web UI loads from slow APIs (Slack members, Crowd users, JetBrains licenses...)."""
import functools
import threading
from typing import Callable, TypeVar

from cachelib import SimpleCache

T = TypeVar('T')

_cache = SimpleCache(threshold=100, default_timeout=600)
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def cached(key: str, *, timeout: int = 600) -> Callable[[Callable[[], T]], Callable[..., T]]:
    """Decorator for a loader without arguments. The decorated function is called as ``loader(refresh=False)`` and
    returns the value stored under ``key``, running the loader (and keeping the result ``timeout`` seconds) when it is
    missing, expired or ``refresh`` is true. One load per key runs at a time, so a second caller waits for the first
    instead of repeating a slow listing. A value of ``None`` is not cached."""
    def decorator(loader: Callable[[], T]) -> Callable[..., T]:
        @functools.wraps(loader)
        def wrapper(refresh: bool = False) -> T:
            with _lock_for(key):
                if not refresh:
                    value = _cache.get(key)
                    if value is not None:
                        return value
                value = loader()
                _cache.set(key, value, timeout=timeout)
                return value
        return wrapper
    return decorator


def clear(key: str | None = None) -> None:
    """Forget one key, or everything."""
    if key:
        _cache.delete(key)
    else:
        _cache.clear()
