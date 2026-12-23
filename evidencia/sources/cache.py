"""The documents a source fetched for each question, with one fetch for requests at the same time."""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from typing import TYPE_CHECKING, Callable

from evidencia.index import Collection
from evidencia.sources.breaker import Breaker
from evidencia.sources.errors import SourceUnavailable

if TYPE_CHECKING:
    from evidencia.sources.base import RemoteSource


CACHE_SIZE = 128                # questions whose fetched documents are kept
CACHE_TTL = 600.0               # seconds a fetched document set is reused


class SingleFlightCache:
    """The last CACHE_SIZE fetched document sets of one source."""

    def __init__(self, source: RemoteSource):
        self.source = source
        self._cache: OrderedDict[str, tuple[float, Collection]] = OrderedDict()
        self._fetching: dict[str, Future] = {}
        self._lock = threading.Lock()

    def get(self, key: str, ttl: float, breaker: Breaker, load: Callable[[], Collection]) -> Collection:
        """The value of ``key`` when it is younger than ``ttl``, else the value of ``load``. A fetch starts only
        when ``breaker`` admits it."""
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                self._cache.move_to_end(key)
                return hit[1]
            if pending := self._fetching.get(key):
                leader = False
            else:
                trial = breaker.admit()
                pending = self._fetching[key] = Future()
                leader = True
        if not leader:
            return pending.result()
        try:
            col = load()
        except Exception as e:
            with self._lock:
                del self._fetching[key]
            pending.set_exception(e)
            raise
        except BaseException:
            with self._lock:
                del self._fetching[key]
            pending.set_exception(SourceUnavailable(f"{self.source.name}: the fetch was interrupted"))
            raise
        finally:
            if trial:
                breaker.end_trial()
        with self._lock:
            self._cache[key] = (time.monotonic(), col)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
            del self._fetching[key]
        pending.set_result(col)
        return col
