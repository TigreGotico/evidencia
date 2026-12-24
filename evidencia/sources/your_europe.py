"""Your Europe: the citizens' rights pages of the Union, in Portuguese."""
from __future__ import annotations

import re
from urllib.parse import urljoin

from evidencia.sources.base import Document
from evidencia.sources.eu import EuSource, _Lines, asks, lines
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import fold


# the rights of a citizen: a word for the Union and a subject of the site, or a subject that is the Union's alone
ASKED = re.compile(
    r"(?=.*\b(?:ue|uniao europeia|europa|europeu|europeia|estados?[- ]membros?|schengen)\b)"
    r"(?=.*\b(?:direitos|posso|viaj\w+|viage\w+|passageiros?|voos?|comboios?|trabalhar|residir|residencia|morar|viver|"
    r"estudar|reforma|pensao|consumidor\w*|compras?|garantia|devolu\w+|reembolso|conducao|medico|hospital|saude|"
    r"passaporte|animais|cao|gato|diploma)\b)|"
    r"\b(?:roaming|cesd|cartao europeu de seguro|passageiros aereos)\b|"
    r"\b(?:voo|comboio)\b(?: \w+){0,2}? (?:atrasad|cancelad)")
# words that say a question is about the Union and name no page
GENERIC = {"europa", "europeu", "europeia", "uniao", "pais", "paises", "estado", "membro", "membros", "direitos",
           "direito", "outro", "posso", "preciso", "tenho", "parlamento"}
# the word of a question, with the word that the page titles use
SYNONYMS = {"voo": "aereos", "voos": "aereos", "aviao": "aereos", "comboio": "ferroviarios", "autocarro": "autocarro",
            "barco": "navios", "carta": "conducao", "medico": "saude", "hospital": "saude", "telemovel": "roaming",
            "reforma": "reforma", "pensao": "pensoes", "passaporte": "viagem", "cao": "animais", "gato": "animais"}
LINK = re.compile(r"(?:https://europa\.eu)?(/youreurope/citizens/[^\"#]+_pt\.htm)")


class _Page(_Lines):
    """One read of a page: its language, its links to citizens' pages, its heading, and the marks that bound the
    article and its sections."""

    def __init__(self):
        super().__init__()
        self.lang = ""
        self.links: list[tuple[str, list[str]]] = []
        self.heading: list[str] = []
        self.link_text: list[str] | None = None
        self.in_heading = False

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        if tag == "html":
            self.lang = given.get("lang") or ""
        elif tag == "h1":
            self.in_heading = True
        elif tag == "h2":
            self.lines += [["\x00section"], []]
        elif tag == "a":
            found = LINK.fullmatch(given.get("href") or "")
            self.link_text = [] if found else None
            if found:
                self.links.append((found[1], self.link_text))
        if given.get("id") == "main-article":
            self.lines += [["\x00article"], []]
        elif given.get("id") in ("last-checked", "share-page"):
            self.lines += [["\x00after"], []]
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "h1":
            self.in_heading = False
        elif tag == "a":
            self.link_text = None
        super().handle_endtag(tag)

    def handle_data(self, data):
        if not self.hidden:
            if self.link_text is not None:
                self.link_text.append(data)
            if self.in_heading:
                self.heading.append(data)
        super().handle_data(data)


class YourEurope(EuSource):
    """The pages of Your Europe on travel, work, health, consumers and residence. The list of pages comes from the
    home page; the pages whose titles match the question are read when asked."""
    name = "your-europe"
    title = "Your Europe - Cidadãos"
    homepage = "https://europa.eu/youreurope/citizens/index_pt.htm"
    licence = "Commission Decision 2011/833/EU; CC BY 4.0"
    description = ("Your rights in the European Union in Portuguese: travel, passengers, work, health abroad, "
                   "consumers and residence.")
    max_bytes = 1_000_000       # the pages are under 250 kB
    pool = 2
    lists_ttl = cache_ttl = 7 * 86_400.0

    @refreshed
    def pages(self) -> dict[str, str]:
        home = _Page()
        lines(self.get(self.homepage).decode("utf-8"), home)
        found = {}
        for path, anchor in home.links:
            title = " ".join("".join(anchor).split())
            if title and not path.endswith("/citizens/index_pt.htm"):
                found.setdefault(path, title)
        if not found:
            raise ValueError("no page link on the home page")
        return found

    def fetch(self, question: str) -> list[Document]:
        if not asks(ASKED, question):
            return []
        # five letters, so "bagagens" finds "bagagem" and "passageiro" finds "passageiros"
        terms = [fold(w) for w in self.terms(question)]
        words = {w[:5] for w in terms if len(w) > 3 and w not in GENERIC}
        topics = {SYNONYMS[w][:5] for w in terms if w in SYNONYMS}
        scored = []
        for path, title in self.pages.items():
            stems = {w[:5] for w in re.findall(r"\w+", fold(title))}
            # a topic the question names counts for more than a word it shares, such as "cancelado"
            score = 2 * len(topics & stems) + len(words & stems)
            if score:
                scored.append((-score, len(title), path))
        return [doc for _, _, path in sorted(scored)[:self.pool] for doc in self.page(path)]

    def page(self, path: str) -> list[Document]:
        url = urljoin(self.homepage, path)
        parser = _Page()
        text = lines(self.get(url).decode("utf-8"), parser)
        title = " ".join("".join(parser.heading).split())
        if not title or "\x00article" not in text:
            raise ValueError(f"{path}: no article on the page")
        checked = next(filter(None, (re.search(r"Última verificação:\s*([\d/]+)", line) for line in text)), None)
        note = f" (verificada em {checked[1]})" if checked else ""
        if not parser.lang.startswith("pt"):
            note += " (não há versão em português, o texto é o inglês)"
        sections: list[list[str]] = [[]]
        for line in text[text.index("\x00article") + 1:]:
            if line == "\x00after":
                break
            if line == "\x00section":
                sections.append([])
            elif not line.startswith(("\x00", "Última verificação")):
                sections[-1].append(line)
        head = f"Your Europe, {title}{note}:"
        return [Document(f"{path}-{i}", f"{title} {i}", url, "\n".join([head, *body]))
                for i, body in enumerate(sections) if body and not body[0].startswith("Precisa de ajuda")]
