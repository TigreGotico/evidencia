"""GEO API PT: municipalities, parishes and postal codes."""
from __future__ import annotations

import re
from urllib.parse import quote

import requests

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.text import number, tails


POSTAL_CODE = re.compile(r"\b\d{4}-\d{3}\b")


def contacts(data: dict) -> str:
    found = [f"telefone {data['telefone']}" if data.get("telefone") else "",
             f"correio eletrónico {data['email']}" if data.get("email") else "",
             f"sítio {data['sitio']}" if data.get("sitio") else ""]
    found = [c for c in found if c]
    return f" Contactos: {', '.join(found)}." if found else ""


class GeoApiPt(RemoteSource):
    """The municipalities, parishes and postal codes named in the question, each fact a sentence."""
    name = "geoapi.pt"
    title = "GEO API PT"
    homepage = "https://geoapi.pt"
    licence = "geoapi.pt terms; data from DGT (CAOP), INE (Censos) and CTT (postal codes)"
    commercial = False
    description = ("Municipalities: district, area, Censos 2011 and 2021 counts, town hall contacts and parishes. "
                   "Parishes: municipality, area, Censos 2021 count and parish council contacts. "
                   "Postal codes: place and streets.")
    api = "https://json.geoapi.pt"
    pool = 3
    max_bytes = 16_000_000      # a reply holds the boundary geometry; Ponta Delgada is 2.6 MB

    def fetch(self, question: str) -> list[Document]:
        lookups = [(self.place, name) for name in self.names(question)]
        lookups += [(self.postal_code, code) for code in POSTAL_CODE.findall(question)]
        lookups = lookups[:self.pool]
        with ContextPool(max(len(lookups), 1)) as pool:
            return [doc for doc in pool.map(lambda lookup: lookup[0](lookup[1]), lookups) if doc]

    def lookup(self, path: str):
        """The JSON at ``path``, or None when the service has no such place."""
        try:
            return self.get_json(f"{self.api}/{quote(path)}")
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise

    def place(self, name: str) -> Document | None:
        """The first municipality or parish among the tails of the name: "Junta de Freguesia de Canaviais" is the
        parish Canaviais."""
        for tail in tails(name):
            if (found := self.lookup(f"municipio/{tail}")) and found.get("nome"):
                return self.municipality(found)
            if (found := self.lookup(f"freguesia/{tail}")) and found.get("nome"):
                return self.parish(found)
        return None

    def municipality(self, data: dict) -> Document:
        town = data["nome"]
        region = f"do distrito de {data['distrito']}" if data.get("distrito") else f"da {data['distrito_ilha']}"
        lines = [f"{town} é um município {region}."]
        area = (((data.get("geojsons") or {}).get("municipio") or {}).get("properties") or {}).get("Area_T_ha")
        if area:
            lines.append(f"A área do município de {town} é de {number(area / 100, 2)} km².")
        census = data.get("censos2021") or {}
        if "N_INDIVIDUOS" in census:
            lines.append(f"Nos Censos de 2021, o município de {town} tinha {number(census['N_INDIVIDUOS'])} habitantes: "
                         f"{number(census['N_INDIVIDUOS_H'])} homens e {number(census['N_INDIVIDUOS_M'])} mulheres.")
            lines.append(f"Nos Censos de 2021, {number(census['N_INDIVIDUOS_0_14'])} residentes de {town} tinham "
                         f"menos de 15 anos e {number(census['N_INDIVIDUOS_65_OU_MAIS'])} tinham 65 anos ou mais.")
            lines.append(f"Nos Censos de 2021, o município de {town} tinha {number(census['N_EDIFICIOS_CLASSICOS'])} "
                         f"edifícios e {number(census['N_ALOJAMENTOS_TOTAL'])} alojamentos.")
        if "N_INDIVIDUOS_RESIDENT" in (old := data.get("censos2011") or {}):
            lines.append(f"Nos Censos de 2011, o município de {town} tinha {number(old['N_INDIVIDUOS_RESIDENT'])} "
                         "habitantes.")
        if data.get("morada"):
            lines.append(f"A Câmara Municipal de {town} fica em {data['morada']}, {data.get('codigopostal') or ''}."
                         f"{contacts(data)}".replace(", .", "."))
        parishes = (self.lookup(f"municipio/{town}/freguesias") or {}).get("freguesias") or []
        if parishes:
            lines.append(f"O município de {town} tem {len(parishes)} freguesia{'s' if len(parishes) > 1 else ''}: "
                         f"{', '.join(parishes)}.")
        return Document(data.get("codigoine") or town, f"Município de {town}", f"{self.api}/{quote(f'municipio/{town}')}",
                        "\n\n".join(lines))

    def parish(self, data: dict) -> Document:
        parish, town = data["nome"], data.get("municipio")
        region = f", distrito de {data['distrito_ilha']}" if data.get("distrito_ilha") else ""
        lines = [f"{parish} é uma freguesia do município de {town}{region}."]
        if area := data.get("area_ha"):
            lines.append(f"A área da freguesia de {parish} é de {number(float(area) / 100, 2)} km².")
        if "N_INDIVIDUOS" in (census := data.get("censos2021") or {}):
            lines.append(f"Nos Censos de 2021, a freguesia de {parish} tinha {number(census['N_INDIVIDUOS'])} "
                         "habitantes.")
        if data.get("morada"):
            lines.append(f"A Junta de Freguesia de {parish} fica em {data['morada']}, {data.get('codigopostal') or ''}."
                         f"{contacts(data)}".replace(", .", "."))
        return Document(data.get("codigoine") or parish, f"Freguesia de {parish}",
                        f"{self.api}/{quote(f'freguesia/{parish}')}?municipio={quote(town or '')}", "\n\n".join(lines))

    def postal_code(self, code: str) -> Document | None:
        data = self.lookup(f"cp/{code}")
        if not data or not data.get("Localidade"):
            return None
        lines = [f"O código postal {code} é de {data['Localidade']}, no município de {data.get('Concelho')}, "
                 f"distrito de {data.get('Distrito')}."]
        streets = [f"{part['Artéria']} ({part['Troço']})" if part.get("Troço") else part["Artéria"]
                   for part in data.get("partes") or [] if part.get("Artéria")]
        if streets:
            lines.append(f"O código postal {code} abrange: {'; '.join(streets[:20])}.")
        return Document(code, f"Código postal {code}", f"{self.api}/cp/{code}", "\n\n".join(lines))
