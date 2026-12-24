"""Dicionário Aberto: definitions of words."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import requests

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource


class DicionarioAberto(RemoteSource):
    """Dictionary definitions for the content words of the question."""
    name = "dicionario-aberto"
    title = "Dicionário Aberto"
    homepage = "https://dicionario-aberto.net"
    licence = "CC BY-SA 2.5 PT"
    description = "Word definitions from a public-domain dictionary, in the spelling before the 1990 reform."
    api = "https://api.dicionario-aberto.net"
    pool = 3

    def fetch(self, question: str) -> list[Document]:
        words = [w for w in self.terms(question) if len(w) > 2][:self.pool]
        with ContextPool(max(len(words), 1)) as pool:
            return [doc for docs in pool.map(self.word, words) for doc in docs]

    def word(self, word: str) -> list[Document]:
        docs = []
        for entry in self.get_json(f"{self.api}/word/{requests.utils.quote(word)}") or []:
            root = ET.fromstring(entry["xml"])
            orth = (root.findtext(".//orth") or word).strip()
            senses = [" ".join("".join(d.itertext()).split()) for d in root.iter("def")]
            senses = [s for s in senses if s]
            if senses:
                text = f"{orth}: " + " ".join(f"({n}) {s}" for n, s in enumerate(senses, 1)) if len(senses) > 1 \
                    else f"{orth}: {senses[0]}"
                docs.append(Document(str(entry.get("word_id", orth)), orth,
                                     f"{self.homepage}/search/{requests.utils.quote(orth.lower())}", text))
        return docs
