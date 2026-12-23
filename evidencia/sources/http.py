"""Reading the reply of a source over HTTP, within a size cap and a time limit."""
from __future__ import annotations

import json
import re
import time
from html import unescape
from typing import TYPE_CHECKING

import requests

if TYPE_CHECKING:
    from evidencia.sources.base import RemoteSource


MAX_REMOTE_BYTES = 2_000_000    # the most text read from one remote document
PAGE_PRE = re.compile(rb"\A\s*<html.*?<pre[^>]*>(.*?)</pre>", re.S | re.I)   # a JSON reply as a browser shows it


def read(source: RemoteSource, send, url: str, **kwargs) -> bytes:
    """The body of one request on the session of the source, within its ``timeout`` and ``max_bytes``."""
    with send(url, timeout=source.timeout, stream=True, **kwargs) as resp:
        # curl_cffi and FlareSolverr return the whole reply within their own timeout; this bounds a slow stream
        deadline = time.monotonic() + source.timeout
        resp.raise_for_status()
        body = bytearray()
        for block in resp.iter_content(64 * 1024):
            body += block
            if len(body) >= source.max_bytes:
                break
            if time.monotonic() > deadline:
                raise requests.Timeout(f"{url}: no complete reply in {source.timeout} s")
    return bytes(body[:source.max_bytes])


def decode_json(body: bytes):
    # a reply that FlareSolverr solved is the page a browser shows, with the JSON inside its <pre>
    if page := PAGE_PRE.match(body):
        body = unescape(page[1].decode("utf-8")).encode("utf-8")
    return json.loads(body)
