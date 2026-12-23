"""The error of a source that cannot answer."""
from __future__ import annotations


class SourceUnavailable(RuntimeError):
    """A remote source could not be reached or returned something unreadable."""
