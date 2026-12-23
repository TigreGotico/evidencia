"""Which source each question reaches: everyday questions, questions that look like a source's and are not, and
questions that a source is for. Every expected source is named; "" is none."""
import pytest

from test_eu_sources import EU_SOURCES, FakeResponse, make, no_pacing   # noqa: F401

EVERYDAY = [
    ('Que tempo faz amanhã em Lisboa?', ""),
    ('Quem escreveu Os Lusíadas?', ""),
    ('Qual é o preço do gasóleo hoje?', ""),
    ('Quando passa o autocarro 1614?', ""),
    ('Qual o NIF da Galp?', ""),
    ('Como renovar o cartão de cidadão?', ""),
    ('Qual é a capital da Mongólia?', ""),
    ('Quanto é o salário mínimo?', ""),
    ('Quem é o presidente da Câmara de Braga?', ""),
    ('Horário da farmácia em Évora', ""),
    ('Receita de bacalhau à Brás', ""),
    ('Que significa saudade?', ""),
    ('Há ofertas de emprego em Coimbra?', ""),
    ('Quantos habitantes tem Viseu?', ""),
    ('Notícias de hoje', ""),
    ('Como marcar consulta no centro de saúde?', ""),
    ('Quando é o feriado municipal do Porto?', ""),
    ('O domínio exemplo.pt está livre?', ""),
    ('Qual o código postal da Torre de Belém?', ""),
    ('Como pedir o subsídio de desemprego?', ""),
    ('Quem ganhou o campeonato nacional?', ""),
    ('Qual a altura da Serra da Estrela?', ""),
    ('Quanto custa o passe Navegante?', ""),
    ('Como se conjuga o verbo haver?', ""),
    ('Quem foi D. Afonso Henriques?', ""),
    ('Há aviso vermelho em Faro?', ""),
    ('Onde fica o IPO de Lisboa?', ""),
    ('Como funciona o IRS jovem?', ""),
    ('Qual é o tempo de espera nas urgências?', ""),
    ('Que rios atravessam o Alentejo?', ""),
    ('Onde votar nas eleições autárquicas?', ""),
    ('Qual é a taxa de desemprego em Portugal?', ""),
    ('Como registar uma marca?', ""),
    ('Que documentos preciso para casar?', ""),
    ('Qual a morada do tribunal de Sintra?', ""),
    ('Quanto pago de IMI em Aveiro?', ""),
    ('Como cancelar um contrato de telecomunicações?', ""),
    ('Há greve de comboios amanhã?', ""),
    ('O que é a Revolução dos Cravos?', ""),
    ('Qual o número da Segurança Social?', ""),
]

ADVERSARIAL = [
    ('Quem ganhou o europeu de futebol de 2016?', ""),
    ('Quando joga o Benfica na Liga Europa?', ""),
    ('Como se regista uma união de facto?', ""),
    ('O que faz uma comissão de trabalhadores?', ""),
    ('Quando reúne o conselho de turma?', ""),
    ('O que é o parlamento dos jovens?', ""),
    ('O que faz o Tribunal de Contas?', ""),
    ('Recebi uma diretiva do chefe', ""),
    ('O que diz o regulamento do condomínio sobre cães?', ""),
    ('Há alerta de mau tempo?', ""),
    ('Onde comprar brinquedos baratos?', ""),
    ('Onde comprar queijo da serra?', ""),
    ('Quem ganhou o concurso de beleza?', ""),
    ('Quero um projeto de arquitetura em Bragança', ""),
    ('Como investir em fundos de investimento?', ""),
    ('Onde passar a passagem de ano?', ""),
    ('O voo de um pássaro cancelado', ""),
    ('Vi as conferências TED sobre educação', ""),
    ('Onde fica a Rua da Europa em Braga?', ""),
    ('Onde fica o centro comercial Europa?', ""),
    ('Bilhetes para o concurso público de canto', ""),
    ('A Europa é um continente?', ""),
    ('Qual o direito de resposta do europeu médio?', ""),
    ('Como se chama o hotel Europa de Lisboa?', ""),
    ('Os produtos recolhidos no ecoponto são perigosos?', ""),
    ('A que horas há comida para os sem-abrigo perigosos?', ""),
    ('O Ema fez a vacina europeia?', ""),
    ('A vacina do cão está autorizada?', ""),
    ('O Parlamento Europeu dos Jovens em Portugal', ""),
    ('O conselho europeu de enoturismo', ""),
    ('Os deputados do PS na Assembleia', ""),
    ('Quem é o deputado do parlamento de Portugal?', ""),
    ('Obras na Rua da União Europeia', ""),
    ('Que alerta de salmonela deu a minha sogra em Portugal?', ""),
    ('Há alimentos estragados e perigosos no meu frigorífico?', ""),
    ('Qual o artigo 17 da Constituição?', ""),
    ('Recorri à sentença c-12/22 do meu processo', ""),
    ('Qual o resumo do medicamento genérico para a gripe?', ""),
    ('Quando é o festival da eurovisão na Europa?', ""),
    ('Como se escreve comissão europeia em inglês?', ""),
]

TARGETED = [
    ('O que diz o artigo 17 do RGPD?', "eur-lex"),
    ('Artigo 101 do TFUE', "eur-lex"),
    ('Que lei transpôs a Diretiva 2019/1023?', "eur-lex"),
    ('O que é o AI Act?', "eur-lex"),
    ('Regulamento (CE) n.º 261/2004', "eur-lex"),
    ('Artigo 6 da Diretiva 2011/83/UE', "eur-lex"),
    ('Artigo 8 da Carta dos Direitos Fundamentais', "eur-lex"),
    ('Processo C-131/12', "curia"),
    ('Acórdão T-123/20', "curia"),
    ('O que decidiu o TJUE no processo C‑311/18?', "curia"),
    ('Quem são os eurodeputados portugueses?', "parlamento-europeu"),
    ('Quantos deputados tem Portugal no Parlamento Europeu?', "parlamento-europeu"),
    ('Notícias do Parlamento Europeu', "parlamento-europeu-noticias"),
    ('O que aprovou o Parlamento Europeu?', "parlamento-europeu-noticias"),
    ('Comunicados do Conselho Europeu', "conselho-ue"),
    ('O que saiu da cimeira europeia?', "conselho-ue"),
    ('Notícias da Comissão Europeia sobre energia', "comissao-europeia"),
    ('O que disse o comissário europeu?', "comissao-europeia"),
    ('Quais os meus direitos num voo cancelado?', "your-europe"),
    ('Posso usar o roaming na UE sem pagar mais?', "your-europe"),
    ('Como obtenho o cartão europeu de seguro de doença?', "your-europe"),
    ('Brinquedos perigosos retirados do mercado', "safety-gate"),
    ('Alertas do Safety Gate', "safety-gate"),
    ('Produtos retirados por serem perigosos', "safety-gate"),
    ('Há alertas alimentares em Portugal?', "rasff"),
    ('Alimentos contaminados com listeria', "rasff"),
    ('Notificações do RASFF sobre amendoins', "rasff"),
    ('Que projetos foram cofinanciados pela UE em Braga?', "kohesio"),
    ('Fundos europeus no Alentejo', "kohesio"),
    ('Kohesio Évora', "kohesio"),
    ('Concursos públicos em Coimbra', "ted"),
    ('Contratação pública de software', "ted"),
    ('Para que serve o medicamento Ozempic?', "ema"),
    ('A vacina Comirnaty está autorizada?', "ema"),
    ('Resumo EPAR do Mounjaro', "ema"),
    ('Que direitos tenho como passageiro na UE se o comboio atrasar?', "your-europe"),
    ('Qual é o regulamento da proteção de dados europeu?', "eur-lex"),
    ('Qual a diretiva europeia sobre o tempo de trabalho?', "eur-lex"),
    ('O que diz a lei europeia sobre inteligência artificial?', "eur-lex"),
    ('Que perigos tem este brinquedo recolhido na Europa?', "safety-gate"),
]
ALL = EVERYDAY + ADVERSARIAL + TARGETED


def reached(question: str) -> list[str]:
    """The names of the sources that send a request for the question."""
    names = []
    for cls in EU_SOURCES:
        source = make(cls, lambda url, params: FakeResponse(b"down", 500))
        try:
            source.fetch(question)
        except Exception:
            pass
        if source.http.calls:
            names.append(cls.name)
    return names


@pytest.mark.parametrize("question, source", ALL)
def test_a_question_reaches_its_source_and_no_other(question, source):
    assert reached(question) == ([source] if source else [])


def test_the_table_holds_at_most_two_look_alike_questions_that_reach_a_source():
    assert [len(EVERYDAY), len(ADVERSARIAL), len(TARGETED)] == [40, 40, 40]
    assert sum(bool(source) for _, source in ADVERSARIAL) <= 2
    assert all(source for _, source in TARGETED) and not any(source for _, source in EVERYDAY)
