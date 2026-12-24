"""ECB: euro reference exchange rates."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from evidencia.sources.base import Document
from evidencia.sources.refresh import refreshed
from evidencia.sources.statistics import (Asked, Indicator, Row, Statistics, asked_day, blank, number_text,
                                          read_period)
from evidencia.sources.text import fold


CUBE = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}Cube"


def currency(code: str, unit: str, words: str) -> Indicator:
    return Indicator(code, f"Câmbio do euro (EUR) em {unit} ({code})", words, f"{unit} ({code}) por 1 euro", "M")


INDICATORS = (
    currency("USD", "dólares dos Estados Unidos",
             r"dolar(?:es)?(?! (?:australian|canadian|neozeland|de hong|de singapura))|usd"),
    currency("GBP", "libras esterlinas", r"libras?|gbp"),
    currency("CHF", "francos suíços", r"francos? suicos?|chf"),
    currency("JPY", "ienes japoneses", r"ienes?|yen|jpy"),
    currency("BRL", "reais brasileiros", r"reais(?: brasileiros)?|real brasileiro|brl"),
    currency("CNY", "yuans chineses", r"yuan|yuans|renminbi|cny"),
    currency("SEK", "coroas suecas", r"coroas? suecas?|sek"),
    currency("NOK", "coroas norueguesas", r"coroas? norueguesas?|nok"),
    currency("DKK", "coroas dinamarquesas", r"coroas? dinamarquesas?|dkk"),
    currency("CZK", "coroas checas", r"coroas? checas?|czk"),
    currency("PLN", "zlótis polacos", r"zlotis?|zloty|pln"),
    currency("HUF", "forints húngaros", r"forints?|huf"),
    currency("RON", "leus romenos", r"leus? romenos?|ron"),
    currency("ISK", "coroas islandesas", r"coroas? islandesas?|isk"),
    currency("TRY", "liras turcas", r"liras? turcas?"),
    currency("AUD", "dólares australianos", r"dolar(?:es)? australianos?|aud"),
    currency("CAD", "dólares canadianos", r"dolar(?:es)? canadianos?|cad"),
    currency("NZD", "dólares neozelandeses", r"dolar(?:es)? neozelandeses?|nzd"),
    currency("HKD", "dólares de Hong Kong", r"dolar(?:es)? de hong kong|hkd"),
    currency("SGD", "dólares de Singapura", r"dolar(?:es)? de singapura|sgd"),
    currency("INR", "rupias indianas", r"rupias? indianas?|inr"),
    currency("ZAR", "rands sul-africanos", r"rands?|zar"),
)

# the words that can follow an amount
UNITS = r"dolar(?:es)?|libras?|francos?|ienes?|reais|yuans?|coroas?|zlotis?|forints?|leus?|liras?|rupias?|rands?"


class Ecb(Statistics):
    """The reference rates of the euro, for the latest day or a day of the last 90."""
    name = "ecb"
    title = "Banco Central Europeu - taxas de câmbio de referência"
    homepage = "https://www.ecb.europa.eu"
    licence = "ECB: free use with the ECB named as the source; documents that are sold must tell buyers it is free"
    description = "Euro reference exchange rates of the ECB, published on working days."
    api = "https://www.ecb.europa.eu/stats/eurofxref"
    url = "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html"
    cache_ttl = lists_ttl = 3600.0
    keep_stale = False
    interval = 5.0      # the Crawl-delay of www.ecb.europa.eu
    indicators = INDICATORS
    context = r"\b(?:euros?|eur|cambio|cotacao)\b"
    filler = frozenset("cambio cotacao euro euros eur taxa referencia bce banco central europeu contra converter "
                       "sao em".split())

    def rates(self, path: str) -> dict[str, dict[str, str]]:
        days = {day.get("time"): {r.get("currency"): r.get("rate") for r in day.findall(CUBE)}
                for day in ET.fromstring(self.get(f"{self.api}/{path}")).iter(CUBE) if day.get("time")}
        if not days:
            raise ValueError(f"{path} holds no day of rates")
        return days

    @refreshed
    def latest(self) -> dict[str, dict[str, str]]:
        return self.rates("eurofxref-daily.xml")

    @refreshed
    def history(self) -> dict[str, dict[str, str]]:
        return self.rates("eurofxref-hist-90d.xml")

    def fetch(self, question: str) -> list[Document]:
        docs = super().fetch(question)
        # two currencies and no euro ask for a rate between them, which the ECB does not give
        if len(docs) > 1 and not re.search(r"\b(?:euros?|eur)\b", fold(question)):
            return []
        return docs

    def read(self, indicator: Indicator, asked: Asked) -> Asked | None:
        day, rest = asked_day(asked.rest, self.today())
        period, rest = read_period(rest, self.today())
        rest = blank(rest, rf"\b\d+(?:[.,]\d+)?(?=\s*(?:euros?\b|eur\b|(?:{UNITS})\b))")     # an amount to convert
        return asked._replace(rest=rest, day=day, period=period)

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        today, day = self.today(), asked.day
        note = "Taxa de referência do BCE."
        if day and day != today:
            days, when = self.history, day.isoformat()
        elif not day and asked.period:
            days, when = {}, "um mês, um trimestre ou um ano"
        else:
            days, when = self.latest, max(self.latest)
            if day and when != day.isoformat():
                note += f" O BCE não publicou em {day.isoformat()}; esta é a última taxa publicada."
        if rate := days.get(when, {}).get(indicator.key):
            return [self.document(indicator, [Row(number_text(rate), indicator.unit, when, "área do euro")], self.url,
                                  when, note)]
        return [self.document(indicator, [], self.url, when,
                              f"Não há taxa de referência do BCE de {indicator.key} para {when}: o BCE publica um "
                              "valor por dia útil, e esta fonte lê os últimos 90 dias.")]
