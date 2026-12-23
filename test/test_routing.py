"""Which of the law and election sources a question goes to."""
import pytest

from evidencia.sources.eleicoes import Eleicoes
from evidencia.sources.legislacao import Legislacao
from evidencia.sources.parlamento import Parlamento
from evidencia.sources.tribunal_constitucional import TribunalConstitucional
from test_sources import STOPWORDS, FakeHttp


def routes(question: str) -> list[str]:
    """The sources that send a request for the question."""
    found = []
    for cls in (Legislacao, Parlamento, TribunalConstitucional, Eleicoes):
        source = cls(FakeHttp(lambda url, params: ValueError("routed")), STOPWORDS)
        source.interval = 0.0
        source.http.post = lambda url, data=None, http=source.http, **kwargs: http._send(url, data)
        try:
            source.fetch(question)
        except Exception:
            pass        # the reply is no file of the source
        if source.http.calls:
            found.append(source.name)
    return found


NOTHING = [
    "Que tempo faz amanhã em Lisboa?", "Qual é o horário do autocarro 1001?", "Quem foi Luís de Camões?",
    "O que significa saudade?", "Qual é o preço do gasóleo em Braga?", "Onde fica a Torre de Belém?",
    "Como renovar o cartão de cidadão?", "Quantos habitantes tem o Porto?", "Qual é o código postal da Rua Augusta?",
    "O NIF 500000000 é válido?", "Notícias de hoje", "Há vagas de emprego em Faro?",
    "Quem é o presidente da Câmara de Lisboa?", "Qual é a capital de Espanha?", "Receita de bacalhau à Brás",
    "Como se diz obrigado em inglês?", "Quando é o Natal?", "Que horas são em Tóquio?",
    "Qual é a população de Portugal?", "Quem escreveu Os Maias?", "Preciso de um artigo de escritório",
    "Quanto custa o passe Navegante?", "O site dns.pt está registado?", "Qual o LEI da EDP?",
    "Há dados abertos sobre ciclovias em Águeda?", "Tempo de espera nas urgências", "Melhores praias do Algarve",
    "Como está o mar em Peniche?", "Quem venceu o campeonato de futebol?", "Qual é o resultado da lotaria?",
    "Como chegar a Sintra de comboio?", "O que é a fotossíntese?", "Quanto é 3 vezes 4?",
    "Qual a altura da Serra da Estrela?", "Quem pintou a Mona Lisa?", "Qual é o feriado municipal de Coimbra?",
    "Definição de democracia", "Onde abastecer mais barato?", "Que filmes estão no cinema?",
    "Qual é o indicativo de Angola?",
    "O que é a lei de Murphy?", "Como votar no Festival da Canção?", "Quem ganhou a eleição do melhor jogador?",
    "Partido ao meio, o que fazer?", "Quanto ganha um deputado municipal?", "O que é a constituição do solo?",
    "código postal", "código de barras", "tribunal de menores", "resultados do Benfica",
    "Como votaram os jurados no programa?", "Quem ganhou o voto do público no Big Brother?", "agenda cultural de Braga",
    "A assembleia de condóminos pode votar a lei?", "ordem do dia da assembleia geral do condomínio",
    "deputado estadual no Brasil", "plenário do Supremo Tribunal de Justiça", "acórdão do Supremo sobre rendas",
    "acórdão da Relação do Porto", "O acordo ortográfico", "Quem ganhou as eleições legislativas em França?",
    "resultados das presidenciais nos Estados Unidos", "resultados das eleições no Benfica",
    "Quem ganhou as autárquicas em Luanda?", "artigo definido em português", "proposta de casamento",
    "projeto de lei da física", "Qual a constituição da água?", "Os mandatos europeus de captura",
    "Quem venceu as eleições presidenciais no Brasil?", "O plenário da ONU votou a resolução",
    "partidos de xadrez: quem venceu a lei dos grandes números",
    "Quem são os deputados eleitos pelo Círculo de Leitores?",
    "ordem do dia da assembleia geral da empresa", "Quem ganhou as presidenciais americanas?"]

SOURCES = {
    "legislacao": [
        "artigo 1305 do Código Civil", "artigo 13 da Constituição", "artigo 131 do Código Penal",
        "artigo 238 do Código do Trabalho", "artigo 1 do CPC", "artigo 1 do CPP", "artigo 3 do CSC",
        "O que diz o art. 120 do CIRE?", "artigo 5 do Código do Procedimento Administrativo", "artigo 62.º da CRP"],
    "parlamento": [
        "Quantos deputados tem o PS?", "Quem são os deputados eleitos por Braga?", "Quantos deputados tem o Chega?",
        "Qual é a agenda do plenário?", "Em que estado está a proposta de lei n.º 12?",
        "Como votaram os partidos a lei da nacionalidade?", "Quantas mulheres há no parlamento?",
        "projeto de lei sobre habitação", "Quem é deputado pela Europa?", "Como votou o PCP o Orçamento do Estado?"],
    "tribunal-constitucional": [
        "Acórdão n.º 123/2024", "acórdão 123/2024 do Tribunal Constitucional",
        "O que decidiu o Tribunal Constitucional sobre a eutanásia?", "Acórdãos do Tribunal Constitucional sobre metadados",
        "acórdãos sobre a lei da nacionalidade"],
    "eleicoes": [
        "Quem ganhou as legislativas de 2025?", "Resultados das europeias em Braga", "Quem venceu as presidenciais?",
        "Quem ganhou as autárquicas em Fafe?", "Abstenção nas legislativas",
        "Quantos votos teve o PSD nas legislativas?", "Quem foi eleito presidente da Câmara do Porto em 2025?",
        "Resultado das eleições legislativas no distrito de Faro", "Percentagem do Chega nas europeias de 2024",
        "Quem ganhou as eleições autárquicas em Lisboa?", "Quem ganhou as eleições?",
        "resultados das eleições para a Assembleia da República", "Quem venceu as eleições presidenciais de 2026?",
        "Quem ganhou a segunda volta?", "Que partido ganhou as eleições para o Parlamento Europeu?"]}


@pytest.mark.parametrize("question", NOTHING)
def test_a_question_about_something_else_goes_to_none(question):
    assert routes(question) == []


@pytest.mark.parametrize("name,question", [(name, q) for name, questions in SOURCES.items() for q in questions])
def test_a_question_goes_to_its_source(name, question):
    assert routes(question) == [name]
