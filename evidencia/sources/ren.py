"""REN DataHub: the daily and monthly electricity balance of mainland Portugal."""
from __future__ import annotations

import re
from datetime import date

import requests

from evidencia.sources.base import Document
from evidencia.sources.refresh import Refreshed
from evidencia.sources.statistics import (Asked, Indicator, Row, Statistics, asked_day, label, number_text,
                                          read_period)
from evidencia.sources.text import fold


def balance(key: str, name: str, words: str) -> Indicator:
    return Indicator(key, name, words, "GWh", "M")


ELECTRIC = r"(?:eletricidade|energia eletrica)"
INDICATORS = (
    balance("PRODUCAO_RENOVAVEL", "Eletricidade de fontes renováveis produzida",
            r"(?:(?:a partir )?de )?(?:fontes )?renovave(?:l|is)"),
    balance("PRODUCAO_TOTAL", "Produção total de eletricidade",
            rf"(?:(?:a partir )?de )?(?:fontes )?renovave(?:l|is)|producao (?:total )?de {ELECTRIC}|"
            rf"{ELECTRIC} (?:foi |se )?(?:produzida|produziu)|(?:produziu|produzida) (?:de )?{ELECTRIC}"),
    balance("CONSUMO", "Consumo de eletricidade",
            rf"consumo de {ELECTRIC}|{ELECTRIC} (?:foi |se )?(?:consumida|consumiu)|"
            rf"(?:consumiu|consumimos) de {ELECTRIC}"),
    balance("EOLICA", "Produção eólica", r"(?:(?:energia|producao) )?eolicas?"),
    balance("SOLAR", "Produção solar", r"(?:energia|producao|eletricidade) (?:solar|fotovoltaica)"),
    balance("HIDRICA", "Produção hídrica",
            r"(?:(?:energia|producao) )?(?:hidricas?|hidroeletricas?)|energia das barragens"),
    balance("GAS_NATURAL", "Produção de eletricidade a gás natural", r"(?:(?:a|de) )?gas natural"),
    balance("SALDO_IMPORTADOR", "Saldo importador de eletricidade",
            rf"importacao de {ELECTRIC}|saldo importador(?: de {ELECTRIC})?|(?:importou|importada) (?:de )?{ELECTRIC}|"
            rf"{ELECTRIC} (?:foi )?importada"),
)


class Ren(Statistics):
    """Electricity produced, consumed and imported in a day or a month, as REN gives it."""
    name = "ren"
    title = "REN DataHub"
    homepage = "https://datahub.ren.pt"
    licence = "REN terms of use; they forbid extracting a substantial part of the contents"
    commercial = False
    description = "Electricity production by source, renewables, consumption and imports, per day or per month."
    api = "https://servicebus.ren.pt/datahubapi/electricity"
    cache_ttl = lists_ttl = 3600.0
    keep_stale = False
    pool = 5
    indicators = INDICATORS
    filler = frozenset("eletricidade energia eletrica rede producao produziu produzida foi fontes gwh quanta ren "
                       "continental continente".split())

    def fetch(self, question: str) -> list[Document]:
        # "gás natural" alone is not about electricity
        return super().fetch(question) if re.search(r"eletric|renovave|solar|eolic|hidric|barragens|importador",
                                                    fold(question)) else []

    def read(self, indicator: Indicator, asked: Asked) -> Asked | None:
        day, rest = asked_day(asked.rest, self.today())
        period, rest = read_period(rest, self.today())
        if period and (day or period.kind != "M"):
            return None
        return asked._replace(rest=rest, day=day, period=period)

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        today = self.today()
        if asked.period:
            return [self.balance(indicator, "Monthly", {"year": year, "month": f"{month:02}"},
                                 label("M", year, month), "monthly_Accumulation",
                                 f"{self.homepage}/pt/eletricidade/balanco-mensal/?year={year}&month={month:02}",
                                 "Mês incompleto." if (year, month) == (today.year, today.month) else "")
                    for year, month in asked.period.items]
        day = asked.day or date.fromordinal(today.toordinal() - 1)      # the balance of a day is out the day after
        return [self.balance(indicator, "Daily", {"date": day.isoformat()}, day.isoformat(), "daily_Accumulation",
                             f"{self.homepage}/pt/eletricidade/balanco-diario/?date={day.isoformat()}")]

    def balance(self, indicator: Indicator, path: str, params: dict, when: str, key: str, url: str,
                note: str = "") -> Document:
        def read(source):
            return source.exact(f"{source.api}/ElectricityConsumptionSupply{path}", culture="pt-PT", **params)
        try:
            # one reply holds every indicator of the day or month
            reply = self._lists.setdefault(when, Refreshed()).get(self, when, read)
        except requests.HTTPError as e:
            if e.response is None or e.response.status_code != 404:
                raise
            return self.document(indicator, [], url, when, f"A REN não tem o balanço de {when}.")
        value = {line["type"]: line[key] for line in reply}[indicator.key]
        return self.document(indicator, [Row(number_text(value), indicator.unit, when, "Portugal continental")], url,
                             when, note)
