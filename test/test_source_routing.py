"""Which of the sources of public bodies a question reaches. A single ambiguous word does not reach one: a
question names the body or service, or holds a word of each of two lists."""
import pytest

from evidencia.sources import CATALOG, SourceUnavailable
from test_feed_sources import fixture
from test_sources import STOPWORDS, FakeHttp


SOURCES = ("diario-da-republica", "metro-lisboa", "provedor-justica", "recuperar-portugal", "fct-noticias", "ttsl",
           "ina", "adse", "cig", "concorrencia", "inem", "insa", "portugal-2030", "cnpd", "erc", "portal-do-governo")


def route(url, params):
    if url.endswith("concelhos-20d.csv"):
        return fixture("concelhos.csv")
    if url.endswith("distrits-islands.json"):
        return {"data": []}
    return ConnectionError("not stubbed")


def reached(question):
    """The new sources that send a request for the question, and ipma for its fire risk and shellfish files."""
    found = []
    for name in SOURCES + ("ipma",):
        source = CATALOG[name](FakeHttp(route), STOPWORDS)
        try:
            source.fetch(question)
        except (ConnectionError, SourceUnavailable):
            pass
        urls = [url for url, _ in source.http.calls]
        if name == "ipma":
            urls = [url for url in urls if any(part in url for part in ("rcm", "bivalves", "concelhos"))]
        if urls:
            found.append(name)
    return found


# the source that each question is about
ABOUT = [
    ("O que saiu hoje no Diário da República?", ("diario-da-republica",)),
    ("Que portarias foram publicadas hoje?", ("diario-da-republica",)),
    ("Que decreto-lei saiu sobre habitação?", ("diario-da-republica",)),
    ("Há algum despacho sobre os bombeiros no DRE?", ("diario-da-republica",)),
    ("Que lei saiu hoje?", ("diario-da-republica",)),
    ("Saiu alguma lei nova sobre arrendamento?", ("diario-da-republica",)),
    ("Há leis novas sobre imigração no jornal oficial?", ("diario-da-republica",)),
    ("O metro está a funcionar?", ("metro-lisboa",)),
    ("A linha amarela do metro tem problemas?", ("metro-lisboa",)),
    ("Há perturbações na linha verde?", ("metro-lisboa",)),
    ("Como está o metropolitano de Lisboa?", ("metro-lisboa",)),
    ("Qual é o risco de incêndio em Mação?", ("ipma",)),
    ("Há perigo elevado de incêndio em Águeda hoje?", ("ipma",)),
    ("Há risco de fogo em Évora amanhã?", ("ipma",)),
    ("Posso apanhar amêijoa na Ria Formosa?", ("ipma",)),
    ("A apanha de mexilhão está interdita em Aveiro?", ("ipma",)),
    ("É proibido apanhar berbigão na Lagoa de Óbidos?", ("ipma",)),
    ("O que fez o Provedor de Justiça?", ("provedor-justica",)),
    ("Há notícias da Provedora de Justiça?", ("provedor-justica",)),
    ("Que recomendações fez a Provedoria?", ("provedor-justica",)),
    ("Há novidades do PRR?", ("recuperar-portugal",)),
    ("O que diz o Plano de Recuperação e Resiliência?", ("recuperar-portugal",)),
    ("Que obras o Recuperar Portugal anunciou?", ("recuperar-portugal",)),
    ("Quando abrem as bolsas de doutoramento da FCT?", ("fct-noticias",)),
    ("Que concursos abriu a Fundação para a Ciência e Tecnologia?", ("fct-noticias",)),
    ("Há novas bolsas de investigação?", ("fct-noticias",)),
    ("Há greve nos barcos do Barreiro?", ("ttsl",)),
    ("Os cacilheiros estão a circular?", ("ttsl",)),
    ("Que avisos tem a Transtejo?", ("ttsl",)),
    ("A ligação fluvial para o Seixal está suspensa?", ("ttsl",)),
    ("Que cursos tem o INA?", ("ina",)),
    ("O Instituto Nacional de Administração abriu formações?", ("ina",)),
    ("O que há de novo na ADSE?", ("adse",)),
    ("A ADSE alterou os reembolsos?", ("adse",)),
    ("O que diz a CIG sobre violência doméstica?", ("cig",)),
    ("Há notícias sobre igualdade de género?", ("cig",)),
    ("Que coimas aplicou a Autoridade da Concorrência?", ("concorrencia",)),
    ("A AdC descobriu algum cartel?", ("concorrencia",)),
    ("Que multas por concertação de preços houve?", ("concorrencia",)),
    ("Que fusões foram notificadas à concorrência?", ("concorrencia",)),
    ("Há novidades do INEM?", ("inem",)),
    ("Como está a emergência médica em Portugal?", ("inem",)),
    ("Como está a gripe em Portugal?", ("insa",)),
    ("O que publicou o Instituto Ricardo Jorge?", ("insa",)),
    ("Que avisos do Portugal 2030 estão abertos?", ("portugal-2030",)),
    ("Que fundos europeus há para empresas?", ("portugal-2030",)),
    ("Há candidaturas abertas no PT2030?", ("portugal-2030",)),
    ("Que multas aplicou a CNPD?", ("cnpd",)),
    ("Há notícias sobre o RGPD?", ("cnpd",)),
    ("O que diz a Comissão de Proteção de Dados?", ("cnpd",)),
    ("O que decidiu a ERC?", ("erc",)),
    ("Há notícias da Entidade Reguladora para a Comunicação Social?", ("erc",)),
    ("Que queixa sobre a RTP analisou o regulador dos media?", ("erc",)),
    ("O que anunciou o governo hoje?", ("portal-do-governo",)),
    ("Que decidiu o Conselho de Ministros?", ("portal-do-governo",)),
    ("O que disse o primeiro-ministro?", ("portal-do-governo",)),
    ("Que medidas anunciou o Executivo?", ("portal-do-governo",)),
    ("Há greve no metro hoje?", ("metro-lisboa",)),
    ("Que municípios têm risco máximo de incêndio?", ()),
    ("Onde é que o marisco está interdito?", ("ipma",)),
]

# questions that share a word with a source and are about something else
NOT_ABOUT = [
    "Quem descobriu a lei da gravidade?",
    "Como funciona uma linha de crédito?",
    "Há risco de incêndio no meu forno?",
    "Quanto custa o metro quadrado em Lisboa?",
    "Quantos metros tem a Torre de Belém?",
    "Um metro são quantos centímetros?",
    "Quanto custa um metro de tecido?",
    "Há concorrência no futebol português?",
    "Tens notícias da minha tia?",
    "Onde há bom marisco no restaurante?",
    "Quem ganhou os 100 metros nos Jogos Olímpicos?",
    "As leis de Newton foram publicadas em que ano?",
    "Quando saiu a lei seca nos Estados Unidos?",
    "Como emoldurar o meu diploma?",
    "O que é um diploma universitário?",
    "Quanto ganha a porteira da portaria do prédio?",
    "Como funciona o despacho aduaneiro de uma encomenda?",
    "Como fazer um barco de papel?",
    "Qual é a diferença entre um barco e um navio?",
    "A Ina é um nome próprio?",
    "Como tratar uma gripe em casa?",
    "Como evitar apanhar uma gripe?",
    "O que é o governo de uma casa?",
    "Como era o governo na Roma antiga?",
    "Quem foi o primeiro-ministro britânico na Segunda Guerra?",
    "O que é a saúde pública?",
    "Como lidar com a violência doméstica?",
    "Posso comer marisco durante a gravidez? É proibido?",
    "O que são moluscos bivalves?",
    "Qual é a linha azul do horizonte?",
    "Como se desenha uma linha vermelha no Word?",
    "Que significa ultrapassar a linha vermelha numa relação?",
    "Qual é a melhor música dos Metro Boomin?",
    "O que é o metro na poesia?",
    "O que é um conversor ADC?",
    "O que é um cartel de droga no México?",
    "Como apanhar um barco para as Berlengas?",
    "Há risco de incêndio numa bateria de lítio?",
    "Que proteção de dados uso no meu telemóvel?",
    "Como fazer a cartelização de um livro?",
    "O que são os fundos de investimento europeus?",
    "Onde fica a Igreja do Provedor?",
    "O que é a emergência médica num avião?",
    "Qual a receita de amêijoas à Bulhão Pato com marisco?",
    "Como se chama o perigo de fogo de artifício?",
    "A que horas abre o Metro, o hipermercado?",
    "Os decretos do Vaticano sobre o casamento",
    "Quem é o ERC, o Conselho Europeu de Investigação?",
    "O que dizem as leis da física sobre o que saiu da explosão?",
    "Quanto pesa um cacilheiro?",
]

EVERYDAY = [
    "Como se faz arroz doce?",
    "Qual é a receita do bacalhau à Brás?",
    "Quem foi D. Afonso Henriques?",
    "Em que ano foi a Revolução dos Cravos?",
    "Quando se usa a vírgula antes de \"mas\"?",
    "Qual é o plural de cidadão?",
    "Quem ganhou a Liga Portuguesa em 2023?",
    "Quantos jogadores tem uma equipa de andebol?",
    "Como baixar a febre de uma criança?",
    "Quais são os sintomas da gripe?",
    "Quanto tempo dura uma constipação?",
    "O NIF 501964843 é válido?",
    "Qual é o nome da empresa com NIPC 500697256?",
    "Vai chover amanhã em Lisboa?",
    "Qual a temperatura no Porto hoje?",
    "Qual é a capital de Portugal?",
    "Quantos habitantes tem Évora?",
    "O que significa a palavra saudade?",
    "Como se conjuga o verbo haver?",
    "Quem escreveu Os Lusíadas?",
    "Como tirar o passaporte?",
    "Onde posso renovar o cartão de cidadão?",
    "Qual o preço do gasóleo em Braga?",
    "Quando passa o autocarro 1001 em Almada?",
    "Há ofertas de emprego para cozinheiro em Faro?",
    "Como se calcula a área de um círculo?",
    "Quem pintou a Mona Lisa?",
    "Como plantar tomates na varanda?",
    "Qual é a altura da Serra da Estrela?",
    "Quantos anos viveu Fernando Pessoa?",
    "Houve algum sismo nos Açores?",
    "Como está o mar em Peniche?",
    "Que exercícios ajudam as dores nas costas?",
    "Quantas calorias tem uma banana?",
    "Como funciona um motor elétrico?",
    "Quando é o Carnaval este ano?",
    "O que é a fotossíntese?",
    "Como se diz obrigado em japonês?",
    "Qual é o rio mais comprido de Portugal?",
    "Que vacinas deve tomar um bebé?",
]


# a question about risk in every municipality names no place, and ipma answers for named places
@pytest.mark.parametrize("question, sources", ABOUT)
def test_a_question_about_a_body_or_service_reaches_its_source(question, sources):
    assert reached(question) == list(sources)


@pytest.mark.parametrize("question", NOT_ABOUT)
def test_an_ambiguous_word_reaches_no_source(question):
    assert reached(question) == []


@pytest.mark.parametrize("question", EVERYDAY)
def test_an_everyday_question_reaches_no_new_source(question):
    assert reached(question) == []

