"""RSS feeds of headlines."""
from __future__ import annotations

import codecs
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from evidencia.sources.base import LISBON, Document, RemoteSource, own_link
from evidencia.sources.page import clean
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import Asks, fold


def feed_items(body: bytes) -> list[ET.Element]:
    """The items of an RSS feed. A reply that is not a feed, such as an HTML page sent with status 200, is a
    changed reply."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        start = body.removeprefix(codecs.BOM_UTF8).lstrip()[:14].lower()
        if start.startswith((b"<!doctype html", b"<html")):
            raise ValueError("the reply is an HTML page, not a feed") from None
        raise
    if root.tag.rpartition("}")[2] not in ("rss", "feed", "RDF"):
        raise ValueError("the reply is not a feed")
    return root.findall("channel/item")


class Rss(RemoteSource):
    """An RSS 2.0 feed of headlines: each item is one passage with its section, its time and its link. The
    retrieval ranks the items against the question."""
    feed = ""
    publisher = ""                      # with its article: "da RTP"
    asks: Asks | None = None            # the questions the feed can answer; None: every question
    hosts: tuple[str, ...] = ()         # hosts that the items link to besides the one of the homepage
    cache_ttl = lists_ttl = 300.0       # a feed changes during the day; every question shares one read of it
    keep_stale = False                  # old news is not an answer: a feed that cannot be read fails the source

    def fetch(self, question: str) -> list[Document]:
        if self.asks and not self.asks(fold(question)):
            return []
        return self.items

    @refreshed
    def items(self) -> list[Document]:
        items = feed_items(self.get(self.feed))
        docs = []
        for item in items:
            title = clean(item.findtext("title") or "")
            link = self.link(item.findtext("link") or "", self.feed)
            if title and link:
                section = clean(item.findtext("category") or "")
                docs.append(self.notice(title, link, section, self.when((item.findtext("pubDate") or "").strip())))
        if items and not docs:
            raise ValueError("no item of the feed has a title and a link")
        return docs

    def link(self, href: str, base: str) -> str:
        """The address of an item when it is on the site of the source, else ""."""
        return own_link(href, base, (urlsplit(self.homepage).hostname.removeprefix("www."), *self.hosts))

    def when(self, text: str) -> str:
        """The time of an item in Lisbon, or "" when the feed gives none that can be read."""
        try:
            stamp = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return ""
        # RFC 2822 "-0000" is a time in UTC with no known zone, and Python leaves it naive
        stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(LISBON).strftime("%Y-%m-%d %H:%M")

    def notice(self, title: str, link: str, section: str, when: str, summary: str = "") -> Document:
        head = f"Notícia {self.publisher}"
        if section:
            head += f", secção {section}"
        if when:
            head += f", de {when}"
        text = f"{head}: {title.rstrip('.')}."
        return Document(link, title, link, f"{text} {summary}" if summary else text)


class RtpNoticias(Rss):
    name = "rtp-noticias"
    title = "RTP Notícias"
    homepage = "https://www.rtp.pt/noticias"
    licence = "RTP terms; headlines and links only, the article text is not used"
    commercial = False
    description = "The latest 50 news headlines of the public broadcaster, with section, time and link."
    feed = "https://www.rtp.pt/noticias/rss"
    publisher = "da RTP"
