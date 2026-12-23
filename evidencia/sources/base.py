"""The base of every source: what a source is, and what every remote source does."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests

from evidencia.index import Collection, Embed, Passage
from evidencia.sources.breaker import Breaker
from evidencia.sources.cache import CACHE_TTL, SingleFlightCache
from evidencia.sources.errors import SourceFault, SourceUnavailable, classify
from evidencia.sources.http import MAX_REMOTE_BYTES, decode_json, read
from evidencia.sources.refresh import LISTS_TTL, Refreshed
from evidencia.sources.text import NAME, SENTENCE_START, fold, gazetteer


MAX_QUERY = 300                 # the longest keyword search: CirrusSearch refuses a longer one
LISBON = ZoneInfo("Europe/Lisbon")
SURROGATE = re.compile("[\ud800-\udfff]")   # half of a pair, which JSON can name and UTF-8 cannot write
UNSAFE_IN_URL = re.compile(r"[\x00-\x20\x7f-\x9f\\]")     # a browser reads these otherwise than urlsplit does
MAX_DOCUMENTS = 100             # the documents of one source that are indexed for one question


def web_address(url: str) -> bool:
    """Whether the text is an absolute http or https URL."""
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def own_link(href: str, base: str, hosts: tuple[str, ...]) -> str:
    """``href`` resolved against ``base``, when it is a web address on one of ``hosts`` or a subdomain of one; else ""."""
    href = href.strip()
    try:
        url = urljoin(base, href) if href else ""
        if not web_address(url) or UNSAFE_IN_URL.search(url):
            return ""
        host = urlsplit(url).hostname
    except ValueError:
        return ""
    return url if any(host == own or host.endswith(f".{own}") for own in hosts) else ""


class Source(Protocol):
    """Anything evidencia can retrieve passages from. ``Collection`` is one."""
    name: str

    def search(self, query: str, k: int) -> list[Passage]: ...


@dataclass(frozen=True)
class Document:
    key: str        # stable remote id, such as a page id
    title: str
    url: str
    text: str
    fmt: str = "text"

    def __post_init__(self):
        # a reply can hold any JSON value where a text belongs
        for value in (self.title, self.url, self.text, f"{self.key}"):
            if not isinstance(value, str) or SURROGATE.search(value):
                raise TypeError(f"a document needs text, got {value!a:.80}")
        if self.url and not web_address(self.url):
            raise TypeError(f"a document needs a web address, got {self.url!a:.80}")


class RemoteSource:
    """A remote service that returns documents for a question.

    The source fetches a fixed number of documents for the question, chunks them, and ranks the chunks with the
    same retrieval as a local collection. A wider round asks for more passages from the same documents, so the
    passages of the round before stay in front and keep their ids.
    """
    name = ""
    title = ""
    homepage = ""
    licence = ""
    commercial = True
    description = ""
    pool = 4        # documents fetched per question
    max_bytes = MAX_REMOTE_BYTES
    cache_ttl = CACHE_TTL       # seconds the documents fetched for one question are reused
    lists_ttl = LISTS_TTL       # seconds a reference list is reused
    keep_stale = True           # a list that cannot be read again is kept, and the source answers from it

    def __init__(self, http: requests.Session, stopwords: frozenset[str] = frozenset(), lang: str = "pt-PT",
                 timeout: float = 10.0, embed: Embed | None = None):
        self.http = http
        self.stopwords = stopwords
        self.lang = lang
        self.timeout = timeout
        self.embed = embed
        self._cache = SingleFlightCache(self)
        self._breaker = Breaker(self)
        self._lists: dict[str, Refreshed] = {}

    @classmethod
    def describe(cls) -> dict:
        return {"name": cls.name, "title": cls.title, "homepage": cls.homepage, "licence": cls.licence,
                "commercial": cls.commercial, "description": cls.description}

    def health(self) -> dict:
        """The fetches since start, the failures, the last error and how long the source stays paused."""
        return self._breaker.health()

    def query(self, question: str) -> str:
        """The content words of the question as one keyword search, cut at a word to MAX_QUERY characters."""
        query = " ".join(self.terms(question))
        if len(query) <= MAX_QUERY:
            return query
        cut = query[:MAX_QUERY + 1]
        return cut.rsplit(" ", 1)[0] if " " in cut else cut[:MAX_QUERY]

    def terms(self, question: str) -> list[str]:
        """The content words of the question, in order, for a keyword search API."""
        words = dict.fromkeys(w for w in re.findall(r"\w+", question.lower()) if w not in self.stopwords)
        return list(words) or re.findall(r"\w+", question.lower())

    def names(self, question: str) -> list[str]:
        """The names in the question, such as "Torre de Belém": runs of capitalised words, joined by de, da or do,
        then the places in the gazetteer that the question names without capitals or accents. A name that folds to
        a place takes the spelling of the place, so "Evora" is Évora."""
        spelling, places = gazetteer()
        found = []
        for match in NAME.finditer(question):
            words = match[0].split()
            # the capitalised first word of a sentence, such as "Quando"; inside a sentence "São" starts a name
            if SENTENCE_START.search(question[:match.start()]):
                while words and words[0].lower() in self.stopwords and fold(" ".join(words)) not in spelling:
                    words.pop(0)
            if words:
                found.append(" ".join(words))
        found = [spelling.get(fold(name), name) for name in found]
        # a question with a capitalised word after its first word is written with capitals, so its places have
        # them too; an acronym such as INE does not count
        if not re.search(r"(?<=\s)[A-ZÀ-Ý][a-zà-ÿ]", question.strip()):
            found += [spelling[match[0]] for match in places.finditer(fold(question))]
        return list(dict.fromkeys(found))

    def fetch(self, question: str) -> list[Document]:
        raise NotImplementedError

    def search(self, query: str, k: int) -> list[Passage]:
        """The top ``k`` passages, with repeated texts dropped: one page often repeats a line in two sections."""
        seen: set[str] = set()
        unique = []
        for p in self._documents(query).search(query, 2 * k):
            if p.text not in seen:
                seen.add(p.text)
                unique.append(p)
        return unique[:k]

    def _documents(self, question: str) -> Collection:
        """The documents for the question, from the cache when they are fresh. Requests for one question at the
        same time share one fetch. After BREAKER_FAILURES failures of the service in a row the source is paused.
        After the pause one request tries the service, and a failure pauses it again."""
        key = " ".join(question.split())
        return self._cache.get(key, self.cache_ttl, self._breaker, lambda: self._fetch(question))

    def _fetch(self, question: str) -> Collection:
        start = time.monotonic()
        try:
            docs = self.fetch(question)
        except Exception as e:
            error = classify(self.name, e)
            if isinstance(error, SourceFault):
                self._breaker.faulted(error, time.monotonic() - start)
            else:
                self._breaker.failed(e, time.monotonic() - start)
            if isinstance(error, SourceUnavailable):
                raise error
            raise SourceUnavailable(f"{self.name}: {type(e).__name__}: {e}") from e
        self._breaker.succeeded(time.monotonic() - start)
        if len(docs) > MAX_DOCUMENTS:
            docs = self.closest(docs, question)
        col = Collection(self.name, lang=self.lang, embed=self.embed)
        titles: set[str] = set()
        batch = []
        for doc in docs:
            # re-adding a source name replaces that document, so a repeated title gets the remote id
            source = f"{doc.title} ({doc.key})" if doc.title in titles else doc.title
            titles.add(doc.title)
            batch.append((doc.text, source, doc.fmt, doc.url))
        col.add_all(batch)
        return col

    def closest(self, docs: list[Document], question: str) -> list[Document]:
        """The MAX_DOCUMENTS documents that hold the most words of the question, in their order among equals."""
        words = [fold(w).rstrip("s") for w in self.terms(question)]
        def missing(doc):
            text = fold(doc.text)
            return -sum(w in text for w in words)
        return sorted(docs, key=missing)[:MAX_DOCUMENTS]

    def get(self, url: str, **params) -> bytes:
        """The body of a GET, cut at ``max_bytes``. The whole request must end within the source timeout."""
        return read(self, self.http.get, url, params=params)

    def get_json(self, url: str, **params):
        return decode_json(self.get(url, **params))

    def post_json(self, url: str, body: dict):
        return json.loads(read(self, self.http.post, url, json=body))
