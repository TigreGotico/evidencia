"""Articles of the Portuguese codes, consolidated by the Diário da República, read from legalize-pt."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from evidencia.sources.base import Document
from evidencia.sources.errors import classify
from evidencia.sources.public import PublicSource, headed
from evidencia.sources.refresh import Refreshed
from evidencia.sources.text import FOREIGN, fold


DR = "https://diariodarepublica.pt/dr/legislacao-consolidada/"


@dataclass(frozen=True)
class Code:
    """A code, and what the Diário da República says about it, to check the file that is read."""
    name: str
    asked: str              # the ways a folded question names it
    path: str               # the file in the repository
    url: str                # the consolidated act, after DR
    last: int               # the number of its last article
    count: int              # how many articles the file holds
    later: tuple = ()       # numbers that the file gives twice, of which the later text is the official one
    leftover: tuple = ()    # numbers above the last article that the file is known to hold
    # (article, day, act): from that day the file does not hold the text in force, so the article is not given.
    # scripts/check_codes.py finds them
    withheld: tuple = ()


# "CC" and "CP" also name an identity card, a copy and the railway company: they need "do", or the article before
def short(letters: str) -> str:
    return rf"(?:(?<=\bdo )|(?<=\bno )|(?<=\d )|(?<=º )){letters}|{letters}(?=,? art)"


CODES = (
    Code("Constituição da República Portuguesa", r"constituicao(?: da republica(?: portuguesa)?| portuguesa)?|crp",
         "1976/DRE-1976-502635", "decreto-aprovacao-constituicao/1976-34520775", 296, 296, later=("296",),
         leftover=(297, 298, 299, 300)),
    Code("Código Civil", rf"codigo civil(?: portugues)?|{short('cc')}", "1966/DRE-1966-47344-477358",
         "decreto-lei/1966-34509075", 2334, 2382, later=("1422", "1846")),
    Code("Código Penal", rf"codigo penal(?: portugues)?|{short('cp')}", "1995/DRE-1995-48-185720",
         "decreto-lei/1995-34437675", 389, 432, later=("321",)),
    Code("Código do Trabalho", r"codigo d[eo] trabalho|codigo laboral", "2009/DRE-2009-7-602073",
         "lei/2009-34546475", 566, 601),
    Code("Código de Processo Civil", r"codigo d[eo] processo civil|cpc", "2013/DRE-2013-41-497406",
         "lei/2013-34580575", 1139, 1146,
         withheld=tuple((article, "2027-01-01", "Decreto-Lei n.º 233/2026")
                        for article in ("1083", "1112-a", "1113", "1117"))),
    Code("Código de Processo Penal", r"codigo d[eo] processo penal|cpp", "1987/DRE-1987-78-662562",
         "decreto-lei/1987-34570075", 524, 574),
    Code("Código das Sociedades Comerciais", r"codigo das sociedades comerciais|csc", "1986/DRE-1986-262-220107",
         "decreto-lei/1986-34443975", 546, 644,
         withheld=(("70-b", "2026-09-01", "Decreto-Lei n.º 171/2026"),)),
    Code("Código do Procedimento Administrativo", r"codigo d[eo] procedimento administrativo|cpa",
         "2015/DRE-2015-4-66041468", "decreto-lei/2015-105602322", 202, 203),
    Code("Código da Insolvência e da Recuperação de Empresas",
         r"codigo da insolvencia(?: e da recuperacao de empresas)?|cire", "2004/DRE-2004-53-538423",
         "decreto-lei/2004-34529075", 304, 328,
         withheld=(("164", "2027-06-09", "Decreto-Lei n.º 222/2026"),)),
    Code("Código do Registo Civil", r"codigo d[eo] registo civil", "1995/DRE-1995-131-521238",
         "decreto-lei/1995-34525275", 305, 348),
    Code("Código dos Contratos Públicos", r"codigo dos contratos publicos|ccp", "2008/DRE-2008-18-248178",
         "decreto-lei/2008-34455475", 476, 570,
         withheld=tuple((article, "2026-10-01", "Declaração de Retificação n.º 39-A/2026/1") for article in (
             "1-b 17 24 43 54-a 70 127-a 161-b 161-c 161-e 164 165-a 188 189 208 283 312 314-a 319-a 375 385 405 409"
             .split()))),
)

# words that ask for a law that is not the Portuguese one in force
OTHER = re.compile(rf"\b(?:{FOREIGN}|federal|europeia|antig[oa]|anterior|velh[oa])\b")

# Signs, right after the name of a code, that it is another law. They are read in the text with its accents, where
# the verb "dá" is not the "da" of "da Guatemala"
ABBREVIATION = re.compile(r"\s*\([a-zA-Z]{2,5}\)")
# "de Marte", "do Vaticano", "da função pública". Typed without the accent, "da" before a masculine word, a number or an
# article is the verb, as in "da direito": the preposition takes a feminine one
OF = re.compile(r"\s+d[eoa]s?\s+(?!(?:portugal|que|o|qual|quais|artigo|\d{4})\b)"
                r"(?!(?<=\bda )(?:\w*(?<![aã])os?|quantas|para|muita|um|uma)\b)\w")
# "cubano", "iraniana", "holandês", "brasileiro", "militar", "grego"
ADJECTIVE = re.compile(r"[\s,(]+(?!portugu[eê]s)(?:\w+(?:an[oa]s?|ense|ês|esa|eir[oa]s?)|militar|disciplinar|"
                       r"greg[oa]|belga|suec[oa]|suíç[oa]|russ[oa]|turc[oa]|polac[oa]|chec[oa]|croata|argentin[oa]|"
                       r"marroquin[oa]|chilen[oa]|israelita|alemão|saudita)\b")
IN_FORCE_ELSEWHERE = re.compile(r"\bem vigor (?:em|n[oa]s?) +(?!portugal\b)\w")
YEAR = re.compile(r"\bde (1[89]\d\d)\b")

# "13", "13.º", "13o", "152.º-B", "152-B" and "152.º B"
ORDINAL = r"(?:\.?[º°]|\.?o(?![a-z]))?"
NUMBER = rf"\d+{ORDINAL}(?:-[a-z]\b| (?-i:[A-Z])(?![\w.]))?"
NEXT = r"\s*(?:,(?:\s*e\b)?|\be\b|\ba\b)\s*"
ARTICLES = re.compile(rf"\b(?:artigos?|arts?(?:\.?[º°o](?![a-z]))?\.?)\s*({NUMBER}(?:{NEXT}{NUMBER})*)",
                      re.IGNORECASE)
ITEM = re.compile(rf"({NEXT})?(\d+){ORDINAL}(?:(?:-| (?=(?-i:[A-Z])(?![\w.])))([a-z])\b)?", re.IGNORECASE)
COMMIT = re.compile(r"(?s)Grit::Commit/([0-9a-f]{40})</id>.*?<updated>([\d-]{10})")
HEADING = re.compile(r"###### Artigo (\d+)(?:\.º)?(?:-([A-Z]+))?(?: — (.*))?$")
EDITOR_NOTE = re.compile(r"(?ms)^> <small>.*?</small>[ \t]*$")


def order(key: str) -> tuple[int, str]:
    number, _, letter = key.partition("-")
    return int(number), letter


def articles(markdown: str, later: tuple = ()) -> dict[str, tuple[str, list[str]]]:
    """The title and lines of each article of the code. The decree that approves a code numbers its own articles
    first, so the code is the longest run of articles that starts at article 1. A file can end with more articles
    of the decree, which continue its numbering. A number that the code still gives twice has no article, but for
    the numbers in ``later``."""
    runs: list[list] = [[]]
    lines: list[str] | None = None
    for line in EDITOR_NOTE.sub("", markdown).splitlines():
        if line.startswith("#"):
            lines = None
            if heading := HEADING.match(line):
                key = heading[1] + (f"-{heading[2].lower()}" if heading[2] else "")
                if key == "1":
                    runs.append([])
                lines = []
                runs[-1].append((key, heading[3] or "", lines))
        elif lines is not None and line.strip():
            lines.append(re.sub(r"\\(?=[^\w\s])", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line.strip())))
    at = max(range(len(runs)), key=lambda i: len(runs[i]))
    decree = runs[at - 1][-1][0] if at and runs[at - 1] else ""
    after = int(decree) + 1 if decree.isdigit() else 0    # the number the decree takes up again
    found: dict[str, list] = {}
    skipping = False
    for key, title, lines in runs[at]:
        skipping = key == str(after) and (skipping or key in found)
        if skipping:
            after += 1
            continue
        while lines and lines[-1].startswith("**") and lines[-1].endswith("**"):
            lines.pop()     # the signatures that close a diploma, which follow one of its articles
        found.setdefault(key, []).append((title, lines))
    return {key: texts[-1] for key, texts in found.items() if len(texts) == 1 or key in later}


def another_law(after: str, year: str) -> bool:
    """Whether the words ``after`` the name of a code, in lower case, make it another law than the one of ``year``."""
    if abbreviation := ABBREVIATION.match(after):
        after = after[abbreviation.end():]
    own = re.match(rf",? (?:de|em) {year}\b", after)
    if own:
        after = after[own.end():]
    elif re.match(r",? (?:de|em) \d{4}\b", after):
        return True
    return bool(OF.match(after) or ADJECTIVE.match(after) or IN_FORCE_ELSEWHERE.search(after)
                or any(found != year for found in YEAR.findall(after)))


class Legislacao(PublicSource):
    """An article of a code, by its number, in the version in force today.

    legalize-pt keeps one file for each act and one commit for each version, dated the day the version enters into
    force. The source reads the file at the last commit dated today or before, so a published amendment that is not
    in force yet does not show. The citation is the consolidated act on the Diário da República."""
    name = "legislacao"
    title = "Legislação consolidada"
    homepage = "https://diariodarepublica.pt/dr/legislacao-consolidada"
    licence = "texts of the Diário da República, free access (Decreto-Lei 83/2016), read from legalize-dev/legalize-pt"
    commercial = False
    description = "Artigos dos códigos e da Constituição, por número, no texto consolidado em vigor."
    pool = 10       # the articles given for one question
    max_bytes = 6_000_000
    history = "https://github.com/legalize-dev/legalize-pt/commits/main"     # the REST API allows 60 requests an hour
    raw = "https://raw.githubusercontent.com/legalize-dev/legalize-pt"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._parsed: dict[str, tuple] = {}     # path -> (commit, version, articles)
        self._refused: dict[str, str] = {}      # path -> the commit that did not pass the check

    def cache_key(self, question: str) -> str:
        return f"{self.today()} {super().cache_key(question)}"   # a version applies from 00:00 of its day

    def _history(self, path: str) -> tuple[date, list]:
        """The day the history was read, and its commits with the day each enters into force, newest first."""
        def read(_):
            entries = COMMIT.findall(self.get(f"{self.history}/{path}.atom").decode("utf-8"))
            if not entries:
                raise ValueError(f"{path}: no history")
            return self.today(), entries

        return self._lists.setdefault(path, Refreshed()).get(self, path, read)

    def _check(self, code: Code, text: str) -> tuple[date, dict]:
        front = dict(re.findall(r'(?m)^(\w+): "(.*)"$', text.split("\n---", 1)[0]))
        if front["surface"] != "cons" or front["consolidated_url"] != DR + code.url:
            raise ValueError(f"{code.path}: not the consolidated text of {code.name}")
        found = articles(text, code.later)
        above = {order(key)[0] for key in found if order(key)[0] > code.last} - set(code.leftover)
        if above:
            raise ValueError(f"{code.path}: articles above {code.last}: {sorted(above)}")
        found = {key: article for key, article in found.items() if order(key)[0] <= code.last}
        if len(found) < code.count * 0.98:
            raise ValueError(f"{code.path}: {len(found)} articles, {code.count} expected")
        return date.fromisoformat(front["last_updated"]), found

    def _code(self, code: Code) -> tuple:
        """The commit in force today, its date and articles, and the day the history was last read."""
        path = f"pt/{code.path}.md"
        checked, entries = self._history(path)
        today = self.today().isoformat()
        commit = next((sha for sha, day in entries if day <= today), None)
        if not commit:
            raise ValueError(f"{path}: no version in force in the history")
        held = self._parsed.get(path)
        if not held or held[0] != commit and self._refused.get(path) != commit:
            text = self.get(f"{self.raw}/{commit}/{path}").decode("utf-8")
            try:
                held = self._parsed[path] = (commit, *self._check(code, text))
            except (KeyError, ValueError) as e:
                if not held:
                    raise
                self._refused[path] = commit    # keep the version that passed, and show the fault in the health
                self._breaker.faulted(classify(self.name, e))
        return (*held, checked)

    def fetch(self, question: str) -> list[Document]:
        accented = unicodedata.normalize("NFC", question).lower()
        q = fold(accented)      # as long as ``accented``, so a place in one is the same place in the other
        codes = [(code, match.end()) for code in CODES if (match := re.search(rf"\b(?:{code.asked})\b", q))]
        plain = "".join(c for c in unicodedata.normalize("NFD", question) if not unicodedata.combining(c))
        asked = [ITEM.findall(group) for group in ARTICLES.findall(plain)]
        if len(codes) != 1 or not asked or OTHER.search(q):
            return []
        (code, end), = codes
        if another_law(accented[end:], code.path[:4]):
            return []
        commit, version, found, checked = self._code(code)
        today = self.today().isoformat()
        withheld = {key for key, day, _ in code.withheld if day <= today}
        found = {key: article for key, article in found.items() if key not in withheld}
        keys = sorted(found, key=order)
        wanted: dict[str, None] = {}
        for group in asked:
            last = None
            for separator, number, letter in group:
                key = number + (f"-{letter.lower()}" if letter else "")
                if separator.strip().lower() == "a" and last:
                    wanted.update(dict.fromkeys(k for k in keys if order(last) <= order(k) <= order(key)))
                elif key in found:
                    wanted[key] = None
                last = key
        stale = f" (verificado na fonte pela última vez em {checked:%d/%m/%Y})" \
            if (self.today() - checked).days > 2 else ""
        docs = []
        for key in list(wanted)[:self.pool]:
            title, lines = found[key]
            number, _, letter = key.partition("-")
            label = f"artigo {number}.º" + (f"-{letter.upper()}" if letter else "")
            heading = f"{code.name}, {label}, texto consolidado de {version:%d/%m/%Y}{stale}"
            docs.append(Document(f"{code.path}#{key}", f"{heading} (legalize-pt {commit[:10]})", DR + code.url,
                                 headed(heading, [title, *lines] if title else lines), "markdown"))
        return docs
