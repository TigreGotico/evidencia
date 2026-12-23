"""Eurostat: Portugal against the European Union and the euro area."""
from __future__ import annotations

import re

from evidencia.sources.base import Document
from evidencia.sources.statistics import (Asked, Indicator, Row, Statistics, flag_note, label, number_text,
                                          observations, periods)


AREAS = {"PT": "Portugal", "EU27_2020": "União Europeia (27 países)", "EA21": "área do euro (21 países)"}
UNION = r"\b(?:uniao europeia|europa|europeu|europeia|ue)\b"
EURO_AREA = r"\b(?:zona euro|zona do euro|area do euro)\b"
INDICATORS = (
    Indicator("une_rt_m", "Taxa de desemprego total, mensal, ajustada de sazonalidade",
              r"(?:taxa de )?desemprego|desempregados", "% da população ativa", "M",
              (("s_adj", "SA"), ("age", "TOTAL"), ("sex", "T"), ("unit", "PC_ACT")),
              r"total|mensal|ajustada de sazonalidade"),
    Indicator("prc_hicp_minr", "Inflação (IHPC, índice harmonizado, variação homóloga), total", r"inflacao|ihpc", "%",
              "M", (("coicop18", "TOTAL"), ("unit", "RCH_A")), r"harmonizada|ihpc|homologa|variacao|total"),
    Indicator("tec00114", "PIB per capita em paridades de poder de compra",
              r"pib per capita|produto interno bruto per capita|poder de compra", "(índice, União Europeia = 100)",
              also=r"em paridades(?: de poder de compra)?"),
    Indicator("sdg_17_40", "Dívida bruta das administrações públicas", r"divida publica", "% do PIB", "A",
              (("unit", "PC_GDP"),), r"bruta|(?:em )?(?:percentagem )?do pib|em percentagem"),
)


class Eurostat(Statistics):
    """A few figures for Portugal beside the same figures for the European Union or the euro area."""
    name = "eurostat"
    title = "Eurostat"
    homepage = "https://ec.europa.eu/eurostat"
    licence = "European Commission reuse policy, with Eurostat named as the source"
    description = ("Unemployment, inflation, GDP per head and public debt of Portugal beside those of the European "
                   "Union or the euro area.")
    api = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data"
    cache_ttl = 86_400.0
    indicators = INDICATORS
    context = rf"{UNION}|{EURO_AREA}"
    filler = frozenset("uniao europeia europa europeu ue zona euro area comparada comparado comparacao compara "
                       "media maior menor eurostat".split())

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        question = asked.question.lower()
        geo = ["PT"] + [code for code, words in (("EU27_2020", r"união europeia|europa|europeu|europeia|\bue\b"),
                                                  ("EA21", r"zona euro|zona do euro|área do euro"))
                        if re.search(words, question)]
        params = dict(indicator.params, geo=geo, lang="EN")     # the service has no Portuguese
        period, wanted = asked.period, []
        if period:
            wanted = [str(y) if indicator.frequency == "A" else f"{y}-{n:02}"
                      for y, n in periods(indicator.frequency, period)]
            params["time"] = wanted
        else:
            params["lastTimePeriod"] = 6    # the newest periods are often not published for every area
        found = []
        if not period or wanted:
            found = observations(self.exact(f"{self.api}/{indicator.key}", **params))
        if not period:
            latest = {at["geo"]: at["time"] for at, *_ in sorted(found, key=lambda f: f[0]["time"])}
            found = [f for f in found if f[0]["time"] == latest[f[0]["geo"]]]
        rows, notes = [], []
        for at, value, flag in sorted(found, key=lambda f: (f[0]["time"], f[0]["geo"] != "PT")):
            year, _, month = at["time"].partition("-")
            when = label(indicator.frequency, int(year), int(month or 0))
            rows.append(Row(number_text(value), indicator.unit, when, AREAS[at["geo"]]))
            if flag:
                notes.append(f"{AREAS[at['geo']]}, {when}: {flag_note(flag)}.")
        if not rows and period:
            notes = [f"O Eurostat não tem dados de {indicator.name} para {' e '.join(period.names())}."]
        return self.passages(indicator, asked, rows,
                             f"{self.homepage}/databrowser/view/{indicator.key}/default/table", notes)
