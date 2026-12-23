"""The circuit breaker of a source and the health it reports."""
from __future__ import annotations

import logging
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import requests

from evidencia.observability import SOURCE_ERRORS, SOURCE_FAULTS, SOURCE_FETCHES, SOURCE_PAUSES
from evidencia.sources.errors import Refused, SourceFault, SourceUnavailable

if TYPE_CHECKING:
    from evidencia.sources.base import RemoteSource


LOG = logging.getLogger("evidencia")
PACKAGE = Path(__file__).parents[1]
BREAKER_FAILURES = 3            # failed fetches in a row that pause a source
BREAKER_PAUSE = 60.0            # seconds a paused source answers SourceUnavailable without a request


class Breaker:
    """Counts the fetches and failures of one source, and pauses it after BREAKER_FAILURES failures in a row."""

    def __init__(self, source: RemoteSource):
        self.source = source        # its name is read when used: a subclass may set it after __init__
        self.paused_until = 0.0
        self._lock = threading.Lock()
        self._fetches = self._failures = self._in_a_row = self._faults = 0
        self._trying = False
        self._last_error: str | None = None
        self._last_error_at: str | None = None
        self._last_latency_ms: int | None = None
        self._last_fault: str | None = None

    def health(self) -> dict:
        """The fetches since start, the failures, the faults and how long the source stays paused."""
        with self._lock:
            return {"fetches": self._fetches, "failures": self._failures, "consecutive_failures": self._in_a_row,
                    "last_error": self._last_error, "last_error_at": self._last_error_at,
                    "last_latency_ms": self._last_latency_ms, "faults": self._faults, "last_fault": self._last_fault,
                    "paused_for_s": max(0, round(self.paused_until - time.monotonic()))}

    def admit(self) -> bool:
        """Raise SourceUnavailable while the source is paused. True when this request is the one that tries the
        service after a pause; its caller then calls ``end_trial``."""
        with self._lock:
            if self._in_a_row < BREAKER_FAILURES:
                return False
            wait = self.paused_until - time.monotonic()
            if wait > 0 or self._trying:
                raise SourceUnavailable(f"{self.source.name}: failed {self._in_a_row} times in a row; "
                                        f"paused for {max(0, round(wait))} s")
            self._trying = True
            return True

    def end_trial(self):
        with self._lock:
            self._trying = False

    def succeeded(self, seconds: float):
        SOURCE_FETCHES.labels(self.source.name).inc()
        with self._lock:
            self._fetches += 1
            self._in_a_row = 0
            self.paused_until = 0.0
            self._last_latency_ms = round(seconds * 1000)

    def failed(self, error: Exception, seconds: float):
        """Count a failed fetch. Only a failure of the service counts towards a pause: a reply that evidencia
        cannot read is the fault of one question, so it does not pause the source for every question."""
        status = error.response.status_code if isinstance(error, requests.HTTPError) and error.response is not None \
            else None
        if isinstance(error, requests.HTTPError):
            of_service = status is None or status >= 500 or status == 429
        else:
            # a requests error is also an OSError, so the requests errors that are not of the service go first
            of_service = isinstance(error, (SourceUnavailable, requests.ConnectionError, requests.Timeout, RuntimeError)) \
                or isinstance(error, OSError) and not isinstance(error, requests.RequestException)
        # a request that was not sent says nothing about the service
        of_service = of_service and not isinstance(error, Refused)
        SOURCE_FETCHES.labels(self.source.name).inc()
        with self._lock:
            self._fetches += 1
            if of_service:
                self._in_a_row += 1
                if self._in_a_row >= BREAKER_FAILURES:
                    # a fetch that started before the pause and fails during it extends the pause, not a new one
                    if self.paused_until <= time.monotonic():
                        SOURCE_PAUSES.labels(self.source.name).inc()
                    self.paused_until = time.monotonic() + BREAKER_PAUSE
            self._last_latency_ms = round(seconds * 1000)
        self.noted(error)

    def noted(self, error: Exception):
        """Count a failure in the health of the source, without counting it towards a pause."""
        SOURCE_ERRORS.labels(self.source.name).inc()
        status = error.response.status_code if isinstance(error, requests.HTTPError) and error.response is not None \
            else None
        with self._lock:
            self._failures += 1
            # the type and status only: the message of an HTTP error holds the URL, and the URL holds the question
            self._last_error = f"{self.source.name}: {type(error).__name__}" + (f" {status}" if status else "")
            self._last_error_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    def faulted(self, error: SourceFault, seconds: float | None = None):
        """Log a fault and count it apart from the failures, once however many readers receive it. It neither counts
        towards a pause nor ends a run of failures. ``seconds``: the duration of the fetch that it failed."""
        with self._lock:
            if error.reported:
                return
            error.reported = True
        cause = error.__cause__
        LOG.error("source fault: %s", error, exc_info=error)
        SOURCE_FAULTS.labels(self.source.name).inc()
        frame = [f for f in traceback.extract_tb(cause.__traceback__) if Path(f.filename).is_relative_to(PACKAGE)][-1]
        if seconds is not None:
            SOURCE_FETCHES.labels(self.source.name).inc()
        with self._lock:
            self._faults += 1
            if seconds is not None:
                self._fetches += 1
                self._last_latency_ms = round(seconds * 1000)
            # the type and line only: the message can hold words of the question
            self._last_fault = (f"{self.source.name}: {type(cause).__name__} at "
                                f"{Path(frame.filename).relative_to(PACKAGE).as_posix()}:{frame.lineno}")
