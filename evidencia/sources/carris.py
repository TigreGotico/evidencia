"""Carris Metropolitana: bus lines and service alerts."""
from __future__ import annotations

import re
import time
from datetime import datetime

from evidencia.sources.base import LISBON, Document, RemoteSource
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import fold, tails


BUS = re.compile(r"\b(?:linhas?(?! de costa| do horizonte)|autocarros?|carreiras?(?! de tiro| profissiona)|carris|paragem|paragens)\b")   # after fold()
# a line number, with the word before it; 2900-461 is a postal code
LINE = re.compile(r"\b(?:(?:linhas?|carreiras?|autocarros?)\s+(?:(?:numero|n\.?\s*[oº]?)\s*)?)?(\d{4})\b(?!-\d{3}\b)")


class CarrisMetropolitana(RemoteSource):
    """The bus lines of the Lisbon metropolitan area, and the service alerts that have not ended."""
    name = "carris-metropolitana"
    title = "Carris Metropolitana"
    homepage = "https://carrismetropolitana.pt"
    licence = "Carris Metropolitana open data; no reuse licence named (Lei n.º 68/2021)"
    commercial = False
    description = ("Bus lines of the Lisbon metropolitan area outside the city of Lisbon: the route, the "
                   "municipalities and localities each line serves, and the service alerts that have not ended.")
    api = "https://api.carrismetropolitana.pt/v2"
    pool = 3
    max_bytes = 4_000_000       # the list of localities is 3 MB
    max_listed = 60             # lines named for one place
    now = staticmethod(time.time)

    @refreshed
    def lines(self) -> dict[str, dict]:
        return {line["id"]: line for line in self.get_json(f"{self.api}/lines")}

    @refreshed
    def municipalities(self) -> dict[str, str]:
        return {m["id"]: m["name"] for m in self.get_json(f"{self.api}/locations/municipalities")["data"]
                if m.get("id") and m.get("name")}

    @refreshed
    def localities(self) -> dict[str, str]:
        # the list holds a row with no id or name
        return {loc["id"]: loc["name"] for loc in self.get_json(f"{self.api}/locations/localities")["data"]
                if loc.get("id") and loc.get("name")}

    def fetch(self, question: str) -> list[Document]:
        asked = fold(question)
        if not BUS.search(asked):
            return []
        alerts = [a for a in self.get_json(f"{self.api}/alerts")
                  if any(period.get("end", 0) >= self.now() for period in a.get("active_period", []))]
        # a number that looks like a year is a line only after the word linha: "em 2026" is a year
        numbers = [m[1] for m in LINE.finditer(asked)
                   if m[1] in self.lines and (m[0] != m[1] or not 1900 <= int(m[1]) <= 2099)][:self.pool]
        docs = [self.line(self.lines[n], alerts) for n in numbers]
        if not numbers:
            docs += [doc for name in self.names(question)[:self.pool] if (doc := self.serving(name))]
        return docs

    def line(self, line: dict, alerts: list[dict]) -> Document:
        towns = [self.municipalities[m] for m in line.get("municipality_ids", []) if m in self.municipalities]
        places = [self.localities[loc] for loc in line.get("locality_ids", []) if loc in self.localities]
        text = f"A linha {line['id']} da Carris Metropolitana faz o percurso {line['long_name']}."
        if towns:
            text += f" Serve {'o município de' if len(towns) == 1 else 'os municípios de'} {joined(towns)}"
            text += f" e as localidades {joined(places)}." if places else "."
        lines = [text]
        for alert in alerts:
            if any(e.get("route_id", "").split("]")[-1].split("_")[0] == line["id"] for e in alert.get("informed_entity", [])):
                lines.append(f"Alerta da Carris Metropolitana para a linha {line['id']}, {self.period(alert)}: "
                             f"{translated(alert, 'header_text').strip().rstrip('.')}. {translated(alert, 'description_text')}")
        return Document(line["id"], f"Linha {line['id']} da Carris Metropolitana",
                        f"{self.homepage}/lines/{line['id']}", "\n\n".join(lines))

    def serving(self, name: str) -> Document | None:
        """The lines that serve the first tail of the name that is a municipality or a locality. A municipality
        comes first: Seixal is a municipality and also a village in Mafra."""
        for tail in tails(name):
            key = fold(tail)
            towns = {i for i, n in self.municipalities.items() if fold(n) == key}
            localities = {i for i, n in self.localities.items() if fold(n) == key}
            found = [line for line in self.lines.values() if towns & set(line.get("municipality_ids", []))] or \
                [line for line in self.lines.values() if localities & set(line.get("locality_ids", []))]
            if found:
                listed = ", ".join(f"{line['id']} ({line['long_name']})" for line in found[:self.max_listed])
                return Document(f"serving-{key}", f"Linhas da Carris Metropolitana em {tail}", f"{self.homepage}/lines",
                                f"As linhas da Carris Metropolitana que servem {tail} são: {listed}.")
        return None

    def period(self, alert: dict) -> str:
        start, end = (datetime.fromtimestamp(alert["active_period"][0][k], LISBON).strftime("%Y-%m-%d %H:%M")
                      for k in ("start", "end"))
        return f"de {start} a {end}"


def joined(items: list[str]) -> str:
    """"A", "A e B", "A, B e C"."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} e {items[-1]}"


def translated(alert: dict, field: str) -> str:
    texts = (alert.get(field) or {}).get("translation", [])
    return next((t["text"] for t in texts if t.get("language") == "pt"), texts[0]["text"] if texts else "").strip()
