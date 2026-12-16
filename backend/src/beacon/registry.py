"""The one table behind every decorator registry (jobs, tools, followers, ...).

Modules register at import time (``beacon/plugins.py`` imports them all), so
a name registered twice is a bug: two modules claiming one job kind, or a
second ``@follower("session")`` that would silently replace the first.
``add`` refuses it.

A ``Registry`` is a ``dict``, so lookups and iteration are the usual ones.
Item assignment (``table[key] = item``) still overwrites: tests use it to
swap an entry for a fake; registering code calls ``add``.
"""

from collections.abc import Callable


class Registry[K, V](dict[K, V]):
    def __init__(self, what: str) -> None:
        super().__init__()
        # What the entries are, for the error message ("job kind", "MCP tool").
        self.what = what

    def add(self, key: K, item: V) -> V:
        """Register ``item`` under ``key``.

        Raises:
            ValueError: ``key`` is registered already.
        """
        if key in self:
            raise ValueError(f"{self.what} {key!r} registered twice")
        self[key] = item
        return item


def qualified_name(fn: Callable[..., object]) -> str:
    """The key of a listener registered by itself: ``module.function``."""
    return f"{fn.__module__}.{fn.__qualname__}"
