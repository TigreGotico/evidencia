"""VIES: the EU VAT register."""
from __future__ import annotations

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.errors import SourceUnavailable
from evidencia.sources.nif import nifs


class Vies(RemoteSource):
    """The EU VAT register: the name and address registered for each Portuguese NIF in the question."""
    name = "vies"
    title = "VIES"
    homepage = "https://ec.europa.eu/taxation_customs/vies/"
    licence = "European Commission VIES terms; no reuse licence stated"
    commercial = False
    description = "The name and address registered for a Portuguese VAT number (NIF or NIPC) named in the question."
    api = "https://ec.europa.eu/taxation_customs/vies/rest-api/ms/PT/vat"
    pool = 3

    def fetch(self, question: str) -> list[Document]:
        numbers = list(dict.fromkeys(nifs(question)))[:self.pool]
        with ContextPool(max(len(numbers), 1)) as pool:
            return list(pool.map(self.company, numbers))

    def company(self, nif: str) -> Document:
        url = f"{self.api}/{nif}"
        data = self.get_json(url)
        if data.get("userError", "VALID") not in ("VALID", "INVALID"):
            raise SourceUnavailable(f"{self.name}: {data['userError']}")
        if not data.get("isValid"):
            return Document(nif, f"NIF {nif}", url, f"O NIF {nif} não tem um número de IVA válido no VIES.")
        holder = (data.get("name") or "").strip()
        address = ", ".join(line.strip() for line in (data.get("address") or "").splitlines() if line.strip())
        lines = [f"O NIF {nif} tem o número de IVA PT{nif}, válido no VIES em {(data.get('requestDate') or '')[:10]}."]
        if holder and holder != "---":
            lines.append(f"O NIF {nif} pertence a {holder}" + (f", com morada em {address}." if address else "."))
        return Document(nif, f"NIF {nif}", url, "\n\n".join(lines))
