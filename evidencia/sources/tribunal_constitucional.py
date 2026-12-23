"""Rulings of the Tribunal Constitucional, by number or by the words of their text."""
from __future__ import annotations

import re
from html import unescape

import requests

from evidencia.sources.base import Document
from evidencia.sources.http import read
from evidencia.sources.public import PublicSource, headed
from evidencia.sources.text import fold


ASKED = re.compile(r"\btribunal constitucional\b|\bacord(?:ao|aos)\b(?!.*\b(?:supremo|relacao|stj|sta|contas)\b)")
NUMBER = re.compile(r"\bacord(?:ao|aos)\b\D{0,40}?\b(\d{1,4})/(\d{4}|\d{2})\b")
DECISION = re.compile(r"(?i)(?:[ivx]+\s*[–—.\-)]*\s*)?(?:[a-d]\)\s*)?decis[ãa]o\.?")
SIGNED = re.compile(r"^Lisboa,\s*(\d{1,2}\s*de\s*\w+\s*de\s*\d{4})")


class TribunalConstitucional(PublicSource):
    """The decision of a ruling, quoted as the court publishes it. The court gives no summary of a ruling."""
    name = "tribunal-constitucional"
    title = "Tribunal Constitucional, acórdãos"
    homepage = "https://www.tribunalconstitucional.pt/tc/acordaos/"
    licence = "public rulings of the court"
    commercial = False
    description = "Decisão dos acórdãos do Tribunal Constitucional, por número e ano ou por palavras do texto."
    pool = 3
    max_bytes = 4_000_000
    search_url = "https://www.tribunalconstitucional.pt/tc/acordaos/"
    cite = "https://www.tribunalconstitucional.pt/tc/acordaos/{}{:04d}.html"

    def _search(self, words: str) -> list[tuple[int, int]]:
        form = dict.fromkeys("acnum acano procnum procano seccao especie relator datadia datames dataano datadia2 "
                             "datames2 dataano2 prepesquisa".split(), "")
        form.update(pesquisatipo="basica", pesquisa=words, submit="Pesquisar")
        self.pace(self.search_url)
        html = read(self, self.http.post, self.search_url, data=form).decode("utf-8")
        if "textoacordaolista" not in html:
            raise ValueError("the reply is not a list of rulings")
        found = re.findall(r'href="[^"]*?\b(\d{4})(\d{4})\.html', html)
        return list(dict.fromkeys((int(number), int(year)) for year, number in found))

    def _ruling(self, number: int, year: int) -> Document | None:
        url = self.cite.format(year, number)
        try:
            html = self.get(url).decode("utf-8")
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise
        start = html.find('class="textoacordao')
        if start < 0:
            raise ValueError(f"{url}: no text of the ruling")
        ruling = html[html.index(">", start) + 1:].split("<!-- fim do html (importado)")[0]
        body = re.sub(r"(?is)<!--.*?-->|<(style|script).*?</\1>", "", ruling)
        lines = [" ".join(unescape(re.sub(r"<[^>]+>", "", part)).split())
                 for part in re.split(r"(?i)</p>|<br\s*/?>|</h\d>|</li>", body)]
        lines = [line for line in lines if line]
        if not lines:
            return None     # the court answers a number that no ruling has with a page without text
        headings = [i for i, line in enumerate(lines) if DECISION.fullmatch(line)]
        if not headings:
            raise ValueError(f"{url}: no decision")
        decision, signed = [], ""
        for line in lines[headings[-1]:]:
            if match := SIGNED.match(line):
                signed = f", de {match[1]}"
                break
            decision.append(line)
        heading = f"Acórdão n.º {number}/{year} do Tribunal Constitucional{signed}"
        return Document(f"{number}/{year}", heading, url, headed(heading, decision), "markdown")

    def fetch(self, question: str) -> list[Document]:
        folded = fold(question)
        if not ASKED.search(folded):
            return []
        if match := NUMBER.search(folded):
            year = int(match[2])
            if year < 100:
                year += 2000 if year < 80 else 1900
            rulings = [(int(match[1]), year)]
        else:
            words = [w for w in self.terms(question) if w not in ("tribunal", "constitucional", "acórdão", "acórdãos")]
            rulings = self._search(" ".join(words))[:self.pool] if words else []
        return [doc for doc in (self._ruling(*r) for r in rulings) if doc]
