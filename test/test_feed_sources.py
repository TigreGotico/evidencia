"""The official journal, the metro, the fire risk, the shellfish bans and the news of public bodies. Each
reply in ``fixtures`` is a real one, cut to a few items."""
import json
import logging
import threading
import time
from html import unescape
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from evidencia import Config, Evidencia
from evidencia.sources import (Adse, Cig, Cnpd, Concorrencia, DiarioDaRepublica, Erc, FctNoticias, Ina, Inem, Insa,
                               Ipma, MetroLisboa, PortalGoverno, Portugal2030, ProvedorJustica, RecuperarPortugal,
                               RtpNoticias, SourceFault, SourceUnavailable, Ttsl, build_sources)
from evidencia.index import Collection
from evidencia.sources.base import LISBON, Document
from evidencia.sources.ipma import FIRE_RISK
from test_gov_sources import clock  # noqa: F401  (a fixture)
from test_sources import STOPWORDS, FakeHttp, FakeResponse

FIXTURES = Path(__file__).parent / "fixtures"
IPMA = "https://api.ipma.pt/open-data"


def fixture(name):
    return (FIXTURES / name).read_bytes()


def journal_route(url, params):
    return fixture("dre1.xml" if "serie1" in url else "dre2.xml")


def ipma_route(url, params):
    if url.endswith("concelhos-20d.csv"):
        return fixture("concelhos.csv")
    if "/rcm/" in url:
        return fixture(url.rsplit("/", 1)[1])
    if url.endswith("CI_SNMB.geojson"):
        return fixture("bivalves.geojson")
    if url.endswith("distrits-islands.json"):
        return {"data": []}
    raise AssertionError(url)


def metro(route):
    source = MetroLisboa(FakeHttp(route), STOPWORDS)
    source.now = lambda: datetime(2026, 12, 23, 21, 30, tzinfo=LISBON)
    return source


def ipma(route):
    source = Ipma(FakeHttp(route), STOPWORDS)
    source.today = lambda: date(2026, 12, 23)
    return source


# source, its fixture, a question for it, the number of documents, and the url and text of the first
FEEDS = [
    (ProvedorJustica, "provedor.xml", "O que fez o Provedor de Justiça?", 3,
     "https://www.provedor-jus.pt/provedoria-de-justica-participa-em-encontro-no-ambito-do-premio-sakharov-2026/",
     "Notícia do Provedor de Justiça, secção Notícias, de 2026-12-18 16:46: Provedoria de Justiça participa em "
     "encontro no âmbito do Prémio Sakharov 2026."),
    (Ina, "ina.xml", "Que cursos tem o INA?", 2,
     "https://www.ina.pt/blog/2026/12/22/ina-e-icjp-promovem-curso-esg-e-ods-obrigacoes-das-empresas-e-"
     "administracao-publica-depois-do-omnibus/",
     "Notícia do Instituto Nacional de Administração (INA), secção Formação, de 2026-12-22 16:07: INA e ICJP "
     "promovem curso ESG e ODS – Obrigações das Empresas e Administração Pública depois do “Omnibus”."),
    (Adse, "adse.xml", "O que há de novo na ADSE?", 3,
     "https://www2.adse.pt/noticias/recomendacoes/fisioterapia-5-regras-essenciais-para-evitar-problemas-no-reembolso/",
     "Notícia da ADSE, secção Recomendações, de 2026-12-16 11:15: Fisioterapia: 5 regras essenciais para evitar "
     "problemas no reembolso."),
    (Cig, "cig.xml", "O que diz a CIG sobre violência doméstica?", 3,
     "https://www.cig.gov.pt/2026/12/cig-divulga-relatorio-anual-da-rnavvd-2025-e-disponibiliza-dashboard-de-indicadores/",
     "Notícia da Comissão para a Cidadania e a Igualdade de Género (CIG), secção Notícias, de 2026-12-21 15:07: CIG "
     "divulga Relatório Anual da RNAVVD 2025 e disponibiliza dashboard de indicadores."),
    (Concorrencia, "adc.xml", "Que coimas aplicou a Autoridade da Concorrência?", 3,
     "https://www.concorrencia.pt/pt/artigos/grupo-boluda-notifica-aquisicao-do-controlo-exclusivo-sobre-sociedades-"
     "tinita-transportes-e",
     "Notícia da Autoridade da Concorrência, de 2026-12-22: Grupo Boluda notifica a aquisição do controlo exclusivo "
     "sobre as sociedades Tinita – Transportes e Reboques Marítimos, Rebonave – Reboques e Assistência Naval e "
     "Multisub – Serviços de Mergulho Profissional."),
    (Inem, "inem.xml", "Há novidades do INEM?", 3,
     "https://www.inem.pt/2026/12/23/mensagem-do-cd-do-inem-obrigado-por-fazerem-parte-desta-missao/",
     "Notícia do INEM, secção Notícias, de 2026-12-23 16:57: Mensagem do CD do INEM: Obrigado por fazerem parte desta "
     "missão!."),
    (Insa, "insa.xml", "Como está a gripe em Portugal?", 3,
     "https://www.insa.min-saude.pt/instituto-ricardo-jorge-promove-1as-jornadas-dos-laboratorios-regionais-de-saude-"
     "publica-2/",
     "Notícia do Instituto Ricardo Jorge (INSA), secção Notícias, de 2026-12-21 21:13: Instituto Ricardo Jorge "
     "promove 1as Jornadas dos Laboratórios Regionais de Saúde Pública."),
    (RecuperarPortugal, "prr.json", "Há novidades do PRR?", 3,
     "https://recuperarportugal.gov.pt/2026/12/23/novo-acesso-em-ansiao-melhora-ligacao-do-parque-empresarial-do-"
     "campores-ao-ic8/",
     "Notícia do Recuperar Portugal (PRR), de 2026-12-23 16:31: Novo acesso em Ansião melhora ligação do Parque "
     "Empresarial do Camporês ao IC8."),
    (FctNoticias, "fct.json", "Quando abrem as bolsas de doutoramento da FCT?", 3,
     "https://www.fct.pt/parceria-europeia-era4health-lanca-concurso-transnacional-de-2027/",
     "Notícia da Fundação para a Ciência e a Tecnologia (FCT), de 2026-12-23 15:51: Parceria Europeia ERA4Health "
     "lança concurso transnacional de 2027."),
    (Ttsl, "ttsl.json", "Há greve nos barcos do Barreiro?", 3, "https://ttsl.pt/ttsl-simplifica-tarifario-em-2027/",
     "Notícia da Transtejo Soflusa (barcos de Lisboa), de 2026-12-22 18:30: TTSL simplifica tarifário em 2027."),
]
BY_CLASS = [pytest.param(*row, id=row[0].name) for row in FEEDS]


@pytest.mark.parametrize("cls, reply, question, count, url, text", BY_CLASS)
def test_a_feed_gives_each_headline_with_its_date_and_link(cls, reply, question, count, url, text):
    docs = cls(FakeHttp(lambda u, params: fixture(reply)), STOPWORDS).fetch(question)
    assert len(docs) == count
    assert (docs[0].url, docs[0].text) == (url, text)


@pytest.mark.parametrize("cls, reply, question, count, url, text", BY_CLASS)
def test_a_feed_is_not_asked_an_unrelated_question(cls, reply, question, count, url, text):
    http = FakeHttp(lambda u, params: fixture(reply))
    assert cls(http, STOPWORDS).fetch("Qual é a capital de Portugal?") == []
    assert http.calls == []


@pytest.mark.parametrize("cls, reply, question, count, url, text", BY_CLASS)
def test_an_empty_feed_adds_nothing(cls, reply, question, count, url, text):
    empty = b"[]" if reply.endswith(".json") else b"<rss><channel><title>x</title></channel></rss>"
    assert cls(FakeHttp(lambda u, params: empty), STOPWORDS).search(question, 3) == []


@pytest.mark.parametrize("cls, reply, question, count, url, text", BY_CLASS)
def test_a_changed_reply_of_a_feed_is_a_fault(cls, reply, question, count, url, text):
    if reply.endswith(".json"):
        changed = [b'{"code": "rest_no_route"}', b'[{"link": "https://x.pt"}]']
    else:
        changed = [b"<html><body>x</body></html>", b"<rss><channel><item><name>x</name></item></channel></rss>"]
    for body in changed:
        source = cls(FakeHttp(lambda u, params: body), STOPWORDS)
        with pytest.raises(SourceFault):
            source.search(question, 3)
        assert source.health()["faults"] == 1


@pytest.mark.parametrize("cls, reply, question, count, url, text", BY_CLASS)
def test_a_feed_is_read_again_after_its_lifetime(clock, cls, reply, question, count, url, text):
    http = FakeHttp(lambda u, params: fixture(reply))
    source = cls(http, STOPWORDS)
    source.search(question, 2)
    clock[0] += source.cache_ttl - 1
    source.search(question, 2)
    assert len(http.calls) == 1
    clock[0] += 2
    source.search(question, 2)
    assert len(http.calls) == 2


def test_the_boats_are_read_every_five_minutes_and_the_other_news_every_hour():
    assert (Ttsl.cache_ttl, Ttsl.lists_ttl) == (300, 300)
    assert {(row[0].cache_ttl, row[0].lists_ttl) for row in FEEDS if row[0] is not Ttsl} == {(3600, 3600)}


def test_wordpress_asks_for_the_latest_posts_with_the_fields_it_reads():
    http = FakeHttp(lambda u, params: fixture("prr.json"))
    RecuperarPortugal(http, STOPWORDS).fetch("prr")
    assert http.calls == [("https://recuperarportugal.gov.pt/wp-json/wp/v2/posts",
                           {"per_page": 50, "_fields": "date_gmt,link,title"})]


def test_journal_gives_each_act_with_body_summary_date_and_link():
    http = FakeHttp(journal_route)
    docs = DiarioDaRepublica(http, STOPWORDS).fetch("O que saiu hoje em Diário da República?")
    assert [url for url, _ in http.calls] == list(DiarioDaRepublica.feeds)
    assert len(docs) == 5
    assert (docs[1].title, docs[1].url) == (
        "Portaria n.º 583-A/2026/1", "https://diariodarepublica.pt/dr/detalhe/portaria/583-a-2026-1207374455")
    assert docs[1].text == (
        "Portaria n.º 583-A/2026/1, publicado no Diário da República n.º 247/2026, Suplemento, Série I de 2026-12-23. "
        "Finanças e Ambiente e Energia Procede à revisão e fixação das taxas unitárias do imposto sobre os produtos "
        "petrolíferos e energéticos.")
    assert "Série II de 2026-12-23" in docs[3].text


@pytest.mark.parametrize("question", [
    "O que saiu hoje em Diário da República?", "Que diplomas foram publicados sobre habitação esta semana?",
    "Saiu alguma portaria sobre rendas?", "Que leis foram publicadas hoje?"])
def test_journal_answers_a_question_about_published_acts(question):
    assert DiarioDaRepublica(FakeHttp(journal_route), STOPWORDS).fetch(question)


@pytest.mark.parametrize("question", ["Qual é a capital de Portugal?", "O que diz a lei da gravidade?"])
def test_journal_is_not_asked_an_unrelated_question(question):
    http = FakeHttp(journal_route)
    assert DiarioDaRepublica(http, STOPWORDS).fetch(question) == []
    assert http.calls == []


def test_journal_with_no_acts_today_adds_nothing():
    empty = b"<rss><channel><title>x</title></channel></rss>"
    assert DiarioDaRepublica(FakeHttp(lambda u, params: empty), STOPWORDS).search("diário da república", 3) == []


@pytest.mark.parametrize("body", [
    b"<html><body>x</body></html>",
    b"<rss><channel><item><title>Portaria</title><link>https://x.pt</link><description>d</description></item></channel></rss>"])
def test_journal_with_a_changed_reply_is_a_fault(body):
    with pytest.raises(SourceFault):
        DiarioDaRepublica(FakeHttp(lambda u, params: body), STOPWORDS).search("diário da república", 3)


def test_journal_with_one_series_changed_is_a_fault_not_half_an_answer():
    changed = b"<rss><channel><item><title>x</title></item></channel></rss>"
    route = lambda u, params: changed if "serie2" in u else fixture("dre1.xml")
    with pytest.raises(SourceFault):
        DiarioDaRepublica(FakeHttp(route), STOPWORDS).search("diário da república", 3)


def test_journal_is_read_again_after_an_hour(clock):
    http = FakeHttp(journal_route)
    source = DiarioDaRepublica(http, STOPWORDS)
    source.search("diário da república", 2)
    clock[0] += 3599
    source.search("diário da república", 2)
    assert len(http.calls) == 2
    clock[0] += 2
    source.search("diário da república", 2)
    assert len(http.calls) == 4


def test_metro_states_each_line_with_the_time_it_was_read():
    docs = metro(lambda u, params: fixture("metro.json")).fetch("A linha verde do metro está a funcionar?")
    assert [d.title for d in docs] == [f"Linha {c} do Metro de Lisboa" for c in ("amarela", "azul", "verde", "vermelha")]
    assert (docs[2].url, docs[2].text) == (
        "https://www.metrolisboa.pt",
        "Linha verde do Metro de Lisboa, estado em 2026-12-23 21:30: circulação normal.")


def test_metro_quotes_the_notice_of_a_line_that_does_not_run_normally():
    reply = json.loads(fixture("metro.json"))
    reply["resposta"]["azul"] = " Circulação interrompida."
    docs = metro(lambda u, params: reply).fetch("greve no metro")
    assert docs[1].text == ("Linha azul do Metro de Lisboa, estado em 2026-12-23 21:30: o operador indica: "
                            "Circulação interrompida.")


@pytest.mark.parametrize("question", ["Qual é o preço do metro quadrado em Lisboa?", "Como está o metro do Porto?",
                                      "Quantos metros tem a Torre de Belém?", "Qual é a capital de Portugal?"])
def test_metro_is_not_asked_an_unrelated_question(question):
    source = metro(lambda u, params: fixture("metro.json"))
    assert source.fetch(question) == []
    assert source.http.calls == []


@pytest.mark.parametrize("reply, error", [
    (b"", SourceUnavailable), ({"codigo": "500", "resposta": dict.fromkeys(("amarela", "azul", "verde", "vermelha"), " Ok")},
                               SourceFault),
    ({}, SourceFault), ({"codigo": "200", "resposta": {}}, SourceFault), ([1], SourceFault)])
def test_metro_with_an_unreadable_reply_adds_no_state(reply, error):
    with pytest.raises(error):
        metro(lambda u, params: reply).search("greve no metro", 2)


def test_metro_is_read_again_after_a_minute(clock):
    source = metro(lambda u, params: fixture("metro.json"))
    source.search("greve no metro", 2)
    clock[0] += 59
    source.search("greve no metro", 2)
    assert len(source.http.calls) == 1
    clock[0] += 2
    source.search("greve no metro", 2)
    assert len(source.http.calls) == 2


def test_ipma_gives_the_fire_risk_of_a_municipality_for_three_days():
    docs = ipma(ipma_route).fetch("Qual é o risco de incêndio em Mação hoje?")
    assert [d.title for d in docs] == ["Risco de incêndio rural em Mação"]
    assert docs[0].url == "https://www.ipma.pt/pt/riscoincendio/rcm.pt/"
    assert docs[0].text.split("\n\n")[0] == ("Risco de incêndio rural previsto pelo IPMA para o município de Mação, "
                                             "quarta-feira, 2026-12-23 (hoje): reduzido (nível 1 de 5).")
    assert len(docs[0].text.split("\n\n")) == 3


@pytest.mark.parametrize("level, word", [(2, "moderado"), (5, "máximo")])
def test_ipma_names_each_fire_risk_level(level, word):
    def route(url, params):
        if "/rcm/" in url:
            reply = json.loads(fixture(url.rsplit("/", 1)[1]))
            reply["local"]["1413"]["data"]["rcm"] = level
            return reply
        return ipma_route(url, params)
    assert ipma(route).fetch("perigo de incendio em macao")[0].text.split("\n\n")[0].endswith(f"{word} (nível {level} de 5).")


def test_ipma_reads_no_fire_risk_for_a_question_about_a_fire_or_a_place_it_does_not_list():
    source = ipma(ipma_route)
    assert source.fetch("Quando houve um incêndio em Mação?") == []
    assert source.fetch("Qual é o risco de incêndio em Narnia?") == []
    assert not [url for url, _ in source.http.calls if "/rcm/" in url]


@pytest.mark.parametrize("part, body", [("/rcm/", {"dataPrev": "2026-12-23", "local": {}}), ("concelhos", b"<html>x</html>\n<p>\n")])
def test_ipma_with_a_changed_fire_risk_reply_is_a_fault(part, body):
    route = lambda url, params: body if part in url else ipma_route(url, params)
    with pytest.raises(SourceFault):
        ipma(route).search("Qual é o risco de incêndio em Mação?", 2)


def test_ipma_gives_the_shellfish_bans_of_the_named_waters():
    docs = ipma(ipma_route).fetch("Posso apanhar bivalves na Ria Formosa?")
    assert [(d.title, d.url) for d in docs] == [
        ("Apanha de bivalves: Ria Formosa, Tavira", "https://www.ipma.pt/pt/pescas/bivalves/")]
    assert docs[0].text == (
        "Boletim do IPMA de 2026-12-23 sobre a apanha de moluscos bivalves, zona Ria Formosa, Tavira (TAV, região "
        "Algarve): apanha interdita de Berbigão; apanha permitida de Ostra-japonesa/gigante, Mexilhão, Amêijoa-boa.")


def test_ipma_gives_every_zone_when_the_question_names_none():
    assert len(ipma(ipma_route).fetch("Onde é proibido apanhar ameijoas?")) == 3


@pytest.mark.parametrize("question", ["Onde se come bom marisco em Faro?", "Posso apanhar cogumelos?"])
def test_ipma_is_not_asked_the_bans_by_an_unrelated_question(question):
    source = ipma(ipma_route)
    source.fetch(question)
    assert not [url for url, _ in source.http.calls if "CI_SNMB" in url]


def test_ipma_with_a_changed_bulletin_is_a_fault():
    route = lambda url, params: {"features": []} if "CI_SNMB" in url else ipma_route(url, params)
    with pytest.raises(SourceFault):
        ipma(route).search("Posso apanhar bivalves?", 2)


def test_ipma_reads_the_fire_risk_and_the_bans_again_after_ten_minutes(clock):
    source = ipma(ipma_route)
    reads = lambda: sum("/rcm/" in url or "CI_SNMB" in url for url, _ in source.http.calls)
    question = "Qual é o risco de incêndio em Mação e posso apanhar bivalves?"
    source.search(question, 2)
    assert reads() == 4
    clock[0] += 599
    source.search(question, 2)
    assert reads() == 4
    clock[0] += 2
    source.search(question, 2)
    assert reads() == 8


ERROR_PAGES = [
    b"<!DOCTYPE html><html><head><meta charset=utf-8></head><body><br><p>Erro</body></html>",     # not XML
    b"\xef\xbb\xbf \n<html lang=pt><body>Manuten\xc3\xa7\xc3\xa3o</html>",
    b'<?xml version="1.0"?><!-- cache --><!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" "x.dtd">'
    b'<html xmlns="http://www.w3.org/1999/xhtml"><body/></html>',
]


@pytest.mark.parametrize("body", ERROR_PAGES)
@pytest.mark.parametrize("cls, question", [(RtpNoticias, "Há greve nos comboios?"), (Inem, "Há novidades do INEM?"),
                                           (DiarioDaRepublica, "Que decretos saíram hoje?")])
def test_an_html_page_in_place_of_a_feed_is_a_fault_not_an_empty_result(cls, question, body):
    source = cls(FakeHttp(lambda u, params: body), STOPWORDS)
    with pytest.raises(SourceFault):
        source.search(question, 3)
    assert source.health()["faults"] == 1


def test_a_feed_that_is_cut_short_is_an_outage_not_a_fault():
    source = RtpNoticias(FakeHttp(lambda u, params: b"<rss><channel><item>"), STOPWORDS)
    with pytest.raises(SourceUnavailable) as e:
        source.search("Há greve?", 3)
    assert not isinstance(e.value, SourceFault)


NOTE = ("Só está disponível a última edição de cada série do Diário da República: os atos de outros dias não estão "
        "incluídos.")


@pytest.mark.parametrize("question", [
    "O que saiu no Diário da República esta semana?", "Que decretos foram publicados este mês?",
    "Que portarias saíram ontem?", "Que diplomas saíram no dia 3?", "Que decretos saíram a 3 de março?",
    "O que diz o Decreto-Lei n.º 5/2026?", "O que diz a Portaria n.º 12?", "O que diz o Decreto-Lei 102-D/2020?", "Que leis foram publicadas em 2025?"])
def test_journal_says_that_it_holds_only_the_latest_edition(question):
    source = DiarioDaRepublica(FakeHttp(journal_route), STOPWORDS)
    plain_docs = source.acts
    docs = source.fetch(question)
    assert [d.url for d in docs] == [d.url for d in plain_docs] and docs
    assert [d.text for d in docs] == [f"{NOTE} {act.text}" for act in plain_docs]


@pytest.mark.parametrize("question", ["Que decretos saíram hoje no Diário da República?", "Que portarias foram publicadas?"])
def test_journal_adds_no_note_to_a_question_about_the_latest_acts(question):
    docs = DiarioDaRepublica(FakeHttp(journal_route), STOPWORDS).fetch(question)
    assert docs and not any("última edição" in d.text for d in docs)


# the class, its fixtures, a question, the number of documents, and the url and text of the first
LISTINGS = [
    (Cnpd, "cnpd.html", "O que anunciou a CNPD?", 3,
     "https://www.cnpd.pt/comunicacao-publica/noticias/cnpd-esteve-presente-na-cerimonia-de-entrega-do-premio-de-"
     "direitos-humanos-2026/",
     "Notícia da Comissão Nacional de Proteção de Dados (CNPD), de 2026-12-22: CNPD esteve presente na cerimónia de "
     "entrega do Prémio de Direitos Humanos 2026."),
    (Erc, "erc.html", "O que decidiu a ERC?", 2,
     "https://www.erc.pt/pt/a-erc/noticias/conselho-consultivo-discute-aplicacao-do-dsa-e-destaca-novas-regras-europei/",
     "Notícia da Entidade Reguladora para a Comunicação Social (ERC), de 2026-12-21: Conselho Consultivo da ERC debate "
     "os desafios da regulação e da sustentabilidade dos media. O encontro reuniu representantes de diversas entidades "
     "ligadas à comunicação social e a setores conexos, proporcionando um espaço de reflexão e partilha de perspetivas "
     "sobre os atuais desafios do setor."),
    (PortalGoverno, "portal-governo.html", "O que anunciou o Governo?", 2,
     "https://portugal.gov.pt/gc25/comunicacao/noticias/conselho-de-ministros-governo-aloca-mais-de-tres-mil-milhoes-"
     "de-euros-a-ciencia",
     "Notícia em destaque no Portal do Governo: Conselho de Ministros - Governo aloca mais de três mil milhões de euros "
     "à ciência."),
]


@pytest.mark.parametrize("cls, reply, question, count, url, text", LISTINGS)
def test_a_listing_page_gives_each_item_with_date_link_and_summary(cls, reply, question, count, url, text):
    http = FakeHttp(lambda u, params: fixture(reply))
    docs = cls(http, STOPWORDS).fetch(question)
    assert (len(docs), docs[0].url, docs[0].text) == (count, url, text)
    assert [u for u, _ in http.calls] == [cls.page]


def test_cnpd_reads_each_shape_of_card():
    docs = Cnpd(FakeHttp(lambda u, params: fixture("cnpd.html")), STOPWORDS).fetch("RGPD")
    assert [d.title for d in docs] == [
        "CNPD esteve presente na cerimónia de entrega do Prémio de Direitos Humanos 2026",
        "CNPD participa na 3.ª Reunião dos Grupos de Trabalho da Rede Ibero-Americana de Proteção de Dados",
        "Webinar sobre o Impacto da Inteligência Artificial e a sua Regulação em Matéria de Proteção de Dados"]
    assert docs[1].text.endswith("de Proteção de Dados. A RIPD foi criada em 2003.")
    assert docs[1].url == ("https://www.cnpd.pt/comunicacao-publica/noticias/cnpd-participa-na-3-ª-reunião-dos-grupos-de-"
                           "trabalho-da-rede-ibero-americana-de-proteção-de-dados/")


@pytest.mark.parametrize("cls, reply, question, count, url, text", LISTINGS)
def test_a_listing_is_not_asked_an_unrelated_question(cls, reply, question, count, url, text):
    http = FakeHttp(lambda u, params: fixture(reply))
    assert cls(http, STOPWORDS).fetch("Qual é a capital de Portugal?") == []
    assert http.calls == []


@pytest.mark.parametrize("cls, reply, question, count, url, text", LISTINGS)
@pytest.mark.parametrize("body", [b"", b"<!DOCTYPE html><html><body><a href='/x'>Erro</a></body></html>"])
def test_a_listing_page_without_items_is_a_fault(cls, reply, question, count, url, text, body):
    source = cls(FakeHttp(lambda u, params: body), STOPWORDS)
    with pytest.raises(SourceFault):
        source.search(question, 3)
    assert source.health()["faults"] == 1


@pytest.mark.parametrize("cls, reply, question, count, url, text", LISTINGS)
def test_a_listing_is_read_at_most_once_an_hour(clock, cls, reply, question, count, url, text):
    http = FakeHttp(lambda u, params: fixture(reply))
    source = cls(http, STOPWORDS)
    source.search(question, 2)
    clock[0] += 3599
    source.search(question + " E mais?", 2)
    assert len(http.calls) == 1
    clock[0] += 2
    source.search(question, 2)
    assert len(http.calls) == 2


def portugal2030(route, today=date(2026, 12, 23)):
    source = Portugal2030(FakeHttp(route), STOPWORDS)
    source.today = lambda: today
    return source


def portugal2030_route(url, params):
    return fixture("aviso2030.json" if url.endswith("/aviso") else "posts2030.json")


def test_portugal_2030_gives_the_open_calls_and_then_the_news():
    docs = portugal2030(portugal2030_route).fetch("Que fundos europeus há para empresas?")
    assert len(docs) == 3
    assert (docs[0].url, docs[0].text) == (
        "https://portugal2030.pt/aviso/contratacao-de-recursos-humanos-altamente-qualificados-por-pme-outros-territorios/",
        "Aviso do Portugal 2030 FA0254/2025 (ALENTEJO2030): Contratação de Recursos Humanos Altamente Qualificados por "
        "PME – Outros Territórios. Candidaturas de 2026-09-21 a 2027-02-22.")
    assert docs[1].text == ("Notícia do Portugal 2030, de 2026-12-22 13:19: Novo Regulamento Geral de Isenção por "
                            "Categoria, aplicável a partir de 1 de janeiro de 2027.")


@pytest.mark.parametrize("today, calls", [(date(2027, 2, 22), 1), (date(2027, 2, 23), 0)])
def test_a_call_is_open_up_to_its_closing_day(today, calls):
    docs = portugal2030(portugal2030_route, today).fetch("Portugal 2030")
    assert sum(d.text.startswith("Aviso") for d in docs) == calls


@pytest.mark.parametrize("first, pages", [(100, [1, 2]), (99, [1])])
def test_portugal_2030_reads_a_second_page_of_calls_only_after_a_full_one(first, pages):
    call = json.loads(fixture("aviso2030.json"))[0]
    source = portugal2030(lambda u, params: ([call] * first if params["page"] == 1 else [])
                          if u.endswith("/aviso") else fixture("posts2030.json"))
    source.fetch("PT2030")
    assert [p["page"] for u, p in source.http.calls if u.endswith("/aviso")] == pages


def test_portugal_2030_is_not_asked_an_unrelated_question():
    source = portugal2030(portugal2030_route)
    assert source.fetch("Qual é a capital de Portugal?") == [] and source.http.calls == []


@pytest.mark.parametrize("calls", [{"code": "rest_no_route"}, [{"link": "https://x.pt"}],
                                   [{"link": "https://x.pt", "title": {"rendered": "x"}, "acf": []}]])
def test_portugal_2030_with_a_changed_reply_is_a_fault(calls):
    source = portugal2030(lambda u, params: calls if u.endswith("/aviso") else fixture("posts2030.json"))
    with pytest.raises(SourceFault):
        source.search("Portugal 2030", 3)


class MetroApi(FakeHttp):
    def get(self, url, params=None, timeout=None, stream=False, headers=None):
        self.headers = headers
        return super().get(url, params, timeout, stream)


def test_metro_with_a_token_reads_the_official_api():
    """From the documentation, not from a live reply: it names the address and the bearer token. It gives no form of
    reply, so the fixture assumes the form of the operator's app."""
    source = MetroLisboa(MetroApi(lambda u, params: fixture("metro.json")), STOPWORDS)
    source.token = "t0k"
    docs = source.fetch("greve no metro")
    assert [u for u, _ in source.http.calls] == [
        "https://api.metrolisboa.pt:8243/estadoServicoML/1.0.1/estadoLinha/todos"]
    assert source.http.headers == {"Authorization": "Bearer t0k"}
    assert len(docs) == 4 and docs[0].text.endswith("circulação normal.")


def test_metro_without_a_token_reads_the_app_and_sends_none():
    source = metro(lambda u, params: fixture("metro.json"))
    source.fetch("greve no metro")
    assert [u for u, _ in source.http.calls] == ["https://app.metrolisboa.pt/status/getLinhas.php"]


class Operator(BaseHTTPRequestHandler):
    """Refuses a request without the token, as the API gateway does."""
    def do_GET(self):
        ok = self.headers.get("Authorization") == "Bearer t0k"
        body = fixture("metro.json") if ok else b"<ams:fault/>"
        self.send_response(200 if ok else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def operator():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Operator)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/todos"
    server.shutdown()


@pytest.mark.parametrize("token", ["t0k", "old"])
def test_the_token_reaches_the_operator_through_the_session(operator, token):
    source = build_sources(["metro-lisboa"], "evidencia-test", STOPWORDS, "pt-PT", 5,
                           metro_lisboa_token=token)["metro-lisboa"]
    source.official = operator
    if token == "old":
        with pytest.raises(SourceUnavailable):
            source.search("greve no metro", 2)
    else:
        assert source.search("greve no metro", 2)


def test_the_metro_token_comes_from_the_file_or_the_environment_and_reaches_the_source(tmp_path):
    path = tmp_path / "evidencia.toml"
    path.write_text('metro_lisboa_token = "file"\n')
    assert Config.load(str(path), env={}).metro_lisboa_token == "file"
    config = Config.load(str(path), env={"EVIDENCIA_METRO_LISBOA_TOKEN": "env"})
    assert config.metro_lisboa_token == "env"
    assert Config().metro_lisboa_token is None
    with pytest.raises(ValueError, match="metro_lisboa_token is empty"):
        Config(metro_lisboa_token="")
    built = Evidencia(Config(metro_lisboa_token="t0k", sources=["metro-lisboa"]), decision=object(), chat=object()).sources
    assert built["metro-lisboa"].token == "t0k"


def rss_feed(*items, head=""):
    return f"{head}<rss><channel>{''.join(items)}</channel></rss>".encode()


def rss_item(title="Título", link="https://www.inem.pt/a", extra=""):
    return f"<item><title>{title}</title><link>{link}</link>{extra}</item>"


def quick(source, question, seconds=1.0):
    start = time.process_time()
    try:
        docs = source.fetch(question)
    except SourceFault:
        docs = None
    assert time.process_time() - start < seconds
    return docs


def test_comments_before_a_feed_are_read_in_linear_time():
    body = rss_feed(rss_item(), head="<!-- c -->" * 2000)
    docs = quick(Inem(FakeHttp(lambda u, params: body), STOPWORDS), "INEM", 0.05)
    assert len(docs) == 1


def test_a_feed_that_holds_html_in_cdata_is_a_feed():
    body = rss_feed(rss_item(extra="<description><![CDATA[<html><body>x</body></html>]]></description>"),
                    head="<!-- <html> -->")
    assert [d.title for d in Inem(FakeHttp(lambda u, params: body), STOPWORDS).fetch("INEM")] == ["Título"]


def card(title="", link="/comunicacao-publica/noticias/a/", date="<div class='c-card-date'>01/02/2026</div>", extra=""):
    return (f"<div class='c-card'><a href='{link}'>{date}<div class='c-card-header'>{title}</div>{extra}</a></div>")


def listing(body, cls=Cnpd):
    return cls(FakeHttp(lambda u, params: body.encode()), STOPWORDS)


@pytest.mark.parametrize("cls", [Cnpd, Erc, PortalGoverno])
@pytest.mark.parametrize("body", [
    "<a href='/comunicacao-publica/noticias/x'>" * 45_000,
    "<div class='c-card'><div class='news__article'><a class='news__article__title' href='/a'>T</a></div></div>" * 19_000,
    "<" * 100_000,
    "<div class='c-card'><div class='news__article'>" + "<div><a href='/x'>t" * 30_000,
], ids=["unclosed anchors", "titles without dates", "angle brackets", "one item that never ends"])
def test_a_large_broken_page_is_read_in_linear_time(cls, body):
    question = {Cnpd: "CNPD", Erc: "ERC", PortalGoverno: "conselho de ministros"}[cls]
    quick(listing(body[:2_000_000], cls), question)


def test_a_large_run_of_angle_brackets_in_a_post_title_is_read_in_linear_time():
    posts = [{"date_gmt": "2026-12-01T10:00:00", "link": "https://ttsl.pt/a", "title": {"rendered": "<" * 100_000}}]
    quick(Ttsl(FakeHttp(lambda u, params: posts), STOPWORDS), "TTSL")


DIRTY = ("Antes <script>var k='INJETADO';</script><style>.x{}</style><b>depois</b>\u202e\u2066\x07 fim")


def test_no_script_style_or_control_character_reaches_a_passage():
    escaped = DIRTY.replace("\x07", "").replace("<", "&lt;").replace(">", "&gt;")
    feed = rss_feed(rss_item(escaped, extra=f"<category>{escaped}</category>"))
    posts = [{"date_gmt": "2026-12-01T10:00:00", "link": "https://ttsl.pt/a", "title": {"rendered": DIRTY}}]
    journal = rss_feed(rss_item("Portaria n.º 1/2026 - Diário da República n.º 2/2026, Série I de 2026-01-03",
                                "https://diariodarepublica.pt/a", f"<description>{escaped}</description>"))
    docs = [*Inem(FakeHttp(lambda u, params: feed), STOPWORDS).fetch("INEM"),
            *Ttsl(FakeHttp(lambda u, params: posts), STOPWORDS).fetch("TTSL"),
            *DiarioDaRepublica(FakeHttp(lambda u, params: journal), STOPWORDS).fetch("diário da república"),
            *listing(card(DIRTY, extra=f"<p class='c-card-text'>{DIRTY}</p>")).fetch("CNPD")]
    assert len(docs) == 5
    for doc in docs:
        assert "Antes depois fim" in doc.text
        assert not any(bad in doc.text + doc.title for bad in ("INJETADO", ".x{}", "<", "\u202e", "\u2066", "\x07"))


@pytest.mark.parametrize("date_part", ["", "<div class='c-card-date'>31/02/2026</div>",
                                       "<div class='c-card-date'>ontem</div>"])
def test_a_listing_item_without_a_readable_date_is_kept_without_one(date_part):
    docs = listing(card("Sem data", date=date_part) + card("Com data")).fetch("CNPD")
    assert [d.text.split(" (CNPD)")[1] for d in docs] == [": Sem data.", ", de 2026-02-01: Com data."]


@pytest.mark.parametrize("when", ["", "<pubDate>30-02-2026</pubDate>", "<pubDate>hoje</pubDate>"])
def test_a_competition_item_without_a_readable_date_is_kept_without_one(when):
    feed = rss_feed(rss_item("Sem data", "https://www.concorrencia.pt/a", when),
                    rss_item("Com data", "https://www.concorrencia.pt/b", "<pubDate>22-12-2026</pubDate>"))
    docs = Concorrencia(FakeHttp(lambda u, params: feed), STOPWORDS).fetch("Autoridade da Concorrência")
    assert [d.text for d in docs] == ["Notícia da Autoridade da Concorrência: Sem data.",
                                      "Notícia da Autoridade da Concorrência, de 2026-12-22: Com data."]


BAD_LINKS = ["javascript:alert(1)", "&#106;avascript:alert(1)", "data:text/html,x", "file:///etc/passwd",
             "//evil.example/x", "https://evil.example/x", "https://inem.pt.evil.example/x",
             "https://www.inem.pt@evil.example/x", "https://evil.example\\@www.inem.pt/x", "http://[", ""]


@pytest.mark.parametrize("link", BAD_LINKS)
def test_a_link_off_the_site_of_the_source_drops_its_item(link):
    feed = rss_feed(rss_item("Mau", link), rss_item("Bom", "/noticias/1"))
    host = "https://www.cnpd.pt"
    cards = card("Mau", link.replace("evil.example/x", "evil.example/comunicacao")) + card("Bom", "/a")
    posts = [{"date_gmt": "2026-12-01T10:00:00", "link": unescape(url), "title": {"rendered": title}}
             for title, url in (("Mau", link), ("Bom", "https://ttsl.pt/1"))]
    journal = rss_feed(*(rss_item(f"Portaria n.º {n}/2026 - Diário da República n.º 2/2026, Série I de 2026-01-03",
                                  url, "<description>x</description>")
                         for n, url in ((1, link), (2, "https://files.diariodarepublica.pt/2"))))
    for docs, urls in [
            (Inem(FakeHttp(lambda u, params: feed), STOPWORDS).fetch("INEM"), ["https://www.inem.pt/noticias/1"]),
            (listing(cards).fetch("CNPD"), [f"{host}/a"]),
            (Ttsl(FakeHttp(lambda u, params: posts), STOPWORDS).fetch("TTSL"), ["https://ttsl.pt/1"]),
            (DiarioDaRepublica(FakeHttp(lambda u, params: journal), STOPWORDS).fetch("diário da república")[::2],
             ["https://files.diariodarepublica.pt/2"])]:
        assert [d.url for d in docs] == urls


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,x", "file:///x", "//evil.example/x", "/x",
                                 "www.inem.pt/x", "https:///x"])
def test_a_document_takes_only_a_web_address(url):
    with pytest.raises(TypeError):
        Document("k", "t", url, "x")


@pytest.mark.parametrize("url", ["", "http://a.pt", "HTTPS://a.pt/b?c=d"])
def test_a_document_takes_an_empty_or_web_address(url):
    assert Document("k", "t", url, "x").url == url


def thirty(source, subject):
    for i in range(30):
        assert source.search(f"{subject} {i}", 2)


def requests_for(source, part):
    return sum(part in url for url, _ in source.http.calls)


def test_the_metro_is_downloaded_once_a_minute_for_all_questions(clock):
    source = metro(lambda u, params: fixture("metro.json"))
    thirty(source, "Há greve no metro?")
    clock[0] += 59
    source.search("greve no metro", 2)
    assert len(source.http.calls) == 1
    clock[0] += 2
    thirty(source, "A linha verde do metro funciona?")
    assert len(source.http.calls) == 2


@pytest.mark.parametrize("subject, part, files", [("Qual é o risco de incêndio em Mação?", "rcm-d", 3),
                                                  ("Posso apanhar amêijoa na Ria Formosa?", "CI_SNMB", 1)])
def test_the_fire_risk_and_the_bans_are_downloaded_once_in_ten_minutes(clock, subject, part, files):
    source = ipma(ipma_route)
    thirty(source, subject)
    clock[0] += 599
    source.search(subject, 2)
    assert requests_for(source, part) == files
    clock[0] += 2
    thirty(source, subject + " Outra vez.")
    assert requests_for(source, part) == 2 * files


@pytest.mark.parametrize("subject", ["Qual é o risco de incêndio em Mação?", "Posso apanhar amêijoa na Ria Formosa?"])
def test_an_old_fire_risk_or_ban_is_not_kept_when_it_cannot_be_read_again(clock, subject):
    down = []
    source = ipma(lambda u, params: requests.ConnectionError("down") if down else ipma_route(u, params))
    assert source.search(subject, 2)
    down.append(True)
    clock[0] += 601
    with pytest.raises(SourceUnavailable):
        source.search(subject, 2)


def towns(question):
    table = ("zid,zname\n" + "".join(f"{i},{n}\n" for i, n in enumerate(
        ["Porto", "Lagoa", "Gaia", "Vila Nova de Gaia", "Santa Maria da Feira", "Tomar", "Mação", "Ponte",
         "Ponte de Lima"]))).encode()
    source = ipma(lambda u, params: table if u.endswith(".csv") else {"data": []})
    return [name for _, name in source.towns(question)]


@pytest.mark.parametrize("question, found", [
    ("Qual é o risco de incêndio em Vila do Porto?", []),
    ("qual e o risco de incendio em vila do porto", []),
    ("Risco de incêndio em Lagoa, nos Açores?", []),
    ("Risco de incêndio em Lagoa, São Miguel?", []),
    ("Risco de incêndio na freguesia de Santa Marinha do Porto?", []),
    ("risco de incendio em santa marinha do porto", []),
    ("Risco de incêndio em Lagoa?", ["Lagoa"]),
    ("Risco de incêndio no Porto?", ["Porto"]),
    ("Risco de incêndio no concelho do Porto?", ["Porto"]),
    ("Risco de incêndio em Vila Nova de Gaia?", ["Vila Nova de Gaia"]),
    ("risco de incendio em vila nova de gaia", ["Vila Nova de Gaia"]),
    ("Risco de incêndio na Câmara Municipal de Vila Nova de Gaia?", ["Vila Nova de Gaia"]),
    ("Risco de incêndio em Santa Maria da Feira?", ["Santa Maria da Feira"]),
    ("Risco de incêndio em Ponte de Lima?", ["Ponte de Lima"]),
    ("Risco de incêndio em Tomar?", ["Tomar"]),
    ("Risco de incêndio: que cuidados tomar?", []),
])
def test_the_fire_risk_is_of_the_municipality_that_the_question_names(question, found):
    assert towns(question) == found


def test_ipma_gives_the_words_of_the_fire_risk_levels_as_the_institute_does():
    assert [FIRE_RISK[n] for n in (1, 2, 3, 4, 5)] == ["reduzido", "moderado", "elevado", "muito elevado", "máximo"]


@pytest.fixture
def builds(monkeypatch):
    built = []
    real = Collection._bm25_for
    monkeypatch.setattr(Collection, "_bm25_for", lambda self, passages: (built.append(len(passages)),
                                                                         real(self, passages))[1])
    return built


def journal_of(count, special=None):
    def item(n):
        body = "Aprova o regime dos faróis." if n == special else "Nomeia um júri."
        return rss_item(f"Portaria n.º {n}/2026 - Diário da República n.º 2/2026, Série I de 2026-01-03",
                        f"https://diariodarepublica.pt/{n}", f"<description>{body}</description>")
    serie1 = rss_feed(*(item(n) for n in range(count)))
    return DiarioDaRepublica(FakeHttp(lambda u, params: serie1 if "serie1" in u else rss_feed()), STOPWORDS)


def test_the_index_of_a_question_is_built_once(builds):
    journal_of(100).search("Que portarias foram publicadas?", 3)
    assert builds == [100]


def test_a_large_source_indexes_the_documents_that_hold_the_words_of_the_question(builds):
    hits = journal_of(300, special=250).search("Que portarias foram publicadas sobre faróis?", 3)
    assert builds == [100]
    assert hits[0].url == "https://diariodarepublica.pt/250"


@pytest.mark.parametrize("question", [
    "Que decretos saíram em março?", "Que decretos saíram em maio?", "Que portarias saíram em dezembro?",
    "Que decretos saíram na sexta-feira?", "Que portarias saíram na segunda?", "Que leis foram publicadas no sábado?",
    "Que diplomas saíram no ano passado?", "Que decretos saíram há três dias?", "Que decretos saíram há 3 dias?",
    "Que portarias saíram na quinzena passada?", "Que decretos saíram em 3/1?", "O que diz a portaria 12 de 2025?",
    "O que diz o Decreto-Lei número 45?"])
def test_journal_says_that_it_holds_only_the_latest_edition_for_an_earlier_day(question):
    docs = DiarioDaRepublica(FakeHttp(journal_route), STOPWORDS).fetch(question)
    assert docs and all(d.text.startswith(NOTE) for d in docs)


def test_a_metro_token_is_stripped_and_never_logged(caplog, operator):
    config = Config(metro_lisboa_token=" t0k\r\n", sources=["metro-lisboa"])
    assert config.metro_lisboa_token == "t0k" and "t0k" not in repr(config)
    source = build_sources(["metro-lisboa"], "ua", STOPWORDS, "pt-PT", 5,
                           metro_lisboa_token=config.metro_lisboa_token)["metro-lisboa"]
    source.official = operator
    with caplog.at_level(logging.DEBUG):
        assert source.search("greve no metro", 2)
    assert "t0k" not in caplog.text


@pytest.mark.parametrize("token", ["SEKRET tok", "SEKRET\ntok", "SEKRET\x00", "SEKRÉT"])
def test_a_token_that_cannot_be_sent_stops_the_start_without_being_printed(token):
    with pytest.raises(ValueError, match="metro_lisboa_token holds") as e:
        Config(metro_lisboa_token=token)
    assert "SEKR" not in str(e.value)


def metro_reply(**changes):
    reply = json.loads(fixture("metro.json"))
    reply["resposta"].update(changes.pop("lines", {}))
    reply.update(changes)
    return metro(lambda u, params: reply).fetch("greve no metro")


@pytest.mark.parametrize("state", ["", "  ", " ."])
def test_metro_says_when_the_operator_gives_no_state(state):
    assert metro_reply(lines={"azul": state})[1].text.endswith(": o operador não indica o estado.")


def test_metro_takes_a_numeric_code():
    assert len(metro_reply(codigo=200)) == 4


@pytest.mark.parametrize("calls, pages", [(100, 2), (200, 2)])
def test_portugal_2030_keeps_the_calls_that_fill_their_pages_exactly(wordpress_site, calls, pages):
    base, asked = wordpress_site
    Calls.count = calls
    source = build_sources(["portugal-2030"], "ua", STOPWORDS, "pt-PT", 5)["portugal-2030"]
    source.homepage, source.hosts, source.today = base, ("portugal2030.pt",), lambda: date(2026, 12, 23)
    docs = source.fetch("Portugal 2030")
    assert sum(d.text.startswith("Aviso") for d in docs) == calls
    assert sum("/aviso" in path for path in asked) == pages


class Calls(BaseHTTPRequestHandler):
    """The calls of a WordPress site, which answers 400 for a page after the last one."""
    count = 100
    asked: list = []

    def do_GET(self):
        self.asked.append(self.path)
        url = urlsplit(self.path)
        status, body = 200, fixture("posts2030.json")
        if url.path.endswith("/aviso"):
            page = int(parse_qs(url.query)["page"][0])
            call = json.loads(fixture("aviso2030.json"))[0]
            found = [call] * max(0, min(100, self.count - 100 * (page - 1)))
            status, body = (200, json.dumps(found).encode()) if found else (400, b'{"code": "rest_post_invalid_page_number"}')
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def wordpress_site():
    Calls.asked = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Calls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", Calls.asked
    server.shutdown()


@pytest.mark.parametrize("status, page", [(500, 2), (400, 1)])
def test_portugal_2030_fails_on_any_other_refused_page(status, page):
    call = json.loads(fixture("aviso2030.json"))[0]
    def route(url, params):
        if not url.endswith("/aviso"):
            return fixture("posts2030.json")
        return FakeResponse(b"{}", status) if params["page"] == page else [call] * 100
    with pytest.raises(SourceUnavailable):
        portugal2030(route).search("Portugal 2030", 3)
