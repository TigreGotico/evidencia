"""RSS feeds of headlines."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from evidencia.sources.base import LISBON, Document, RemoteSource
from evidencia.sources.refresh import refreshed


class Rss(RemoteSource):
    """An RSS 2.0 feed of headlines: each item is one passage with its section, its time and its link. The
    retrieval ranks the items against the question."""
    feed = ""
    publisher = ""
    cache_ttl = lists_ttl = 300.0       # a feed changes during the day; every question shares one read of it
    keep_stale = False                  # old news is not an answer: a feed that cannot be read fails the source

    def fetch(self, question: str) -> list[Document]:
        return self.items

    def published(self, item: ET.Element) -> datetime | None:
        try:
            return parsedate_to_datetime((item.findtext("pubDate") or "").strip())
        except (TypeError, ValueError):
            return None

    @refreshed
    def items(self) -> list[Document]:
        root = ET.fromstring(self.get(self.feed))
        docs = []
        for item in root.iterfind("./channel/item"):
            title = " ".join((item.findtext("title") or "").split())
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue
            head = f"Notícia da {self.publisher}"
            if section := " ".join((item.findtext("category") or "").split()):
                head += f", secção {section}"
            if stamp := self.published(item):
                # RFC 2822 "-0000" is a time in UTC with no known zone, and Python leaves it naive
                stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
                head += f", de {stamp.astimezone(LISBON).strftime('%Y-%m-%d %H:%M')}"
            docs.append(Document(link, title, link, f"{head}: {title.rstrip('.')}."))
        return docs


class RtpNoticias(Rss):
    name = "rtp-noticias"
    title = "RTP Notícias"
    homepage = "https://www.rtp.pt/noticias"
    licence = "RTP terms; headlines and links only, the article text is not used"
    commercial = False
    description = "The latest 50 news headlines of the public broadcaster, with section, time and link."
    feed = "https://www.rtp.pt/noticias/rss"
    publisher = "RTP"
