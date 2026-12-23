"""News listing pages of public bodies that publish no feed."""
from __future__ import annotations

import re
from datetime import datetime

from evidencia.sources.base import Document
from evidencia.sources.page import Items
from evidencia.sources.refresh import refreshed
from evidencia.sources.rss import Rss
from evidencia.sources.text import Asks


DATE = re.compile(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{4}\b")


class Listing(Rss):
    """The news listed on one page, read with the data of the site: ``item`` and ``parts`` as ``Items`` takes
    them, with the parts ``link`` and ``title`` and, where the page has them, ``date`` and ``summary``."""
    page = ""
    item: tuple[str, str]
    parts: dict[str, tuple[str, str, str]]
    date_format = ""
    licence = "no reuse licence read; headlines, dates and links only"
    commercial = False
    cache_ttl = lists_ttl = 3600.0
    max_bytes = 1_000_000       # the pages are under 250 kB, and a page of this size is read in under a second

    @refreshed
    def items(self) -> list[Document]:
        reader = Items(self.item, self.parts)
        reader.feed(self.get(self.page).decode("utf-8", "replace"))    # a cut page can end inside a character
        reader.close()
        docs = []
        for found in reader.items:
            # a card with one text gives it as the summary, and that text is the title
            title, summary = found.get("title"), found.get("summary", "")
            if not title:
                title, summary = summary, ""
            if title and (link := self.link(found.get("link", ""), self.page)):
                docs.append(self.notice(title, link, "", self.day(found.get("date", "")), summary))
        if not docs:
            raise ValueError("no news item on the listing page")
        return docs

    def day(self, text: str) -> str:
        """The date in the text, or "" when it holds none that can be read."""
        try:
            return datetime.strptime(DATE.search(text)[0], self.date_format).date().isoformat()
        except (TypeError, ValueError):
            return ""


class Cnpd(Listing):
    name = "cnpd"
    title = "CNPD"
    homepage = "https://www.cnpd.pt"
    page = "https://www.cnpd.pt/comunicacao-publica/noticias/"
    licence = "CNPD legal notices: free reproduction with the source, not for commercial use"
    description = "News of the data protection authority, with date and link."
    publisher = "da Comissão Nacional de Proteção de Dados (CNPD)"
    asks = Asks(name=r"cnpd|rgpd|comissao (?:nacional )?de protecao de dados",
                pairs=((r"protecao de dados", r"multas?|coimas?|queixas?|noticias?|deliberac\w*|comissao|autoridade"),))
    date_format = "%d/%m/%Y"
    item = ("div", "c-card")
    parts = {"link": ("a", "", "href"), "title": ("div", "c-card-header", ""), "summary": ("", "c-card-text", ""),
             "date": ("div", "c-card-date", "")}


class Erc(Listing):
    name = "erc"
    title = "ERC"
    homepage = "https://www.erc.pt"
    page = "https://www.erc.pt/pt/a-erc/noticias/"
    description = "News of the media regulator, with date, summary and link."
    publisher = "da Entidade Reguladora para a Comunicação Social (ERC)"
    asks = Asks(name=r"erc|entidade reguladora para a comunicacao",
                pairs=((r"regulador", r"media|comunicacao social"),), never=r"europeu de investigacao|conselho europeu")
    date_format = "%d.%m.%Y"
    item = ("div", "news__article")
    parts = {"link": ("a", "news__article__title", "href"), "title": ("a", "news__article__title", ""),
             "summary": ("p", "", ""), "date": ("div", "news__article__meta", "")}


class PortalGoverno(Listing):
    name = "portal-do-governo"
    title = "Portal do Governo"
    homepage = "https://portugal.gov.pt"
    page = "https://portugal.gov.pt/pt"     # it redirects to the home page of the government in office
    description = ("The news in the carousel of the government's home page, with title and link. The page gives no "
                   "dates, and the full news list needs a browser.")
    publisher = "em destaque no Portal do Governo"
    asks = Asks(name=r"conselho de ministros",
                pairs=((r"governo|primeiro.ministro|executivo",
                        r"anunci\w*|disse|decidi\w*|aprov\w*|apresent\w*|medidas?|hoje|noticias?|comunicados?"),))
    item = ("a", "carousel-v2-slide-link")
    parts = {"link": ("a", "carousel-v2-slide-link", "href"), "title": ("a", "carousel-v2-slide-link", "title")}
