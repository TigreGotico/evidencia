"""EU money and public procurement: the projects of cohesion policy (Kohesio) and the notices of TED."""
from __future__ import annotations

import re
from datetime import date

from evidencia.sources.base import Document
from evidencia.sources.eu import ASKING, COUNTRIES, EuSource, asks, leftover
from evidencia.sources.text import fold, gazetteer, number, tails


PROJECTS = re.compile(r"\b(?:projetos?|investimentos?|obras?)\b.*\b(?:europe[ui]|cofinanciad|fundos (?:europeus|comunitarios)|ue\b|uniao europeia)|"
                      r"\bfundos (?:europeus|comunitarios|estruturais)\b|\bkohesio\b")
# the words of a question about projects that narrow nothing
PROJECT_WORDS = re.compile(
    rf"{ASKING}|projetos?|investimentos?|obras?|fundos?|europe\w+|comunitari[oa]s?|estrutura\w+|cofinanciad[oa]s?|"
    r"financiad[oa]s?|apoiad[oa]s?|ue|uniao|kohesio|portugal|concelho|municipio|cidade|regiao|recebeu|recebidos|"
    r"politica|coesao|quais|foram|pela")
STREET = re.compile(r"\b(?:rua|avenida|praca|largo) d[aeo]")
# names that two municipalities share
HOMONYMS = {"lagoa", "calheta"}
YEAR = re.compile(r"\b(?:19|20)\d\d\b")


def places(source: EuSource, question: str) -> list[str]:
    """The municipalities or districts that the question names."""
    spelling, _ = gazetteer()
    found = (next((spelling[fold(t)] for t in tails(name) if fold(t) in spelling), "") for name in source.names(question))
    return list(dict.fromkeys(filter(None, found)))


class Kohesio(EuSource):
    """The projects that cohesion policy co-finances in Portugal, by municipality or by subject."""
    name = "kohesio"
    title = "Kohesio"
    homepage = "https://kohesio.ec.europa.eu/pt/"
    licence = "European Commission Kohesio terms; not cleared"
    commercial = False
    description = "EU co-financed projects in a Portuguese municipality or on a subject, with budget and dates."
    api = "https://kohesio.ec.europa.eu/api/projects"
    portugal = "https://linkedopendata.eu/entity/Q18"
    pool = 8
    cache_ttl = 86_400.0

    def fetch(self, question: str) -> list[Document]:
        folded = fold(question)
        if not asks(PROJECTS, question) or STREET.search(folded) or YEAR.search(folded) or re.search(r"\bdistrito\b", folded):
            return []
        towns = places(self, question)
        if len(towns) > 1 or any(fold(t) in HOMONYMS for t in towns):
            return []
        town = towns[0] if towns else ""
        rest = re.sub(rf"\b{fold(town)}\b", " ", folded) if town else folded
        words = leftover(rest, PROJECT_WORDS)
        if not town and not words:
            return []
        # the search has no filter that selects by place, so it searches the text, and only a project whose text
        # holds the place and every other word is kept; no total is known
        asked = " ".join([w for w in self.terms(question) if fold(w) in words] + ([town] if town else []))
        found = self.get_json(self.api, language="pt", country=self.portugal, limit=self.pool * 5, keywords=asked)
        needed = [rf"\b{re.escape(w[:5])}" for w in words] + ([rf"\b{fold(town)}\b"] if town else [])
        docs = []
        for p in found["list"]:
            item, description = p["item"], (p.get("descriptions") or [""])[0]
            if not all(re.search(n, fold(f"{p['labels'][0]} {description}")) for n in needed):
                continue
            text = f"Projeto cofinanciado pela União Europeia, cujo texto refere \"{asked}\": {p['labels'][0]}."
            if p.get("startTimes") or p.get("endTimes"):
                text += f" De {(p.get('startTimes') or ['?'])[0]} a {(p.get('endTimes') or ['?'])[0]}."
            for field, label in (("euBudgets", "Contribuição da UE"), ("totalBudgets", "Orçamento total")):
                if p.get(field):
                    text += f" {label}: {number(float(p[field][0].replace(',', '.')), 2)} euros."
            if description:
                text += f" {description}"
            docs.append(Document(item, p["labels"][0], f"https://kohesio.ec.europa.eu/pt/projects/{item}", text))
        return docs[:self.pool]


NOTICES = re.compile(r"\bconcursos? publicos?\b|\bconcursos europeus\b|\b(?:anuncios?|avisos?) (?:do|no) ted\b|\badjudicac|\bcontratacao publica\b|"
                     r"\banuncios? de concurso\b")
# a competition for a job or a prize is no procurement
JOBS = re.compile(r"\b(?:professor|docente|funcao publica|emprego|vagas?|carreira|bilhetes?|canto|beleza|danca)")
NOTICE_WORDS = {"concurso", "concursos", "publico", "publicos", "europeu", "europeus", "ted", "adjudicacao",
                "contratacao", "publica", "anuncio", "anuncios", "portugal", "portugueses", "abertos", "aberto"}
ABROAD = re.compile(rf"\b(?:{'|'.join(c for c in COUNTRIES if c != 'portugal')})\b")


def texts(value) -> str:
    """A multilingual field of a TED notice in Portuguese, else in English."""
    if not value:
        return ""
    found = value.get("por") or value.get("eng") or next(iter(value.values()))
    return ", ".join(dict.fromkeys(found)) if isinstance(found, list) else found


class Ted(EuSource):
    """The procurement notices of Portuguese contracting authorities in Tenders Electronic Daily."""
    name = "ted"
    title = "TED - Tenders Electronic Daily"
    homepage = "https://ted.europa.eu"
    licence = "TED legal notice; not cleared"
    commercial = False
    description = "Public procurement notices of Portuguese bodies published in the EU journal, by subject."
    api = "https://api.ted.europa.eu/v3/notices/search"
    pool = 8
    cache_ttl = 3600.0

    def fetch(self, question: str) -> list[Document]:
        folded = fold(question)
        if not NOTICES.search(folded) or JOBS.search(folded):
            return []
        # the search is over the notices of Portuguese bodies, of any year
        if YEAR.search(folded) or ABROAD.search(folded):
            return []
        words = [w for w in self.terms(question) if fold(w) not in NOTICE_WORDS and w.isalnum()][:4]
        query = "buyer-country=PRT" + "".join(f' AND FT~"{w}"' for w in words) + " SORT BY publication-date DESC"
        found = self.post_json(self.api, {
            "query": query, "limit": self.pool,
            "fields": ["publication-number", "notice-title", "buyer-name", "publication-date", "total-value",
                       "total-value-cur", "deadline-receipt-tender-date-lot"]})
        docs = []
        for n in found["notices"]:
            code = n["publication-number"]
            title = texts(n.get("notice-title"))
            text = f"Anúncio TED {code}, publicado em {n['publication-date'][:10]}: {title}. Entidade: {texts(n.get('buyer-name'))}."
            if value := n.get("total-value"):
                currency = n.get("total-value-cur") or ["EUR"]
                text += f" Valor: {number(float(value), 2)} {currency[0] if isinstance(currency, list) else currency}."
            if deadlines := n.get("deadline-receipt-tender-date-lot"):
                text += f" Prazo para propostas: {min(deadlines)[:10]}."
            if "por" not in n.get("notice-title", {}):
                text += " O anúncio não tem título em português."
            docs.append(Document(code, title, f"https://ted.europa.eu/pt/notice/-/detail/{code}", text))
        return docs
