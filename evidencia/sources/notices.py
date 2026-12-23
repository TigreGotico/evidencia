"""RSS feeds of the news and notices of public bodies."""
from __future__ import annotations

from datetime import datetime

from evidencia.sources.rss import Rss
from evidencia.sources.text import Asks


class PublicBody(Rss):
    """The RSS feed of a public body that changes a few times a week."""
    licence = "no reuse licence read; headlines and links only"
    commercial = False
    cache_ttl = lists_ttl = 3600.0


class ProvedorJustica(PublicBody):
    name = "provedor-justica"
    title = "Provedor de Justiça"
    homepage = "https://www.provedor-jus.pt"
    feed = "https://www.provedor-jus.pt/feed/"
    description = "News headlines of the Portuguese Ombudsman, with time and link."
    publisher = "do Provedor de Justiça"
    asks = Asks(name=r"provedora? de justica|provedoria de justica",
                pairs=((r"provedoria|provedora?", r"justica|recomend\w*|noticias?|queixas?|relatorios?|fez|disse"),),
                never=r"igreja")


class Ina(PublicBody):
    name = "ina"
    title = "INA"
    homepage = "https://www.ina.pt"
    feed = "https://www.ina.pt/feed/"
    description = "News headlines of the national institute of administration, such as training for public servants."
    publisher = "do Instituto Nacional de Administração (INA)"
    asks = Asks(name=r"instituto nacional de administracao",
                pairs=((r"ina", r"cursos?|formac\w*|concursos?|noticias?|recrutamento"),))


class Adse(PublicBody):
    name = "adse"
    title = "ADSE"
    homepage = "https://www2.adse.pt"
    hosts = ("adse.pt",)
    feed = "https://www2.adse.pt/feed/"
    description = "News headlines of the health subsystem of public servants."
    publisher = "da ADSE"
    asks = Asks(name=r"adse")


class Cig(PublicBody):
    name = "cig"
    title = "CIG"
    homepage = "https://www.cig.gov.pt"
    feed = "https://www.cig.gov.pt/feed/"
    description = "News headlines of the commission for citizenship and gender equality."
    publisher = "da Comissão para a Cidadania e a Igualdade de Género (CIG)"
    asks = Asks(name=r"cig|comissao para a cidadania",
                pairs=((r"violencia domestica|igualdade de genero",
                        r"noticias?|relatorios?|campanhas?|dados|numeros"),))


class Concorrencia(PublicBody):
    name = "concorrencia"
    title = "Autoridade da Concorrência"
    homepage = "https://www.concorrencia.pt"
    feed = "https://www.concorrencia.pt/pt/feed"
    licence = "AdC terms, all rights reserved; headlines and links only"
    description = "News headlines of the competition authority: fines, merger notices and decisions."
    publisher = "da Autoridade da Concorrência"
    asks = Asks(name=r"autoridade da concorrencia",
                pairs=((r"concorrencia|adc",
                        r"coimas?|multas?|fus(?:ao|oes)|concentrac\w*|notificad\w*|cartel|investig\w*|acusa\w*"),
                       (r"cartel|cartelizacao|concertacao de precos",
                        r"coimas?|multas?|autoridade|investig\w*|acusa\w*|condena\w*")))

    def when(self, text: str) -> str:
        try:
            return datetime.strptime(text, "%d-%m-%Y").date().isoformat()     # the feed gives no RFC 2822 date
        except ValueError:
            return ""


class Inem(PublicBody):
    name = "inem"
    title = "INEM"
    homepage = "https://www.inem.pt"
    feed = "https://www.inem.pt/feed/"
    licence = "INEM terms: free use with attribution, not for profit; headlines and links only"
    description = "News headlines of the medical emergency institute."
    publisher = "do INEM"
    asks = Asks(name=r"inem",
                pairs=((r"emergencia medica", r"portugal|noticias?|greve|instituto|como esta"),))


class Insa(PublicBody):
    name = "insa"
    title = "Instituto Ricardo Jorge"
    homepage = "https://www.insa.min-saude.pt"
    feed = "https://www.insa.min-saude.pt/feed/"
    description = "News headlines of the national health institute, such as flu surveillance."
    publisher = "do Instituto Ricardo Jorge (INSA)"
    asks = Asks(name=r"insa|ricardo jorge",
                pairs=((r"gripes?|gripal|saude publica",
                        r"portugal|boletim|vigilancia|surtos?|epidemi\w*|atividade|instituto|noticias?"),))
