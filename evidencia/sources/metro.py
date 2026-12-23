"""Metro de Lisboa: the state of each line."""
from __future__ import annotations

import re
from datetime import datetime

from evidencia.sources.base import LISBON, Document, RemoteSource
from evidencia.sources.http import decode_json, read
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import Asks, fold


STATE = r"circul\w*|perturbac\w*|greves?|funciona\w*|avarias?|interromp\w*|interrupc\w*|atras\w*|problemas?|parad[oa]s?"
ASKS = Asks(name=r"metro de lisboa|metropolitano",
            pairs=((r"metro", rf"linhas?|estac(?:ao|oes)|comboios?|abert\w*|fechad\w*|servico|horarios?|{STATE}"),
                   (r"linha (?:amarela|azul|verde|vermelha)", rf"suspens\w*|normal|{STATE}")),
            never=r"metro (?:quadrado|cubico|de tecido|do porto|de superficie|do mondego)|boomin|poesia|hipermercado")
LINES = ("amarela", "azul", "verde", "vermelha")


class MetroLisboa(RemoteSource):
    """Whether each line of the Lisbon metro runs normally, or the notice that the operator gives for it."""
    name = "metro-lisboa"
    title = "Metro de Lisboa"
    homepage = "https://www.metrolisboa.pt"
    licence = "Metropolitano de Lisboa terms: personal use with attribution, no commercial use"
    commercial = False
    description = "The current state of the four lines of the Lisbon metro."
    api = "https://app.metrolisboa.pt/status/getLinhas.php"     # the operator's app; it publishes no contract
    official = "https://api.metrolisboa.pt:8243/estadoServicoML/1.0.1/estadoLinha/todos"
    token: str | None = None        # the access token of an application in the API store; it selects ``official``
    cache_ttl = lists_ttl = 60.0
    keep_stale = False      # an older state is not the current one
    now = staticmethod(lambda: datetime.now(LISBON))

    def fetch(self, question: str) -> list[Document]:
        return self.lines if ASKS(fold(question)) else []

    @refreshed
    def lines(self) -> list[Document]:
        if self.token:
            reply = decode_json(read(self, self.http.get, self.official,
                                     headers={"Authorization": f"Bearer {self.token}"}))
        else:
            reply = self.get_json(self.api)
        if str(reply["codigo"]) != "200":
            raise ValueError(f"the reply has code {reply['codigo']!a:.20}")
        read_at = self.now().strftime("%Y-%m-%d %H:%M")
        docs = []
        for line in LINES:
            state = reply["resposta"][line].strip().rstrip(".").strip()
            if state == "Ok":
                state = "circulação normal"
            else:
                state = f"o operador indica: {state}" if state else "o operador não indica o estado"
            docs.append(Document(line, f"Linha {line} do Metro de Lisboa", self.homepage,
                                 f"Linha {line} do Metro de Lisboa, estado em {read_at}: {state}."))
        return docs
