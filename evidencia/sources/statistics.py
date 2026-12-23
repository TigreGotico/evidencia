"""The shape of a statistics source: indicators as data, one request, rows of value, unit, period and geography.
A source answers only when it reads every word of the question; a word it does not read narrows what is asked."""
from __future__ import annotations

import itertools
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import NamedTuple

import requests

from evidencia.sources.base import LISBON, Document, RemoteSource
from evidencia.sources.errors import Refused
from evidencia.sources.http import decode_json
from evidencia.sources.text import fold


MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")
FOLDED_MONTHS = [fold(month) for month in MONTHS]
ORDINALS = ("primeiro", "segundo", "terceiro", "quarto")
RANK = {"A": 0, "Q": 1, "M": 2}     # annual, quarterly, monthly
MOST_PERIODS = 12                   # the longest list or range of periods that is read
MOST_WAIT = 10.0                    # seconds a request waits for its turn before it is refused
PAUSE_429, MOST_PAUSE = 60.0, 3600.0        # seconds after a 429 without, and at most with, a Retry-After
YEAR = r"(?:1[89]\d\d|20\d\d)"
MONTH = "|".join(FOLDED_MONTHS)
# one period. A year, a month or a quarter; "3T" and "T3" only with a year, since "T2" is also a flat
PERIOD = re.compile(
    rf"\b(?:(?P<quarter>[1-4]) ?\.? ?[ºo°]? ?trimestre(?: (?:de )?(?P<quarter_year>{YEAR}))?"
    rf"|(?P<ordinal>{'|'.join(ORDINALS)}) trimestre(?: (?:de )?(?P<ordinal_year>{YEAR}))?"
    rf"|(?P<t>[1-4])t ?(?:de )?(?P<t_year>{YEAR})|[tq](?P<q>[1-4]) (?:de )?(?P<q_year>{YEAR})"
    rf"|(?P<number>0?[1-9]|1[0-2])/(?P<number_year>{YEAR})|(?P<iso_year>{YEAR})-(?P<iso>0[1-9]|1[0-2])(?![-\d])"
    rf"|(?P<month>{MONTH})(?: (?:de )?(?P<month_year>{YEAR}))?"
    rf"|(?P<relative>(?:ano|mes|trimestre) passado|(?:este|neste|ultimo) (?:ano|mes)|ultimo trimestre)"
    rf"|(?P<year>{YEAR}))\b")
# words that show a number is a quantity and no year
QUANTITY = re.compile(r"\s*(?:€|%|(?:euros?|habitantes|desempregados|pessoas|dolares|libras)\b)")
# a question about what a thing is, or how it works, asks for no figure
DEFINITION = re.compile(r"\b(?:(?:o que|que) (?:e|sao|significa)|significa\w*|explic\w+|defini\w+)\b")
# polite and neutral phrases
PHRASES = (r"^\W*(?:ola|bom dia|boa tarde|boa noite)\b(?:,? \w+)?[.,!:]",
           r"\b(?:muito )?obrigad[oa](?: pela (?:ajuda|atencao|resposta))?\b",
           r"\b(?:por favor|se faz favor|em media|hoje em dia|bom dia|boa tarde|boa noite)\b",
           r"\b(?:segundo|diz) (?:o |a )?"
           r"(?:ine|instituto nacional de estatistica|banco de portugal|bce|eurostat|ren)\b")
# words that narrow nothing
FILLER = frozenset("""
a ao aos as à às com da das de do dos d e em na nas no nos num numa o os ou para pela pelo por que se um uma face
qual quais quanto quanta quantos quantas como sao foi foram era eram esta estao estava tem tinha ha havia houve vale
valem valia custa custam custou fica anda vive vivem moram reside residem nasceram morreram veio vieram visitaram
registou registada registado atingiu
valor valores numero atual atuais atualmente agora neste nesta momento atualidade mais recente recentes ultimo
ultima dado dados disponivel disponiveis taxa indice nivel
portugal portugues portuguesa portugueses pais nacional
me diga diz dizer sabe sabes saber queria gostaria pode podes podia favor sff ola
""".split()) - {"mais"}


class Indicator(NamedTuple):
    key: str                # the code of the series at its source
    name: str
    words: str              # a regex of the folded words of a question that ask for it
    unit: str
    frequency: str = "A"
    params: tuple = ()      # the other request parameters that select the series
    also: str = ""          # a regex of the folded words that narrow to what the series already is


class Row(NamedTuple):
    value: str              # the digits the service gave
    unit: str
    period: str
    geography: str


class Period(NamedTuple):
    kind: str                           # "A", "Q" or "M"
    items: tuple[tuple[int, int], ...]  # (year, quarter or month); 0 for a year
    listed: bool = False                # the question names a list or a range

    def names(self) -> list[str]:
        return [label(self.kind, year, number) for year, number in self.items]


class Asked(NamedTuple):
    rest: str                   # the question, folded, without the words already read
    question: str               # the question as written, with the same positions
    period: Period | None = None
    day: date | None = None
    places: tuple = ("PT",)


def label(frequency: str, year: int, number: int) -> str:
    if frequency == "A":
        return str(year)
    return f"{number}.º trimestre de {year}" if frequency == "Q" else f"{MONTHS[number - 1]} de {year}"


def blank(text: str, *patterns: str) -> str:
    """``text`` with each match of the patterns made blank, so that the positions stay."""
    for pattern in filter(None, patterns):
        text = re.sub(pattern, lambda m: " " * len(m[0]), text)
    return text


def read_period(rest: str, today: date) -> tuple[Period | None, str]:
    """The period that ``rest`` names, and ``rest`` without it. A period that cannot be read stays in ``rest``."""
    atoms = []
    for m in PERIOD.finditer(rest):
        g, before = m.groupdict(), rest[:m.start()]
        linked = re.search(r"(?:\bem|\bde|\bano|\be|\ba|\bentre|\bpara|,)\s*$", before)
        if g["year"]:
            only = len(re.findall(r"\d+", rest)) == 1
            if QUANTITY.match(rest, m.end()) or not (linked or only):
                continue
            atoms.append((m, "A", int(g["year"]), 0))
        elif g["month"]:
            if not (linked or g["month_year"]):
                continue    # "Marco" is also a person
            atoms.append((m, "M", g["month_year"] and int(g["month_year"]), FOLDED_MONTHS.index(g["month"]) + 1))
        elif g["number"] or g["iso"]:
            atoms.append((m, "M", int(g["number_year"] or g["iso_year"]), int(g["number"] or g["iso"])))
        elif relative := g["relative"]:
            unit, past = relative.split()[-1] if "passado" not in relative else relative.split()[0], \
                "este" not in relative
            if unit == "ano":
                atoms.append((m, "A", today.year - past, 0))
            else:
                size = 1 if unit == "mes" else 3
                index = today.year * 12 + today.month - 1 - past * size
                year, month = divmod(index, 12)
                atoms.append((m, "M" if unit == "mes" else "Q", year, month // size + 1))
        else:
            number = g["quarter"] or g["t"] or g["q"]
            number = int(number) if number else ORDINALS.index(g["ordinal"]) + 1
            year = g["quarter_year"] or g["ordinal_year"] or g["t_year"] or g["q_year"]
            atoms.append((m, "Q", year and int(year), number))
    if not atoms or len({kind for _, kind, _, _ in atoms}) > 1:
        return None, rest
    kind = atoms[0][1]
    items, following = [], None
    for _, _, year, number in reversed(atoms):
        year = year or following
        following = year
        items.insert(0, (year or today.year - (kind == "M" and number > today.month), number))
    first = atoms[0][0]
    gap = rest[first.end():atoms[1][0].start()].strip() if len(atoms) > 1 else ""
    between = re.search(r"\bentre(?: em)?\s*$", rest[:first.start()])
    if (between and gap in ("e", "e em")) or gap in ("a", "ate"):
        if len(atoms) != 2:
            return None, rest
        size = {"A": 1, "Q": 4, "M": 12}[kind]
        low, high = (year * size + max(number - 1, 0) for year, number in items)
        if high <= low:
            return None, rest
        items = [(i // size, 0 if kind == "A" else i % size + 1) for i in range(low, high + 1)]
        rest = blank(rest, r"\bentre\b") if between else rest
        rest = rest[:first.end()] + blank(rest[first.end():atoms[1][0].start()], r"\w+") + rest[atoms[1][0].start():]
    if len(items) > MOST_PERIODS:
        return None, rest
    for m, *_ in atoms:
        rest = rest[:m.start()] + " " * len(m[0]) + rest[m.end():]
    return Period(kind, tuple(items), len(atoms) > 1), rest


def asked_day(rest: str, today: date) -> tuple[date | None, str]:
    """The day that ``rest`` names, and ``rest`` without it: hoje, ontem, anteontem, 2026-12-22, 22/12/2026 or
    22 de dezembro (de 2026)."""
    for word, ago in (("anteontem", 2), ("ontem", 1), ("hoje", 0)):
        if re.search(rf"\b{word}\b", rest):
            return today - timedelta(ago), blank(rest, rf"\b{word}\b")
    for pattern, order in ((r"(\d{4})-(\d\d)-(\d\d)", (1, 2, 3)), (r"(\d{1,2})/(\d{1,2})/(\d{4})", (3, 2, 1)),
                           (rf"(\d{{1,2}}) de ({MONTH})(?: de (\d{{4}}))?", (3, 2, 1))):
        if not (found := re.search(rf"\b(?:(?:no )?dia )?{pattern}\b", rest)):
            continue
        year, month, day = (found[i] for i in order)
        month = FOLDED_MONTHS.index(month) + 1 if month in FOLDED_MONTHS else int(month)
        year = int(year or today.year - ((month, int(day)) > (today.month, today.day)))
        try:
            when = date(year, month, int(day))
        except ValueError:
            return None, rest   # no such day, such as 31 de abril
        return when, rest[:found.start()] + " " * len(found[0]) + rest[found.end():]
    return None, rest


def periods(frequency: str, period: Period) -> list[tuple[int, int]]:
    """The (year, quarter or month) periods of a series that make up the asked ones. A series has none for a period
    finer than its own."""
    if RANK[frequency] < RANK[period.kind]:
        return []
    found = []
    for year, number in period.items:
        if frequency == "A":
            numbers = [0]
        elif period.kind == frequency:
            numbers = [number]
        elif frequency == "Q":
            numbers = range(1, 5)
        else:
            numbers = range(3 * number - 2, 3 * number + 1) if period.kind == "Q" else range(1, 13)
        found += [(year, n) for n in numbers]
    return found


def number_text(value) -> str:
    """The digits of a number with a decimal comma. Anything else is a changed reply."""
    if isinstance(value, bool) or not re.fullmatch(r"-?\d+(?:\.\d+)?", str(value)):
        raise ValueError(f"the reply has no number: {value!a:.40}")
    return str(value).replace(".", ",")


FLAGS = {"p": "valor provisório", "e": "valor estimado", "b": "quebra de série", "d": "definição diferente",
         "u": "fiabilidade reduzida", "f": "previsão", "s": "estimativa do Eurostat"}


def flag_note(flag: str, meanings: dict[str, str] = FLAGS) -> str:
    """What the flag of a value says, letter by letter; a flag that is not known is quoted as it came."""
    letters = flag.lower()
    if not set(letters) <= meanings.keys():
        return f'sinalizador "{flag}"'
    return ", ".join(filter(None, (meanings[c] for c in letters)))


def observations(data: dict) -> list[tuple[dict[str, str], object, str]]:
    """The values of a JSON-stat reply: the category of each dimension, the value, and its flag."""
    codes = []
    for dimension in data["id"]:
        index = data["dimension"][dimension]["category"]["index"]
        codes.append(index if isinstance(index, list) else sorted(index, key=index.get))
    if [len(c) for c in codes] != data["size"]:
        raise ValueError(f"JSON-stat sizes {data['size']} do not match the categories")
    values, status = data["value"], data.get("status") or {}
    found = []
    for i, combination in enumerate(itertools.product(*codes)):
        value = values.get(str(i)) if isinstance(values, dict) else values[i]
        if value is not None:
            flag = status.get(str(i)) if isinstance(status, dict) else status[i]
            found.append((dict(zip(data["id"], combination)), value, flag or ""))
    return found


class Statistics(RemoteSource):
    """A source of figures. It answers only a question whose every word it reads."""
    indicators: tuple[Indicator, ...] = ()
    context = ""                # a regex the folded question must also match
    filler: frozenset = frozenset()     # words that narrow nothing at this source
    pool = 4                    # indicators answered per question
    interval = 0.0              # seconds between two requests to the service
    today = staticmethod(lambda: datetime.now(LISBON).date())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._turn = threading.Lock()
        self._next = self._blocked = 0.0

    def get(self, url: str, **params) -> bytes:
        """A GET no sooner than ``interval`` after the one before, and none while the service says to wait."""
        with self._turn:
            now = time.monotonic()
            if self._blocked > now:
                raise Refused(f"{self.name}: the service asks to wait {round(self._blocked - now)} s")
            turn = max(now, self._next)
            if turn - now > MOST_WAIT:
                raise Refused(f"{self.name}: o serviço está ocupado")
            self._next = turn + self.interval
        if turn > now:
            time.sleep(turn - now)
        try:
            return super().get(url, **params)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 429:
                self._blocked = time.monotonic() + self.pause(e.response.headers.get("Retry-After"))
            raise

    @staticmethod
    def pause(after: str | None) -> float:
        """The seconds that a Retry-After header asks for: a whole number or an HTTP date."""
        after = (after or "").strip()
        if re.fullmatch(r"\d+", after):
            return min(float(after), MOST_PAUSE)
        try:
            return min(max(parsedate_to_datetime(after).timestamp() - time.time(), 0.0), MOST_PAUSE)
        except (TypeError, ValueError):
            return PAUSE_429

    def fetch(self, question: str) -> list[Document]:
        question = unicodedata.normalize("NFC", question)
        asked = fold(question)
        if DEFINITION.search(asked) or not re.search(self.context, asked):
            return []
        found = [i for i in self.indicators if re.search(rf"\b(?:{i.words})\b", asked)]
        rest = blank(asked, *(rf"\b(?:{i.words})\b" for i in found), *PHRASES)
        docs = []
        for indicator in found[:self.pool]:
            read = self.read(indicator, Asked(blank(rest, indicator.also and rf"\b(?:{indicator.also})\b"), question))
            if read and set(re.findall(r"\w+", read.rest)) <= FILLER | self.filler:
                docs += self.figures(indicator, read)
        return docs

    def read(self, indicator: Indicator, asked: Asked) -> Asked | None:
        """``asked`` with the places and the period that the source reads in the question."""
        period, rest = read_period(asked.rest, self.today())
        return asked._replace(rest=rest, period=period)

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        raise NotImplementedError

    def exact(self, url: str, **params):
        """The JSON at ``url``, with each decimal number as the text the service wrote."""
        return decode_json(self.get(url, **params), parse_float=str)

    def document(self, indicator: Indicator, rows: list[Row], url: str, key: str = "", note: str = "") -> Document:
        text = " ".join(f"{indicator.name}, {r.geography}, {r.period}: {r.value} {r.unit}." for r in rows)
        places = ", ".join(dict.fromkeys(r.geography for r in rows))
        return Document(f"{indicator.key}-{key}", f"{indicator.name}, {places}" if places else indicator.name, url,
                        f"{text} {note}".strip())

    def passages(self, indicator: Indicator, asked: Asked, rows: list[Row], url: str,
                 notes: list[str]) -> list[Document]:
        """One passage of the rows, or one for each period when the question lists periods."""
        if rows and asked.period and asked.period.kind == "A" and \
                max(year for year, _ in asked.period.items) >= self.today().year:
            notes = notes + ["Valor provisório, ano incompleto."]
        key = "-".join(asked.period.names()) if asked.period else ""
        groups = [[r for r in rows if r.period == period] for period in dict.fromkeys(r.period for r in rows)]
        if not (asked.period and asked.period.listed and len(groups) > 1):
            return [self.document(indicator, rows, url, key, " ".join(notes))] if rows or notes else []
        docs = [self.document(indicator, group, url, f"{key}-{group[0].period}",
                              " ".join(n for n in notes if group[0].period in n or "ano incompleto" in n))
                for group in groups]
        rest = [n for n in notes if "não tem dados" in n]
        return docs + ([self.document(indicator, [], url, f"{key}-", " ".join(rest))] if rest else [])
