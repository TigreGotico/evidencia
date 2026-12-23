"""Results of the last national elections, from the files of eleicoes.mai.gov.pt."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from importlib import resources

from evidencia.sources.base import Document
from evidencia.sources.public import PublicSource, headed
from evidencia.sources.refresh import Background, Refreshed
from evidencia.sources.text import FOREIGN, common_places, fold, number


@dataclass(frozen=True)
class Election:
    asked: str          # the ways a folded question names it
    title: str
    day: str
    year: str
    path: str
    root: str | int     # the whole electorate
    home: str | int     # the territory whose children are the districts
    organ: str          # AR or PE in the older files, the organ number in the newer ones
    share: str          # what the percentages are of


def named(kind: str) -> str:
    """A word that is also an adjective, as "europeias", only where it names the election."""
    return rf"\b(?:eleic\w+ (?:para (?:as |o )?)?|[nd]?as ){kind}\b|\b{kind} de \d{{4}}\b"


ELECTIONS = (
    Election(named("legislativas") + r"|\beleic\w+ (?:para a|da) assembleia da republica\b", "Eleições legislativas",
             "18/05/2025", "2025", "legislativas2025", "GLOBAL-990000", "LOCAL-500000", "AR", "dos votantes"),
    Election(named("europeias") + r"|\bparlamento europeu\b", "Eleições europeias", "09/06/2024", "2024", "europeias2024",
             "GLOBAL-990000", "LOCAL-500000", "PE", "dos votantes"),
    Election(r"\bpresidenciais\b|\bsegunda volta\b(?!.*\bcampeonato\b)", "Eleições presidenciais, 2.ª volta",
             "08/02/2026", "2026", "presidenciais2026_2S", 65608, 65611, "3", "dos votos válidos"),
    Election(r"\bautarquicas\b|\bpresidentes? da camara\b", "Eleições autárquicas, câmaras municipais", "12/10/2025",
             "2025", "autarquicas2025", 1, 1, "4", "dos votantes"),
)
FIRST_ROUND = "18/01/2026"

# "who won the elections", of no kind, asks for the most recent one
LATEST = re.compile(r"^(?:quem (?:ganhou|venceu) |(?:quais (?:sao|foram) )?(?:os )?resultados d)a?s (?:ultimas )?"
                    r"eleicoes(?: (?:em|n[oa]s?) [\w -]+)?\W*$")
RESULT = re.compile(r"\b(?:ganh\w+|venc\w+|result\w+|votos?|votaram|votou|abstenc\w+|mandatos?|percentagem|"
                    r"eleit[oa]s?)\b")
ABROAD = re.compile(rf"\b(?:{FOREIGN})\b")
# the words after which a question names a place
BEFORE_PLACE = re.compile(r"\b(?:em|n[oa]s?|(?:concelho|distrito|municipio|cidade|freguesia|circulo(?: eleitoral)?|"
                          r"camara(?: municipal)?|legislativas|europeias|presidenciais|autarquicas|eleicoes) d[eoa]s?)\s+")
# the names of parties as people say them; the result files hold only their letters
PARTIES = (r"bloco de esquerda|partido social.democrata|partido socialista|partido comunista(?: portugues)?|"
           r"pessoas\W+animais\W+natureza|juntos pelo povo|alianca democratica|iniciativa liberal|chegas?|livres?|blocos?|"
           r"socialistas?|liberal|liberais|soci(?:al|ais).democratas?|democratas?|comunistas?|ps|psd|pcp|cdu|cds|il|be|pan|ad|jpp")
# a word that can stand in a question about an election and names no place
ELECTION_WORDS = re.compile(r"\d+|eleic\w+|eleitor\w*|legislativas|europeias|presidenciais|autarquicas|camaras?|"
                            r"municipa(?:l|is)|president\w+|parlamento|europeu|assembleia|republica|segunda|primeira|"
                            r"volta|concelhos?|distritos?|municipios?|cidade|portugal|pais|nacional|nacionais|regiao|"
                            r"autonoma|ilhas?|partidos?|coligac\w+|candidat\w+|listas?|deputad\w+|percentagens?|"
                            r"numeros?|total|totais|geral|ultim[oa]s?|vitori\w+|derrot\w+|perde\w+|consegui\w+|"
                            r"obt[eiv]\w+|mostra\w*|quero|saber|ver|dados|oficiais|finais|final|brancos|nulos|votantes|"
                            r"participacao|cada|dia|corre|correu")
# the short forms of places that are not in the list
SHORT_NAMES = ((r"\bv\.?\s?n\.?\s+(?:d[ea]\s+)?", "Vila Nova de "), (r"(?<!vila nova de )\bgaia\b", "Vila Nova de Gaia"))
NOT_A_PLACE = re.compile(r"(?:\d|portugal\b|ultimas?\b|primeira\b|segunda\b|total\b|percentagem\b|geral\b|pais\b|"
                         r"legislativas\b|europeias\b|presidenciais\b|autarquicas\b|eleic\w+|parlamento europeu\b|"
                         r"assembleia da republica\b|concelho\b|distrito\b|municipio\b|cidade\b|camara\b|"
                         rf"(?:{PARTIES}|partidos?)\b)")
ISLANDS = {"Calheta": "ilha de São Jorge, Açores", "Lagoa": "ilha de São Miguel, Açores"}


@cache
def places() -> tuple[dict[str, str], dict[str, list[str]], set[str], re.Pattern]:
    """The municipalities and districts of the elections: each folded name with its spelling, each municipality
    with its districts, the districts, and a pattern that finds a name in a folded question."""
    data = json.loads((resources.files("evidencia") / "locale" / "pt-municipalities.json").read_text(encoding="utf-8"))
    municipalities = data["municipalities"]
    districts = {d for names in municipalities.values() for d in names}
    spelling = {fold(name): name for name in [*districts, *municipalities]}
    keys = sorted(spelling, key=len, reverse=True)
    return spelling, municipalities, districts, re.compile(rf"\b(?:{'|'.join(map(re.escape, keys))})\b")


class Eleicoes(PublicSource):
    """National, district and municipal results by party or candidate of the last election of each kind."""
    name = "eleicoes"
    title = "Resultados eleitorais, Administração Eleitoral (SGMAI)"
    homepage = "https://www.eleicoes.mai.gov.pt/"
    licence = "official results of the Administração Eleitoral"
    commercial = False
    description = "Resultados das últimas legislativas, europeias, presidenciais e autárquicas, por território."
    site = "https://www.eleicoes.mai.gov.pt"

    def _cached(self, url: str, held: bool = False):
        """One file of results, read once a day: the results do not change after an election. A ``held`` file is
        read by a thread when the source is started."""
        entry = self._lists.setdefault(url, Background() if held and self.background else Refreshed())
        return entry.get(self, url, lambda _: self.get_json(url))

    def preload(self):
        """The files that every question about an election reads."""
        def load(url):
            entry = self._lists.setdefault(url, Background())
            entry.load(self, url, lambda _: self.get_json(url))
            return entry.hit and entry.hit[2]

        for election in ELECTIONS:
            settings = election.organ.isdigit() and load(self._settings(election))
            if election.organ.isdigit() and not settings:
                continue
            ident = settings and settings["electionId"]
            load(self._children_url(election, election.home, ident))
            load(self._results_url(election, election.root, ident))

    def _settings(self, election: Election) -> str:
        return f"{self.site}/{election.path}/app-settings.json"

    def _children_url(self, election: Election, key, ident) -> str:
        base = f"{self.site}/{election.path}/assets/static"
        if election.organ.isdigit():
            return f"{base}/territory/children-electionId={ident}-territoryId={key}.json"
        return f"{base}/territory-children/territory-children-{key}.json"

    def _results_url(self, election: Election, key, ident) -> str:
        base = f"{self.site}/{election.path}/assets/static"
        if election.organ.isdigit():
            return f"{base}/result/territory-electionId={ident}-territoryId={key}-organId={election.organ}.json"
        return f"{base}/territory-results/territory-results-{key}-{election.organ}.json"

    def _election(self, election: Election) -> int | None:
        return self._cached(self._settings(election), held=True)["electionId"] if election.organ.isdigit() else None

    def _key(self, election: Election, name: str, district: str | None):
        """The key of a district, or of a municipality in its district."""
        key = election.home
        for wanted, held in [(district or name, True)] + ([(name, False)] if district else []):
            rows = self._cached(self._children_url(election, key, self._election(election)), held)
            if election.organ.isdigit():
                found = {fold(r["descriptionShort"]): r["id"] for r in rows["data"]}
            else:
                found = {fold(r["name"]): r["territoryKey"] for r in rows}
            key = found[fold(wanted)]
        return key

    def _results(self, election: Election, key) -> tuple[dict, dict | None]:
        """The results of a territory, and of the first round when the election has one."""
        data = self._cached(self._results_url(election, key, self._election(election)), held=key == election.root)
        if not election.organ.isdigit():
            return data["currentResults"], None
        first = data["data"].get("previousResults") if "presidenciais" in election.title else None
        return data["data"]["currentResults"], first

    def _places(self, election: Election, question: str) -> list[tuple[str, str, str | None]] | None:
        """The territories the question names, as (heading, name, district of a municipality), none when it names
        none, and None when it names a place that is not one of them or holds a word that nothing explains."""
        plain = "".join(c for c in unicodedata.normalize("NFD", question) if not unicodedata.combining(c))
        for short, name in SHORT_NAMES:
            plain = re.sub(short, name, plain, flags=re.IGNORECASE)
        q = plain.casefold()
        spelling, municipalities, districts, pattern = places()
        after = set()
        for before in BEFORE_PLACE.finditer(q):
            rest = q[before.end():]
            if match := pattern.match(rest):
                after.add(before.end() + match.start())
            elif not NOT_A_PLACE.match(rest):
                return None
        mentions = [m for m in pattern.finditer(q)
                    if m[0] not in common_places() or m.start() in after or plain[m.start()].isupper()]
        names = list(dict.fromkeys(spelling[m[0]] for m in mentions))
        stopwords = {fold(word) for word in self.stopwords}
        unnamed = re.sub(rf"\b(?:{PARTIES})\b", lambda m: " " * len(m[0]), q)
        left = {w[0] for w in re.finditer(r"\w+", unnamed)
                if not any(m.start() <= w.start() < m.end() for m in mentions) and w[0] not in stopwords
                and not (RESULT.fullmatch(w[0]) or ELECTION_WORDS.fullmatch(w[0]))}
        if left:    # a word that is left can be a place, unless the results give it to a party or a candidate
            parties = self._results(election, election.root)[0]["resultsParty"]
            if left - {word for party in parties for word in re.findall(r"\w+", fold(party["acronym"]))}:
                return None
        local = election.organ == "4"
        within = {d for name in names for d in municipalities.get(name, ()) if d != name} & set(names)
        found = []
        for name in names:
            if name in within:      # "Lagoa, Açores": the district says which Lagoa
                continue
            as_district = name in districts and (name not in municipalities or "distrito" in q
                                                 or not local and not re.search(r"\b(?:concelho|municipio|camara)\b", q))
            if as_district:
                found.append((name, name, None))
            elif "distrito" in q:
                return None
            else:
                theirs = municipalities[name]
                chosen = [d for d in theirs if d in within] or theirs
                for district in chosen:
                    title = name
                    if len(theirs) > 1:
                        where = ISLANDS[name] if district == "Açores" else \
                            "Madeira" if district == "Madeira" else f"distrito de {district}"
                        title = f"{name} ({where})"
                    found.append((title, name, district))
        return found

    def fetch(self, question: str) -> list[Document]:
        q = fold(question)
        if not RESULT.search(q) or ABROAD.search(q):
            return []
        elections = [e for e in ELECTIONS if re.search(e.asked, q)]
        if not elections and LATEST.match(q):
            elections = [max(ELECTIONS, key=lambda e: e.day.split("/")[::-1])]
        years = re.findall(r"\b(?:19|20)\d\d\b", q)
        docs = []
        for election in elections:
            if years and election.year not in years:
                continue
            found = self._places(election, question)
            if found is None:
                continue
            for name, place, district in found[:self.pool] or [("Portugal", None, None)]:
                key = self._key(election, place, district) if place else election.root
                current, first = self._results(election, key)
                url = f"{self.site}/{election.path}/"
                heading = f"{election.title} de {election.day}, resultados em {name}"
                note = "As coligações são listadas em separado dos partidos que as compõem." \
                    if election.organ == "4" and not place else ""
                docs.append(self._document(f"{election.path}:{key}", heading, url, current, election.share, note))
                if first:
                    heading = f"Eleições presidenciais, 1.ª volta de {FIRST_ROUND}, resultados em {name}"
                    docs.append(self._document(f"{election.path}:{key}:1", heading, url, first, election.share))
        return docs

    def _document(self, key: str, heading: str, url: str, results: dict, share: str, note: str = "") -> Document:
        voters = results["numberVoters"] if "numberVoters" in results else results["totalVoters"]
        lines = [f"Votantes: {number(voters)} ({number(results['percentageVoters'], 2)}% dos inscritos). "
                 f"Brancos: {number(results['blankVotes'])}. Nulos: {number(results['nullVotes'])}."]
        if note:
            lines.append(note)
        parties = sorted(results["resultsParty"], key=lambda p: -p["votes"])
        shown = [p for p in parties if p["percentage"] >= 1]    # the local elections have a long tail of lists
        if len(shown) < len(parties):
            lines.append(f"Listas abaixo de 1% dos votantes, não indicadas: {len(parties) - len(shown)}.")
        for party in shown:
            line = (f"{party['acronym']}: {number(party['votes'])} votos, "
                    f"{number(party['percentage'], 2)}% {share}")
            if party.get("mandates") is not None and share == "dos votantes":
                line += f", mandatos: {party['mandates']}"
            if party.get("presidents") is not None:
                line += f", presidências de câmara: {party['presidents']}"
            lines.append(line + ".")
        return Document(key, heading, url, headed(heading, lines), "markdown")
