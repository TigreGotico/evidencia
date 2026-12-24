"""What the sources of public bodies share: one request a second to a host, and passages under a heading."""
from __future__ import annotations

import textwrap
import threading
import time
import urllib.parse
from datetime import date, datetime

from evidencia.index import MAX_PASSAGE_CHARS
from evidencia.sources.base import LISBON, RemoteSource


_LOCK = threading.Lock()
_FREE: dict[str, float] = {}    # when each host takes the next request


class PublicSource(RemoteSource):
    interval = 1.0              # seconds between two requests to one host
    now = staticmethod(time.time)

    def pace(self, url: str):
        host = urllib.parse.urlsplit(url).netloc
        with _LOCK:
            start = max(time.monotonic(), _FREE.get(host, 0.0))
            _FREE[host] = start + self.interval
        time.sleep(max(0.0, start - time.monotonic()))

    def get(self, url: str, **params) -> bytes:
        self.pace(url)
        return super().get(url, **params)

    def today(self) -> date:
        return datetime.fromtimestamp(self.now(), LISBON).date()


def headed(heading: str, lines: list[str]) -> str:
    """A Markdown document of whole lines in passages that each fit, so that each passage keeps the heading. A line
    longer than a passage is cut between words."""
    room = MAX_PASSAGE_CHARS - len(heading) - 1
    blocks, block = [], ""
    for line in lines:
        for part in textwrap.wrap(line, room, break_long_words=False, break_on_hyphens=False):
            if block and len(block) + 1 + len(part) > room:
                blocks.append(block)
                block = part
            else:
                block = f"{block}\n{part}" if block else part
    return "\n\n".join([f"# {heading}", *blocks, block])
