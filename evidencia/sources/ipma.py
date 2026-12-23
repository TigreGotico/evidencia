"""IPMA: forecasts, warnings, earthquakes, sea state, UV index, rural fire risk and shellfish bans."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime

from evidencia.sources.base import LISBON, Document, RemoteSource
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import Asks, fold, gazetteer, number, tails


WIND = {"N": "norte", "NE": "nordeste", "E": "leste", "SE": "sudeste", "S": "sul", "SW": "sudoeste", "W": "oeste",
        "NW": "noroeste"}
WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
WARNING_LEVELS = {"yellow": "amarelo", "orange": "laranja", "red": "vermelho"}
# the words of a question about earthquakes, the sea or the UV index, after fold()
SEISMIC = re.compile(r"\b(?:sismos?|sismic[ao]s?|terramotos?|abalos?(?! financeir| politic| emociona)|tremor(?:es)? de terra)\b")
SEA = re.compile(r"\b(?:mar|ondas?(?! de (?:calor|frio|choque))|ondulacao|agitacao maritima|surf)\b")
UV = re.compile(r"\b(?:uv|ultravioleta)\b")
FIRE = re.compile(r"\b(?:risco|perigo) (?:\w+ )?de (?:incendios?|fogo)\b")
ANIMALS = r"bivalves?|moluscos?|marisco|ameijoas?|mexilh(?:ao|oes)|berbigao|ostras?|conquilhas?|lapas?"
BAN = r"interdic\w*|interdit\w*|proib\w*|zonas?|abert[oa]s?|fechad[oa]s?|permitid[oa]s?"
# shellfish and gathering or a ban: a question about eating it is neither
SHELLFISH = Asks(pairs=((ANIMALS, rf"apanh\w*|{BAN}"), (r"apanh\w*", BAN)),
                 never=r"gravidez|gravidas?|restaurantes?|receitas?")
# the autonomous regions and their islands, after fold(); the fire risk of IPMA covers the mainland only
ISLANDS = re.compile(r"\b(?:acores|madeira|porto santo|sao miguel|santa maria|sao jorge|graciosa|faial|corvo|"
                     r"ilha (?:da |do |das )?(?:terceira|pico|flores)|(?:na|da) terceira|(?:no|do) pico|(?:nas|das) flores)\b")
# words after which "do" or "da" leads to the municipality itself: "concelho do Porto"
BEFORE_TOWN = {"concelho", "municipio", "municipal", "cidade", "distrito", "zona", "regiao", "incendio", "incendios", "fogo"}
FIRE_RISK = {1: "reduzido", 2: "moderado", 3: "elevado", 4: "muito elevado", 5: "máximo"}
SEISMIC_AREAS = {7: ("Portugal continental e Madeira", "em Portugal continental e na Madeira"), 3: ("Açores", "nos Açores")}
MAX_QUAKES = 20     # quakes listed for one area
UV_RISK = ((3, "baixo"), (6, "moderado"), (8, "elevado"), (11, "muito elevado"))   # WHO bands of the whole index; 11 and over is extremo
NO_MAGNITUDE = -9     # IPMA gives -99 to a quake that has no magnitude


class Ipma(RemoteSource):
    """Weather forecasts and warnings for the places named in the question that IPMA forecasts, and the other
    open data of IPMA that the question asks for."""
    name = "ipma"
    title = "IPMA"
    homepage = "https://www.ipma.pt"
    licence = "IPMA open data terms; IPMA asks each user to tell webmaster@ipma.pt what the data is used for"
    commercial = False
    description = ("Five-day forecasts and weather warnings for the district capitals and the islands; the "
                   "earthquakes of the last 30 days; sea state on the coast; the UV index; the rural fire risk of the "
                   "mainland municipalities; and the shellfish harvesting bans.")
    api = "https://api.ipma.pt/open-data"
    pool = 2
    max_bytes = 6_000_000       # the map of the shellfish zones is 3.4 MB
    today = staticmethod(lambda: datetime.now(LISBON).date())

    @refreshed
    def places(self) -> dict[str, dict]:
        return {fold(p["local"]): p for p in self.get_json(f"{self.api}/distrits-islands.json")["data"]}

    @refreshed
    def weather_types(self) -> dict[int, str]:
        return {t["idWeatherType"]: t["descWeatherTypePT"]
                for t in self.get_json(f"{self.api}/weather-type-classe.json")["data"]}

    @refreshed
    def wind_classes(self) -> dict[int, str]:
        return {int(c["classWindSpeed"]): c["descClassWindSpeedDailyPT"]
                for c in self.get_json(f"{self.api}/wind-speed-daily-classe.json")["data"]}

    @refreshed
    def coast(self) -> dict[str, dict]:
        """The places of the sea forecast, keyed by the folded name before the comma: "Faro, costa" is faro."""
        return {fold(p["local"].split(",")[0]): p for p in self.get_json(f"{self.api}/sea-locations.json")}

    @refreshed
    def municipalities(self) -> dict[str, tuple[str, str]]:
        """The code and name of each mainland municipality, read from a climate file of IPMA that names them."""
        table = self.get(f"{self.api}/observation/climate/precipitation/"
                         "prec-p1d-continental-obssup-idw-concelhos-20d.csv").decode("utf-8")
        return {fold(row["zname"]): (row["zid"], row["zname"]) for row in csv.DictReader(io.StringIO(table))}

    @refreshed(ttl=600.0, keep_stale=False)
    def fire_days(self) -> list[dict]:
        return [self.get_json(f"{self.api}/forecast/meteorology/rcm/rcm-d{day}.json") for day in range(3)]

    @refreshed(ttl=600.0, keep_stale=False)
    def bulletin(self) -> dict:
        return self.get_json(f"{self.api}/observation/biology/bivalves/CI_SNMB.geojson")

    def towns(self, question: str) -> list[tuple[str, str]]:
        """The mainland municipalities that the question names, as (code, name). The longest name wins, so "Vila do
        Porto" is not Porto, and a name that ends another one, as in "Santa Marinha do Porto", names none."""
        asked, spelling, places = fold(question), *gazetteer()
        named = {fold(name) for name in self.names(question)}
        if not named:
            return []
        known = sorted({*self.municipalities, *spelling}, key=len, reverse=True)
        towns = []
        for match in re.finditer(rf"\b(?:{'|'.join(map(re.escape, known))})\b", asked):
            key = match[0]
            led = re.search(r"(\w+) d[ao] $", asked[:match.start()])
            # a place that is also a common word, such as Tomar, needs its capital
            if key in self.municipalities and (places.fullmatch(key) or key in named) \
                    and not (led and led[1] not in BEFORE_TOWN):
                towns.append(key)
        rest = asked
        for key in towns:
            rest = rest.replace(key, " ")
        return [] if ISLANDS.search(rest) else [self.municipalities[key] for key in dict.fromkeys(towns)]

    def fetch(self, question: str) -> list[Document]:
        asked, names = fold(question), self.names(question)
        # the longest tail that is a place: "Vila do Porto" is not also Porto
        named = [next((fold(t) for t in tails(name) if fold(t) in self.places), "") for name in names]
        places = list({key: self.places[key] for key in named if key}.values())[:self.pool]
        docs = []
        if SEISMIC.search(asked):
            # a question that names the Azores, or Madeira or the mainland, asks about the areas it names
            areas = [area for area, pattern in ((7, r"\b(?:madeira|continente)\b"), (3, r"\bacores\b"))
                     if re.search(pattern, asked)] or list(SEISMIC_AREAS)
            docs += [doc for area in areas if (doc := self.earthquakes(area, names))]
        if SEA.search(asked):
            coast = [next((fold(t) for t in tails(name) if fold(t) in self.coast), "") for name in names]
            if keys := [key for key in dict.fromkeys(coast) if key][:self.pool]:
                days = [self.get_json(f"{self.api}/forecast/oceanography/daily/hp-daily-sea-forecast-day{day}.json")
                        for day in range(3)]
                docs += [self.sea(self.coast[key], days) for key in keys]
        if FIRE.search(asked) and (towns := self.towns(question)[:self.pool]):
            docs += [self.fire(code, town, self.fire_days) for code, town in towns]
        if SHELLFISH(asked):
            docs += self.shellfish(names)
        if UV.search(asked) and places:
            docs += [doc for place in places if (doc := self.uv(place))]
        if places:
            warnings = self.get_json(f"{self.api}/forecast/warnings/warnings_www.json")
            docs += [self.forecast(place, warnings) for place in places]
        return docs

    def earthquakes(self, area: int, names: list[str]) -> Document | None:
        """The quakes of the last 30 days in one area: a count with the largest, then each quake that people felt,
        that has magnitude 2.5 or more, or that is in a named place, the named ones first and then the newest."""
        quakes = [q for q in self.get_json(f"{self.api}/observation/seismic/{area}.json")["data"]
                  if q.get("time") and q.get("magnitud") and float(q["magnitud"]) > NO_MAGNITUDE]
        if not quakes:
            return None
        title, where = SEISMIC_AREAS[area]
        largest = max(quakes, key=lambda q: float(q["magnitud"]))
        last = max(q["time"] for q in quakes)[:10]
        lines = [f"Nos 30 dias até {last}, o IPMA registou {len(quakes)} sismo{'s' if len(quakes) > 1 else ''} "
                 f"{where}. O maior teve magnitude {number(float(largest['magnitud']), 1)}, em {largest['time'][:10]}, "
                 f"na região {' '.join(largest['obsRegion'].split())}."]
        keys = [re.compile(rf"\b{re.escape(fold(t))}\b") for name in names for t in tails(name)]
        def in_named(q):
            # the region starts with a compass point, such as "SE Monchique"
            region = re.sub(r"^[NSEW]{1,3}\s+", "", q["obsRegion"].strip())
            return any(key.search(fold(f"{region} {q.get('local') or ''}")) for key in keys)
        listed = [q for q in quakes if q.get("sensed") or float(q["magnitud"]) >= 2.5 or in_named(q)]
        listed.sort(key=lambda q: q["time"], reverse=True)
        listed.sort(key=lambda q: not in_named(q))
        for q in listed[:MAX_QUAKES]:
            near = f", perto de {q['local']}" if q.get("local") else ""
            felt = f" Foi sentido, com intensidade {q['degree']}." if q.get("sensed") and q.get("degree") else \
                " Foi sentido." if q.get("sensed") else ""
            depth = f", a {q['depth']} km de profundidade" if q.get("depth") is not None else ""
            lines.append(f"Sismo de magnitude {number(float(q['magnitud']), 1)} em {q['time'][:10]} às {q['time'][11:16]} "
                         f"UTC, na região {' '.join(q['obsRegion'].split())}{near}{depth}.{felt}")
        return Document(f"seismic-{area}", f"Sismos registados pelo IPMA: {title}",
                        f"{self.api}/observation/seismic/{area}.json", "\n\n".join(lines))

    def sea(self, place: dict, days: list[dict]) -> Document:
        local, today = place["local"].split(",")[0], self.today()
        lines = []
        for forecast in days:
            for p in forecast["data"]:
                if p["globalIdLocal"] == place["globalIdLocal"]:
                    when = self.label(date.fromisoformat(forecast["forecastDate"]), today)
                    wave = WIND.get(p.get("predWaveDir"), p.get("predWaveDir") or "")
                    def span(lo, hi):
                        low, high = number(float(p[lo]), 1), number(float(p[hi]), 1)
                        return low if low == high else f"{low} a {high}"
                    lines.append(f"Estado do mar previsto pelo IPMA para {local}, {when}: ondulação de {wave} com "
                                 f"{span('waveHighMin', 'waveHighMax')} m e período de {span('wavePeriodMin', 'wavePeriodMax')} s; "
                                 f"altura total do mar de {span('totalSeaMin', 'totalSeaMax')} m; temperatura da água do "
                                 f"mar de {span('sstMin', 'sstMax')} °C.")
        head = f"O IPMA prevê o estado do mar para {local} nos próximos 3 dias."
        return Document(f"sea-{place['globalIdLocal']}", f"Estado do mar previsto pelo IPMA para {local}",
                        f"{self.api}/forecast/oceanography/daily/", "\n\n".join([head] + lines))

    def uv(self, place: dict) -> Document | None:
        local, today = place["local"], self.today()
        days = sorted((u["data"], float(u["iUv"])) for u in self.get_json(f"{self.api}/forecast/meteorology/uv/uv.json")
                      if u["globalIdLocal"] == place["globalIdLocal"])
        if not days:
            return None
        lines = [f"Índice ultravioleta previsto pelo IPMA para {local}, {self.label(date.fromisoformat(day), today)}: "
                 f"{number(index, 1)}, risco {next((risk for top, risk in UV_RISK if int(index + 0.5) < top), 'extremo')}."
                 for day, index in days]
        return Document(f"uv-{place['globalIdLocal']}", f"Índice ultravioleta previsto pelo IPMA para {local}",
                        f"{self.api}/forecast/meteorology/uv/uv.json", "\n\n".join(lines))

    def fire(self, code: str, town: str, days: list[dict]) -> Document:
        today = self.today()
        lines = []
        for forecast in days:
            level = forecast["local"][code]["data"]["rcm"]
            when = self.label(date.fromisoformat(forecast["dataPrev"]), today)
            lines.append(f"Risco de incêndio rural previsto pelo IPMA para o município de {town}, {when}: "
                         f"{FIRE_RISK[level]} (nível {level} de 5).")
        return Document(f"fire-{code}", f"Risco de incêndio rural em {town}",
                        f"{self.homepage}/pt/riscoincendio/rcm.pt/", "\n\n".join(lines))

    def shellfish(self, names: list[str]) -> list[Document]:
        """The harvesting state of each zone, or of the zones whose name or region holds a name of the question."""
        bulletin = self.bulletin
        published = bulletin["publication_date"]
        zones = [feature["properties"] for feature in bulletin["features"]]
        keys = [re.compile(rf"\b{re.escape(fold(t))}\b") for name in names for t in tails(name)]
        named = [z for z in zones if any(key.search(fold(f"{z['name']}, {z['region_name']}")) for key in keys)]
        docs = []
        for zone in named or zones:
            states = []
            for state, verb in (("close", "interdita"), ("open", "permitida")):
                if species := [s["specie_c"] for s in zone["interdictions"][state]]:
                    states.append(f"apanha {verb} de {', '.join(species)}")
            text = (f"Boletim do IPMA de {published} sobre a apanha de moluscos bivalves, zona {zone['name']} "
                    f"({zone['code']}, região {zone['region_name']}): {'; '.join(states) or 'sem espécies indicadas'}.")
            docs.append(Document(f"shellfish-{zone['code']}", f"Apanha de bivalves: {zone['name']}",
                                 f"{self.homepage}/pt/pescas/bivalves/", text))
        return docs

    def label(self, when: date, today: date) -> str:
        """The weekday and the date, with hoje, amanhã or depois de amanhã when it is one of those."""
        relative = {0: "hoje", 1: "amanhã", 2: "depois de amanhã"}.get((when - today).days)
        return f"{WEEKDAYS[when.weekday()]}, {when.isoformat()}" + (f" ({relative})" if relative else "")

    def forecast(self, place: dict, warnings: list[dict]) -> Document:
        url = f"{self.api}/forecast/meteorology/cities/daily/{place['globalIdLocal']}.json"
        local, today = place["local"], self.today()
        lines = [self.day(local, day, today) for day in self.get_json(url)["data"]]
        active = [w for w in warnings if w.get("idAreaAviso") == place["idAreaAviso"]
                  and w.get("awarenessLevelID") in WARNING_LEVELS]
        for w in active:
            start, end = (w[k].replace("T", " ")[:16] for k in ("startTime", "endTime"))
            text = f" {w['text'].strip()}" if (w.get("text") or "").strip() else ""
            lines.append(f"Aviso {WARNING_LEVELS[w['awarenessLevelID']]} do IPMA para a zona de {local}: "
                         f"{w['awarenessTypeName']}, de {start} a {end}.{text}")
        if not active:
            lines.append(f"O IPMA não tem avisos meteorológicos amarelos, laranja ou vermelhos para a zona de {local}.")
        return Document(str(place["globalIdLocal"]), f"Previsão do IPMA para {local}", url, "\n\n".join(lines))

    def day(self, local: str, day: dict, today: date) -> str:
        label = self.label(date.fromisoformat(day["forecastDate"]), today)
        sky = self.weather_types.get(day.get("idWeatherType"), "") if day.get("idWeatherType", -99) > 0 else ""
        facts = [sky[:1].lower() + sky[1:]]
        if "tMin" in day and "tMax" in day:
            facts.append(f"temperatura mínima {number(float(day['tMin']), 1)} °C e máxima {number(float(day['tMax']), 1)} °C")
        if float(day.get("precipitaProb", -99)) >= 0:
            facts.append(f"probabilidade de precipitação {number(float(day['precipitaProb']))} %")
        if int(day.get("classWindSpeed", -99)) > 0 and (wind := self.wind_classes.get(int(day["classWindSpeed"]))):
            facts.append(f"vento {wind.lower()}" + (f" de {WIND[day['predWindDir']]}" if day.get("predWindDir") in WIND else ""))
        return f"Previsão do IPMA para {local}, {label}: {'; '.join(f for f in facts if f)}."
