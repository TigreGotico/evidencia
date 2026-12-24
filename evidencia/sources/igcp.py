"""IGCP: the interest rates of the Treasury savings products on sale, read from its pages."""
from __future__ import annotations

import re
from html import unescape

from evidencia.sources.base import Document
from evidencia.sources.refresh import refreshed
from evidencia.sources.statistics import MONTHS, Asked, Indicator, Row, Statistics, blank, read_period
from evidencia.sources.text import fold


PRODUCTS = "/pt/aforristas/produtos-de-aforro"
SERIES = r"\bserie [a-z0-9]+\b"
INDICATORS = (
    Indicator("certificados-de-aforro", "Certificados de Aforro", r"certificados? de aforro",
              "% (taxa de juro bruta para novas subscrições)"),
    Indicator("certificados-do-tesouro", "Certificados do Tesouro", r"certificados? do tesouro",
              "% (taxa de juro fixa)"),
)


class Igcp(Statistics):
    """The rate of the series of Certificados de Aforro and Certificados do Tesouro that can be subscribed."""
    name = "igcp"
    title = "IGCP - Agência de Gestão da Tesouraria e da Dívida Pública"
    homepage = "https://www.igcp.pt"
    licence = "IGCP; no open licence stated"
    commercial = False
    description = "Interest rates of the Certificados de Aforro and Certificados do Tesouro on sale."
    cache_ttl = lists_ttl = 3600.0
    keep_stale = False
    max_bytes = 200_000
    interval = 1.0
    indicators = INDICATORS
    filler = frozenset("juro juros rende rendem rendimento rentabilidade bruta novas subscricoes igcp".split())

    def page(self, path: str) -> str:
        return self.get(f"{self.homepage}{path}").decode("utf-8")

    @staticmethod
    def text(page: str) -> str:
        """The text of a page, in time that grows with its length."""
        return " ".join(unescape(re.sub(r"<[^<>]*>", " ", page)).split())

    @staticmethod
    def find(pattern: str, text: str) -> re.Match:
        if found := re.search(pattern, text):
            return found
        raise ValueError(f"the page has no match for {pattern}")

    @refreshed
    def aforro(self) -> tuple[str, list[Row], str]:
        """The series on sale, its rate and a note; no rate when the page marks the series as closed."""
        text = self.text(self.page(f"{PRODUCTS}/certificados-de-aforro"))
        series, month, year, rate = self.find(
            r"taxa de juro bruta para novas subscrições de Certificados de Aforro, (Série \w+), em (\w+) de (\d{4}) "
            r"foi fixada em (\d+(?:,\d+)?) ?%", text).groups()
        if re.search(rf"{series} \((?:suspensa|encerrada)\)", text):
            return series, [], ""
        return series, [Row(rate, INDICATORS[0].unit, f"{month} de {year}", series)], ""

    @refreshed
    def tesouro(self) -> tuple[str, list[Row], str]:
        # the page of the products links the sheet of the series on sale first
        index = self.page(f"{PRODUCTS}/certificados-do-tesouro")
        sheet, number = self.find(r'href="(/pt/ficha-tecnica-certificados-do-tesouro-serie-(\d+)[^"]*)"',
                                  index).groups()
        series = f"«série {number}»"
        listed = self.find(rf"(?i)certificados do tesouro « ?série {number} ?»"
                           r".*?(?=certificados do tesouro poupança|$)",
                           self.text(index))[0]
        if re.search(r"(?i)suspens|encerrad", listed):
            return series, [], ""
        text = self.text(self.page(sheet))
        updated = self.find(r"Informação atualizada em (\d{1,2} \w+ \d{4})", text)[1]
        found = re.findall(r"\b(\d{1,2})\.º ano - (\d+(?:,\d+)?) ?%", text)
        # one table: the years run from 1 without a gap or a repeat
        if not found or [int(year) for year, _ in found] != list(range(1, len(found) + 1)):
            raise ValueError(f"{sheet} holds no one table of rates")
        rows = [Row(rate, INDICATORS[1].unit, f"{year}.º ano", series) for year, rate in found]
        return series, rows, f"Ficha técnica atualizada em {updated}."

    def read(self, indicator: Indicator, asked: Asked) -> Asked | None:
        named = re.search(SERIES, asked.rest)
        period, rest = read_period(blank(asked.rest, SERIES), self.today())
        return asked._replace(rest=rest, period=period, places=(named[0] if named else "",))

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        series, rows, note = self.aforro if indicator.key == "certificados-de-aforro" else self.tesouro
        # another series than the one on sale is not read
        if not rows or asked.places[0] and asked.places[0] != fold(series).strip("«»"):
            return []
        url = f"{self.homepage}{PRODUCTS}/{indicator.key}"
        if period := asked.period:
            current = [fold(f"{month} de {self.today().year}") for month in MONTHS][self.today().month - 1]
            if period.kind != "M" or [fold(name) for name in period.names()] != [current]:
                return [self.document(indicator, [], url, "-".join(period.names()),
                                      f"Esta fonte lê só a taxa em vigor dos {indicator.name}; não tem dados para "
                                      f"{' e '.join(period.names())}.")]
        return [self.document(indicator, rows, url, note=note)]
