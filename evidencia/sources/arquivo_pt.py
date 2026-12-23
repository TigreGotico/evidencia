"""Arquivo.pt: the Portuguese web archive."""
from __future__ import annotations

import hashlib
import logging
import re

import requests

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource


LOG = logging.getLogger("evidencia")


class ArquivoPt(RemoteSource):
    """The Portuguese web archive: full-text search over archived pages."""
    name = "arquivo.pt"
    title = "Arquivo.pt"
    homepage = "https://arquivo.pt"
    licence = "Arquivo.pt terms of use, non-commercial"
    commercial = False
    description = "Archived Portuguese web pages since 1996. Page text includes menus and other page furniture."
    api = "https://arquivo.pt/textsearch"

    def fetch(self, question: str) -> list[Document]:
        data = self.get_json(self.api, q=" ".join(self.terms(question)), maxItems=self.pool, prettyPrint="false")
        hits = data.get("response_items", [])
        with ContextPool(max(len(hits), 1)) as pool:
            return [doc for doc in pool.map(self.page, hits) if doc]

    def page(self, hit: dict) -> Document | None:
        link = hit["linkToExtractedText"]
        if not link.startswith(self.homepage + "/"):
            # the search reply names the link; reading a host it names would let it point the service anywhere
            LOG.warning("arquivo.pt: extracted text outside %s ignored: %s", self.homepage, link)
            return None
        try:
            text = self.get(link).decode("utf-8", errors="replace")
        except (requests.RequestException, OSError, RuntimeError) as e:
            LOG.warning("arquivo.pt: could not read %s: %s", hit.get("linkToArchive"), e)
            return None
        # the extracted text has no paragraph breaks; one sentence per line lets the chunker split it
        text = re.sub(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý])", "\n\n", text)
        key = hashlib.sha256(hit["linkToArchive"].encode()).hexdigest()[:12]
        stamp = str(hit.get("tstamp", ""))[:8]
        title = f"{hit.get('title') or hit.get('originalURL')}, {stamp[:4]}-{stamp[4:6]}-{stamp[6:]}" if stamp \
            else hit.get("title") or hit.get("originalURL", "")
        return Document(key, title, hit["linkToArchive"], text)
