"""The European Union sources, over trimmed replies of each service in ``fixtures/eu``. No test calls the network."""
import json
import time
from datetime import date
from pathlib import Path

import pytest
import requests

from evidencia.sources import (CATALOG, ComissaoEuropeia, ConselhoUe, Curia, Ema, EurLex, Europarl, Kohesio,
                               ParlamentoNoticias, Rasff, SafetyGate, SourceFault, Ted, YourEurope,
                               eu)
from evidencia.index import chunk
from evidencia.sources.ema import STATUS
from evidencia.sources.eu import lines
from evidencia.sources.eurlex import articles, celex_numbers
from test_sources import STOPWORDS, FakeHttp, FakeResponse

FIXTURES = Path(__file__).parent / "fixtures" / "eu"
EU_SOURCES = (EurLex, Curia, Europarl, ParlamentoNoticias, ConselhoUe, ComissaoEuropeia, YourEurope, SafetyGate, Rasff,
              Kohesio, Ted, Ema)


def raw(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def reply(name: str):
    return json.loads(raw(name))


class EuHttp(FakeHttp):
    """A FakeHttp that also records the headers of a GET; ``route`` gets them in ``params["headers"]``."""

    def get(self, url, params=None, timeout=None, stream=False, headers=None):
        return self._send(url, dict(params or {}) | ({"headers": headers} if headers else {}))


@pytest.fixture(autouse=True)
def no_pacing(monkeypatch):
    monkeypatch.setattr(eu, "INTERVAL", 0.0)
    monkeypatch.setattr(eu, "_next", {})      # the times of requests of earlier tests are on a real clock


def make(cls, route):
    return cls(EuHttp(route), STOPWORDS)


MISSING = FakeResponse(b"not found", 404)


def law_route(texts: dict, meta="meta-rgpd.json"):
    """CELLAR: ``texts`` maps (CELEX number, language) to a fixture; every other text is missing."""
    def route(url, params):
        if url == eu.SPARQL:
            query = params["query"]
            if "measure_national_implementing" in query:
                return reply("nim-1023.json")
            return reply(meta) if "32016R0679" in query else {"results": {"bindings": []}}
        key = (url.removeprefix(eu.CELLAR), params["headers"]["Accept-Language"])
        return raw(texts[key]) if key in texts else FakeResponse(b"not found", 404)
    return route


RGPD = {("02016R0679-20160504", "por"): "rgpd.xhtml", ("02016R0679-20160504", "eng"): "rgpd-en.xhtml",
        ("32016R0679", "por"): "rgpd.xhtml"}


def test_an_article_is_quoted_exactly_with_the_act_its_dates_and_the_portuguese_url():
    [doc] = make(EurLex, law_route(RGPD)).fetch("O que diz o artigo 17.º do RGPD?")
    assert doc.url == "https://eur-lex.europa.eu/legal-content/PT/TXT/?uri=CELEX:02016R0679-20160504"
    assert doc.title == "Regulamento (UE) 2016/679 do Parlamento Europeu e do Conselho (RGPD), artigo 17"
    assert doc.text.startswith("Regulamento (UE) 2016/679 do Parlamento Europeu e do Conselho (RGPD), artigo 17.º, "
                               "ato de 2016-04-27, versão consolidada de 2016-05-04:\n"
                               "Direito ao apagamento dos dados («direito a ser esquecido»)\n")
    # the point, its number and its superscript ordinal on one line, the words as the Official Journal has them
    assert ("1. O titular tem o direito de obter do responsável pelo tratamento o apagamento dos seus dados pessoais, "
            "sem demora injustificada, e este tem a obrigação de apagar os dados pessoais, sem demora injustificada, "
            "quando se aplique um dos seguintes motivos:") in doc.text
    assert "n.º 1" in doc.text
    assert "Direito à limitação do tratamento" not in doc.text and "Direito de retificação" not in doc.text


def test_a_nickname_and_a_celex_number_reach_the_same_act():
    by_name = make(EurLex, law_route(RGPD)).fetch("Artigo 17 do RGPD")
    by_celex = make(EurLex, law_route(RGPD)).fetch("Artigo 17 do ato 32016R0679")
    by_number = make(EurLex, law_route(RGPD)).fetch("Artigo 17 do Regulamento (UE) 2016/679")
    assert by_name == by_celex == by_number != []


@pytest.mark.parametrize("question, celex", [
    ("Diretiva 2019/1023", ["32019L1023"]),
    ("Regulamento (CE) n.º 261/2004", ["32004R0261"]),
    ("Regulamento (UE) n.º 1215/2012", ["32012R1215"]),
    ("Regulamento (CE) n.º 2006/2004", ["32004R2006", "32006R2004"]),
    ("Diretiva 95/46/CE", ["31995L0046"]),
    ("Que diz a Diretiva (UE) 2019/771?", ["32019L0771"]),
    ("O que é o AI Act?", ["32024R1689"]),
    ("O DSA e o DMA aplicam-se em Portugal?", ["32022R2065", "32022R1925"]),
    ("Regulamento n.º 12/2020 da Câmara", []),
    ("Lei n.º 9/2022", []),
    ("Decreto-Lei n.º 47/2019", []),
    ("A rua Dsantos tem 12/2020?", []),
])
def test_the_acts_a_question_names(question, celex):
    assert list(celex_numbers(question)) == celex


def test_an_article_that_does_not_exist_gives_no_passage_and_never_the_nearest():
    assert make(EurLex, law_route(RGPD)).fetch("O que diz o artigo 99 do RGPD?") == []
    assert make(EurLex, law_route(RGPD)).search("Artigo 19 do RGPD", 3) == []


def test_an_act_that_cellar_does_not_know_gives_no_passage():
    assert make(EurLex, law_route(RGPD)).fetch("Artigo 1 do Regulamento (UE) 2099/1") == []


def test_portuguese_is_read_before_english_and_english_says_so():
    source = make(EurLex, law_route(RGPD))
    [doc] = source.fetch("Artigo 17 do RGPD")
    assert [p["headers"]["Accept-Language"] for _, p in source.http.calls if "headers" in p] == ["por"]
    assert "Direito ao apagamento" in doc.text and "Right to erasure" not in doc.text

    [english] = make(EurLex, law_route({("02016R0679-20160504", "eng"): "rgpd-en.xhtml"})).fetch("Artigo 17 do RGPD")
    assert "Right to erasure" in english.text
    assert "não há versão em português, o texto é o inglês" in english.text
    assert english.url.startswith("https://eur-lex.europa.eu/legal-content/EN/")


def test_an_act_with_no_consolidated_version_says_it_has_no_amendments():
    def route(url, params):
        found = law_route({("32016R0679", "por"): "rgpd.xhtml"})(url, params)
        if url == eu.SPARQL:
            del found["results"]["bindings"][0]["cons"]
        return found
    [doc] = make(EurLex, route).fetch("Artigo 17 do RGPD")
    assert "ato de 2016-04-27, texto original sem alterações consolidadas:" in doc.text


@pytest.mark.parametrize("language, missing", [("por", "não tem em português,"), ("eng", "não tem em português nem em inglês")])
def test_a_consolidated_version_that_cellar_has_in_no_language_read_is_named(language, missing):
    texts = {("32016R0679", language): "rgpd.xhtml" if language == "por" else "rgpd-en.xhtml"}
    [doc] = make(EurLex, law_route(texts)).fetch("Artigo 17 do RGPD")
    assert "texto original; há uma versão consolidada de 2016-05-04, que o CELLAR" in doc.text
    assert missing.rstrip(",") in doc.text and "sem alterações consolidadas" not in doc.text
    assert doc.url.endswith("CELEX:32016R0679")


def test_only_a_consolidated_version_in_force_today_is_asked_for():
    source = make(EurLex, law_route(RGPD))
    source.fetch("Artigo 17 do RGPD")
    query = next(p["query"] for url, p in source.http.calls if url == eu.SPARQL)
    # a consolidation of another act that this one amends is not a version of this one
    assert (f'filter(strstarts(str(?cc), "02016R0679-") && str(?cc) <= "02016R0679-{date.today():%Y%m%d}")') in query


def test_an_act_without_an_article_gives_the_act_and_all_its_articles():
    docs = make(EurLex, law_route(RGPD)).fetch("O que é o RGPD?")
    assert [d.title.rsplit(" ", 1)[-1] for d in docs[1:]] == ["16", "17", "18", "61"]
    assert "relativo à proteção das pessoas singulares" in docs[0].text


def test_a_treaty_article_is_read_by_its_own_celex_number():
    route = law_route({("12016E101", "por"): "tfue-101.xhtml"})
    [doc] = make(EurLex, route).fetch("O que diz o artigo 101 do TFUE?")
    assert doc.url.endswith("CELEX:12016E101")
    assert "São incompatíveis com o mercado interno e proibidos todos os acordos entre empresas" in doc.text
    assert make(EurLex, route).fetch("O que diz o artigo 999 do TFUE?") == []


def test_the_national_measures_that_transpose_a_directive():
    docs = make(EurLex, law_route({})).fetch("Que lei transpôs a Diretiva 2019/1023?")
    assert docs[0].text == f"Portugal notificou {len(docs) - 1} medidas nacionais de transposição do ato 32019L1023 da União Europeia."
    assert docs[1].text.startswith("Medida nacional de Portugal que transpõe o ato 32019L1023 da União Europeia: "
                                   "Decreto-Lei n.º 87/2024, de 7 de novembro, Diário da República")
    assert docs[0].url == "https://eur-lex.europa.eu/legal-content/PT/NIM/?uri=CELEX:32019L1023"


def test_a_text_without_article_headings_is_a_fault_not_an_answer():
    route = law_route({("02016R0679-20160504", "por"): "youreurope-home.html"})
    with pytest.raises(SourceFault):
        make(EurLex, route).search("Artigo 17 do RGPD", 3)


def curia_route(url, params):
    return reply("curia-meta.json") if url == eu.SPARQL else raw("judgment.xhtml")


def test_a_judgment_by_case_number_gives_parties_subject_and_ruling():
    [doc] = make(Curia, curia_route).fetch("O que decidiu o processo C‑131/12?")
    assert doc.url == "https://eur-lex.europa.eu/legal-content/PT/TXT/?uri=CELEX:62012CJ0131"
    assert doc.text.startswith("Processo C-131/12, 2014-05-13:\nAcórdão do Tribunal de Justiça")
    assert "Google Spain SL" in doc.text
    ruling = doc.text.split("decisão do Tribunal:", 1)[1]
    assert "O artigo 2.º, alíneas b) e d), da Diretiva 95/46/CE" in ruling
    assert "Assinaturas" not in ruling


def test_a_case_cellar_does_not_have_gives_no_passage():
    assert make(Curia, lambda url, params: {"results": {"bindings": []}}).fetch("Processo C-1/99") == []


def europarl_route(url, params):
    if url.endswith("meps/show-current"):
        return reply("meps-pt.json")
    return reply("meps-bodies.json" if "corporate-bodies" in url else "meps-details.json")


def test_the_members_elected_in_portugal_are_the_twenty_one_with_party_group_and_committees():
    docs = make(Europarl, europarl_route).fetch("Quem são os eurodeputados portugueses?")
    assert docs[0].text.startswith("Portugal tem 21 deputados ao Parlamento Europeu")
    assert len(docs) == 22
    member = next(d for d in docs if d.title == "Lídia PEREIRA")
    assert "Partido nacional: Partido Social Democrata." in member.text
    assert "Grupo do Partido Popular Europeu" in member.text
    assert "Comissões parlamentares:" in member.text
    assert member.url == "https://www.europarl.europa.eu/meps/pt/197738"


def test_a_member_body_that_ended_is_not_named():
    source = make(Europarl, europarl_route)
    held = next(p for p in reply("meps-details.json")["data"] if p["identifier"] == "197738")
    ended = {m["organization"].split("/")[1] for m in held["hasMembership"]
             if m.get("memberDuring", {}).get("endDate", "9999") < date.today().isoformat()}
    running = {m["organization"].split("/")[1] for m in held["hasMembership"]
               if "endDate" not in m.get("memberDuring", {})}
    names = {b["identifier"]: b.get("prefLabel", {}).get("pt", "") for b in reply("meps-bodies.json")["data"]}
    member = next(d for d in source.fetch("eurodeputados") if d.title == "Lídia PEREIRA")
    for body in ended - running:
        assert not names.get(body) or names[body] not in member.text


def test_parliament_news_marks_a_release_that_is_only_in_english():
    docs = make(ParlamentoNoticias, lambda url, params: raw("ep-press.rss")).fetch("Que notícias há do Parlamento Europeu?")
    assert docs[0].text.startswith("Notícia da página do Parlamento Europeu")
    assert all(("Não há versão em português" in d.text) == d.title.startswith("Press release") for d in docs)
    assert any(d.title.startswith("Press release") for d in docs)


def test_council_press_releases_carry_their_date_and_link():
    docs = make(ConselhoUe, lambda url, params: raw("council.rss")).fetch("O que anunciou o Conselho Europeu?")
    assert docs[0].url.startswith("https://www.consilium.europa.eu/pt/press/press-releases/2026/12/23/")
    assert docs[0].text.startswith("Notícia da página do Conselho da UE, secção Sanções, de 2026-12-23")


def test_commission_releases_are_searched_by_subject_in_portuguese():
    source = make(ComissaoEuropeia, lambda url, params: reply("presscorner.json"))
    docs = source.fetch("O que anunciou a Comissão Europeia sobre habitação?")
    assert source.http.calls[0][1] == {"language": "pt", "pagenumber": 1, "pagesize": 6, "text": "habitação"}
    assert docs[1].url == "https://ec.europa.eu/commission/presscorner/detail/pt/ip_26_2866"
    assert docs[1].text.startswith("Comissão Europeia, 2026-12-17, Comunicado de imprensa: O Eurobarómetro")


def youreurope_route(url, params):
    return raw("youreurope-home.html" if url.endswith("citizens/index_pt.htm") else "youreurope-air.html")


def test_your_europe_reads_the_page_that_the_question_is_about_with_its_check_date():
    source = make(YourEurope, youreurope_route)
    docs = source.fetch("Que direitos tenho se o meu voo for cancelado na UE?")
    assert source.http.calls[1][0] == \
        "https://europa.eu/youreurope/citizens/travel/passenger-rights/air/index_pt.htm"
    assert docs[0].text.startswith("Your Europe, Direitos dos passageiros dos transportes aéreos "
                                   "(verificada em 18/11/2026):\n")
    assert "a origem e destino do voo for um aeroporto da UE" in " ".join(d.text for d in docs)
    # the check date is in the heading of each passage, and the sharing links under the article are not its text
    assert not any("Última verificação:" in d.text.split("\n", 1)[1] or "Partilhar esta página" in d.text for d in docs)


def test_an_untranslated_page_says_it_is_in_english():
    def route(url, params):
        page = youreurope_route(url, params)
        return page if url.endswith("citizens/index_pt.htm") else page.replace(b'lang="pt"', b'lang="en"')
    docs = make(YourEurope, route).fetch("Posso reclamar de um voo atrasado na UE?")
    assert "não há versão em português" in docs[0].text


def safety_route(url, params):
    return raw("safety-list.xml" if "/list/" in url else "safety-report.xml")


def test_safety_gate_alerts_carry_date_risk_and_link():
    docs = make(SafetyGate, safety_route).fetch("Há produtos perigosos retirados do mercado?")
    helmet = next(d for d in docs if d.key == "SR/03768/26")
    assert helmet.url == "https://ec.europa.eu/safety-gate-alerts/screen/webReport/alertDetail/10119015"
    assert helmet.text.startswith("Alerta SR/03768/26 do Safety Gate, publicado em 15-12-2026. Produto: Capacete de bicicleta.")
    assert "Perigo: A capacidade de absorção de choque do capacete é insuficiente" in helmet.text


def test_a_category_in_the_question_narrows_the_alerts_and_portugal_can_have_notified_them():
    toys = make(SafetyGate, safety_route).fetch("Há brinquedos perigosos?")
    assert toys and all("Categoria: Brinquedos." in d.text for d in toys)
    [none] = make(SafetyGate, safety_route).fetch("Há alertas de produtos notificados por Portugal?")
    assert none.text.endswith("não têm nenhum alerta notificado por Portugal.")
    [none] = make(SafetyGate, safety_route).fetch("Há brinquedos perigosos com origem em Portugal?")
    assert none.text.endswith('nenhum alerta de um produto com origem em Portugal com "brinquedos" na categoria.')


def test_rasff_searches_the_english_word_and_the_products_distributed_in_portugal():
    source = make(Rasff, lambda url, params: reply("rasff.json"))
    docs = source.fetch("Há alertas alimentares sobre ovos em Portugal?")
    assert source.http.calls[0][1] == {"parameters": {"pageNumber": 1, "itemsPerPage": 20}, "subject": "egg",
                                       "distributionCountry": [5029]}
    assert "em inglês, porque o RASFF não publica em português" in docs[0].text
    assert docs[1].text.startswith("Alerta RASFF 2021.6082, 09-11-2021 de produtos distribuídos em Portugal: "
                                   "undeclared eggs in sugar decorations.")
    assert docs[1].url == "https://webgate.ec.europa.eu/rasff-window/screen/notification/513893"


def test_rasff_asks_by_origin_for_products_made_in_portugal():
    source = make(Rasff, lambda url, params: reply("rasff.json"))
    source.fetch("Há alertas alimentares de produtos portugueses?")
    assert source.http.calls[0][1]["originCountry"] == [5029]


def test_kohesio_searches_the_text_keeps_the_projects_that_hold_the_place_and_states_no_total():
    source = make(Kohesio, lambda url, params: reply("kohesio.json"))
    [doc] = source.fetch("Que projetos europeus há em Bragança?")
    assert source.http.calls[0][1]["keywords"] == "Bragança" and "town" not in source.http.calls[0][1]
    assert doc.url == f"https://kohesio.ec.europa.eu/pt/projects/{doc.key}"
    assert doc.text.startswith('Projeto cofinanciado pela União Europeia, cujo texto refere "Bragança": CarbonTech')
    assert "Contribuição da UE: " in doc.text and " euros." in doc.text
    assert not any(c in doc.text for c in ("regista", "0 projetos"))
    # no project of the reply names Braga, and nothing is said about how many there are
    assert make(Kohesio, lambda url, params: reply("kohesio.json")).fetch("Projetos europeus em Braga") == []


def test_a_word_about_the_project_must_be_in_its_text_too():
    source = make(Kohesio, lambda url, params: reply("kohesio.json"))
    assert source.fetch("Projetos europeus de biochar em Bragança")
    assert source.fetch("Projetos europeus de hospitais em Bragança") == []


def test_ted_searches_portuguese_buyers_by_subject_and_reads_the_portuguese_title():
    source = make(Ted, lambda url, params: reply("ted.json"))
    docs = source.fetch("Há concursos públicos de ambulâncias?")
    assert source.http.calls[0][1]["query"] == \
        'buyer-country=PRT AND FT~"ambulâncias" SORT BY publication-date DESC'
    assert docs[0].url == "https://ted.europa.eu/pt/notice/-/detail/875326-2026"
    assert "publicado em 2026-12-17: Portugal – Serviços de ambulâncias" in docs[0].text
    assert "Entidade: Unidade Local de Saúde do Oeste, EPE." in docs[0].text
    assert "5 200 000,00 EUR" in docs[0].text


def ema_route(missing=()):
    def route(url, params):
        if url.endswith(".json"):
            return reply("ema.json")
        return FakeResponse(b"no", 404) if any(f"/{lang}/" in url for lang in missing) else raw("comirnaty.pdf")
    return route


def test_ema_gives_the_facts_and_the_portuguese_summary():
    facts, summary = make(Ema, ema_route()).fetch("Para que serve a vacina Comirnaty?")
    assert facts.text.startswith("Comirnaty, medicamento de uso humano na União Europeia: estado autorizado.")
    assert "Data da autorização: 21/12/2020." in facts.text
    assert summary.url == "https://www.ema.europa.eu/pt/documents/overview/comirnaty-epar-medicine-overview_pt.pdf"
    assert "Comirnaty" in summary.text and "COVID-19" in summary.text
    assert "não há versão em português" not in summary.text


def test_ema_falls_back_to_the_english_summary_and_says_so():
    _, summary = make(Ema, ema_route(missing=("pt",))).fetch("Para que serve a vacina Comirnaty?")
    assert summary.url.endswith("_en.pdf")
    assert "não há versão em português" in summary.text
    assert len(make(Ema, ema_route(missing=("pt", "en"))).fetch("Para que serve a vacina Comirnaty?")) == 1


ASKING = {EurLex: "Artigo 17 do RGPD", Curia: "Processo C-131/12", Europarl: "Quem são os eurodeputados portugueses?",
          ParlamentoNoticias: "Que notícias há do Parlamento Europeu?", ConselhoUe: "Que disse o Conselho Europeu?",
          ComissaoEuropeia: "Que disse a Comissão Europeia?", YourEurope: "Que direitos tenho na UE se o voo for cancelado?",
          SafetyGate: "Há brinquedos perigosos?", Rasff: "Há alertas alimentares?",
          Kohesio: "Que projetos europeus há em Bragança?", Ted: "Há concursos públicos de ambulâncias?",
          Ema: "Para que serve a vacina Comirnaty?"}

EVERYDAY = ["Qual é a capital de Portugal?", "Como peço o subsídio de desemprego?", "Vai chover amanhã em Braga?",
            "Quantos habitantes tem Évora?", "O que diz o artigo 17 do Código do Trabalho?",
            "Onde está o gasóleo mais barato em Faro?", "Que autocarros passam em Alhos Vedros?",
            "Há ofertas de emprego para cozinheiro em Sintra?", "Como faço o IRS este ano?",
            "O que significa saudade?", "Há concursos públicos para professores?", "O que é a salmonela?",
            "Junto uma mica de sal ao arroz?"]


@pytest.mark.parametrize("cls", EU_SOURCES)
def test_each_source_is_asked_its_own_question_and_no_everyday_one(cls):
    asked = make(cls, lambda url, params: FakeResponse(b"down", 500))
    for question in EVERYDAY:
        assert asked.fetch(question) == []
    assert asked.http.calls == []
    with pytest.raises(requests.HTTPError):
        asked.fetch(ASKING[cls])
    assert asked.http.calls


@pytest.mark.parametrize("cls", EU_SOURCES)
def test_a_reply_of_another_shape_is_a_fault_not_an_empty_answer(cls):
    other = b"<other/>" if cls in (ParlamentoNoticias, ConselhoUe, SafetyGate) else {"changed": True}
    source = make(cls, lambda url, params: other)
    with pytest.raises(SourceFault):
        source.search(ASKING[cls], 3)
    assert source.health()["faults"] == 1


def test_every_source_of_the_union_is_in_the_catalog_and_uncleared_terms_are_not_commercial():
    assert {cls.name for cls in EU_SOURCES} <= set(CATALOG)
    assert {cls.name for cls in EU_SOURCES if cls.commercial} == {"eur-lex", "curia", "comissao-europeia",
                                                                  "your-europe"}


def test_the_reply_of_a_question_is_reused_for_a_day_and_read_again_after_it(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("evidencia.sources.base.time.monotonic", lambda: now[0])
    source = make(Curia, curia_route)
    source.search("Processo C-131/12", 2)
    calls = len(source.http.calls)
    now[0] += 86_399
    source.search("Processo C-131/12", 2)
    assert len(source.http.calls) == calls
    now[0] += 2
    source.search("Processo C-131/12", 2)
    assert len(source.http.calls) == 2 * calls


def test_the_members_are_read_once_a_day_and_an_act_once(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("evidencia.sources.base.time.monotonic", lambda: now[0])
    source = make(Europarl, europarl_route)
    source.search("eurodeputados", 1)
    source.search("eurodeputados portugueses", 1)
    assert len(source.http.calls) == 3
    now[0] += 86_401
    source.search("eurodeputados", 1)
    assert len(source.http.calls) == 6
    law = make(EurLex, law_route(RGPD))
    law.fetch("Artigo 17 do RGPD")
    law.fetch("Artigo 18 do RGPD")
    assert sum(url.startswith(eu.CELLAR) for url, _ in law.http.calls) == 1


def test_one_host_gets_at_most_one_request_a_second(monkeypatch):
    monkeypatch.setattr(eu, "INTERVAL", 1.0)
    monkeypatch.setattr(eu, "_next", {})
    now, slept = [50.0], []
    monkeypatch.setattr(eu.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(eu.time, "sleep", slept.append)
    for url in ("https://a.example/1", "https://a.example/2", "https://b.example/1", "https://a.example/3"):
        eu.pace(url)
    assert slept == [1.0, 2.0]


# an article is quoted from the whole text of an act as CELLAR gives it


def eidas_route(url, params):
    if url == eu.SPARQL:
        row = {"c": {"value": "32014R0910"}, "date": {"value": "2014-07-23"},
               "title": {"value": "Regulamento (UE) n.º 910/2014 do Parlamento Europeu e do Conselho"},
               "cons": {"value": "02014R0910-20240520"}}
        return {"results": {"bindings": [row]}}
    return raw("eidas.xhtml")


def test_the_marks_of_the_amendments_leave_nothing_in_the_text_of_an_article():
    docs = make(EurLex, eidas_route).fetch("artigos 2.º e 5.º do Regulamento (UE) n.º 910/2014")
    assert [d.key for d in docs] == ["32014R0910-2", "32014R0910-5"]
    assert docs[0].text.split("\n")[1] == "Âmbito de aplicação"
    for doc in docs:
        assert not any(mark in doc.text for mark in "▼►◄")
        assert not [line for line in doc.text.split("\n") if line == "B" or line.endswith((" B", "M1", "—————"))]


def test_the_last_article_ends_before_the_annex_and_the_footnotes():
    [doc] = make(EurLex, eidas_route).fetch("artigo 52 do Regulamento (UE) n.º 910/2014")
    assert "ANEXO" not in doc.text and "JO L" not in doc.text
    old = {("32004R0261", "por"): "air-oj.html"}
    meta = {"results": {"bindings": [{"date": {"value": "2004-02-11"}, "title": {
        "value": "Regulamento (CE) n.º 261/2004 do Parlamento Europeu e do Conselho"}}]}}
    route = law_route(old)
    [doc] = make(EurLex, lambda url, params: meta if url == eu.SPARQL else route(url, params)).fetch(
        "artigo 19 do Regulamento (CE) n.º 261/2004")
    assert doc.text.endswith("directamente aplicável em todos os Estados-Membros.")


def test_an_old_page_without_marked_articles_ends_the_last_one_at_the_annex():
    page = ('<p class="title-article-norm">Artigo 19.o</p><p class="norm">Em todos os Estados-Membros.</p>'
            '<p class="title-annex-1">DECLARAÇÃO DA COMISSÃO</p><p class="norm">A Comissão recorda.</p>'
            '<p class="footnote">(1) JO L 240 de 24.8.1992.</p>')
    assert articles(lines(page)) == {"19": ["Em todos os Estados-Membros."]}
    footnote = ('<p class="title-article-norm">Artigo 19.o</p><p class="norm">Em todos os Estados-Membros.</p>'
                '<p class="footnote">(1) JO L 240 de 24.8.1992.</p>')
    assert articles(lines(footnote)) == {"19": ["Em todos os Estados-Membros."]}


def test_the_line_that_marks_a_deletion_is_no_part_of_the_text():
    page = '<p>Um.</p><p class="modref"><a title="x">▼M1</a>\xa0—————</p><p>Dois.</p>'
    assert lines(page) == ["Um.", "Dois."]


def test_a_text_of_another_act_is_a_fault_and_is_not_quoted():
    def route(url, params):
        if url == eu.SPARQL:
            row = {"date": {"value": "2024-04-11"}, "title": {"value": "Regulamento (UE) 2024/1183 do Parlamento"}}
            return {"results": {"bindings": [row]}}
        return raw("eidas.xhtml")
    with pytest.raises(SourceFault):
        make(EurLex, route).search("Artigo 5 do Regulamento (UE) 2024/1183", 3)


def oj_route(url, params):
    return law_route({("32016R0679", "por"): "rgpd-oj.xhtml", ("02016R0679-20160504", "por"): "rgpd.xhtml"})(url, params)


def test_a_recital_is_given_from_the_act_as_published_or_not_at_all():
    source = make(EurLex, oj_route)
    docs = source.fetch("O que diz o considerando 26 do RGPD?")
    assert [d.key for d in docs] == ["32016R0679-considerando-26"]
    assert docs[0].text.split("\n")[1].startswith("(26) Os princípios da proteção de dados deverão aplicar-se")
    assert docs[0].url.endswith("CELEX:32016R0679") and "(27)" not in docs[0].text
    assert [d.key[-2:] for d in make(EurLex, oj_route).fetch("considerandos 26 e 27 do RGPD")] == ["26", "27"]
    assert make(EurLex, oj_route).fetch("considerando 999 do RGPD") == []
    assert make(EurLex, oj_route).fetch("considerandos 26 e 999 do RGPD") == []
    assert make(EurLex, oj_route).fetch("Que diz o considerando do RGPD sobre os dados?") == []


def test_an_annex_is_not_read_and_gives_no_article_in_its_place():
    source = make(EurLex, eidas_route)
    assert source.fetch("anexo I do Regulamento (UE) n.º 910/2014") == []
    assert source.http.calls == []


@pytest.mark.parametrize("question, keys", [
    ("artigos 16.º e 18.º do RGPD", ["16", "18"]),
    ("artigos 16 a 18 do RGPD", ["16", "17", "18"]),
    ("artigo 17 do RGPD, e o transporte de dados?", ["17"]),
    ("artigo 17 do RGPD e a lei que o transpõe", ["17"]),
])
def test_every_article_named_is_given_whatever_else_the_question_says(question, keys):
    assert [d.key.rsplit("-", 1)[1] for d in make(EurLex, law_route(RGPD)).fetch(question)] == keys


def test_an_article_that_is_missing_from_a_list_gives_nothing():
    assert make(EurLex, law_route(RGPD)).fetch("artigos 17 e 99.º do RGPD") == []


@pytest.mark.parametrize("question, transposed", [
    ("Que lei transpôs a Diretiva 2019/1023?", True), ("Quem transpõe a Diretiva 2019/1023?", True),
    ("Transposição da Diretiva 2019/1023", True), ("Portugal já transpôs a Diretiva 2019/1023?", True),
    ("A Diretiva 2019/1023 aplica-se ao transporte?", False),
])
def test_transport_is_not_transposition(question, transposed):
    source = make(EurLex, law_route({}))
    source.fetch(question)
    assert any("measure_national_implementing" in p.get("query", "") for _, p in source.http.calls) is transposed


def test_no_limit_cuts_the_list_of_transposition_measures():
    source = make(EurLex, law_route({}))
    source.fetch("Que lei transpôs a Diretiva 2019/1023?")
    assert "limit" not in source.http.calls[0][1]["query"]


@pytest.mark.parametrize("question, acts", [
    ("Regulamento (CE) 1998/2006", {"32006R1998": "1998/2006", "31998R2006": "1998/2006"}),
    ("Regulamento (CE) n.º 1987/2006", {"32006R1987": "1987/2006", "31987R2006": "1987/2006"}),
    ("Regulamento (CE) 2006/2004", {"32004R2006": "2006/2004", "32006R2004": "2006/2004"}),
    ("Regulamento (CE) 261/2004", {"32004R0261": ""}),
    ("Regulamento (UE) 2019/2088", {"32019R2088": ""}),
    ("Diretiva 93/13/CEE", {"31993L0013": ""}),
    ("Diretiva 2019/1023", {"32019L1023": ""}),
])
def test_a_number_that_reads_two_ways_gives_both_acts(question, acts):
    assert celex_numbers(question) == acts


def test_of_two_readings_of_a_number_the_title_says_which_act_it_is():
    titles = {"32006R1998": "Regulamento (CE) n.º 1998/2006 da Comissão",
              "31998R2006": "Regulamento (CE) n.º 2006/98 da Comissão"}

    def route(url, params):
        if url == eu.SPARQL:
            celex = next(c for c in titles if c in params["query"])
            return {"results": {"bindings": [{"date": {"value": "2006-12-15"}, "title": {"value": titles[celex]}}]}}
        return f"<p>{titles['32006R1998']}</p><p>Artigo 1.o</p><p>Texto.</p>".encode()
    [doc] = make(EurLex, route).fetch("artigo 1 do Regulamento (CE) 1998/2006")
    assert doc.key == "32006R1998-1"


@pytest.mark.parametrize("question", [
    "Decreto-Lei n.º 261/2004", "Lei n.º 261/2004", "Portaria n.º 261/2004", "Diretiva n.º 1/2019 da ERSE",
    "Diretiva 1/2019", "Diretiva 2/2023 da PGR", "Diretiva 93/13 da ERSE", "Regulamento 261/2004 da ANACOM",
])
def test_a_portuguese_act_is_never_read_as_an_act_of_the_union(question):
    assert celex_numbers(question) == {}


def test_a_reply_cut_at_the_size_limit_is_a_fault_not_a_shorter_article():
    source = make(EurLex, law_route(RGPD))
    source.max_bytes = len(raw("rgpd.xhtml")) - 100
    with pytest.raises(SourceFault):
        source.search("Artigo 17 do RGPD", 3)


# medicines


@pytest.mark.parametrize("name", ["Xeljanz", "Multaq"])
def test_the_authorised_medicine_is_kept_when_a_name_is_listed_twice(name):
    facts = make(Ema, ema_route()).fetch(f"O medicamento {name} está autorizado?")[0]
    assert "estado autorizado." in facts.text


def test_every_status_of_the_list_has_its_portuguese_words():
    for status in ("Authorised", "Withdrawn", "Refused", "Suspended", "Application withdrawn", "Opinion", "Lapsed",
                   "Expired", "Revoked", "Withdrawn from rolling review"):
        assert STATUS[status] != status


def test_a_veterinary_medicine_is_not_a_human_one():
    vet = next(m for m in reply("ema.json")["data"] if m["category"] == "Veterinary")["name_of_medicine"]
    assert make(Ema, ema_route()).fetch(f"O medicamento {vet} está autorizado?") == []


def test_each_passage_of_a_summary_has_its_date_and_no_page_footer():
    _, summary = make(Ema, ema_route()).fetch("Para que serve a vacina Comirnaty?")
    passages = summary.text.split("\n\n")
    assert all(p.startswith("Comirnaty, resumo da EMA para o público, resumo de ") for p in passages) or \
        all("resumo sem data; ficha atualizada em " in p.split("\n")[0] for p in passages)
    for footer in ("Telephone", "Official address", "An agency of the European Union", "Send us a question", "EMADOC",
                   "Página "):
        assert footer not in summary.text


def test_a_short_paragraph_of_a_summary_is_kept(monkeypatch):
    seen = []

    def chunks(content, fmt, min_words=5):
        seen.append(min_words)
        return ["Não tome na gravidez.", "Comirnaty é uma vacina.\nPágina 2/5", "Este resumo foi atualizado pela última vez em 08-2025."]
    monkeypatch.setattr("evidencia.sources.ema.chunk", chunks)
    _, summary = make(Ema, ema_route()).fetch("Para que serve a vacina Comirnaty?")
    assert seen == [0]
    assert summary.text.split("\n\n")[0] == ("Comirnaty, resumo da EMA para o público, resumo de 08-2025:\n"
                                             "Não tome na gravidez.")
    assert "Página" not in summary.text


def test_a_pdf_paragraph_of_few_words_is_read_when_no_minimum_is_asked():
    body = raw("comirnaty.pdf")
    assert len(chunk(body, "pdf", min_words=0)) > len(chunk(body, "pdf"))


# a word that narrows the question is honoured, or the source gives nothing


@pytest.mark.parametrize("question, parameters", [
    ("Há alertas alimentares em Portugal?", {"distributionCountry": [5029]}),
    ("Alertas alimentares sobre produtos distribuídos em Portugal", {"distributionCountry": [5029]}),
    ("Alertas alimentares sobre queijo português com listeria", {"originCountry": [5029], "subject": "cheese"}),
    ("Alimentos portugueses retirados por salmonela", {"originCountry": [5029], "subject": "salmonella"}),
    ("Alertas alimentares sobre produtos de origem portuguesa", {"originCountry": [5029]}),
    ("Alertas alimentares de produtos vindos de Portugal", {"originCountry": [5029]}),
])
def test_rasff_tells_origin_from_distribution(question, parameters):
    source = make(Rasff, lambda url, params: reply("rasff.json"))
    source.fetch(question)
    sent = source.http.calls[0][1]["parameters"]
    assert {k: v for k, v in source.http.calls[0][1].items() if k != "parameters"} | \
        {k: v for k, v in sent.items() if k not in ("pageNumber", "itemsPerPage")} == parameters


@pytest.mark.parametrize("question", [
    "Alertas alimentares notificados por Portugal", "Há alertas alimentares vindos de Espanha?",
    "Alertas alimentares em Espanha", "Alertas alimentares em Portugal em 2020", "Alertas alimentares sobre kiwi",
    "Alertas alimentares de Portugal para França",
])
def test_rasff_gives_nothing_for_what_it_cannot_search(question):
    source = make(Rasff, lambda url, params: reply("rasff.json"))
    assert source.fetch(question) == [] and source.http.calls == []


def test_rasff_keeps_the_notices_that_hold_every_food_word_and_states_no_total():
    source = make(Rasff, lambda url, params: reply("rasff.json"))
    assert source.fetch("Alertas alimentares sobre ovos com listeria") == []
    docs = make(Rasff, lambda url, params: reply("rasff.json")).fetch("Alertas alimentares sobre ovos")
    assert docs[0].key == "total"


@pytest.mark.parametrize("question", [
    "Há brinquedos perigosos vendidos em Espanha?", "Há brinquedos perigosos em Portugal?",
    "Automóveis perigosos, alertas de produtos", "Produtos perigosos retirados em 2020",
    "Alertas de produtos perigosos da marca Xpto", "Cosméticos perigosos notificados pela China",
    "Brinquedos perigosos espanhóis retirados",
])
def test_safety_gate_never_answers_a_narrower_question_with_every_alert(question):
    assert make(SafetyGate, safety_route).fetch(question) == []


def test_safety_gate_filters_by_the_country_that_notified_and_the_country_of_origin():
    every = make(SafetyGate, safety_route).fetch("Há produtos perigosos retirados?")
    for question, label in (("notificados pela Alemanha", "País que notificou: Alemanha."),
                            ("com origem na China", "País de origem: República Popular da China.")):
        found = make(SafetyGate, safety_route).fetch(f"Há produtos perigosos {question}?")
        assert [d.key for d in found] == [d.key for d in every if label in d.text]


@pytest.mark.parametrize("question", [
    "Projetos europeus no distrito de Braga", "Fundos europeus em Lagoa", "Fundos europeus em Braga em 2015",
    "Comparar fundos europeus em Braga e Évora",
])
def test_kohesio_gives_nothing_for_a_place_or_a_year_it_cannot_select(question):
    source = make(Kohesio, lambda url, params: reply("kohesio.json"))
    assert source.fetch(question) == [] and source.http.calls == []


@pytest.mark.parametrize("question", ["Concursos públicos em Espanha", "Concursos públicos de obras em Braga em 2024"])
def test_ted_gives_nothing_for_another_country_or_a_year(question):
    source = make(Ted, lambda url, params: reply("ted.json"))
    assert source.fetch(question) == [] and source.http.calls == []


def test_one_bad_date_leaves_out_that_date_and_not_the_feed():
    first = raw("council.rss").index(b"updated>") + len(b"updated>")
    body = raw("council.rss")[:first] + b"ontem" + raw("council.rss")[raw("council.rss").index(b"<", first):]
    docs = make(ConselhoUe, lambda url, params: body).fetch("O que anunciou o Conselho Europeu?")
    assert ", de 2026" not in docs[0].text and ", de 2026" in docs[1].text
    assert len(docs) == len(make(ConselhoUe, lambda url, params: raw("council.rss")).fetch("O que anunciou o Conselho Europeu?"))


@pytest.mark.parametrize("hostile", [
    b'<a href="/youreurope/citizens/x_pt.htm">' * 20_000, b"<a " * 200_000, b"<h1>" * 100_000, b"<html " * 100_000,
    b"<!--" * 100_000, b"<div>" * 100_000, b"<" * 500_000,
])
def test_a_hostile_page_is_read_in_time_that_grows_with_its_size(hostile):
    source = make(YourEurope, lambda url, params: hostile)
    began = time.perf_counter()
    for read in (lambda: source.pages, lambda: source.page("/youreurope/citizens/x_pt.htm")):
        with pytest.raises((ValueError, SourceFault)):
            read()
    assert time.perf_counter() - began < 5


def test_a_page_over_the_size_limit_is_a_fault():
    source = make(YourEurope, youreurope_route)
    source.max_bytes = 500
    with pytest.raises(SourceFault):
        source.search("Que direitos tenho na UE se o voo for cancelado?", 3)


def test_the_footnotes_of_a_consolidated_act_are_no_part_of_its_last_article():
    docs = make(EurLex, law_route(RGPD)).fetch("O que é o RGPD?")
    assert docs[-1].title.endswith("artigo 61")
    assert "JO L" in raw("rgpd.xhtml").decode() and "JO L" not in docs[-1].text
