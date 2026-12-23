"""Press releases and news of the European institutions, in Portuguese."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import datetime

from evidencia.sources.base import Document
from evidencia.sources.eu import EuSource, asks
from evidencia.sources.rss import Rss
from evidencia.sources.text import fold


# a word that asks for what an institution said or did: a mere name of it asks for no news
NEWS = r"\b(?:notici|comunicad|anunci|aprov|decid|disse|diz|adot|acord|conclus|propo|apresent|saiu|sancoes)"


class EuFeed(EuSource, Rss):
    """A Portuguese feed of one EU institution, read only for a question that names it."""
    asked: re.Pattern

    def fetch(self, question: str) -> list[Document]:
        if not asks(self.asked, question):
            return []
        if not self.items:
            raise ValueError("no item in the feed")
        return self.items


class ParlamentoNoticias(EuFeed):
    name = "parlamento-europeu-noticias"
    title = "Parlamento Europeu - Notícias"
    homepage = "https://www.europarl.europa.eu/news/pt"
    licence = "European Parliament terms; not cleared"
    commercial = False
    description = "The latest news of the European Parliament in Portuguese."
    feed = "https://www.europarl.europa.eu/rss/doc/press-releases/pt.xml"
    publisher = "página do Parlamento Europeu"
    asked = re.compile(r"(?!.*\bparlamento europeu dos jovens\b)(?=.*\bparlamento europeu\b)(?=.*\b(?:notici|comunicad|anunci|aprov|vot|debat|decid))")

    def fetch(self, question: str) -> list[Document]:
        # a release that is not yet translated is in the Portuguese feed with its English title
        note = " Não há versão em português."
        return [replace(d, text=d.text + note) if d.title.startswith("Press release") else d
                for d in super().fetch(question)]


class ConselhoUe(EuFeed):
    name = "conselho-ue"
    title = "Conselho da UE e Conselho Europeu"
    homepage = "https://www.consilium.europa.eu/pt/press/press-releases/"
    licence = "Council of the EU terms; not cleared"
    commercial = False
    description = "The latest press releases of the Council of the EU and the European Council in Portuguese."
    feed = "https://www.consilium.europa.eu/pt/rss/pressreleases.ashx"
    publisher = "página do Conselho da UE"
    asked = re.compile(rf"(?=.*\bconselho (?:da ue|da uniao europeia|europeu)\b)(?=.*{NEWS})|\bcimeira europeia\b")

    def published(self, item: ET.Element) -> datetime | None:
        # this feed dates an item with the Atom element and not with pubDate
        try:
            return datetime.fromisoformat((item.findtext("{http://www.w3.org/2005/Atom}updated") or "").strip())
        except ValueError:
            return None


ASKED_COMMISSION = re.compile(rf"(?=.*\b(?:comissao europeia|comissario europeu)\b)(?=.*{NEWS})")
NOT_SUBJECT = {"comissao", "europeia", "europeu", "comissario", "ue", "uniao", "disse", "anunciou", "anuncia",
               "anunciaram", "noticia", "noticias", "comunicado", "comunicados", "sobre", "ultimos", "ultimas"}


class ComissaoEuropeia(EuSource):
    """The press releases of the European Commission, found by the search of its press corner."""
    name = "comissao-europeia"
    title = "Comissão Europeia - Sala de imprensa"
    homepage = "https://ec.europa.eu/commission/presscorner/home/pt"
    licence = "Commission Decision 2011/833/EU; CC BY 4.0"
    description = "Press releases and daily news of the European Commission in Portuguese, on the subject asked."
    api = "https://ec.europa.eu/commission/presscorner/api/search"
    pool = 6
    cache_ttl = 300.0

    def fetch(self, question: str) -> list[Document]:
        if not asks(ASKED_COMMISSION, question):
            return []
        words = " ".join(w for w in self.terms(question) if fold(w) not in NOT_SUBJECT)
        found = self.get_json(self.api, language="pt", pagenumber=1, pagesize=self.pool, **({"text": words} if words else {}))
        docs = []
        for item in found["docuLanguageListResources"]:
            code = item["refCode"].lower().replace("/", "_")
            url = f"https://ec.europa.eu/commission/presscorner/detail/pt/{code}"
            text = f"Comissão Europeia, {item['eventDate']}, {item['docutype']['description']}: {item['title']}."
            if item["languageCode"] != "PT":
                text += " Não há versão em português."
            if item.get("leadText"):
                text += f" {item['leadText']}"
            docs.append(Document(item["refCode"], item["title"], url, text))
        return docs
