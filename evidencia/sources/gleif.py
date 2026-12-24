"""GLEIF: the global register of legal entities."""
from __future__ import annotations

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.nif import nifs
from evidencia.sources.text import tails


ENTITY_STATUS = {"ACTIVE": "ativa", "INACTIVE": "inativa"}


class Gleif(RemoteSource):
    """The global LEI register: Portuguese companies and other legal entities that match a name or a NIPC."""
    name = "gleif"
    title = "GLEIF"
    homepage = "https://www.gleif.org"
    licence = "CC0 1.0"
    description = ("Companies, associations and public bodies with a Legal Entity Identifier: legal name, registered "
                   "address, NIPC, date of creation and status.")
    api = "https://api.gleif.org/api/v1/lei-records"
    pool = 4

    def fetch(self, question: str) -> list[Document]:
        searches = [{"filter[entity.legalName]": name} for name in self.names(question)[:2]]
        searches += [{"filter[entity.registeredAs]": nif} for nif in nifs(question)][:2]
        if not searches:
            return []
        with ContextPool(len(searches)) as pool:
            pages = list(pool.map(self.lookup, searches))
        # a name with no entity may hold one at its end: "NIPC da EDP" is EDP. Only then, because the end of
        # "Câmara Municipal do Porto" is a place that many companies have in their name
        retry = [{"filter[entity.legalName]": tails(f["filter[entity.legalName]"])[-1]} for f, page in zip(searches, pages)
                 if not page and len(tails(f.get("filter[entity.legalName]", ""))) > 1]
        with ContextPool(max(len(retry), 1)) as pool:
            pages += pool.map(self.lookup, retry)
        records = {r["id"]: r for page in pages for r in page}
        return [self.document(r["attributes"]) for r in records.values()]

    def lookup(self, search: dict[str, str]) -> list[dict]:
        return self.get_json(self.api, **search, **{"filter[entity.legalAddress.country]": "PT",
                                                    "page[size]": self.pool})["data"]

    def document(self, record: dict) -> Document:
        entity, lei = record["entity"], record["lei"]
        legal = entity["legalName"]["name"]
        place = entity.get("legalAddress") or {}
        address = ", ".join([*place.get("addressLines", []), " ".join(filter(None, (place.get("postalCode"),
                                                                                    place.get("city"))))])
        lines = [f"{legal} é uma entidade jurídica com sede em {address}."]
        if entity.get("registeredAs"):
            lines.append(f"O NIPC de {legal} é {entity['registeredAs']}.")
        if created := (entity.get("creationDate") or "")[:10]:
            lines.append(f"{legal} foi constituída em {created}.")
        if status := ENTITY_STATUS.get(entity.get("status", "")):
            lines.append(f"O registo LEI de {legal} indica que a entidade está {status}.")
        lines.append(f"O LEI de {legal} é {lei}.")
        return Document(lei, legal, f"https://search.gleif.org/#/record/{lei}", "\n\n".join(lines))
