"""The Wikimedia wikis: Wikipédia, Wikisource and Wikcionário."""
from __future__ import annotations

import re

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource


class MediaWiki(RemoteSource):
    """A Wikimedia wiki: full-text search, then the plain text of each page found."""
    host = ""
    homepage = ""
    licence = "CC BY-SA 4.0"

    @property
    def api(self) -> str:
        return f"https://{self.host}/w/api.php"

    def titles(self, question: str) -> list[str]:
        """The page titles to look up before the keyword search."""
        return self.names(question)

    def fetch(self, question: str) -> list[Document]:
        # a keyword search needs every word in the page, so the page named in the question comes first
        ids = []
        if names := self.titles(question):
            titled = self.get_json(self.api, action="query", titles="|".join(names[:self.pool]), redirects=1,
                                   format="json", formatversion=2)
            ids = [page["pageid"] for page in titled["query"]["pages"] if "pageid" in page]
        found = self.get_json(self.api, action="query", list="search", srsearch=self.query(question),
                         srlimit=self.pool, srprop="", format="json", formatversion=2)
        ids = list(dict.fromkeys(ids + [hit["pageid"] for hit in found["query"]["search"]]))[:self.pool]
        if not ids:
            return []
        with ContextPool(len(ids)) as pool:
            return [doc for doc in pool.map(self.page, ids) if doc]

    def page(self, pageid: int) -> Document | None:
        data = self.get_json(self.api, action="query", prop="extracts|info", inprop="url", explaintext=1,
                        exsectionformat="wiki", pageids=pageid, format="json", formatversion=2)
        page = data["query"]["pages"][0]
        text = page.get("extract") or ""
        if not text.strip():
            return None
        title = page["title"]
        # each section heading carries the page title, so every passage says which page it is from
        body = re.sub(r"^(=+)\s*(.*?)\s*=+\s*$", lambda m: f"{'#' * len(m[1])} {title}: {m[2]}", text, flags=re.M)
        return Document(str(pageid), title, page.get("fullurl", ""), f"# {title}\n\n{body}", "markdown")


class Wikipedia(MediaWiki):
    name = "pt.wikipedia"
    title = "Wikipédia em português"
    host = "pt.wikipedia.org"
    homepage = "https://pt.wikipedia.org"
    description = "Encyclopedia articles. Articles are in European or Brazilian Portuguese."


class Wikisource(MediaWiki):
    name = "pt.wikisource"
    title = "Wikisource em português"
    host = "pt.wikisource.org"
    homepage = "https://pt.wikisource.org"
    description = "Public-domain texts: literature, laws and historical documents."


# the words a question uses to ask about a word, such as "Como se pronuncia a palavra cônjuge?"
WORD_TALK = {"palavra", "palavras", "termo", "expressão", "origem", "etimologia", "pronuncia", "pronúncia", "pronunciar",
             "escreve", "escrever", "plural", "feminino", "masculino", "sinónimo", "sinónimos", "antónimo", "quer", "dizer",
             "quê"}


class Wiktionary(MediaWiki):
    name = "pt.wiktionary"
    title = "Wikcionário"
    host = "pt.wiktionary.org"
    homepage = "https://pt.wiktionary.org"
    description = "Dictionary entries: meanings, grammar and pronunciation."

    def titles(self, question: str) -> list[str]:
        # an entry title is the word in lower case, as the question asks it; two lookups leave room for the search
        # the first word of a question has a capital whether or not its entry has one: "Saudade significa o quê?"
        first = question.split()[0].strip(".,;:!?¿¡«»\"'()") if question.split() else ""
        names = self.names(question)
        lead = [first.lower(), first] if first in names else []
        names = [name for name in names if name != first]
        in_names = {w for name in names + lead for w in re.findall(r"\w+", name.lower())}
        words = [w for w in self.terms(question) if w not in WORD_TALK and w not in in_names]
        return list(dict.fromkeys(lead + words + names))[:2]
