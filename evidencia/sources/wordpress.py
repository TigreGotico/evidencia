"""The latest posts of public bodies that publish with WordPress."""
from __future__ import annotations

from datetime import date, datetime, timezone

import requests

from evidencia.sources.base import LISBON, Document
from evidencia.sources.page import clean
from evidencia.sources.refresh import refreshed
from evidencia.sources.rss import Rss
from evidencia.sources.text import Asks


class WordPress(Rss):
    """The latest 50 posts of a WordPress site, read from its REST API, as headlines."""

    @refreshed
    def items(self) -> list[Document]:
        return self.posts()

    def posts(self) -> list[Document]:
        posts = self.get_json(f"{self.homepage}/wp-json/wp/v2/posts", per_page=50, _fields="date_gmt,link,title")
        docs = []
        for post in posts:
            when = datetime.fromisoformat(post["date_gmt"]).replace(tzinfo=timezone.utc)
            title, link = clean(post["title"]["rendered"]), self.link(post["link"], f"{self.homepage}/")
            if title and link:
                docs.append(self.notice(title, link, "", when.astimezone(LISBON).strftime("%Y-%m-%d %H:%M")))
        if posts and not docs:
            raise ValueError("no post has a title and a link")
        return docs


class RecuperarPortugal(WordPress):
    name = "recuperar-portugal"
    title = "Recuperar Portugal (PRR)"
    homepage = "https://recuperarportugal.gov.pt"
    licence = "no reuse licence read; headlines and links only"
    commercial = False
    description = "The latest 50 news headlines of the Recovery and Resilience Plan (PRR), with time and link."
    publisher = "do Recuperar Portugal (PRR)"
    asks = Asks(name=r"prr|recuperar portugal|recuperacao e resiliencia")
    cache_ttl = lists_ttl = 3600.0


class FctNoticias(WordPress):
    name = "fct-noticias"
    title = "FCT - Notícias"
    homepage = "https://www.fct.pt"
    licence = "no reuse licence read; headlines and links only"
    commercial = False
    description = "The latest 50 news headlines of the science foundation, such as calls for grants and projects."
    publisher = "da Fundação para a Ciência e a Tecnologia (FCT)"
    asks = Asks(name=r"fct|fundacao para a ciencia",
                pairs=((r"bolsas? de (?:doutoramento|investigacao)",
                        r"abr\w*|concursos?|candidatur\w*|nov[ao]s?|prazos?|resultados?"),))
    cache_ttl = lists_ttl = 3600.0


class Ttsl(WordPress):
    name = "ttsl"
    title = "Transtejo Soflusa"
    homepage = "https://ttsl.pt"
    licence = "no reuse licence read; headlines and links only"
    commercial = False
    description = "The latest 50 notices of the Lisbon river boats: service changes, strikes and fares."
    publisher = "da Transtejo Soflusa (barcos de Lisboa)"
    asks = Asks(name=r"ttsl|transtejo|soflusa",
                pairs=((r"cacilheiros?|barcos?|ligac(?:ao|oes) fluvia(?:l|is)|travessia do tejo",
                        r"greves?|circul\w*|suspens\w*|horarios?|avisos?|perturbac\w*|barreiro|seixal|cacilhas|montijo|"
                        r"trafaria|tejo"),),
                never=r"de papel|rabelos?|de pesca")


class Portugal2030(WordPress):
    """The news of Portugal 2030 and its calls that have not closed."""
    name = "portugal-2030"
    title = "Portugal 2030"
    homepage = "https://portugal2030.pt"
    licence = "Portugal 2030 terms: all rights reserved; headlines, dates and links only"
    commercial = False
    description = ("The latest 50 news headlines of Portugal 2030, and the calls for applications that have not "
                   "closed, with programme, code and dates.")
    publisher = "do Portugal 2030"
    asks = Asks(name=r"portugal ?2030|pt ?2030",
                pairs=((r"fundos europeus", r"candidatur\w*|avisos?|apoios?|empresas?|abert\w*|concursos?|noticias?"),))
    cache_ttl = lists_ttl = 3600.0
    today = staticmethod(lambda: datetime.now(LISBON).date())

    @refreshed
    def items(self) -> list[Document]:
        calls, today = [], self.today()
        for page in (1, 2):     # the latest 200 calls, by date of publication
            try:
                found = self.get_json(f"{self.homepage}/wp-json/wp/v2/aviso", per_page=100, page=page,
                                      _fields="link,title,acf.codigo,acf.data_inicio,acf.data_fim,acf.programa")
            except requests.HTTPError as e:
                # WordPress answers 400 for a page after the last one, when the calls fill the pages before it
                if page == 1 or e.response.status_code != 400:
                    raise
                break
            calls += found
            if len(found) < 100:
                break
        docs = []
        for call in calls:
            acf = call["acf"]
            if date.fromisoformat(acf["data_fim"]) >= today:
                title, link = clean(call["title"]["rendered"]), self.link(call["link"], f"{self.homepage}/")
                if link:
                    docs.append(Document(link, title, link, clean(
                        f"Aviso do Portugal 2030 {acf['codigo']} ({', '.join(acf['programa'])}): {title}. "
                        f"Candidaturas de {acf['data_inicio']} a {acf['data_fim']}.")))
        return docs + self.posts()
