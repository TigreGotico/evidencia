"""E-REDES open data: scheduled interruptions and continuity of service of a municipality."""
from __future__ import annotations

from datetime import datetime

from evidencia.sources.base import LISBON, Document
from evidencia.sources.geo import Places
from evidencia.sources.refresh import refreshed
from evidencia.sources.statistics import (Asked, Indicator, Row, Statistics, asked_day, number_text, read_period)


CONTINUITY = "12-continuidade-de-servico-indicadores-gerais-de-continuidade-de-servico"
INTERRUPTIONS = "network-scheduling-work"
LISTED = 20         # interruptions quoted for one municipality
OUTAGE = r"(?:luz|eletricidade|energia)"
INDICATORS = (
    Indicator(INTERRUPTIONS, "Interrupções programadas pela E-REDES",
              rf"falta de {OUTAGE}|(?:vai |vao )?faltar (?:a )?{OUTAGE}|cortes? de {OUTAGE}|sem (?:luz|eletricidade)|"
              rf"interrup(?:cao|coes) programadas?|interrup(?:cao|coes) de {OUTAGE}", "",
              also=r"programad[oa]s?|previst[oa]s?"),
    Indicator("tiepi_mt_min", "TIEPI, tempo de interrupção equivalente da potência instalada em média tensão",
              r"tiepi|tempo de interrupcao|continuidade de servico", "minutos"),
    Indicator("saidi_bt_min", "SAIDI, duração média das interrupções por cliente em baixa tensão",
              r"saidi|duracao (?:media )?das interrupcoes|continuidade de servico", "minutos"),
    Indicator("saifi_bt_num", "SAIFI, número médio de interrupções por cliente em baixa tensão",
              r"saifi|(?:numero|quantas) (?:de )?interrupcoes|continuidade de servico", "interrupções"),
)


class ERedes(Statistics):
    """What the distributor of electricity of mainland Portugal publishes for one municipality."""
    name = "e-redes"
    title = "E-REDES Open Data"
    homepage = "https://e-redes.opendatasoft.com"
    licence = "CC BY 4.0, with E-REDES named as the source"
    description = ("Scheduled electricity interruptions and continuity of service (TIEPI, SAIDI, SAIFI) of a "
                   "municipality of mainland Portugal.")
    api = "https://e-redes.opendatasoft.com/api/explore/v2.1/catalog/datasets"
    cache_ttl = 3600.0
    interval = 1.0
    indicators = INDICATORS
    filler = frozenset("vai vao haver faltar eredes redes".split())
    now = staticmethod(lambda: datetime.now(LISBON))

    def records(self, dataset: str, **params) -> list[dict]:
        return self.exact(f"{self.api}/{dataset}/records", **params)["results"]

    @refreshed
    def municipalities(self) -> Places:
        found = self.records(CONTINUITY, select="concelho", group_by="concelho", limit=400)
        if not found:
            raise ValueError("the continuity dataset names no municipality")
        return Places([(record["concelho"], 5, record["concelho"]) for record in found])

    def read(self, indicator: Indicator, asked: Asked) -> Asked | None:
        places, rest = self.municipalities.find(asked.rest, asked.question)
        if not places or places == ("PT",):
            return None
        day, rest = asked_day(rest, self.today())
        period, rest = read_period(rest, self.today())
        # the list of interruptions is of what is to come; the figures of continuity are of whole years
        if indicator.key == INTERRUPTIONS and (period or day not in (None, self.today())) or \
                indicator.key != INTERRUPTIONS and day:
            return None
        return asked._replace(rest=rest, day=day, period=period, places=places)

    def figures(self, indicator: Indicator, asked: Asked) -> list[Document]:
        read = self.interruptions if indicator.key == INTERRUPTIONS else self.continuity
        return [doc for place in asked.places if place != "PT" for doc in read(indicator, place, asked)]

    def interruptions(self, indicator: Indicator, place: str, asked: Asked) -> list[Document]:
        now = self.now()

        def time(text: str) -> datetime:
            when = datetime.fromisoformat(text)
            return when if when.tzinfo else when.replace(tzinfo=LISBON)

        # the times are text, which the service cannot compare with a date
        found = [r for r in self.records(INTERRUPTIONS, where=f'municipality="{place}"',
                                         group_by="parish,startdatetime,enddatetime", order_by="startdatetime",
                                         limit=100)
                 if time(r["enddatetime"]) > now and (not asked.day or time(r["startdatetime"]).date() <= asked.day)]
        when = " para hoje" if asked.day else ""
        lines = [f"{indicator.name}, {r['parish']}, {place}: de {r['startdatetime']} a {r['enddatetime']}."
                 for r in found[:LISTED]] or [f"A E-REDES não lista interrupções programadas{when} para {place}."]
        if len(found) > LISTED:
            lines.append(f"Só constam aqui as primeiras {LISTED}.")
        lines.append("A lista não inclui avarias.")
        return [Document(f"{indicator.key}-{place}", f"{indicator.name}, {place}",
                         f"{self.homepage}/explore/dataset/{INTERRUPTIONS}/", " ".join(lines))]

    def continuity(self, indicator: Indicator, place: str, asked: Asked) -> list[Document]:
        where, limit, period = f'concelho="{place}" and zona_rqs="Concelho"', 1, asked.period
        if period and period.kind == "A":
            wanted = " or ".join(f'ano="{year}"' for year, _ in period.items)
            where, limit = f"{where} and ({wanted})", len(period.items)
        found = [] if period and period.kind != "A" else \
            self.records(CONTINUITY, where=where, order_by="ano desc", limit=limit)
        rows = [Row(number_text(r[indicator.key]), indicator.unit, r["ano"], place) for r in found]
        notes = [] if rows else \
            [f"A E-REDES não tem dados de {indicator.name} em {place} para {' e '.join(period.names())}."]
        return self.passages(indicator, asked, rows, f"{self.homepage}/explore/dataset/{CONTINUITY}/", notes)
