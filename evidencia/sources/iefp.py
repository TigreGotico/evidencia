"""IEFP: job offers of the public employment service."""
from __future__ import annotations

import re
from html import unescape
from urllib.parse import urlencode

from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.text import fold, gazetteer, number, tails


JOB = re.compile(r"\b(?:ofertas? de (?:emprego|trabalho)"   # after fold()
                 r"|vagas? (?:de|para)(?! (?:[ao] )?(?:calor|frio|estacionamento|estacionar|garagem|curso|universidade|escola|creche))"
                 r"|procur\w* (?:de )?(?:trabalho|emprego)|(?<!centro de )(?<!centros de )(?<!taxa de )empregos?|iefp)\b")
JOB_WORDS = {"oferta", "ofertas", "emprego", "empregos", "trabalho", "vaga", "vagas", "iefp", "procuro", "procura",
             "arranjar", "encontrar", "municipio", "concelho"}


class Iefp(RemoteSource):
    """The job offers of the public employment service for the job and the municipality in the question."""
    name = "iefp"
    title = "IEFP - Ofertas de emprego"
    homepage = "https://iefponline.iefp.pt"
    licence = "IEFP terms; no reuse licence stated"
    commercial = False
    description = ("Job offers of the public employment service: job title, municipality, schedule, contract and "
                   "required education, for the job and the municipality in the question.")
    api = "https://iefponline.iefp.pt/IEFP/pesquisas"

    def fetch(self, question: str) -> list[Document]:
        if not JOB.search(fold(question)):
            return []
        spelling, _ = gazetteer()
        town = next((spelling[fold(t)] for name in self.names(question) for t in tails(name) if fold(t) in spelling), "")
        skip = JOB_WORDS | {fold(w) for w in self.stopwords} | {fold(w) for w in town.split()}
        # the server reads ISO-8859-1, and a word it cannot read would empty the search
        job = " ".join(w for w in self.terms(question) if fold(w) not in skip and w.encode("iso-8859-1", "ignore").decode("iso-8859-1") == w)
        if not job and not town:
            return []
        params = {"cat": "ofertaEmprego"} | ({"text": job} if job else {}) | ({"concelho_facet": town.upper()} if town else {})
        # the server reads the query in ISO-8859-1: ÉVORA in UTF-8 finds nothing
        body = self.get(f"{self.api}/search.do?{urlencode(params, encoding='iso-8859-1')}")
        try:
            page = body.decode("utf-8")
        except UnicodeDecodeError:    # the server sends ISO-8859-1 and names it only in the header
            page = body.decode("cp1252", errors="replace")
        offers = [doc for card in re.findall(r'(?s)<article class="card[^"]*card-oferta.*?</article>', page)
                  if (doc := self.offer(card))]
        if total := re.search(r'id="totalResultados">\s*(\d+)', page):
            count = int(total[1])
        elif "foram encontrados resultados" in unescape(page):
            count = 0
        else:
            return offers
        # the text search finds an offer with any of the words, so the count is the count of a search
        found = f"oferta{'s' if count != 1 else ''} de emprego"
        where = f" no município de {town}" if town else ""
        if job and count:
            head = f'A pesquisa do IEFP por "{job}" encontra {number(count)} {found}{where}.'
        elif job:
            head = f'A pesquisa do IEFP por "{job}" não encontra ofertas de emprego{where}.'
        elif count:
            head = f"O IEFP tem {number(count)} {found}{where}."
        else:
            head = f"O IEFP não tem ofertas de emprego{where}."
        return [Document(f"total-{job}-{town}", "Ofertas de emprego do IEFP", f"{self.api}/search.do?cat=ofertaEmprego",
                         head)] + offers

    def offer(self, card: str) -> Document | None:
        def field(label: str) -> str:
            found = re.search(rf"(?s){label}\s*</div>\s*<div><strong>(.*?)</strong></div>", card)
            return " ".join(unescape(re.sub(r"<[^>]+>", "", found[1])).split()) if found else ""
        offer = re.search(r'id="ofertacard_(\d+)"', card)
        title = re.search(r'(?s)min-height: 3rem;"><strong>(.*?)</strong>', card)
        if not offer or not title:
            return None
        title = " ".join(unescape(title[1]).split())
        place, _, schedule = field("Localização e Horário").partition("|")
        place = " ".join(place.split())
        spelling, _ = gazetteer()
        place = spelling.get(fold(place), place.title())
        contract = re.sub(r"\s*\((.*)\)", r", \1", field("Tipo de contrato")).lower()
        form = field("Forma de prestação de trabalho").lower()
        conditions = [" ".join(unescape(re.sub(r"<[^>]+>", "", li)).split()) for li in re.findall(r"(?s)<li>(.*?)</li>", card)]
        text = f"Oferta de emprego do IEFP n.º {offer[1]}: {title}, em {place}"
        text += f", horário {schedule.strip().lower()}." if schedule.strip() else "."
        if contract:
            text += f" Contrato {contract}."
        if form:
            text += f" Trabalho {form}."
        for condition in conditions:
            label, _, value = condition.partition(":")
            text += f" {label}: {value.strip().lower()}." if value else f" {condition}."
        return Document(offer[1], title, f"{self.api}/detalheOfertas2.do?idOferta={offer[1]}", text)
