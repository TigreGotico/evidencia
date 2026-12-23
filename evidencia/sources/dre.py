"""Diário da República: the acts of the latest editions of series I and II."""
from __future__ import annotations

import re
from dataclasses import replace

from evidencia.sources.base import Document, RemoteSource, own_link
from evidencia.sources.page import clean
from evidencia.sources.refresh import refreshed
from evidencia.sources.rss import feed_items
from evidencia.sources.text import Asks, fold


MONTHS = "janeiro|fevereiro|abril|junho|julho|agosto|setembro|outubro|novembro|dezembro"
# after fold(): a question about another day, a longer period or an act by its number, which the latest edition
# may not hold. "marco" and "maio" are also names, so they count after a preposition
EARLIER = (r"semana|quinzena|mes(?:es)?|ontem|anteontem|ultim[oa]s (?:dias|semanas)|ano passado|ha \w+ dias?|"
           r"(?:segunda|terca|quarta|quinta|sexta)-feira|(?:na|no|da|do|desde) "
           r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)|"
           rf"dia \d{{1,2}}|(?:em|de|desde|ate|a) (?:marco|maio)|{MONTHS}|\d{{1,2}}[/-]\d{{1,2}}|em (?:19|20)\d\d|"
           r"n\.?\s*[ºo°]\.?\s*\d+|\d+(?:-[a-z]+)?/(?:19|20)\d\d|"
           r"(?:lei|decreto|portaria|despacho|resolucao)(?: numero| n\.?)? \d+")
ACT = r"leis?|decretos?(?:-lei)?|portarias?|despachos?|diplomas?|resoluc(?:ao|oes)"
ASKS = Asks(name=r"diario da republica|dre|jornal oficial",
            pairs=((ACT, rf"publica\w*|sai|saem|saiu|sairam|hoje|aprovad\w*|numero|nov[oa]s?|em vigor|{EARLIER}"),),
            never=r"leis? (?:de newton|da fisica|da gravidade|seca)|vaticano|universitari[oa]s?")
EARLIER_DAY = re.compile(rf"\b(?:{EARLIER})(?!\w)")
# "Portaria n.º 1/2026  -  Diário da República n.º 2/2026, Série I de 2026-01-03"
TITLE = re.compile(r"(.+?)\s+-\s+(Diário da República .+? de \d{4}-\d{2}-\d{2})")


class DiarioDaRepublica(RemoteSource):
    """The acts of the latest edition of each series of the official journal, each with its body, summary and link."""
    name = "diario-da-republica"
    title = "Diário da República"
    homepage = "https://diariodarepublica.pt"
    licence = "INCM; no reuse licence read"
    commercial = False
    description = ("The acts in the latest edition of series I and II of the official journal: type, number, issuing "
                   "body, summary, date and link. Earlier editions are not covered.")
    feeds = ("https://files.diariodarepublica.pt/rss/serie1-html.xml",
             "https://files.diariodarepublica.pt/rss/serie2-html.xml")
    cache_ttl = lists_ttl = 3600.0
    keep_stale = False      # yesterday's edition is not today's

    def fetch(self, question: str) -> list[Document]:
        asked = fold(question)
        if not ASKS(asked):
            return []
        if not EARLIER_DAY.search(asked):
            return self.acts
        note = ("Só está disponível a última edição de cada série do Diário da República: os atos de outros dias não "
                "estão incluídos.")
        return [replace(act, text=f"{note} {act.text}") for act in self.acts]

    @refreshed
    def acts(self) -> list[Document]:
        docs = []
        for feed in self.feeds:
            items, found = feed_items(self.get(feed)), len(docs)
            for item in items:
                title = TITLE.fullmatch(clean(item.findtext("title") or ""))
                summary = clean(item.findtext("description") or "")
                link = own_link(item.findtext("link") or "", feed, ("diariodarepublica.pt",))
                if title and summary and link:
                    docs.append(Document(link, title[1], link,
                                         f"{title[1]}, publicado no {title[2]}. {summary.rstrip('.')}."))
            if items and len(docs) == found:
                raise ValueError("no item of the feed is an act")
        return docs
