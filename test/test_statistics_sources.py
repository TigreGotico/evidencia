"""The statistics sources, each against a trimmed reply of its real service."""
import json
import re
import time
from datetime import date, datetime
from pathlib import Path

import pytest
import requests

from evidencia.sources import (CATALOG, Bpstat, Ecb, ERedes, Eurostat, Igcp, Ine, Ren, SourceFault,
                               SourceUnavailable, build_sources)
from evidencia.sources.base import LISBON
from evidencia.sources.ine import ANNUAL
from evidencia.sources.statistics import MOST_PAUSE, PAUSE_429, Period, asked_day, periods, read_period
from test_sources import STOPWORDS, FakeHttp, FakeResponse

TODAY = date(2026, 12, 23)
FIXTURES = Path(__file__).parent / "fixtures" / "statistics"


def raw(name):
    return (FIXTURES / name).read_bytes()


def reply(name):
    return json.loads(raw(name))


def source(cls, route):
    http = FakeHttp(route)
    built = cls(http, STOPWORDS)
    built.today = lambda: TODAY
    built.now = lambda: datetime(2026, 12, 23, 12, tzinfo=LISBON)
    built.interval = 0.0        # the tests that pace the requests set it
    return built, http


def ine_route(url, params):
    if url.endswith("pindicaMeta.jsp"):
        return raw("ine-meta-0012918.json")
    return raw(f"ine-data-{params['varcd']}.json")


def eredes_route(url, params):
    if params.get("group_by") == "concelho":
        return raw("eredes-municipalities.json")
    if "network-scheduling-work" in url:
        return raw("eredes-interruptions.json")
    return raw("eredes-continuity-2.json" if 'ano="' in params["where"] else "eredes-continuity.json")


def igcp_route(url, params):
    if "ficha-tecnica" in url:
        return raw("igcp-ficha.html")
    return raw("igcp-tesouro.html" if url.endswith("tesouro") else "igcp-aforro.html")


def data_calls(http):
    return [params for url, params in http.calls if url.endswith("pindica.jsp")]


def test_ine_reads_the_latest_population_of_a_municipality():
    ine, http = source(Ine, ine_route)
    (doc,) = ine.fetch("Quantos habitantes tem Braga?")
    assert doc.text == "População residente, total (habitantes), Braga, 2025: 212 635 pessoas."
    assert doc.url == "https://www.ine.pt/xurl/indx/0012918"
    assert data_calls(http) == [{"Dim3": "T", "Dim4": "T", "op": 2, "varcd": "0012918", "lang": "PT",
                                 "Dim2": "1120303"}]


def test_ine_asks_for_the_named_year():
    ine, http = source(Ine, ine_route)
    ine.fetch("Qual era a população residente de Braga em 2023?")
    assert data_calls(http)[0]["Dim1"] == "S7A2023"


def test_ine_says_that_a_period_has_no_data_and_asks_for_no_other():
    ine, http = source(Ine, ine_route)
    (doc,) = ine.fetch("Quantos habitantes tinha Braga em 2011?")
    assert doc.text == "O INE não tem dados de População residente, total (habitantes) para 2011."
    assert data_calls(http) == []


def test_ine_gives_nothing_for_a_place_it_does_not_have():
    ine, http = source(Ine, ine_route)
    assert ine.fetch("Quantos habitantes tem Xyzburgo?") == []
    assert data_calls(http) == []


def test_ine_gives_nothing_for_a_name_that_two_municipalities_share():
    meta = reply("ine-meta-0012918.json")
    other = {"dim_num": "2", "categ_cod": "2004201", "categ_dsg": "Lagoa", "categ_nivel": "5"}
    meta[0]["Dimensoes"]["Categoria_Dim"][0]["Dim_Num2_2004201"] = [other]
    ine, http = source(Ine, lambda url, params: meta)
    assert ine.fetch("Quantos habitantes tem Lagoa?") == []
    assert data_calls(http) == []


def test_ine_takes_portugal_when_the_question_names_no_place_and_flags_a_preliminary_value():
    ine, http = source(Ine, ine_route)
    (doc,) = ine.fetch("Quantos óbitos houve? Diz o INE.")
    assert data_calls(http)[0]["Dim2"] == "PT"
    assert doc.text == ("Óbitos (mortes) por local de residência, total, Portugal, 2026: 110 174 óbitos. "
                        "Portugal, 2026: Dado preliminar.")


def test_bpstat_quotes_every_digit_of_the_euribor():
    bpstat, http = source(Bpstat, lambda url, params: raw("bpstat-13168437.json"))
    (doc,) = bpstat.fetch("A quanto está a Euribor a 12 meses?")
    assert doc.text == "Euribor a 12 meses (média mensal), área do euro, novembro de 2026: 3,3139 %."
    assert doc.url == "https://bpstat.bportugal.pt/serie/13168437"
    assert http.calls == [("https://bpstat.bportugal.pt/data/v1/domains/22/datasets/"
                           "2829cb9155cb4f6ba6906db6b204c4bc/",
                           {"lang": "PT", "series_ids": "13168437", "obs_last_n": 1})]


def test_bpstat_asks_for_the_dates_of_the_named_period():
    bpstat, http = source(Bpstat, lambda url, params: raw("bpstat-13168437.json"))
    bpstat.fetch("Qual foi a Euribor a 12 meses no 1.º trimestre de 2025?")
    assert (http.calls[0][1]["obs_since"], http.calls[0][1]["obs_to"]) == ("2025-01-01", "2025-03-31")


def test_bpstat_says_when_a_period_has_no_data():
    empty = reply("bpstat-13168437.json")
    empty.update(value=[], status=[], size=[1] * 9 + [0])
    empty["dimension"]["reference_date"]["category"]["index"] = []
    bpstat, _ = source(Bpstat, lambda url, params: empty)
    (doc,) = bpstat.fetch("Qual era a Euribor a 12 meses em 1970?")
    assert doc.text == "O Banco de Portugal não tem dados de Euribor a 12 meses (média mensal) para 1970."


def test_a_bpstat_reply_of_more_than_one_series_is_a_fault():
    two = reply("bpstat-13168437.json")
    two["size"][0] = 2
    two["dimension"]["18"]["category"]["index"] = ["37", "35"]
    two["value"], two["status"] = [1, 2], ["F", "F"]
    bpstat, _ = source(Bpstat, lambda url, params: two)
    with pytest.raises(SourceFault):
        bpstat.search("Euribor a 12 meses?", 4)


def ecb_route(url, params):
    return raw("ecb-hist.xml" if url.endswith("90d.xml") else "ecb-daily.xml")


def test_ecb_gives_the_latest_rate_with_its_day():
    ecb, http = source(Ecb, ecb_route)
    (doc,) = ecb.fetch("Quanto vale um euro em dólares hoje?")
    assert doc.text == ("Câmbio do euro (EUR) em dólares dos Estados Unidos (USD), área do euro, 2026-12-23: 1,0678 "
                        "dólares dos Estados Unidos (USD) por 1 euro. Taxa de referência do BCE.")
    assert doc.url.startswith("https://www.ecb.europa.eu/")
    assert [url for url, _ in http.calls] == ["https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"]


def test_ecb_reads_a_named_day_and_never_the_nearest_one():
    ecb, _ = source(Ecb, ecb_route)
    (doc,) = ecb.fetch("Qual era o câmbio da libra ontem?")
    assert "2026-12-22: 0,83609 libras esterlinas (GBP)" in doc.text
    (doc,) = ecb.fetch("Quanto valia o euro em dólares a 20 de dezembro?")
    assert doc.text.startswith("Não há taxa de referência do BCE de USD para 2026-12-20")
    assert "1,0" not in doc.text
    (doc,) = ecb.fetch("Quanto valia o euro em dólares em 2020?")
    assert "1,0" not in doc.text


def ren_route(url, params):
    if params.get("date") == "2026-12-22":
        return raw("ren-daily-2026-12-22.json")
    return FakeResponse(b'{"message":"No data available"}', 404)


def test_ren_gives_the_renewables_and_the_total_of_yesterday_and_no_share():
    ren, http = source(Ren, ren_route)
    docs = ren.fetch("Quanta eletricidade veio de renováveis ontem?")
    assert [d.text for d in docs] == [
        "Eletricidade de fontes renováveis produzida, Portugal continental, 2026-12-22: 124 GWh.",
        "Produção total de eletricidade, Portugal continental, 2026-12-22: 153 GWh."]
    assert docs[0].url == "https://datahub.ren.pt/pt/eletricidade/balanco-diario/?date=2026-12-22"
    assert len(http.calls) == 1


def test_ren_says_when_a_day_has_no_balance_and_takes_yesterday_when_no_day_is_named():
    ren, http = source(Ren, ren_route)
    (doc,) = ren.fetch("Qual é o consumo de eletricidade hoje?")
    assert doc.text == "A REN não tem o balanço de 2026-12-23."
    (doc,) = ren.fetch("Qual é o consumo de eletricidade?")
    assert "174 GWh" in doc.text
    assert http.calls[-1][1]["date"] == "2026-12-22"
    assert ren.fetch("Qual foi o consumo de eletricidade em 2025?") == []


def test_ren_reads_the_month_of_the_question():
    month = [{"monthly_Accumulation": 4604, "type": "CONSUMO"}]
    ren, http = source(Ren, lambda url, params: month)
    (doc,) = ren.fetch("Qual foi o consumo de eletricidade em novembro de 2026?")
    assert doc.text == "Consumo de eletricidade, Portugal continental, novembro de 2026: 4604 GWh."
    assert http.calls == [("https://servicebus.ren.pt/datahubapi/electricity/ElectricityConsumptionSupplyMonthly",
                           {"culture": "pt-PT", "year": 2026, "month": "11"})]


def eurostat_route(url, params):
    return raw("eurostat-une_rt_m.json")


def test_eurostat_takes_the_latest_published_month_of_each_area():
    eurostat, http = source(Eurostat, eurostat_route)
    (doc,) = eurostat.fetch("Qual é a taxa de desemprego em Portugal comparada com a União Europeia?")
    assert doc.text == ("Taxa de desemprego total, mensal, ajustada de sazonalidade, Portugal, outubro de 2026: "
                        "5,7 % da população "
                        "ativa. Taxa de desemprego total, mensal, ajustada de sazonalidade, "
                        "União Europeia (27 países), outubro de "
                        "2026: 6,2 % da população ativa.")
    assert doc.url == "https://ec.europa.eu/eurostat/databrowser/view/une_rt_m/default/table"
    assert http.calls[0][1]["geo"] == ["PT", "EU27_2020"]


def test_eurostat_asks_for_the_months_of_the_named_quarter():
    eurostat, http = source(Eurostat, eurostat_route)
    eurostat.fetch("Qual foi o desemprego na UE no 2.º trimestre de 2025?")
    assert http.calls[0][1]["time"] == ["2025-04", "2025-05", "2025-06"]


@pytest.mark.parametrize("cls, question", [
    (Ine, "Como peço o subsídio de desemprego?"),
    (Ine, "Onde fica a Câmara Municipal de Braga?"),
    (Bpstat, "Qual é a dívida pública de França?"),
    (Bpstat, "Como funciona a habitação social?"),
    (Ecb, "Quantos dólares custa um bilhete?"),
    (Ecb, "Quando entrou o euro em circulação?"),
    (Ren, "Como mudo de fornecedor de eletricidade?"),
    (Ren, "O que é o sistema solar?"),
    (Eurostat, "Qual é a taxa de desemprego?"),
    (Eurostat, "Qual é a taxa de desemprego em Espanha comparada com a UE?"),
    (ERedes, "Como mudo de fornecedor de eletricidade?"),
    (Igcp, "Como funciona a dívida pública?")])
def test_a_question_that_names_no_indicator_of_a_source_asks_it_nothing(cls, question):
    built, http = source(cls, ine_route if cls is Ine else lambda url, params: AssertionError(url))
    assert built.fetch(question) == []
    assert data_calls(http) == [] and (cls is Ine or http.calls == [])


@pytest.mark.parametrize("cls, question, body", [
    (Ine, "Quantos habitantes tem Braga?", [{"Sucesso": {"Falso": []}}]),
    (Bpstat, "Euribor a 12 meses?", {"message": "changed"}),
    (Ecb, "Quanto vale um euro em dólares?", b"<Envelope><Cube/></Envelope>"),
    (Ecb, "Quanto valia um euro em dólares ontem?", b"<Envelope><Cube/></Envelope>"),
    (Ren, "Consumo de eletricidade ontem?", [{"type": "CONSUMO", "accumulation": 1}]),
    (Eurostat, "Desemprego na UE?", {"id": ["geo"], "size": [2], "value": {}, "dimension": {}}),
    (ERedes, "Há cortes de luz em Braga?", {"results": []}),
    (ERedes, "Há cortes de luz em Braga?", {"error": "changed"}),
    (Igcp, "Taxa dos Certificados de Aforro?", b"<p>A taxa mudou de lugar.</p>"),
    (Igcp, "Taxa dos Certificados do Tesouro?", b'<a href="/pt/ficha-tecnica-certificados-do-tesouro-serie-6">x</a>')])
def test_a_changed_reply_is_a_fault(cls, question, body):
    def route(url, params):
        return ine_route(url, params) if url.endswith("pindicaMeta.jsp") else body
    built, _ = source(cls, route)
    with pytest.raises(SourceFault):
        built.search(question, 4)
    assert built.health()["faults"] == 1


@pytest.mark.parametrize("cls, question, route, seconds", [
    (Ine, "Quantos habitantes tem Braga?", ine_route, 86_400),
    (Bpstat, "Euribor a 12 meses?", lambda url, params: raw("bpstat-13168437.json"), 3600),
    (Ecb, "Quanto vale um euro em dólares?", ecb_route, 3600),
    (Ren, "Consumo de eletricidade ontem?", ren_route, 3600),
    (Eurostat, "Desemprego na UE?", eurostat_route, 86_400),
    (ERedes, "Há cortes de luz em Braga?", eredes_route, 3600),
    (Igcp, "Taxa dos Certificados de Aforro?", igcp_route, 3600)])
def test_figures_are_reused_for_their_time_to_live(monkeypatch, cls, question, route, seconds):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    built, http = source(cls, route)
    built.search(question, 4)
    first = len(http.calls)
    now[0] += seconds - 1
    built.search(question, 4)
    assert len(http.calls) == first
    now[0] += 2
    built.search(question, 4)
    assert len(http.calls) > first


@pytest.mark.parametrize("question", [
    "Quantos habitantes há em xyzlândia?",
    "quantos habitantes ha em xyzlandia",
    "Quantos habitantes há em Xyzlândia?",
    "Quantos habitantes há no concelho de xyzlândia?",
    "Quantos habitantes há na cidade de xyzlândia?",
    "Quantos habitantes de xyzlândia há?",
    "Qual é a população de xyzlândia?",
    "quantos habitantes tem xyzlandia",
    "Quantos habitantes há no meu concelho?",
    "Quantos habitantes tem Braga e quantos há em xyzlândia?"])
def test_a_place_the_source_does_not_have_gets_no_figure(question):
    ine, http = source(Ine, ine_route)
    assert ine.fetch(question) == []
    assert data_calls(http) == []


@pytest.mark.parametrize("question", [
    "Quantos habitantes há? Obrigado.",
    "Quantos habitantes há? Muito Obrigado",
    "Olá Maria. Quantos habitantes há?",
    "Quantos habitantes há em Portugal?",
    "Quantos habitantes há no país?",
    "Qual é a população residente nacional?",
    "Qual é o número de habitantes na atualidade?",
    "Em média, quantos habitantes há?"])
def test_a_question_that_names_no_place_gets_the_national_figure(question):
    ine, http = source(Ine, ine_route)
    assert ine.fetch(question)
    assert data_calls(http)[0]["Dim2"] == "PT"


@pytest.mark.parametrize("question", [
    "quantos habitantes tem braga", "Quantos habitantes há em Braga? Obrigado.", "Braga tem quantos habitantes?",
    "Quantos habitantes há no concelho de Braga?"])
def test_a_place_of_the_source_is_found_however_it_is_written(question):
    ine, http = source(Ine, ine_route)
    ine.fetch(question)
    assert data_calls(http)[0]["Dim2"] == "1120303"


class Busy(FakeResponse):
    def __init__(self, headers):
        super().__init__(b"", 429)
        self.headers = headers


@pytest.fixture
def clock(monkeypatch):
    """A clock that only ``time.sleep`` and the test move; it keeps each sleep."""
    now, slept = [1000.0], []
    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "sleep", sleep)
    return now, slept


def test_ine_waits_between_two_requests(clock):
    now, slept = clock
    ine, http = source(Ine, ine_route)
    del ine.interval            # the interval of the class
    ine.fetch("Quantos habitantes tem Braga?")
    assert len(http.calls) == 2 and slept == [2.0]


@pytest.mark.parametrize("headers, seconds", [({"Retry-After": "120"}, 120),
                                              ({"Retry-After": "Thu, 01 Jan 1970 00:18:40 GMT"}, 120), ({}, 60)])
def test_a_429_is_unavailable_and_no_request_follows_before_retry_after(clock, monkeypatch, headers, seconds):
    now, _ = clock
    monkeypatch.setattr(time, "time", lambda: now[0])       # 1000 s after 1970, which is 00:16:40
    ine, http = source(Ine, lambda url, params: Busy(headers))
    with pytest.raises(SourceUnavailable) as raised:
        ine.search("Quantos habitantes tem Braga?", 4)
    assert not isinstance(raised.value, SourceFault)
    with pytest.raises(SourceUnavailable):
        ine.search("Quantos habitantes há no país?", 4)
    assert len(http.calls) == 1
    now[0] += seconds + 1
    sent = len(http.calls)
    with pytest.raises(SourceUnavailable):
        ine.search("Quantos habitantes vivem em Braga?", 4)
    assert len(http.calls) == sent + 1


def test_ine_keeps_a_figure_for_a_day_however_it_is_asked(clock):
    now, _ = clock
    ine, http = source(Ine, ine_route)
    ine.search("Quantos habitantes tem Braga?", 4)
    ine.search("Qual é a população de Braga?", 4)
    assert len(data_calls(http)) == 1
    now[0] += 86_401
    ine.search("Quantas pessoas vivem em Braga?", 4)
    assert len(data_calls(http)) == 2


def test_a_named_year_of_a_quarterly_series_takes_the_annual_indicator():
    ine, http = source(Ine, lambda url, params: raw(
        "ine-meta-0012173.json" if url.endswith("pindicaMeta.jsp") else f"ine-data-{params['varcd']}.json"))
    (doc,) = ine.fetch("Qual foi a taxa de desemprego em 2025?")
    assert doc.text == "Taxa de desemprego anual, total, Portugal, 2025: 6,0 %."
    assert data_calls(http)[0]["varcd"] == "0012173" and data_calls(http)[0]["Dim1"] == "S7A2025"


def test_a_named_year_without_an_annual_indicator_gives_the_four_quarters_and_says_so():
    meta = reply("ine-meta-0012918.json")
    quarters = {f"Dim_Num1_S5A2025{n}": [{"dim_num": "1", "categ_cod": f"S5A2025{n}"}] for n in range(1, 5)}
    meta[0]["Dimensoes"]["Categoria_Dim"][0].update(quarters)
    data = [{"Dados": {f"{n}.º Trimestre de 2025": [{"geodsg": "Portugal", "ind_string": f"{n},0", "valor": f"{n}"}]
                       for n in range(1, 5)}}]
    ine, http = source(Ine, lambda url, params: meta if url.endswith("pindicaMeta.jsp") else data)
    doc = ine.fetch("Qual foi o preço das casas em 2025?")[0]
    assert data_calls(http)[0]["Dim1"] == "S5A20251,S5A20252,S5A20253,S5A20254"
    assert [f"{n}.º Trimestre de 2025: {n},0" in doc.text for n in range(1, 5)] == [True] * 4
    assert doc.text.endswith("Valores de cada trimestre; esta fonte não tem um valor do ano.")


def test_eredes_lists_the_scheduled_interruptions_from_today_on():
    found = reply("eredes-interruptions.json")
    past = {"parish": "Passada", "startdatetime": "2026-12-22T01:00:00", "enddatetime": "2026-12-22T02:00:00"}
    found["results"].insert(0, past)
    eredes, http = source(ERedes, lambda url, params:
                          found if "network-scheduling-work" in url else eredes_route(url, params))
    (doc,) = eredes.fetch("Há falta de eletricidade em braga?")
    assert ("Interrupções programadas pela E-REDES, Braga (São Vítor), Braga: de 2026-12-28T00:00:52 a "
            "2026-12-28T06:00:52.") in doc.text
    assert "Passada" not in doc.text and doc.text.endswith("A lista não inclui avarias.")
    assert http.calls[-1][1]["where"] == 'municipality="Braga"'


def test_eredes_says_when_a_municipality_has_no_scheduled_interruption():
    eredes, _ = source(ERedes, lambda url, params:
                       {"results": []} if "network-scheduling-work" in url else eredes_route(url, params))
    (doc,) = eredes.fetch("Há cortes de luz em Braga?")
    assert doc.text.startswith("A E-REDES não lista interrupções programadas para Braga.")


def test_eredes_quotes_every_digit_of_the_continuity_of_a_municipality():
    eredes, http = source(ERedes, eredes_route)
    (doc,) = eredes.fetch("Qual é o SAIDI em Braga?")
    assert doc.text == ("SAIDI, duração média das interrupções por cliente em baixa tensão, Braga, 2025: "
                        "78,69784169253631 minutos.")
    assert http.calls[-1][1]["where"] == 'concelho="Braga" and zona_rqs="Concelho"'
    docs = eredes.fetch("Qual foi o SAIDI em Braga em 2023 e 2024?")
    assert http.calls[-1][1]["where"].endswith('and (ano="2023" or ano="2024")')
    assert [("2023" in d.text, "2024" in d.text) for d in docs] == [(False, True), (True, False)]


def test_eredes_has_no_figure_of_a_month_and_none_without_a_municipality():
    eredes, http = source(ERedes, eredes_route)
    (doc,) = eredes.fetch("Qual foi o SAIDI em Braga em março de 2025?")
    assert doc.text.startswith("A E-REDES não tem dados de SAIDI") and "março de 2025" in doc.text
    assert len(http.calls) == 1         # the list of municipalities only
    for question in ("Há falta de eletricidade no meu concelho?", "Há falta de eletricidade?",
                     "Há falta de luz em casa?", "Há falta de luz em xyzlândia?"):
        assert eredes.fetch(question) == []
    assert len(http.calls) == 1


def test_igcp_reads_the_rate_of_the_certificados_de_aforro_on_sale():
    igcp, http = source(Igcp, igcp_route)
    (doc,) = igcp.fetch("Qual é a taxa dos Certificados de Aforro?")
    assert doc.text == ("Certificados de Aforro, Série F, dezembro de 2026: 2,500 % "
                        "(taxa de juro bruta para novas subscrições).")
    assert len(http.calls) == 1
    (doc,) = igcp.fetch("Qual era a taxa dos certificados de aforro em 2020?")
    assert "2,500" not in doc.text and "não tem dados para 2020." in doc.text and len(http.calls) == 1


def test_igcp_reads_the_sheet_that_the_page_of_the_products_links_first():
    igcp, http = source(Igcp, igcp_route)
    (doc,) = igcp.fetch("Qual é a taxa dos Certificados do Tesouro?")
    assert http.calls[1][0] == "https://www.igcp.pt/pt/ficha-tecnica-certificados-do-tesouro-serie-5-0"
    assert doc.text.startswith("Certificados do Tesouro, «série 5», 1.º ano: 2,35 % (taxa de juro fixa).")
    assert "«série 5», 10.º ano: 3,35 %" in doc.text
    assert doc.text.endswith("Ficha técnica atualizada em 16 Julho 2026.")


def test_igcp_follows_the_page_of_the_products_to_the_next_series():
    listed = raw("igcp-tesouro.html").replace(b"serie-5-0", b"serie-6").replace("série 5".encode(), "série 6".encode())
    igcp, http = source(Igcp, lambda url, params: listed if url.endswith("tesouro") else raw("igcp-ficha.html"))
    igcp.fetch("Qual é a taxa dos Certificados do Tesouro?")
    assert http.calls[1][0] == "https://www.igcp.pt/pt/ficha-tecnica-certificados-do-tesouro-serie-6"


def test_an_igcp_sheet_without_a_rate_is_a_fault():
    empty = raw("igcp-ficha.html").replace(b".\xc2\xba ano - ", b".\xc2\xba ano: ")
    igcp, _ = source(Igcp, lambda url, params: empty if "ficha-tecnica" in url else raw("igcp-tesouro.html"))
    with pytest.raises(SourceFault):
        igcp.search("Taxa dos Certificados do Tesouro?", 4)


@pytest.mark.parametrize("question, kind, items", [
    ("em 2025", "A", [(2025, 0)]),
    ("pib 2024", "A", [(2024, 0)]),
    ("no ano passado", "A", [(2025, 0)]),
    ("este ano", "A", [(2026, 0)]),
    ("no 3.º trimestre de 2025", "Q", [(2025, 3)]),
    ("no primeiro trimestre", "Q", [(2026, 1)]),
    ("no 3t 2025", "Q", [(2025, 3)]),
    ("no t3 de 2025", "Q", [(2025, 3)]),
    ("no trimestre passado", "Q", [(2026, 3)]),
    ("no mes passado", "M", [(2026, 11)]),
    ("em marco", "M", [(2026, 3)]),
    ("em dezembro", "M", [(2026, 12)]),
    ("em marco de 2024", "M", [(2024, 3)]),
    ("em 03/2025", "M", [(2025, 3)]),
    ("em 2025-03", "M", [(2025, 3)]),
    ("em dezembro de 2024 e janeiro de 2025", "M", [(2024, 12), (2025, 1)]),
    ("entre marco e junho de 2025", "M", [(2025, 3), (2025, 4), (2025, 5), (2025, 6)]),
    ("entre 2020 e 2024", "A", [(2020, 0), (2021, 0), (2022, 0), (2023, 0), (2024, 0)]),
    ("de 2022 a 2024", "A", [(2022, 0), (2023, 0), (2024, 0)]),
    ("em 2022 e 2024", "A", [(2022, 0), (2024, 0)])])
def test_a_period_that_is_read_is_one_period_or_a_list(question, kind, items):
    period, rest = read_period(question, TODAY)
    assert (period.kind, list(period.items)) == (kind, items)
    assert not {"2020", "2024", "2025", "marco", "trimestre", "entre"} & set(rest.split())


@pytest.mark.parametrize("question", [
    "o marco diz o que", "desde 2015", "ate 2015", "antes de 2020", "ha dez anos", "nos ultimos 5 anos",
    "durante a pandemia", "daqui a um ano", "no t3", "um t2", "em mar. 2025", "no inicio de 2025",
    "no primeiro semestre de 2025", "em 2024 e no 1.o trimestre de 2025", "entre 2000 e 2024",
    "se ganho 2000 euros", "superior a 1500 desempregados", "quando havia 2000 e 3000"])
def test_a_period_that_is_not_read_stays_in_the_question(question):
    period, rest = read_period(question, TODAY)
    left = set(re.findall(r"\w+", rest)) - {"o", "a", "de", "em", "no", "ha", "um", "e", "se"}
    assert left, period


@pytest.mark.parametrize("question", ["se ganho 2000 euros", "superior a 1500 desempregados",
                                      "quando havia 2000 e 3000", "um salario de 2000 euros", "2026 pessoas e 3"])
def test_a_number_with_a_unit_or_beside_others_is_not_a_year(question):
    period, rest = read_period(question, TODAY)
    assert period is None and rest == question


def test_a_level_above_the_municipality_is_not_one(spies):
    ine = spies["ine"]
    for question, places in (("Quantos nascimentos houve no concelho do Cávado?", []),
                             ("Quantos nascimentos houve na região do Cávado?", [("112",)]),
                             ("Quantos nascimentos houve no Algarve?", [("150",)])):
        ine.reads.clear()
        ine.fetch(question)
        assert [asked.places for _, asked in ine.reads] == places, question


def test_a_series_has_no_period_finer_than_its_own():
    assert periods("A", Period("Q", ((2025, 1),))) == []
    assert periods("Q", Period("M", ((2025, 4),))) == []
    assert periods("Q", Period("A", ((2025, 0),))) == [(2025, 1), (2025, 2), (2025, 3), (2025, 4)]
    assert periods("M", Period("Q", ((2025, 2),))) == [(2025, 4), (2025, 5), (2025, 6)]


@pytest.mark.parametrize("question, expected", [
    ("hoje", TODAY), ("ontem", date(2026, 12, 22)), ("anteontem", date(2026, 12, 21)),
    ("em 2026-11-02", date(2026, 11, 2)), ("a 2/11/2026", date(2026, 11, 2)),
    ("a 24 de dezembro", date(2025, 12, 24)), ("a 31 de abril", None), ("em 2025", None)])
def test_asked_day(question, expected):
    assert asked_day(question, TODAY)[0] == expected


def test_the_statistics_sources_are_in_the_catalogue():
    names = ["ine", "bpstat", "ecb", "ren", "eurostat", "e-redes", "igcp"]
    assert set(names) <= set(CATALOG)
    assert list(build_sources(names, "evidencia-test", STOPWORDS, "pt-PT", 1.0)) == names
    assert [CATALOG[n].commercial for n in names] == [True, False, True, False, True, True, False]
    assert len({i.key for i in CATALOG["ine"].indicators}) == 20


PLACES = reply("ine-places.json")
TITLES = reply("titles.json")


def meta_of(code):
    """The metadata of an indicator with its saved places; every period from 2010 on."""
    periods = [f"S7A{y}" for y in range(2010, 2027)] + [f"S5A{y}{q}" for y in range(2010, 2027) for q in (1, 2, 3, 4)] \
        + [f"S3A{y}{m:02}" for y in range(2010, 2027) for m in range(1, 13)]
    members = [{"dim_num": "1", "categ_cod": code} for code in periods]
    members += [{"dim_num": "2", "categ_cod": c, "categ_nivel": str(level), "categ_dsg": name}
                for c, level, name in PLACES["sets"][PLACES["indicators"][code]]]
    return [{"Dimensoes": {"Categoria_Dim": [{str(i): [m] for i, m in enumerate(members)}]}}]


def read_route(url, params):
    if url.endswith("pindicaMeta.jsp"):
        return meta_of(params["varcd"])
    if params.get("group_by") == "concelho":
        return raw("eredes-municipalities.json")
    raise AssertionError(url)


def spy(cls):
    """A source that keeps what it read of a question in ``reads`` and asks for no figure."""
    class Spy(cls):
        def figures(self, indicator, asked):
            self.reads.append((indicator.key, asked))
            return []

    built, _ = source(Spy, read_route)
    built.reads = []
    return built


NAMES = ["ine", "bpstat", "ecb", "ren", "eurostat", "e-redes", "igcp"]
ROUTING = [line.split("\t") for line in raw("routing.tsv").decode().splitlines()]


@pytest.fixture(scope="module")
def spies():
    return {name: spy(CATALOG[name]) for name in NAMES}


def routed(spies, question):
    found = []
    for name, built in spies.items():
        built.reads.clear()
        built.fetch(question)
        found += [name] if built.reads else []
    return found


def test_the_routing_table_has_every_question():
    assert [sum(bool(w) == routes for _, w in ROUTING) for routes in (True, False)] == [40, 71]


@pytest.mark.parametrize("question, expected", ROUTING, ids=[q for q, _ in ROUTING])
def test_a_question_reaches_the_source_that_has_its_figure_and_no_other(spies, question, expected):
    assert routed(spies, question) == ([expected] if expected else [])


ASK = {"0012918": "Quantos habitantes tem {}?",
       "0012653": "Qual é o salário médio em {}?", "0012234": "Qual o preço das casas em {}?",
       "0012248": "Qual a avaliação bancária em {}?", "0014696": "Quanto são as rendas medianas em {}?",
       "0012088": "Quantas dormidas houve em {}?", "0012089": "Quantos hóspedes houve em {}?",
       "0012909": "Qual o índice de envelhecimento em {}?", "0013189": "Qual a densidade populacional de {}?",
       "0013044": "Qual a natalidade em {}?", "0012260": "Qual a criminalidade em {}?",
       "0012244": "Quantas empresas foram criadas em {}?"}


def municipalities(code):
    rows = PLACES["sets"][PLACES["indicators"][code]]
    above = next(level for c, level, _ in rows if c == "PT") - 1
    return [(c, name) for c, level, name in rows if level - above == 5]


def test_every_indicator_with_municipalities_is_in_the_loop():
    with_them = {i.key for i in CATALOG["ine"].indicators if municipalities(i.key)}
    assert with_them == set(ASK)


@pytest.mark.parametrize("code", sorted(ASK))
def test_each_of_the_308_municipalities_gets_its_own_code(spies, code):
    ine, wrong = spies["ine"], []
    found = municipalities(code)
    assert len(found) == 308

    def sent(question):
        ine.reads.clear()
        ine.fetch(question)
        return [asked.places for key, asked in ine.reads if key == code]

    for place, name in found:
        written = "Lagoa, no Algarve" if name == "Lagoa" else name
        for question in (ASK[code].format(written), ASK[code].format(written).lower()):
            if sent(question) != [(place,)]:
                wrong.append((question, sent(question)))
    assert not wrong, f"{len(wrong)} wrong: {wrong[:5]}"
    for name in ("Lagoa", "Calheta"):
        assert sent(ASK[code].format(name)) == []


@pytest.mark.parametrize("question, code", [
    ("Quantos habitantes tem a Lagoa (Açores)?", "2004201"), ("Quantos habitantes tem Lagoa nos Açores?", "2004201"),
    ("Quantos habitantes tem a Calheta, na Madeira?", "3003101"),
    ("Quantos habitantes tem a Lagoa, no distrito de Faro?", "1500806"),
    ("Quantos habitantes há na Área Metropolitana do Porto?", "11A"),
    ("Quantos habitantes há na Grande Lisboa?", "1A0"),
    ("Quantos habitantes há na região de Aveiro?", "191"), ("Quantos habitantes há na região do Algarve?", "150"),
    ("Quantos habitantes há no Algarve?", "150"), ("Quantos habitantes há no Alentejo?", "1C"),
    ("Quantos habitantes há no norte de Portugal?", "11"), ("Quantos habitantes há na Madeira?", "300"),
    ("Quantos habitantes têm os Açores?", "200"), ("Quantos habitantes há no concelho de Braga?", "1120303"),
    ("quantos habitantes tem evora", "1C40705"), ("Quantos habitantes há em Portugal continental?", "PT")])
def test_a_geography_is_its_own_entry(spies, question, code):
    ine = spies["ine"]
    ine.reads.clear()
    ine.fetch(question)
    assert [asked.places for _, asked in ine.reads] == [(code,)] or code == "PT" and \
        [asked.places for _, asked in ine.reads] in ([("PT",)], [("1",)])


def test_a_freguesia_is_asked_by_its_word_and_two_places_can_be_compared(spies):
    ine = spies["ine"]
    parish = next((c, n) for c, level, n in PLACES["sets"][PLACES["indicators"]["0012234"]]
                  if level == 6 and n == "Lousa")
    for question, places in (("Qual o preço das casas na freguesia de Lousa?", [(parish[0],)]),
                             ("Qual o preço das casas na Lousã?", [("1920607",)]),
                             ("Qual o preço das casas em Braga e no Porto?", [("1120303", "11A1312")]),
                             ("Qual o preço das casas em Braga e em Portugal?", [("1120303", "PT")])):
        ine.reads.clear()
        ine.fetch(question)
        assert [asked.places for _, asked in ine.reads] == places, question


@pytest.mark.parametrize("question", [
    "Quantos habitantes há no distrito de Lisboa?", "Quantos habitantes há no distrito de Braga?",
    "Quantos habitantes há na área metropolitana de Lisboa?", "Quantos habitantes há no centro de Lisboa?",
    "Quantos habitantes há na região de Braga?", "Quantos habitantes há no sul de Portugal?",
    "Quantos habitantes há no interior?", "Quantos habitantes há no Minho?", "quantos habitantes tem esta aldeia",
    "Qual é a taxa de desemprego espanhola?", "taxa de desemprego Espanha", "Espanha tem que taxa de desemprego?",
    "pib brasil", "PIB brasileiro", "inflação angolana", "a inflação lá fora", "Qual é a população de Espanha?",
    "taxa de desemprego jovem", "taxa de desemprego feminina", "taxa de desemprego entre licenciados",
    "salário médio de um professor", "PIB per capita", "óbitos por covid", "quantas mortes por cancro",
    "quantos turistas chineses", "preço das casas novas em Lisboa", "renda média de um T2 em Lisboa",
    "inflação da energia", "inflação mensal", "inflação em cadeia", "criminalidade violenta",
    "crescimento do PIB em cadeia", "PIB em volume em euros", "salário médio segundo Guimarães Rosa",
    "Quantos habitantes há na vila de Évóra?", "preço das casas em Lousâ",
    "Qual é a taxa de desemprego há dez anos?", "inflação nos últimos 5 anos", "inflação durante a pandemia",
    "inflação daqui a um ano", "inflação desde 2015", "inflação até 2015", "inflação no T3",
    "Qual é o salário médio, se ganho 2000 euros?", "A taxa de desemprego é superior a 1500?",
    "Quantos habitantes há com mais de 2000 habitantes em Braga?", "O que é a inflação?", "euribor explicada",
    "Quantos habitantes de uma colmeia?", "Qual a renda média de um jogador de futebol em euros?"])
def test_a_word_that_narrows_the_question_and_is_not_read_gets_nothing(spies, question):
    assert routed(spies, question) == []


@pytest.mark.parametrize("question, keys", [
    ("PIB a preços correntes", ["0013428"]), ("PIB em volume", ["0013431"]), ("Qual é o PIB?", ["0013428", "0013431"]),
    ("inflação homóloga em Portugal", ["0014648"]),
    ("Dívida pública em percentagem do PIB", ["12561507"]), ("Dívida pública em milhões de euros", ["12561506"]),
    ("Desemprego na zona euro", ["une_rt_m"]), ("PIB per capita na União Europeia", ["tec00114"]),
    ("Quantos reais vale um euro?", ["BRL"]), ("Vai faltar a luz em Sintra?", ["network-scheduling-work"]),
    ("Há falta de luz hoje em Braga?", ["network-scheduling-work"]),
    ("Quantos dólares são 100 euros?", ["USD"]), ("Qual é a taxa dos Certificados de Aforro, Série F?",
                                                 ["certificados-de-aforro"]),
    ("Bom dia, qual é a inflação? Muito obrigado.", ["0014648"]),
    ("Qual é a inflação? Obrigado pela ajuda.", ["0014648"]),
    ("Qual o preço por metro quadrado das casas em Lisboa?", ["0012234"]),
    ("Quanta eletricidade se consumiu ontem?", ["CONSUMO"]),
    ("Quanta eletricidade foi produzida a partir de fontes renováveis ontem?",
     ["PRODUCAO_RENOVAVEL", "PRODUCAO_TOTAL"])])
def test_a_qualifier_that_an_indicator_covers_selects_it(spies, question, keys):
    found = []
    for built in spies.values():
        built.reads.clear()
        built.fetch(question)
        found += [key for key, _ in built.reads]
    assert found == keys


@pytest.mark.parametrize("question", [
    "Quanto vale um euro em dólares de Taiwan?", "dólar jamaicano em euros", "dólares zimbabueanos em euros",
    "Qual o câmbio do euro para a libra egípcia?", "libra libanesa euro", "dólares da Namíbia em euros",
    "Quanto custam 5 libras de carne em euros?", "cotação do dólar em euros há um ano",
    "cotação do dólar na semana passada em euros", "cotação do dólar em euros amanhã",
    "cotação do dólar em euros no fim de semana", "o dólar em euros no sábado",
    "cotação do dólar em euros entre 21/12/2026 e 23/12/2026", "dólar em euros desde ontem",
    "câmbio USD GBP", "Qual o câmbio do dólar para a libra?"])
def test_ecb_gives_nothing_for_a_currency_or_a_day_it_does_not_read(spies, question):
    assert not [d for d in source(Ecb, ecb_route)[0].fetch(question)]


def test_ecb_says_that_it_did_not_publish_today():
    ecb, _ = source(Ecb, ecb_route)
    ecb.today = lambda: date(2026, 12, 27)
    (doc,) = ecb.fetch("Quanto vale um euro em dólares hoje?")
    assert "2026-12-23" in doc.text and doc.text.endswith("O BCE não publicou em 2026-12-27; esta é a última taxa "
                                                          "publicada.")


def required(code):
    """The words that the saved official title of a series requires in its name."""
    title = TITLES[code]["IndicadorNome"].casefold()
    words = [word for said, word in {
        "últimos 12 meses": "últimos 12 meses", "homóloga": "homóloga", "preços correntes": "preços correntes",
        "volume": "volume", "mediano": "median", "média dos últimos": "média", "bruta": "bruta",
        "média mensal": "média mensal", "sazonalidade": "sazonalidade", "mãe": "mãe", "trimestral": "trimestral",
        "novos": "nov", "novas operações": "novas operações", "em % do pib": "percentagem do pib",
        "harmonised": "harmonizado", "per capita": "per capita", "pps": "poder de compra", "gross": "bruta",
        "anual - ine, inquérito": "anual"}.items() if said in title]
    if {"T", "TOT"} & {k.split(":")[1] for k in TITLES[code].get("other", {})}:
        words.append("total")
    return words


@pytest.mark.parametrize("name", ["ine", "bpstat", "eurostat"])
def test_each_name_says_what_the_official_title_narrows(name):
    indicators = list(CATALOG[name].indicators) + (list(ANNUAL.values()) if name == "ine" else [])
    for i in indicators:
        # the quarterly GDP series and the annual titles say their frequency where it changes the meaning
        needed = [w for w in required(i.key) if not (w == "trimestral" and i.key in ("0013428", "0013431", "0012234",
                                                                                     "0014696", "12561506",
                                                                                     "12561507"))]
        assert [w for w in needed if w not in i.name.casefold()] == [], (i.key, i.name)
    assert "últimos 12 meses" in {i.key: i.name for i in CATALOG["ine"].indicators}["0012234"]
    assert "renegociações" in {i.key: i.name for i in CATALOG["bpstat"].indicators}["12533735"]


def answered(cls, question, route):
    built, http = source(cls, route)
    return built.fetch(question), http


def test_gdp_is_quoted_in_millions_of_euros():
    (doc, *_), _ = answered(Ine, "Qual é o PIB a preços correntes?", lambda url, params:
                            meta_of(params["varcd"]) if url.endswith("pindicaMeta.jsp")
                            else raw("ine-data-0013428.json"))
    assert doc.text == ("Produto interno bruto (PIB) a preços correntes, Portugal, 3.º Trimestre de 2026: "
                        "82 862,388 milhões de euros.")


def test_house_prices_are_of_all_houses_and_the_unemployment_of_eurostat_is_adjusted():
    ine, http = source(Ine, lambda url, params: meta_of(params["varcd"]) if url.endswith("pindicaMeta.jsp")
                       else [{"Dados": {}}])
    ine.fetch("Qual o preço das casas em Braga?")
    assert data_calls(http)[0]["Dim3"] == "H1"
    eurostat, http = source(Eurostat, eurostat_route)
    eurostat.fetch("Desemprego na UE e na zona euro?")
    assert http.calls[0][1]["s_adj"] == "SA" and http.calls[0][1]["geo"] == ["PT", "EU27_2020", "EA21"]


@pytest.mark.parametrize("flag, said", [("p", "valor provisório"), ("ep", "valor estimado, valor provisório"),
                                        ("bp", "quebra de série, valor provisório"), ("z", 'sinalizador "z"')])
def test_eurostat_says_each_flag(flag, said):
    data = reply("eurostat-une_rt_m.json")
    data["status"] = {str(i): flag for i in range(len(data["value"]) * 4)}
    (doc,), _ = answered(Eurostat, "Desemprego na UE?", lambda url, params: data)
    assert said + "." in doc.text


def bpstat_reply(value="3.3130", status="P", day="2026-09-30"):
    text = raw("bpstat-13168437.json").decode()
    text = re.sub(r'"value": ?\[[^]]*\]', f'"value": [{value}]', text)
    text = re.sub(r'"status": ?\[[^]]*\]', f'"status": ["{status}"]', text)
    return text.replace("2026-11-30", day).encode()


def test_bpstat_keeps_every_digit_and_says_that_a_value_is_provisional():
    (doc, *_), _ = answered(Bpstat, "Euribor a 12 meses?", lambda url, params: bpstat_reply())
    assert "3,3130 %." in doc.text and doc.text.endswith("novembro de 2026: valor provisório.") is False
    assert "setembro de 2026: valor provisório." in doc.text


def test_bpstat_names_the_quarter_of_a_quarterly_series():
    (doc, *_), _ = answered(Bpstat, "Qual é a dívida pública?", lambda url, params: bpstat_reply(status="F"))
    assert "Portugal, 3.º trimestre de 2026: 3,3130" in doc.text and "sinalizador" not in doc.text


def test_a_year_that_has_not_ended_is_said_to_be_incomplete():
    docs, _ = answered(Bpstat, "Euribor a 12 meses este ano?", lambda url, params: bpstat_reply(status="F"))
    assert docs[0].text.endswith("Valor provisório, ano incompleto.")


def test_each_listed_period_has_its_passage():
    def route(url, params):
        if url.endswith("pindicaMeta.jsp"):
            return meta_of(params["varcd"])
        months = {"S3A202412": "Dezembro de 2024", "S3A202501": "Janeiro de 2025"}
        return [{"Dados": {months[c]: [{"geodsg": "Portugal", "ind_string": "1,0", "valor": "1"}]
                           for c in params["Dim1"].split(",")}}]

    docs, http = answered(Ine, "Qual foi a inflação em dezembro de 2024 e janeiro de 2025?", route)
    assert data_calls(http)[0]["Dim1"] == "S3A202412,S3A202501"
    assert [d.text.count("Inflação") for d in docs] == [1, 1]
    assert "Dezembro de 2024" in docs[0].text and "Janeiro de 2025" in docs[1].text


def test_a_request_that_would_wait_too_long_is_refused_and_does_not_count(clock):
    now, slept = clock
    ine, http = source(Ine, ine_route)
    ine._next = now[0] + 30
    for question in ("Quantos habitantes tem Braga?", "Qual é a população de Braga?", "habitantes de Braga",
                     "quantas pessoas vivem em Braga"):
        with pytest.raises(SourceUnavailable, match="ocupado"):
            ine.search(question, 4)
        now[0] += 0.1
        ine._next = now[0] + 30
        ine._lists.clear()
    assert http.calls == [] and slept == []
    assert ine.health()["consecutive_failures"] == 0 and ine.health()["paused_for_s"] == 0


@pytest.mark.parametrize("header, seconds", [("soon", PAUSE_429), ("-5", PAUSE_429), ("1.5", PAUSE_429),
                                             (None, PAUSE_429), ("999999999", MOST_PAUSE), ("7", 7.0)])
def test_only_a_sane_retry_after_is_taken(clock, header, seconds):
    now, _ = clock
    ine, _ = source(Ine, lambda url, params: Busy({} if header is None else {"Retry-After": header}))
    with pytest.raises(SourceUnavailable) as raised:
        ine.search("Quantos habitantes tem Braga?", 4)
    assert not isinstance(raised.value, SourceFault) and ine.health()["faults"] == 0
    assert ine._blocked == now[0] + seconds


def ren_value(value):
    return lambda url, params: ('[{"type": "CONSUMO", "daily_Accumulation": ' + value + "}]").encode()


@pytest.mark.parametrize("value", ["null", '".."', "NaN", "true", '"12,3"'])
def test_ren_gives_no_figure_for_a_value_that_is_no_number(value):
    ren, _ = source(Ren, ren_value(value))
    with pytest.raises(SourceFault):
        ren.search("Consumo de eletricidade ontem?", 4)


def test_ren_writes_a_decimal_comma_and_says_that_a_month_is_not_over():
    (doc,), _ = answered(Ren, "Consumo de eletricidade ontem?", ren_value("0.1230"))
    assert doc.text.endswith("0,1230 GWh.")
    (doc,), _ = answered(Ren, "Consumo de eletricidade este mês?", lambda url, params:
                         [{"type": "CONSUMO", "monthly_Accumulation": 3}])
    assert doc.text.endswith("dezembro de 2026: 3 GWh. Mês incompleto.")


@pytest.mark.parametrize("question", ["Consumo de eletricidade este ano?", "Consumo de eletricidade há um mês?",
                                      "Consumo de eletricidade na semana passada?",
                                      "Consumo de eletricidade amanhã?", "Qual é o preço do gás natural?"])
def test_ren_gives_nothing_for_a_period_it_does_not_have(question):
    docs, http = answered(Ren, question, ren_route)
    assert docs == [] and http.calls == []


def test_eredes_does_not_list_an_interruption_that_has_ended():
    found = {"results": [
        {"parish": "Acabada", "startdatetime": "2026-12-23T07:00:00", "enddatetime": "2026-12-23T11:59:00"},
        {"parish": "A decorrer", "startdatetime": "2026-12-23T09:00:00", "enddatetime": "2026-12-23T12:30:00"},
        {"parish": "Depois", "startdatetime": "2026-12-24T09:00:00", "enddatetime": "2026-12-24T10:00:00"}]}
    route = lambda url, params: found if "network" in url else eredes_route(url, params)
    (doc,), _ = answered(ERedes, "Há cortes de luz em Braga?", route)
    assert "Acabada" not in doc.text and "A decorrer" in doc.text and "Depois" in doc.text
    (doc,), _ = answered(ERedes, "Há cortes de luz hoje em Braga?", route)
    assert "A decorrer" in doc.text and "Depois" not in doc.text
    assert answered(ERedes, "Há cortes de luz amanhã em Braga?", route)[0] == []


def igcp_with(page, old, new):
    def route(url, params):
        body = igcp_route(url, params)
        if page in url.rsplit("/", 1)[1]:
            assert old.encode() in body
            return body.replace(old.encode(), new.encode())
        return body
    return route


@pytest.mark.parametrize("question, page, old, new", [
    ("Taxa dos Certificados de Aforro?", "aforro", "Série F (ativa)", "Série F (suspensa)"),
    ("Taxa dos Certificados do Tesouro?", "certificados-do-tesouro", "A sua subscrição",
     "A sua subscrição está suspensa. A sua subscrição")])
def test_a_series_that_is_closed_is_not_the_one_on_sale(question, page, old, new):
    assert answered(Igcp, question, igcp_with(page, old, new))[0] == []


def test_two_tables_of_rates_are_a_fault_and_another_series_gets_nothing():
    igcp, _ = source(Igcp, igcp_with("ficha", "10.º ano", "1.º ano"))
    with pytest.raises(SourceFault):
        igcp.search("Taxa dos Certificados do Tesouro?", 4)
    assert answered(Igcp, "Taxa dos Certificados de Aforro, Série E?", igcp_route)[0] == []


def test_the_text_of_a_page_takes_time_in_proportion_to_its_length():
    start = time.perf_counter()
    Igcp.text("<" * Igcp.max_bytes)
    assert time.perf_counter() - start < 1
