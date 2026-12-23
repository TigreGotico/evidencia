"""The base of the European Union sources: one request a second per host, and reading HTML as lines of text."""
from __future__ import annotations

import re
import threading
import time
from html.parser import HTMLParser
from urllib.parse import urlsplit

from evidencia.sources.base import RemoteSource
from evidencia.sources.http import decode_json, read
from evidencia.sources.text import fold


INTERVAL = 1.0          # seconds between two requests to one host
CELLAR = "https://publications.europa.eu/resource/celex/"
SPARQL = "http://publications.europa.eu/webapi/rdf/sparql"
CDM = "prefix cdm: <http://publications.europa.eu/ontology/cdm#> "
LANGUAGE = "<http://publications.europa.eu/resource/authority/language/{}>"
XSD_STRING = "^^<http://www.w3.org/2001/XMLSchema#string>"

_next: dict[str, float] = {}
_lock = threading.Lock()


def pace(url: str) -> None:
    """Wait until the host of ``url`` may get the next request."""
    host = urlsplit(url).netloc
    with _lock:
        now = time.monotonic()
        at = max(now, _next.get(host, 0.0))
        _next[host] = at + INTERVAL
    if at > now:
        time.sleep(at - now)


class EuSource(RemoteSource):
    """A source of a European Union body. A reply cut at ``max_bytes`` is a changed reply, never half a text."""

    def get(self, url: str, headers: dict | None = None, **params) -> bytes:
        pace(url)
        extra = {"headers": headers} if headers else {}
        return self.whole(read(self, self.http.get, url, params=params, **extra))

    def post_json(self, url: str, body: dict):
        pace(url)
        return decode_json(self.whole(read(self, self.http.post, url, json=body)))

    def whole(self, body: bytes) -> bytes:
        if len(body) >= self.max_bytes:
            raise ValueError(f"a reply of {self.max_bytes} bytes or more was cut")
        return body

    def sparql(self, query: str) -> list[dict[str, str]]:
        """The rows of one query on the CELLAR triple store of the Publications Office."""
        found = self.get_json(SPARQL, query=CDM + query, format="application/sparql-results+json")
        return [{name: cell["value"] for name, cell in row.items()} for row in found["results"]["bindings"]]


END_DIV = "\x00end"


class _Lines(HTMLParser):
    """The text of an HTML document, one line for each block. The cells of a table row share a line, so "a)" stays
    with the point that it numbers, and a superscript "o" after a number is the ordinal sign it stands for. The
    amendment marks of a consolidated act and the footnotes are left out. The ``div`` of an article or of a recital is opened by a
    line such as "\\x00art 8-A" or "\\x00rct 26" and closed by END_DIV."""
    BLOCKS = {"p", "div", "li", "br", "table", "h1", "h2", "h3", "h4", "h5", "ul", "ol"}
    HIDDEN = {"script", "style", "head"}
    # the classes of a paragraph that is no text of an article: an amendment mark or a footnote
    DROPPED = {"modref", "arrow", "footnote", "oj-note"}
    UNIT = re.compile(r"(art|rct)_(\d+)([a-z]*)")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[list[str]] = [[]]
        self.tags: list[str] = []
        self.spans: list[bool] = []     # which open spans are superscripts
        self.hidden = self.rows = 0
        self.divs: list[bool] = []      # which open divs are an article or a recital
        self.units = 0                  # how many of them are open: one, as a unit is not marked inside another
        self.mark: list = []            # the tag of an open amendment mark, and how many of that tag are open

    def handle_starttag(self, tag, attrs):
        if self.mark:
            self.mark[1] += tag == self.mark[0]
            return
        if self.DROPPED & set((dict(attrs).get("class") or "").split()):
            self.mark = [tag, 1]
            return
        if "title-annex-1" in (dict(attrs).get("class") or ""):
            self.lines += [[END_DIV], []]       # an annex or a declaration under the act, in a page with no marks
        if tag == "div":
            unit = self.UNIT.fullmatch(dict(attrs).get("id") or "")
            self.divs.append(bool(unit) and not self.units)
            if self.divs[-1]:
                self.units += 1
                key = unit[2] + (f"-{unit[3].upper()}" if unit[3] else "")
                self.lines += [[f"\x00{unit[1]} {key}"], []]
        if tag == "span":
            self.spans.append("super" in (dict(attrs).get("class") or ""))
        elif tag in self.HIDDEN:
            self.hidden += 1
        elif tag == "tr":
            self.rows += 1
            self.lines.append([])
        elif tag in self.BLOCKS and not self.rows:
            self.lines.append([])
        elif tag in self.BLOCKS or tag == "td":
            self.lines[-1].append(" ")

    def handle_endtag(self, tag):
        if self.mark:
            self.mark[1] -= tag == self.mark[0]
            if not self.mark[1]:
                self.mark = []
            return
        if tag == "div" and self.divs and self.divs.pop():
            self.units -= 1
            self.lines += [[END_DIV], []]
        if tag == "span" and self.spans:
            self.spans.pop()
        elif tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag == "tr":
            self.rows = max(0, self.rows - 1)
            self.lines.append([])
        elif tag in self.BLOCKS and not self.rows:
            self.lines.append([])

    def handle_data(self, data):
        if not self.hidden and not self.mark:
            self.lines[-1].append("º" if data == "o" and self.spans and self.spans[-1] else data)


# the number or letter of a point, which a layout can put apart from its text
MARKER = re.compile(r"(?:\d+(?:-[A-Z])?\.|\(?(?:\d+|[a-z]{1,4})\)|—)")


def lines(page: str, parser: _Lines | None = None) -> list[str]:
    """The lines of text of an HTML page, without the marks that a consolidated act puts around its amendments."""
    parser = parser or _Lines()
    parser.feed(page)
    parser.close()
    out = (" ".join(re.sub(r"[▼►]\s*(?:[MBC]\d*\b)?|◄", " ", "".join(line)).split()) for line in parser.lines)
    joined: list[str] = []
    for line in filter(None, out):
        if joined and MARKER.fullmatch(joined[-1]) and not line.startswith("\x00"):
            joined[-1] += f" {line}"
        else:
            joined.append(line)
    return joined


def asks(pattern: re.Pattern, question: str) -> bool:
    """True when ``pattern`` is in the question, without case and accents."""
    return bool(pattern.search(fold(question)))


# the names of countries as questions give them, without accents, and as Safety Gate writes them
COUNTRIES = {
    "portugal": "Portugal", "espanha": "Espanha", "franca": "França", "italia": "Itália", "alemanha": "Alemanha",
    "paises baixos": "Países Baixos", "holanda": "Países Baixos", "belgica": "Bélgica", "polonia": "Polónia",
    "suecia": "Suécia", "austria": "Áustria", "dinamarca": "Dinamarca", "finlandia": "Finlândia", "irlanda": "Irlanda",
    "grecia": "Grécia", "chipre": "Chipre", "malta": "Malta", "luxemburgo": "Luxemburgo", "chequia": "Chéquia",
    "eslovaquia": "Eslováquia", "eslovenia": "Eslovénia", "hungria": "Hungria", "romenia": "Romênia",
    "bulgaria": "Bulgária", "croacia": "Croácia", "estonia": "Estónia", "letonia": "Letónia", "lituania": "Lituânia",
    "noruega": "Noruega", "suica": "Suíça", "china": "República Popular da China", "turquia": "Turquia",
    "reino unido": "Reino Unido", "estados unidos": "Estados Unidos", "brasil": "Brasil", "india": "Índia",
}


def leftover(question: str, filler: re.Pattern) -> list[str]:
    """The words of the question, without case and accents, that ``filler`` does not account for. Each of them
    narrows the question, so a source that cannot honour it answers nothing."""
    return [w for w in re.findall(r"\w+", fold(question)) if not filler.fullmatch(w)]


# the Portuguese words that ask and join, which narrow no question
ASKING = (r"[aoe]|as|os|um|uma|uns|umas|de|do|da|dos|das|d|em|no|na|nos|nas|num|numa|por|pelo|pela|pelos|pelas|para|"
          r"com|sobre|ao|aos|que|qual|quais|quem|como|onde|quando|quanto|quantos|quantas|ha|existem|existe|sao|foi|foram|"
          r"ser|sido|esta|estao|tem|teve|tiveram|ja|me|se|sua|seu|suas|seus|este|estes|estas|ou")
