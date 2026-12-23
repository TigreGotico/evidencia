"""Reference lists of a source, such as its bus lines, read again when they are old."""
from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Callable

from evidencia.sources.breaker import BREAKER_PAUSE
from evidencia.sources.errors import SourceFault, classify

if TYPE_CHECKING:
    from evidencia.sources.base import RemoteSource


LOG = logging.getLogger("evidencia")
LISTS_TTL = 86_400.0            # seconds a reference list of a source, such as its bus lines, is reused


class Refreshed:
    """One reference list of one source, with the time it was read."""

    def __init__(self):
        self.hit: tuple[float, float, object] | None = None     # (read at, fresh until, value)
        self.failures: tuple[int, Exception | None] = (0, None)
        self.lock = threading.Lock()

    def get(self, source: RemoteSource, name: str, fetch: Callable):
        hit = self.hit
        if hit and time.monotonic() < hit[1]:
            return hit[2]
        failures = self.failures[0]
        with self.lock:
            hit = self.hit
            now = time.monotonic()
            if hit and now < hit[1]:
                return hit[2]
            # a fetch that failed while this reader waited fails this reader too, instead of a fetch per reader
            now_failures, error = self.failures
            if now_failures > failures:
                raise error
            try:
                value = fetch(source)
            except Exception as e:
                error = classify(source.name, e)
                if not hit or not source.keep_stale:
                    self.failures = (now_failures + 1, error)
                    raise error
                if isinstance(error, SourceFault):
                    source._breaker.faulted(error)
                else:
                    source._breaker.noted(e)
                LOG.warning("%s: cannot refresh %s (%s); keeping the list read %d s ago",
                            source.name, name, e, now - hit[0])
                self.hit = (hit[0], now + BREAKER_PAUSE, hit[2])
                return hit[2]
            self.hit = (now, now + source.lists_ttl, value)
            return value


def refreshed(fetch: Callable) -> property:
    """A property that is fetched again after ``lists_ttl`` seconds of its source. Readers at the same time share
    one fetch. When the source cannot be read or its code for it fails, that counts in the health of the source.
    A source with ``keep_stale`` then keeps the older value and tries again after BREAKER_PAUSE seconds; another
    source fails the question."""
    name = fetch.__name__
    return property(lambda source: source._lists.setdefault(name, Refreshed()).get(source, name, fetch),
                    doc=fetch.__doc__)
