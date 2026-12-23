import json
import pathlib
import re
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import requests

from evidencia.sources import SourceUnavailable, cache, eleicoes, legislacao, public, refresh
from evidencia.sources.base import LISBON
from evidencia.sources.eleicoes import Eleicoes
from evidencia.sources.legislacao import Legislacao, articles
from evidencia.sources.parlamento import Parlamento
from evidencia.sources.public import PublicSource, headed
from evidencia.sources.tribunal_constitucional import TribunalConstitucional
from test_sources import STOPWORDS, FakeHttp, FakeResponse

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def reply(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """The day of the fixtures, no pause between requests, and the clock of the lists, which the test moves."""
    now = [0.0]
    for module in (cache, refresh):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(PublicSource, "interval", 0.0)
    monkeypatch.setattr(PublicSource, "now", staticmethod(lambda: datetime(2026, 12, 23, tzinfo=LISBON).timestamp()))
    # the fixtures hold a few articles of each code
    monkeypatch.setattr(legislacao, "CODES", tuple(replace(code, count=0) for code in legislacao.CODES))
    return now


def source(cls, route, http=None):
    return cls(http or FakeHttp(route), STOPWORDS)


# parliament

FILES = {"DAInformacaoBase": "parlamento-informacao-base.json", "DAIniciativas": "parlamento-iniciativas.json",
         "DABoletimInformativo": "parlamento-agenda.json"}


def parliament(broken: dict | None = None):
    """The page of a file links to the folders of the legislatures, and the folder of one to the file."""
    page = []

    def route(url, params):
        if url.endswith(".aspx") and "Path=" not in url:
            page.append(url.rsplit("/", 1)[1][:-5])
            return reply("parlamento-index.html")
        if "doc.txt" in url:
            return broken.get(page[-1], reply(FILES[page[-1]])) if broken is not None else reply(FILES[page[-1]])
        return reply("parlamento-folder.html")

    return source(Parlamento, route)


def test_the_seats_of_the_groups_add_up_to_the_chamber():
    hit, = parliament().search("Quantos deputados tem o PS?", 3)
    assert "Partido Socialista (PS): 58 deputados." in hit.text
    counts = re.search(r"^(PSD: .*)\.$", hit.text, re.M)[1]
    assert sum(int(part.split(": ")[1]) for part in counts.split(", ")) == 230
    assert "Total: 230 deputados." in hit.text
    assert "CH: 59," in counts and "Ninsc: 1," in counts    # a member who left a group counts where they are now
    assert hit.url == "https://www.parlamento.pt/DeputadoGP/Paginas/Deputadoslista.aspx"
    assert hit.source == "Deputados em funções na XVII Legislatura"


def test_the_deputies_of_a_constituency():
    hits = parliament().search("Quem são os deputados eleitos por Braga?", 3)
    text = "\n".join(h.text for h in hits)
    assert "19 deputados eleitos por Braga." in text
    assert "Total: 19 deputados." in text
    assert len(re.findall(r"\((?:PSD|PS|CH|IL|L|CDS-PP|PCP|BE|PAN|JPP|Ninsc)\)", text)) == 19
    abroad, = parliament().search("deputados eleitos por Fora da Europa", 3)
    assert "2 deputados eleitos por Fora da Europa." in abroad.text


def test_a_vote_with_abstentions():
    hits = parliament().search("Como votaram os partidos o projeto de lei n.º 20 da nacionalidade?", 3)
    text = "\n".join(h.text for h in hits)
    assert hits[0].source == "Projeto de Lei n.º 20/XVII/1.ª"
    assert hits[0].url == "https://www.parlamento.pt/ActividadeParlamentar/Paginas/DetalheIniciativa.aspx?BID=315073"
    assert "Rejeitado. A Favor: CH; Contra:PSD, PS, IL, L, PCP, CDS-PP, BE, PAN; Abstenção:JPP" in text


def test_an_initiative_by_its_number():
    hit, = parliament().search("Em que estado está o projeto de lei n.º 731?", 3)
    assert hit.source == "Projeto de Lei n.º 731/XVII/1.ª"
    assert "Última fase: Despacho admissibilidade PAR, em 10/09/2026." in hit.text


def test_the_state_of_an_initiative_by_its_subject():
    hits = parliament().search("Em que estado está a proposta de lei sobre a nacionalidade?", 3)
    assert hits[0].source == "Proposta de Lei n.º 1/XVII/1.ª"
    assert any("Última fase: Confirmação do decreto, em 03/07/2026." in h.text for h in hits)
    assert not parliament().search("Em que estado está a proposta de lei sobre submarinos amarelos?", 3)


def test_the_plenary_meetings_to_come():
    hits = parliament().search("Qual é a agenda do plenário?", 5)
    assert {h.source for h in hits} == {"Plenário da Assembleia da República de 06/01/2027",
                                       "Plenário da Assembleia da República de 07/01/2027"}
    assert not any("<" in h.text for h in hits)


def test_parliament_is_asked_only_about_parliament():
    p = parliament()
    for question in ("Que tempo faz em Braga?", "Quem são os deputados do Parlamento Europeu?",
                     "O que decidiu o plenário do Tribunal Constitucional?", "Qual é a lei da gravidade?"):
        assert not p.search(question, 3), question
    assert not p.http.calls


@pytest.mark.parametrize("page,body,question", [
    ("DAInformacaoBase", b'{"Deputados": [], "GruposParlamentares": []}', "Quantos deputados tem o PS?"),
    ("DAIniciativas", b'{"Message": "moved"}', "Como votaram os partidos a lei da nacionalidade?"),
    ("DABoletimInformativo", b'[{"Titulo": "x"}]', "Qual é a agenda do plenário?")])
def test_a_changed_file_is_a_fault_and_the_file_read_before_stays(clock, page, body, question):
    broken = {}
    p = parliament(broken)
    before = [h.text for h in p.search(question, 3)]
    broken[page] = body
    clock[0] += p.lists_ttl + 1
    assert [h.text for h in p.search(question, 3)] == before
    assert p.health()["faults"] == 1
    first = parliament({page: body})
    with pytest.raises(SourceUnavailable):
        first.search(question, 3)
    assert first.health()["faults"] == 1


def test_a_file_is_read_again_after_a_day(clock):
    p = parliament()
    p.search("Quantos deputados tem o PS?", 1)
    clock[0] += p.lists_ttl - 1
    p.search("Quantos deputados tem o PSD?", 1)
    assert len(p.http.calls) == 3
    clock[0] += 2
    p.search("Quantos deputados tem o CH?", 1)
    assert len(p.http.calls) == 6


# legislation

CC, CT = "1966/DRE-1966-47344-477358", "2009/DRE-2009-7-602073"


def legal(history: bytes | None = None, text: bytes | None = None):
    def route(url, params):
        if url.endswith(".atom"):
            return history if history is not None else reply("legalize-history.atom")
        if text is not None:
            return text
        return reply("legalize-codigo-trabalho.md" if CT in url else "legalize-codigo-civil.md")

    return source(Legislacao, route)


def test_an_article_is_quoted_with_its_version_and_the_official_address():
    law = legal()
    hit, = law.search("O que diz o artigo 1305.º do Código Civil?", 3)
    assert hit.text == (
        "Código Civil, artigo 1305.º, texto consolidado de 01/07/2026\nPropriedade das coisas\n"
        "O proprietário goza de modo pleno e exclusivo dos direitos de uso, fruição e disposição das coisas que lhe "
        "pertencem, dentro dos limites da lei e com observância das restrições por ela impostas.")
    assert hit.url == "https://diariodarepublica.pt/dr/legislacao-consolidada/decreto-lei/1966-34509075"
    assert hit.source.endswith("(legalize-pt 32ceefb666)")


def test_the_version_in_force_is_read_not_one_that_starts_later():
    law = legal()
    law.search("artigo 1305 do codigo civil", 1)
    (history, _), (file, _) = law.http.calls
    assert history.endswith(f"/commits/main/pt/{CC}.md.atom")
    assert file == (f"https://raw.githubusercontent.com/legalize-dev/legalize-pt/"
                    f"32ceefb6664b3a8fc04c620665b547fad2813982/pt/{CC}.md")


@pytest.mark.parametrize("question", ["artigo 1305 do Código Civil", "ARTIGO 1305.º DO CODIGO CIVIL",
                                      "art. 1305º do código civil"])
def test_a_law_is_named_with_and_without_accents(question):
    hit, = legal().search(question, 3)
    assert "Propriedade das coisas" in hit.text


def test_an_article_is_its_own_and_not_its_neighbour_or_the_decree():
    law = legal()
    animals, = law.search("artigo 1305.º-A do Código Civil", 3)
    assert "Propriedade de animais" in animals.text and "Propriedade das coisas" not in animals.text
    first, = law.search("artigo 1.º do Código Civil", 3)
    assert "Fontes imediatas" in first.text
    both = law.search("artigos 1305.º e 1306.º do Código Civil", 5)
    assert len(both) == 2 and len({h.source for h in both}) == 2


def test_an_article_that_does_not_exist_gives_no_passage():
    law = legal()
    assert not law.search("artigo 1307.º do Código Civil", 3)
    assert not law.search("artigo 130.º do Código Civil", 3)


def test_legislation_is_asked_only_about_an_article_of_a_code():
    law = legal()
    for question in ("O que diz o Código Civil?", "artigo 13.º", "Li um artigo sobre 1305 ovelhas",
                     "artigo 3.º da Constituição dos Estados Unidos", "artigo 1.º do regulamento"):
        assert not law.search(question, 3), question
    assert not law.http.calls


def test_notes_links_and_signatures_are_not_text_of_the_law():
    civil = articles(reply("legalize-codigo-civil.md").decode())
    assert civil["508"][1][-1].endswith("em legislação especial.")
    labour = articles(reply("legalize-codigo-trabalho.md").decode())
    assert labour["566"][1][-1].startswith("2 - ")
    assert "366-a" in labour    # an article that the file holds after the signatures
    assert not any("](" in line or "**" in line for _, lines in [*civil.values(), *labour.values()] for line in lines)


def test_a_long_article_keeps_its_heading_on_every_passage():
    text = headed("Código X, artigo 2.º", [f"{n} - " + "palavra " * 60 for n in range(8)])
    blocks = text.split("\n\n")[1:]
    assert len(blocks) > 1 and all(len(b) + len("Código X, artigo 2.º\n") <= 1500 for b in blocks)
    law = legal(text=reply("legalize-codigo-civil.md").replace(
        "O proprietário goza".encode(), ("palavra " * 500 + "O proprietário goza").encode()))
    hits = law.search("artigo 1305.º do Código Civil", 9)
    assert len(hits) > 2
    assert all(h.text.startswith("Código Civil, artigo 1305.º, texto consolidado de 01/07/2026\n") for h in hits)


def test_a_file_is_fetched_again_only_when_it_has_a_new_commit(clock):
    law = legal()
    law.search("artigo 1305.º do Código Civil", 1)
    clock[0] += law.lists_ttl + 1
    law.search("artigo 1306.º do Código Civil", 1)
    assert [url.endswith(".atom") for url, _ in law.http.calls] == [True, False, True]


@pytest.mark.parametrize("broken", [{"history": b"<feed></feed>"}, {"text": b"<html>moved</html>"},
                                    {"text": b'---\nsurface: "pub"\nlast_updated: "1994-05-03"\nconsolidated_url: "u"\n---\n'
                                             b'###### Artigo 1.\xc2\xba\nx'}])
def test_a_changed_reply_of_the_repository_is_a_fault(broken):
    law = legal(**broken)
    with pytest.raises(SourceUnavailable):
        law.search("artigo 1305.º do Código Civil", 1)
    assert law.health()["faults"] == 1


# Constitutional Court

class Court(FakeHttp):
    def post(self, url, data=None, timeout=None, stream=False):
        return self._send(url, data)


def court(ruling: bytes | None = None, found: bytes | None = None):
    def route(url, params):
        if url.endswith("/acordaos/"):
            return found if found is not None else reply("tc-pesquisa.html")
        if url.endswith("20269999.html"):
            return FakeResponse(b"", 404)
        return ruling if ruling is not None else reply("tc-acordao.html")

    return source(TribunalConstitucional, None, Court(route))


def test_the_decision_of_a_ruling_by_number():
    tc = court()
    hits = tc.search("O que decidiu o acórdão 1143/2026 do Tribunal Constitucional?", 3)
    assert hits[0].source == "Acórdão n.º 1143/2026 do Tribunal Constitucional, de 16 de dezembro de 2026"
    assert hits[0].url == "https://www.tribunalconstitucional.pt/tc/acordaos/20261143.html"
    assert hits[0].text.split("\n")[1] == "III – Decisão"    # from the decision, not the whole ruling
    assert "decide-se:\na) Indeferir a presente reclamação" in hits[0].text
    assert "Lisboa" not in hits[0].text
    assert [url for url, _ in tc.http.calls] == [hits[0].url]


def test_rulings_by_the_words_of_their_text():
    tc = court()
    hits = tc.search("Acórdãos do Tribunal Constitucional sobre metadados", 9)
    assert {h.url.rsplit("/", 1)[1] for h in hits} == {"20261110.html", "20260680.html", "20260483.html"}
    assert tc.http.calls[0][1]["pesquisa"] == "metadados"


def test_a_ruling_that_does_not_exist_gives_no_passage():
    assert not court().search("acórdão 9999/2026", 3)


def test_the_court_is_asked_only_about_its_rulings():
    tc = court()
    for question in ("Quem é o presidente do tribunal?", "acórdão 5/2024 do Supremo Tribunal de Justiça"):
        assert not tc.search(question, 3), question
    assert not tc.http.calls


@pytest.mark.parametrize("broken,question", [
    ({"ruling": b"<html>Manutencao</html>"}, "acórdão 1143/2026"),
    ({"ruling": b'<div class="textoacordao"><p>Relatorio</p></div>'}, "acórdão 1143/2026"),
    ({"found": b"<html>Manutencao</html>"}, "acórdãos sobre metadados")])
def test_a_changed_page_of_the_court_is_a_fault(broken, question):
    tc = court(**broken)
    with pytest.raises(SourceUnavailable):
        tc.search(question, 3)
    assert tc.health()["faults"] == 1


# elections

def elections(broken: dict | None = None):
    def route(url, params):
        name = url.rsplit("/", 1)[1]
        if broken and name in broken:
            return broken[name]
        if name == "app-settings.json":
            return {"electionId": 61}
        if name.startswith("territory-children-LOCAL-500000"):
            return reply("eleicoes-distritos.json")
        if name.startswith("territory-children-"):
            return reply("eleicoes-concelhos.json") if "030000" in name else []
        if name.startswith("children-"):
            return {"data": []}
        if "organId=3" in name:
            return reply("eleicoes-presidenciais.json")
        return reply("eleicoes-braga.json" if "LOCAL-0303" in name or "LOCAL-030000" in name
                     else "eleicoes-legislativas.json")

    return source(Eleicoes, route)


def test_national_results_by_party():
    hit, = elections().search("Quem ganhou as legislativas de 2025?", 3)
    assert hit.source == "Eleições legislativas de 18/05/2025, resultados em Portugal"
    assert hit.url == "https://www.eleicoes.mai.gov.pt/legislativas2025/"
    assert "PPD/PSD.CDS-PP: 1 971 558 votos, 31,21% dos votantes, mandatos: 88." in hit.text
    assert "Listas abaixo de 1% dos votantes, não indicadas: 1." in hit.text


def test_both_rounds_of_the_presidential_election():
    first, second = sorted(elections().search("Quem venceu as presidenciais?", 3), key=lambda h: "2.ª" in h.source)
    assert "António José Seguro: 3 505 846 votos, 66,83% dos votos válidos." in second.text
    assert "1.ª volta de 18/01/2026" in first.source and "mandatos" not in second.text


@pytest.mark.parametrize("question,place,file", [
    ("Resultados das legislativas em Braga", "Braga", "LOCAL-030000"),
    ("Resultados das legislativas no concelho de Braga", "Braga", "LOCAL-030300"),
    ("Quem ganhou as legislativas em Fafe?", "Fafe", "LOCAL-030700")])
def test_results_of_a_district_or_a_municipality(question, place, file):
    e = elections()
    hit = e.search(question, 3)[0]
    assert hit.source.endswith(f"resultados em {place}")
    assert any(f"territory-results-{file}-AR.json" in url for url, _ in e.http.calls)


def test_no_results_for_a_place_or_a_year_that_the_files_do_not_hold():
    e = elections()
    assert not e.search("Quem ganhou as legislativas em Paris?", 3)
    assert not e.search("Quem ganhou as legislativas de 2019?", 3)


def test_elections_are_asked_only_for_results_of_an_election():
    e = elections()
    for question in ("Quando são as legislativas?", "Quem ganhou o campeonato?",
                     "Qual o resultado das reformas legislativas?", "Resultados das instituições europeias"):
        assert not e.search(question, 3), question
    assert not e.http.calls


def test_a_changed_results_file_is_a_fault():
    e = elections({"territory-results-GLOBAL-990000-AR.json": {"results": []}})
    with pytest.raises(SourceUnavailable):
        e.search("Quem ganhou as legislativas?", 3)
    assert e.health()["faults"] == 1


def test_a_history_that_stops_making_sense_keeps_the_text_read_before(clock):
    reply_ = [reply("legalize-history.atom")]
    law = source(Legislacao, lambda url, params: reply_[0] if url.endswith(".atom") else reply("legalize-codigo-civil.md"))
    law.search("artigo 1305.º do Código Civil", 1)
    reply_[0] = b"<feed></feed>"
    clock[0] += law.lists_ttl + 1
    hit, = law.search("artigo 1305.º do Código Civil", 1)
    assert "Propriedade das coisas" in hit.text
    assert law.health()["faults"] == 1


def test_requests_to_one_host_are_a_second_apart(monkeypatch):
    slept = []
    monkeypatch.setattr(PublicSource, "interval", 1.0)
    monkeypatch.setattr(public, "time", SimpleNamespace(monotonic=lambda: 100.0, sleep=slept.append, time=time.time))
    monkeypatch.setattr(public, "_FREE", {})
    law = source(Legislacao, lambda url, params: b"")
    for url in ("https://a.example/1", "https://a.example/2", "https://b.example/1", "https://a.example/3"):
        law.get(url)
    assert slept == [0.0, 1.0, 0.0, 2.0]


# what a question narrows is honoured, or nothing comes back

def code_file(url: str, numbers: str, updated: str = "2026-01-01", body: str = "Texto do artigo {}.") -> bytes:
    """A file of a code with the articles ``numbers``, in the form of the repository."""
    head = f'---\nsurface: "cons"\nlast_updated: "{updated}"\nconsolidated_url: "{legislacao.DR}{url}"\n---\n'
    return (head + "".join(f"\n###### Artigo {n.replace('-', '.º-') if '-' in n else n + '.º'} — (T)\n\n"
                           f"{body.format(n)}\n" for n in numbers.split())).encode()


CIVIL = "decreto-lei/1966-34509075"


def civil(numbers: str = "1 2 3 13 14 152 152-B 1305", **kwargs):
    return legal(text=code_file(CIVIL, numbers, **kwargs))


def asked(law, question: str) -> list[str]:
    return [doc.key.split("#")[1] for doc in law.fetch(question)]


@pytest.mark.parametrize("question,numbers", [
    ("art.º 1305.º do CC", ["1305"]), ("artº 1305 do CC", ["1305"]), ("Código Civil, art 1305", ["1305"]),
    ("Código Civil artigo 1305", ["1305"]), ("artigo 1305 CC", ["1305"]),
    ("artigo 152.º B do Código Civil", ["152-b"]), ("artigo 152-B do Código Civil", ["152-b"]),
    ("artigo 152.º-B do Código Civil", ["152-b"]), ("artigo 152.º C do Código Civil", []),
    ("artigos 1.º a 3.º do Código Civil", ["1", "2", "3"]), ("artigo 13 e 14 do Código Civil", ["13", "14"]),
    ("artigos 1, 3 e 13 do Código Civil", ["1", "3", "13"]), ("artigo 13.º e artigo 14.º do Código Civil", ["13", "14"]),
    ("artigo 1 do Código Civil de 1966", ["1"]), ("artigo 9999 do Código Civil", [])])
def test_the_forms_a_question_gives_an_article_in(question, numbers):
    assert asked(civil(), question) == numbers


def test_a_range_stops_at_ten_articles():
    assert asked(civil(" ".join(map(str, range(1, 30)))), "artigos 1 a 29 do Código Civil") \
        == [str(n) for n in range(1, 11)]


@pytest.mark.parametrize("question", [
    "artigo 5 da Constituição do Brasil", "artigo 5 da constituição brasileira", "artigo 5 da Constituição Federal",
    "artigo 1 da constituição espanhola", "artigo 1 do Código Civil brasileiro", "artigo 1 do Código Civil francês",
    "artigo 121 do Código Penal brasileiro", "artigo 2 do Código Civil do Canadá",
    "artigo 2 do Código Penal sueco", "artigo 1 do Código Penal de Macau", "artigo 13 da Constituição de Angola",
    "artigo 2 da Constituição dos Estados Unidos", "artigo 5 da Constituição de 1933",
    "artigo 1305 do Código Civil de 1867", "artigo 1 do Código do Trabalho de 2003", "artigo 1 do antigo Código Penal",
    "o meu CC tem o artigo 5 em falta", "artigo 12 do regulamento, envie o CV para cc",
    "1305º do Código Civil e artigo 62 da Constituição", "artigo 13 do Código Civil e do Código Penal"])
def test_a_law_that_is_not_the_one_in_force_gives_nothing(question):
    law = legal()
    assert not law.fetch(question)
    assert not law.http.calls


def test_a_number_given_twice_gives_no_text_unless_it_is_recorded():
    text = code_file(CIVIL, "1 2 5 5 6").decode()
    assert "5" not in articles(text) and "6" in articles(text)
    assert articles(text, ("5",))["5"][1] == ["Texto do artigo 5."]


def test_the_decree_that_ends_a_file_does_not_replace_the_code():
    cire = articles(reply("legalize-cire.md").decode())
    assert cire["6"][0].startswith("Noções de administradores")
    assert cire["13"][0] == "Representação de entidades públicas"
    assert not {"8", "9", "10"} & set(cire) and "17-a" in cire
    law = legal(text=reply("legalize-cire.md"))
    hit, = law.search("artigo 7.º do CIRE", 3)
    assert "Tribunal competente" in hit.text and "Registo Comercial" not in hit.text


def test_the_constitution_stops_at_its_last_article():
    law = legal(text=reply("legalize-constituicao.md"))
    assert asked(law, "artigos 295.º a 300.º da CRP") == ["295", "296"]
    hit, = law.search("artigo 296.º da CRP", 1)
    assert "Data e entrada em vigor" in hit.text     # the later of the two texts the file gives


def test_a_heading_without_the_ordinal_is_an_article():
    text = code_file(CIVIL, "1 2").decode() + "\n###### Artigo 112-A — Pagamento\n\nTexto.\n###### Artigo 198 — (X)\n\ny\n"
    assert {"112-a", "198"} <= set(articles(text))


def test_a_repealed_line_is_part_of_the_text():
    law = civil("1", body="1 - (Revogado.)\n\n2 - Fica.")
    hit, = law.search("artigo 1 do Código Civil", 1)
    assert "1 - (Revogado.)\n2 - Fica." in hit.text


@pytest.mark.parametrize("url,name,article,day", [
    ("lei/2013-34580575", "Código de Processo Civil", "1083", datetime(2027, 1, 1)),
    ("lei/2013-34580575", "Código de Processo Civil", "1113", datetime(2027, 1, 1)),
    ("lei/2013-34580575", "Código de Processo Civil", "1117", datetime(2027, 1, 1)),
    ("decreto-lei/2004-34529075", "CIRE", "164", datetime(2027, 6, 9)),
    ("decreto-lei/1986-34443975", "Código das Sociedades Comerciais", "70-B", datetime(2026, 9, 1)),
    ("decreto-lei/2008-34455475", "Código dos Contratos Públicos", "17", datetime(2026, 10, 1))])
def test_an_article_is_withheld_from_the_day_the_file_is_out_of_date(monkeypatch, url, name, article, day):
    history = (b"<entry><id>tag:github.com,2008:Grit::Commit/" + b"b" * 40 + b"</id>"
               b"<updated>2020-01-01T00:00:00Z</updated></entry>")
    text = code_file(url, f"1 {article}")
    law = source(Legislacao, lambda u, params: history if u.endswith(".atom") else text)
    for moment, given in ((day - timedelta(minutes=1), True), (day, False)):
        monkeypatch.setattr(PublicSource, "now",
                            staticmethod(lambda moment=moment: moment.replace(tzinfo=LISBON).timestamp()))
        assert bool(law.search(f"artigo {article} do {name}", 1)) is given, moment
        assert law.search(f"artigo 1 do {name}", 1)


@pytest.mark.parametrize("question", [
    "artigo 5 da Constituição de Marte", "artigo 5 da Constituição de Cuba", "artigo 5 da Constituição da Guatemala",
    "artigo 1 do Código Civil de Andorra", "artigo 1 do Código Civil de Seabra", "artigo 121 do Código Penal cubano",
    "artigo 1 do Código Penal militar", "artigo 121 do CP, militar", "artigo 1 do Código Civil no Uruguai",
    "artigo 5 da Constituição da República de Cuba",
    "artigo 1 do Código Civil de 1966 de Macau", "artigo 121 do Código Penal (cubano)"])
def test_a_law_named_with_something_more_is_another_law(question):
    law = civil()
    assert not law.fetch(question)
    assert not law.http.calls


@pytest.mark.parametrize("question", [
    "O Código Civil prevê no artigo 13 o quê?", "O Código Civil, no artigo 13, prevê o quê?",
    "O que diz o artigo 13 do Código Civil?", "artigo 13 do Código Civil de Portugal",
    "artigo 13 do Código Civil sobre pessoas", "artigo 13 do Código Civil português",
    "No Código Civil (CC), o artigo 13", "artigo 13 do Código Civil em vigor", "o Código Civil no seu artigo 13",
    "artigo 13 do Código Civil diz o quê?", "O Código Civil determina no artigo 13 o quê?",
    "artigo 13 do Código Civil, n.º 2", "Código Civil - artigo 13"])
def test_the_words_that_may_follow_the_name_of_a_code(question):
    assert asked(civil(), question) == ["13"]


@pytest.mark.parametrize("bad", [
    code_file("decreto-lei/1967-1", "1 2 3 4 5"), code_file(CIVIL, "1 2 3 4 5 2335"), code_file(CIVIL, "1 2 3 4")],
    ids=["another act", "an article above the last", "articles gone"])
def test_a_file_that_does_not_pass_the_check_keeps_the_one_before(clock, monkeypatch, bad):
    monkeypatch.setattr(legislacao, "CODES", tuple(replace(c, count=5) for c in legislacao.CODES))
    state = {"history": reply("legalize-history.atom"), "file": code_file(CIVIL, "1 2 3 4 5")}
    law = source(Legislacao, lambda url, params: state["history"] if url.endswith(".atom") else state["file"])
    before = law.search("artigo 1 do Código Civil", 1)[0].text
    state["file"] = bad
    state["history"] = state["history"].replace(b"32ceefb6664b3a8fc04c620665b547fad2813982", b"a" * 40)
    clock[0] += law.lists_ttl + 1
    assert law.search("artigo 1 do Código Civil", 1)[0].text == before
    assert law.health()["faults"] == 1
    law.search("artigo 2 do Código Civil", 1)
    assert sum("/aaaa" in url for url, _ in law.http.calls) == 1     # the refused file is not fetched again
    first = source(Legislacao, lambda url, params: state["history"] if url.endswith(".atom") else bad)
    with pytest.raises(SourceUnavailable):
        first.search("artigo 1 do Código Civil", 1)


def test_a_version_applies_from_midnight_in_lisbon(monkeypatch):
    law = civil()
    for moment, commit in ((datetime(2026, 12, 31, 23, 59, tzinfo=LISBON), "32ceefb666"),
                           (datetime(2027, 1, 1, 0, 1, tzinfo=LISBON), "ac50f6136e")):
        monkeypatch.setattr(PublicSource, "now", staticmethod(lambda: moment.timestamp()))
        hit, = law.search("artigo 1 do Código Civil", 1)
        assert commit in hit.source


def test_a_passage_says_when_the_text_was_last_checked_after_two_days(clock, monkeypatch):
    law = civil()
    down = []
    route = law.http.route
    law.http.route = lambda url, params: requests.ConnectionError() if down else route(url, params)
    law.search("artigo 1 do Código Civil", 1)
    down.append(1)
    for day, note in ((24, False), (25, False), (26, True)):
        monkeypatch.setattr(PublicSource, "now",
                            staticmethod(lambda day=day: datetime(2026, 12, day, 12, tzinfo=LISBON).timestamp()))
        clock[0] += 86401
        hit, = law.search("artigo 1 do Código Civil", 1)
        assert ("verificado na fonte pela última vez em 23/12/2026" in hit.text) is note, day


# parliament: what each vote was on

def initiative(votes: list, ident: str = "1") -> dict:
    return {"IniId": ident, "IniNr": "7", "IniSel": "1", "IniLeg": "XVII", "IniDescTipo": "Projeto de Lei",
            "IniTitulo": "Arrendamento urbano", "IniAutorOutros": {"nome": "Grupos Parlamentares"},
            "IniAutorGruposParlamentares": [{"GP": "PS"}],
            "IniEventos": [{"Fase": "Entrada", "DataFase": "2026-01-05", "Votacao": None}]
            + [{"Fase": stage, "DataFase": "2026-02-05", "Votacao": [
                {"data": "2026-02-05", "descricao": subject, "resultado": result, "unanime": None, "detalhe": None}]}
               for stage, subject, result in votes]}


def test_a_vote_says_what_it_was_on_and_the_final_one_comes_first():
    votes = [("Votação na especialidade", "Proposta do PSD, de substituição do n.º 4", "Rejeitado"),
             ("Votação final global", None, "Aprovado"),
             ("Votação na generalidade", None, "Aprovado")]
    p = parliament({"DAIniciativas": json.dumps([initiative(votes)]).encode()})
    text = p.fetch("Como votaram o projeto de lei n.º 7?")[0].text
    assert text.index("Votação final global, votação de 05/02/2026: Aprovado.") \
        < text.index("Outra votação, Votação na especialidade (Proposta do PSD, de substituição do n.º 4), "
                     "votação de 05/02/2026: Rejeitado.") \
        < text.index("Outra votação, Votação na generalidade, votação de")


def test_an_initiative_that_cannot_be_read_is_skipped(caplog):
    broken = initiative([], "2") | {"IniEventos": []}
    p = parliament({"DAIniciativas": json.dumps([broken, initiative([], "3"), {"IniId": "x"}]).encode()})
    hits = p.fetch("Em que estado está o projeto de lei n.º 7?")
    assert [h.key for h in hits] == ["3"]
    assert "skipping initiative 2" in caplog.text and p.health()["faults"] == 0


def test_a_plenary_meeting_that_has_passed_is_not_listed(monkeypatch):
    monkeypatch.setattr(PublicSource, "now", staticmethod(lambda: datetime(2027, 1, 7, tzinfo=LISBON).timestamp()))
    hits = parliament().search("Qual é a agenda do plenário?", 5)
    assert {h.source for h in hits} == {"Plenário da Assembleia da República de 07/01/2027"}


@pytest.mark.parametrize("question,found", [
    ("Quantos deputados tem o Bloco?", "Bloco De Esquerda (BE): 1 deputado."),
    ("Quantos deputados tem o CDS?", "(CDS-PP): 2 deputados."),
    ("Quantos deputados tem o ps?", "Partido Socialista (PS): 58 deputados.")])
def test_the_names_a_question_gives_a_group(question, found):
    assert found in parliament().search(question, 1)[0].text


def test_a_coalition_is_no_parliamentary_group():
    assert not parliament().fetch("Quantos deputados tem a AD?")


# elections: the place and the election of the question

def every_place():
    """Election files with every municipality of the bundled list."""
    municipalities = eleicoes.places()[1]
    districts = sorted({d for names in municipalities.values() for d in names})
    party = {"acronym": "A", "votes": 10, "percentage": 99.01, "mandates": 1}
    current = {"numberVoters": 10, "totalVoters": 10, "percentageVoters": 50, "blankVotes": 0, "nullVotes": 0,
               "resultsParty": [party, {**party, "acronym": "UM", "percentage": 1.0},
                                {**party, "acronym": "POUCO", "percentage": 0.99}]}

    def route(url, params):
        name = url.rsplit("/", 1)[1]
        if name == "app-settings.json":
            return {"electionId": 61}
        if "children" in name:
            key = re.search(r"territoryId=(.*)\.json", name) or re.search(r"territory-children-(.*)\.json", name)
            key = key[1]
            names = districts if key in ("LOCAL-500000", "1", "65611") else \
                [n for n, where in municipalities.items() if key in where]
            ids = [n if key in ("LOCAL-500000", "1", "65611") else f"{key}/{n}" for n in names]
            if "territory-children" in name:
                return [{"name": n, "territoryKey": i} for n, i in zip(names, ids)]
            return {"data": [{"descriptionShort": n, "id": i} for n, i in zip(names, ids)]}
        if "territory-results-" in name:
            return {"currentResults": current}
        return {"data": {"currentResults": current}}

    return source(Eleicoes, route)


def where(e, question: str) -> list[str]:
    return [doc.title.split("resultados em ")[1] for doc in e.fetch(question)]


@pytest.mark.parametrize("question,places", [
    ("Quem ganhou as autárquicas na Amadora?", ["Amadora"]), ("Quem ganhou as autárquicas no Funchal?", ["Funchal"]),
    ("Quem ganhou as autárquicas na Maia?", ["Maia"]), ("Quem ganhou as autárquicas no Barreiro?", ["Barreiro"]),
    ("Quem ganhou as autárquicas na Figueira da Foz?", ["Figueira da Foz"]),
    ("Quem ganhou as autárquicas em amadora?", ["Amadora"]), ("resultados das autárquicas em sintra", ["Sintra"]),
    ("Resultados das autárquicas na cidade do Porto", ["Porto"]),
    ("Quem foi eleito presidente da Câmara do Porto em 2025?", ["Porto"]),
    ("Quem ganhou as autárquicas em Vila Franca de Xira?", ["Vila Franca de Xira"]),
    ("resultados das legislativas na Madeira", ["Madeira"]), ("Resultados das autárquicas de Braga", ["Braga"]),
    ("Quem ganhou as autárquicas em Lagoa?", ["Lagoa (ilha de São Miguel, Açores)", "Lagoa (distrito de Faro)"]),
    ("Quem ganhou as autárquicas em Calheta?", ["Calheta (ilha de São Jorge, Açores)", "Calheta (Madeira)"]),
    ("Quem ganhou as autárquicas em Lagoa, Faro?", ["Lagoa (distrito de Faro)"]),
    ("Quem ganhou as autárquicas em 2025?", ["Portugal"]), ("Quem ganhou as autárquicas em Portugal?", ["Portugal"])])
def test_the_places_of_a_question_about_elections(question, places):
    assert where(every_place(), question) == places


@pytest.mark.parametrize("question", [
    "Quem ganhou as autárquicas em Vila Nova?", "Quem ganhou as autárquicas em Alvalade?",
    "Resultados das autárquicas na freguesia de Benfica, em Lisboa", "Quem ganhou as autárquicas em Luanda?",
    "Quem ganhou as eleições legislativas em França?", "resultados das presidenciais nos Estados Unidos",
    "Quem venceu as eleições presidenciais no Brasil?", "Resultados das eleições no Benfica",
    "Quantos votos teve o PS nas legislativas de Alvalade?"])
def test_a_place_that_is_not_known_gives_nothing_and_asks_for_nothing(question):
    e = every_place()
    assert not e.fetch(question)
    assert not e.http.calls


@pytest.mark.parametrize("question", [
    "resultados autárquicas Benfica", "resultados autárquicas Queluz", "Alvalade autárquicas quem ganhou",
    "autárquicas Alvalade resultados", "resultados autárquicas Cacém", "Freguesia Benfica autárquicas resultados",
    "resultados autárquicas Vila Franca", "resultados autárquicas maia"])
def test_a_word_that_nothing_explains_gives_nothing(question):
    assert not every_place().fetch(question)


@pytest.mark.parametrize("question,places", [
    ("resultados autárquicas gaia", ["Vila Nova de Gaia"]),
    ("resultados autarquicas V.N. Famalicão", ["Vila Nova de Famalicão"]),
    ("resultados autárquicas VN de Gaia", ["Vila Nova de Gaia"]),
    ("Resultados autárquicas Vila Nova de Gaia", ["Vila Nova de Gaia"]),
    ("resultados autarquicas sintra", ["Sintra"]), ("autárquicas: Sintra, quem ganhou?", ["Sintra"]),
    ("Quem ganhou as Autárquicas?", ["Portugal"]), ("Qual foi a Abstenção nas autárquicas?", ["Portugal"]),
    ("Quantos votos teve o Chega nas autárquicas?", ["Portugal"]),
    ("Quantos votos teve o POUCO nas autárquicas?", ["Portugal"])])
def test_the_words_of_a_question_with_no_preposition(question, places):
    assert where(every_place(), question) == places


@pytest.mark.parametrize("party", [
    "o Bloco de Esquerda", "os socialistas", "os comunistas", "os Pessoas Animais Natureza", "o Pessoas-Animais-Natureza",
    "a Aliança Democrática", "o Juntos pelo Povo", "os liberais", "os sociais-democratas", "o Partido Comunista Português",
    "a Iniciativa Liberal"])
def test_the_spoken_names_of_parties(party):
    assert where(every_place(), f"Qual foi o resultado d{party} nas legislativas?") == ["Portugal"]
    assert where(every_place(), f"Como correu a {party} o resultado das legislativas?") == ["Portugal"]


# questions as people ask them, and laws that are not the ones in force
ORDINARY = [
    'O artigo 1305 do Código Civil diz o quê?',
    'O artigo 13 da Constituição fala de quê?',
    'O artigo 131 do Código Penal pune que crime?',
    'O artigo 238 do Código do Trabalho dá quantos dias de férias?',
    'O artigo 13 da Constituição protege o quê?',
    'O artigo 1305 do Código Civil explica o quê?',
    'O artigo 1096 do Código Civil ainda está em vigor?',
    'O artigo 24 da Constituição afirma o quê?',
    'Artigo 131 do Código Penal, pode mostrar?',
    'Artigo 131 do Código Penal por favor',
    'O artigo 1305 do Código Civil é sobre o quê?',
    'O artigo 62 da Constituição reconhece que direito?',
    'O que o artigo 238 do Código do Trabalho concede?',
    'O artigo 127 do Código do Trabalho impõe que deveres?',
    'No artigo 13 da Constituição está escrito o quê?',
    'O artigo 2 do Código de Processo Civil proíbe o quê?',
    'O artigo 5 do Código Civil começa como?',
    'Mostra-me o artigo 131 do Código Penal na íntegra',
    'O artigo 53 da Constituição assegura o quê?',
    'O artigo 1305 do Código Civil atribui que direitos ao proprietário?',
    'O artigo 152 do Código Penal abrange namorados?',
    'O artigo 238 do Código do Trabalho fixa que duração?',
    'O artigo 13 da CRP consagra o princípio da igualdade?',
    'Do artigo 131 do Código Penal resulta que pena?',
    'O artigo 64 da Constituição dá direito à saúde?',
]
ANOTHER_LAW = [
    'artigo 5 da Constituição de Cuba',
    'artigo 5 da Constituição do Irão',
    'artigo 5 da Constituição da Guatemala',
    'artigo 121 do Código Penal cubano',
    'artigo 121 do Código Penal militar',
    'artigo 1 do Código Civil de Andorra',
    'artigo 1 do Código Civil de Seabra',
    'artigo 7 da Constituição iraniana',
    'artigo 3 do Código Civil grego',
    'O que diz o artigo 12 do Código Penal da Nicarágua?',
    'Qual é o artigo 2 da Constituição do Vaticano?',
    'artigo 4 do Código do Trabalho holandês',
    'artigo 9 da Constituição de Marte',
    'artigo 1 do Código Penal em vigor em Cuba',
    'o artigo 5 da Constituição portuguesa de 1911',
]
MORE = [("O artigo 70 do Código Civil protege a personalidade?", True), ("Artigo 494 do Código Civil, se faz favor", True),
       ("O artigo 143 do Código Penal ainda se aplica?", True), ("artigo 18 da constituicao da muita importancia aos direitos?", True),
       ("O artigo 65 da Constituição da República Portuguesa garante a habitação?", True),
       ("Segundo o artigo 340 do Código do Trabalho, como cessa o contrato?", True),
       ("O artigo 9 do Código Civil explica a interpretação da lei?", True), ("O artigo 21 da Constituição, na prática, serve para quê?", True),
       ("artigo 203 do Código Penal sobre o furto de bens alheios", True), ("O que diz o artigo 1577 do Código Civil acerca do casamento?", True),
       ("artigo 5 da Constituição angolana", False), ("O artigo 121 do Código Penal de Moçambique diz o quê?", False),
       ("artigo 10 do Código Civil macaense", False), ("artigo 3 do Código Penal em vigor na Guiné", False),
       ("artigo 2 do Código Civil de 1867 sobre o quê?", False)]


@pytest.mark.parametrize("question,answered", [(q, True) for q in ORDINARY] + [(q, False) for q in ANOTHER_LAW] + MORE
                         + [("o artigo 64 da constituicao da direito a saude", True),
                            ("O artigo 13 da Constituição dá quantos direitos?", True),
                            ("artigo 13 do Código do Trabalho da função pública", False),
                            ("artigo 13 do Codigo do Trabalho da funcao publica", False),
                            ("artigo 5 da constituicao da guatemala", False),
                            ("artigo 13 da Constituição da República Portuguesa", True),
                            ("artigo 13 do Código Civil de Portugal", True),
                            ("artigo 13 do Código do Trabalho português", True),
                            ("O artigo 238 do Código do Trabalho dá férias?", True),
                            ("artigo 1 do Código Civil na versão de 1867", False),
                            ("artigo 1 do Código Civil (CC) cubano", False),
                            ("artigo 1 do Código Civil (CC) de Marte", False)])
def test_only_a_sign_of_another_law_refuses_an_article(question, answered):
    assert legislacao_answers(question) is answered


def legislacao_answers(question: str) -> bool:
    """Whether the source reads a code for the question."""
    law = legal(history=b"<feed></feed>")
    try:
        law.fetch(question)
    except SourceUnavailable:
        pass        # the history is empty
    return bool(law.http.calls)


def test_a_question_of_no_kind_takes_the_latest_election():
    docs = every_place().fetch("Quem ganhou as eleições?")
    assert docs[0].title == "Eleições presidenciais, 2.ª volta de 08/02/2026, resultados em Portugal"
    assert [d.title for d in every_place().fetch("Quem ganhou a segunda volta?")] == [d.title for d in docs]


def test_national_local_results_say_that_coalitions_are_apart_and_list_from_one_percent():
    note = "As coligações são listadas em separado"
    national = every_place().fetch("Quem ganhou as autárquicas?")[0].text
    assert note in national and note not in every_place().fetch("Quem ganhou as autárquicas em Fafe?")[0].text
    assert "UM: " in national and "POUCO" not in national


# the court

def test_the_answer_of_the_court_for_a_number_with_no_ruling_is_empty():
    page = (b'<div class="textoacordao tc18acordaos">\n<div id="acimport">\n<!-- contenttype_utf8 --></div\n</div>\n'
            b"<!-- fim do html (importado) -->\n</article><p><br /></p></div>")
    tc = court(ruling=page)
    assert not tc.search("acórdão 9999/2024", 3)
    assert tc.health()["faults"] == 0


def test_the_last_decision_of_a_ruling_is_the_one_quoted():
    page = ('<div class="textoacordao"><p>Decisão</p><p>A da instância.</p><p>III – Decisão</p><p>A do Tribunal.</p>'
            "<p>Lisboa, 3 de março de 2026</p></div>").encode()
    text = court(ruling=page).search("acórdão 1143/2026", 1)[0].text
    assert "A do Tribunal." in text and "A da instância." not in text


# lists that are read by a thread

def held(p, question: str) -> list:
    for _ in range(500):
        try:
            return p.search(question, 3)
        except SourceUnavailable as e:
            assert "a carregar" in str(e)
            time.sleep(0.01)
    raise AssertionError("never read")


def test_no_question_waits_for_a_list_that_a_thread_reads(clock):
    gate = threading.Event()
    p = parliament()
    route = p.http.route
    p.http.route = lambda url, params: gate.wait(20) and route(url, params)
    p.start()
    for _ in range(5):      # more failures than pause a source
        with pytest.raises(SourceUnavailable, match="a carregar"):
            p.search("Quantos deputados tem o PS?", 3)
    assert p.health()["consecutive_failures"] == 0 and p.health()["fetches"] == 0
    gate.set()
    first = held(p, "Quantos deputados tem o PS?")
    gate.clear()
    clock[0] += p.lists_ttl + 1
    assert p.search("Quantos deputados tem o PS?", 3) == first     # the held list, while a thread reads it again
    gate.set()


def test_a_first_read_that_fails_is_counted_and_tried_again_after_a_pause(clock):
    p = parliament()
    route, down = p.http.route, [1]
    p.http.route = lambda url, params: requests.ConnectionError() if down else route(url, params)
    p.background = True

    def failure() -> str:
        for _ in range(500):
            try:
                p.search("Quantos deputados tem o PS?", 3)
            except SourceUnavailable as e:
                if "a carregar" not in str(e):
                    return str(e)
            time.sleep(0.01)
        return ""

    assert "ConnectionError" in failure()
    assert p.health()["consecutive_failures"] == 1
    down.clear()
    clock[0] += 61
    assert held(p, "Quantos deputados tem o PS?")


def test_a_source_that_is_not_started_reads_its_list_for_the_question():
    assert parliament().search("Quantos deputados tem o PS?", 3)
