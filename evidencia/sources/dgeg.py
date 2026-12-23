"""DGEG: fuel prices at filling stations."""
from __future__ import annotations

import re

from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import fold, tails


FUELS = {"gasóleo": "Gasóleo simples", "diesel": "Gasóleo simples", "gasolina": "Gasolina simples 95",
         "gpl": "GPL Auto"}     # the fuel a question means when it names no type


class Dgeg(RemoteSource):
    """Fuel prices at the filling stations of a mainland municipality or district named in the question."""
    name = "dgeg"
    title = "DGEG - Preços dos Combustíveis"
    homepage = "https://precoscombustiveis.dgeg.gov.pt"
    licence = "DGEG terms; no reuse licence stated"
    commercial = False
    description = ("Pump prices that filling stations report, cheapest first, for the mainland municipality or "
                   "district in the question.")
    api = "https://precoscombustiveis.dgeg.gov.pt/api/PrecoComb"
    pool = 3        # with the cheapest-station passage, all fit in the default top_k of 4

    @refreshed
    def fuels(self) -> dict[str, int]:
        return {fold(f["Descritivo"]): f["Id"] for f in self.get_json(f"{self.api}/GetTiposCombustiveis")["resultado"]}

    @refreshed
    def municipalities(self) -> dict[str, dict]:
        return {fold(m["Descritivo"]): m for m in self.get_json(f"{self.api}/GetMunicipios")["resultado"]}

    @refreshed
    def districts(self) -> dict[str, int]:
        return {fold(d["Descritivo"]): d["Id"] for d in self.get_json(f"{self.api}/GetDistritos")["resultado"]}

    def fetch(self, question: str) -> list[Document]:
        asked = fold(question)
        fuel = next((self.fuels[n] for n in self.fuels if n in asked), None)
        fuel = fuel or next((self.fuels.get(fold(FUELS[w])) for w in FUELS if re.search(rf"\b{fold(w)}\b", asked)), None)
        if fuel is None:
            return []
        # every district shares its name with a municipality, so the district only when the question says so
        district_first = re.search(r"\bdistrito\b", asked)
        for name in self.names(question):
            for tail in tails(name):
                town = self.municipalities.get(fold(tail))
                district = self.districts.get(fold(tail))
                if district is not None and (district_first or not town):
                    return self.stations(fuel, district, "")
                if town:
                    return self.stations(fuel, town["IdDistrito"], str(town["Id"]))
        return []

    def stations(self, fuel: int, district: int, town: str) -> list[Document]:
        found = self.get_json(f"{self.api}/PesquisarPostos", idsTiposComb=fuel, idDistrito=district,
                              idsMunicipios=town, qtdPorPagina=self.pool, pagina=1)["resultado"] or []
        found = [{k: " ".join(v.split()) if isinstance(v, str) else v for k, v in station.items()} for station in found]
        docs = []
        if found:
            # the reply is sorted by price, so the first station is the cheapest
            s, area = found[0], f"município de {found[0]['Municipio']}" if town else f"distrito de {found[0]['Distrito']}"
            docs.append(Document(f"cheapest-{fuel}-{district}-{town}", f"{s['Combustivel']} mais barato no {area}",
                                 self.homepage, f"O combustível {s['Combustivel']} mais barato no {area} custava "
                                 f"{s['Preco'].replace(' €', ' euros')} por litro, no posto {s['Nome']} ({s['Marca']}), "
                                 f"em {s['Morada']}, {s['Localidade']}, em {s['DataAtualizacao']}."))
        for rank, s in enumerate(found, 1):
            price = s["Preco"].replace(" €", " euros")
            text = (f"No posto {s['Nome']} ({s['Marca']}), em {s['Morada']}, {s['Localidade']}, município de "
                    f"{s['Municipio']}, o combustível {s['Combustivel']} custava {price} por litro em {s['DataAtualizacao']}. "
                    f"É o {rank}.º preço mais baixo do combustível {s['Combustivel']} entre os postos do "
                    f"{'município' if town else 'distrito'} de {s['Municipio'] if town else s['Distrito']}.")
            docs.append(Document(str(s["Id"]), f"{s['Nome']}, {s['Combustivel']}", self.homepage, text))
        return docs
