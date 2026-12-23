"""The open data of the Assembleia da República: deputies, initiatives, votes and the plenary agenda."""
from __future__ import annotations

import json
import logging
import math
import re
import urllib.parse
from collections import Counter
from datetime import datetime
from html import unescape

from evidencia.sources.base import LISBON, Document
from evidencia.sources.public import PublicSource, headed
from evidencia.sources.refresh import preloaded
from evidencia.sources.text import FOREIGN, fold, plain

LOG = logging.getLogger("evidencia")
DEPUTY = re.compile(r"\b(?:deputad[oa]s?|grupos? parlamentar(?:es)?)\b")
AGENDA = re.compile(r"\b(?:plenario|agenda parlamentar|(?:agenda|ordem do dia) d[oa] "
                    r"(?:parlamento|assembleia da republica|plenario))\b")
# another assembly, court or law than the ones of the Assembleia da República
ELSEWHERE = re.compile(rf"\b(?:{FOREIGN}|europe[ua]s?|tribuna(?:l|is)|municipa(?:l|is)|estadua(?:l|is)|condomin\w+|"
                       r"eleic\w+|leis? d[ao]s? (?:fisica|gravidade|quimica|matematica|natureza|oferta|termodinamica))\b")
CIRCLE = re.compile(r"\bcirculo(?: eleitoral)? d[eoa]s? (?!(?:aveiro|beja|braga|braganca|castelo branco|coimbra|"
                    r"evora|faro|guarda|leiria|lisboa|portalegre|porto|santarem|setubal|viana do castelo|vila real|"
                    r"viseu|acores|madeira|europa|fora da europa)\b)")
# the names of a group that are not its own letters or full name
ALIASES = {"bloco": "BE", "cds": "CDS-PP"}
INITIATIVE = re.compile(r"\b(?:propostas? de (?:lei|resolucao)|projet?os? de (?:lei|resolucao)|parlamento|"
                        r"assembleia da republica|(?:votou|votaram|votacao)\b.*\b(?:lei|partidos?|orcamento|"
                        r"resolucao))")
NUMBER = re.compile(r"\b(proposta|projet?o) de (?:lei|resolucao)\s+(?:n\.?\s*[º°o]?\.?\s*)?(\d+)\b")
KIND = re.compile(r"\b(proposta|projet?o) de (lei|resolucao)\b")
# words of the question that say what is asked, not which initiative
FRAME = frozenset("lei leis proposta propostas projeto projetos projecto resolucao estado esta parlamento assembleia "
                  "republica partidos partido votaram votou votacao deputados deputado sobre resultado aprovada "
                  "aprovado chumbada iniciativa".split())
# the keys of the initiatives file that are read; the file has 100 MB of others
# the stages that vote the whole text at its end
FINAL = ("Votação final global", "Votação final", "Votação global")
FIELDS = frozenset("IniId IniNr IniSel IniLeg IniDescTipo IniTitulo IniAutorOutros IniAutorGruposParlamentares "
                   "IniEventos Fase DataFase Votacao data resultado detalhe descricao unanime GP nome sigla".split())


def stems(text: str) -> set[str]:
    return {w.removesuffix("s") for w in re.findall(r"\w+", fold(text)) if len(w) >= 3}


def day(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%d/%m/%Y")


class Parlamento(PublicSource):
    """Deputies and seats by group and constituency, initiatives with their state and votes, and the plenary
    meetings to come, of one legislature. Each file is read once a day."""
    name = "parlamento"
    title = "Assembleia da República, dados abertos"
    homepage = "https://www.parlamento.pt/Cidadania/Paginas/DadosAbertos.aspx"
    licence = "free reuse with attribution to the Assembleia da República"
    commercial = True
    description = "Deputados, grupos parlamentares, iniciativas legislativas, votações e agenda do plenário."
    max_bytes = 160_000_000     # the initiatives file is 107 MB: half as much again
    legislature = "XVII"
    pages = "https://www.parlamento.pt/Cidadania/Paginas"
    site = "https://www.parlamento.pt"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timeout = max(self.timeout, 120.0)

    def _file(self, page: str, **kwargs):
        """The JSON file of the legislature, two links down from its page of the open data."""
        index = f"{self.pages}/{page}.aspx"
        html = self.get(index).decode("utf-8")
        folder = re.search(rf'href="([^"]*Path=[^"]*)"[^>]*>{self.legislature} Legislatura<', html)
        if not folder:
            raise ValueError(f"{page}: no folder of the {self.legislature} legislature")
        listing = self.get(urllib.parse.urljoin(index, unescape(folder[1]))).decode("utf-8")
        file = re.search(r'href="([^"]*fich=[^"&]*_json\.txt[^"]*)"', listing)
        if not file:
            raise ValueError(f"{page}: no JSON file")
        return json.loads(self.get(unescape(file[1])), **kwargs)

    @preloaded
    def deputies(self):
        """The groups by their short name, and the seated deputies as (name, group, constituency)."""
        data = self._file("DAInformacaoBase")
        groups = {g["sigla"]: g["nome"] for g in data["GruposParlamentares"]}
        seated = []
        for d in data["Deputados"]:
            if any(s["sioDtFim"] is None and s["sioDes"].startswith("Efetivo") for s in d["DepSituacao"]):
                group = max(d["DepGP"], key=lambda g: g["gpDtInicio"])["gpSigla"]
                seated.append((d["DepNomeParlamentar"], group, d["DepCPDes"]))
        if not seated:
            raise ValueError("no seated deputies")
        return groups, sorted(seated)

    @preloaded
    def initiatives(self):
        """The initiatives, the newest last, and how many titles hold each word."""
        data = self._file("DAIniciativas", object_hook=lambda d: {k: v for k, v in d.items() if k in FIELDS})
        if not isinstance(data, list) or not data:
            raise ValueError("no initiatives")
        found = []
        for ini in data:
            try:
                events = ini["IniEventos"]
                authors = [g["GP"] for g in ini["IniAutorGruposParlamentares"] or []]
                author = ini["IniAutorOutros"]["nome"] + (f" ({', '.join(authors)})" if authors else "")
                votes = [(e["Fase"], plain(v.get("descricao") or ""), v["data"], v["resultado"], bool(v["unanime"]),
                          plain((v["detalhe"] or "").replace("<BR>", "; ")))
                         for e in events for v in e["Votacao"] or []]
                for vote in votes:
                    day(vote[2])
                day(events[0]["DataFase"]), day(events[-1]["DataFase"])
                found.append((int(ini["IniId"]), ini["IniId"], ini["IniDescTipo"], ini["IniNr"], ini["IniLeg"],
                              ini["IniSel"], ini["IniTitulo"], author, events[0]["DataFase"], events[-1]["Fase"],
                              events[-1]["DataFase"], votes, stems(ini["IniTitulo"])))
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
                ident = ini.get("IniId") if isinstance(ini, dict) else None
                LOG.warning("%s: skipping initiative %s (%s: %s)", self.name, ident, type(e).__name__, e)
        if not found:
            raise ValueError("no initiative can be read")
        found = [ini[1:] for ini in sorted(found, key=lambda ini: ini[0])]
        return found, Counter(word for ini in found for word in ini[-1])

    @preloaded
    def agenda(self):
        """The plenary meetings of the agenda, as (day, title, text, key)."""
        data = self._file("DABoletimInformativo")
        found = []
        for item in data:
            if item["Section"] == "Plenário":
                html = re.sub(r"(?is)<table.*?</table>", " ", unescape(item["InternetText"] or ""))
                found.append((datetime.strptime(item["EventStartDate"], "%d/%m/%Y").date(), item["Subtitle"] or "",
                              plain(html), f"agenda:{item['Id']}"))
        if not data:
            raise ValueError("an empty agenda")
        return sorted(found)

    def fetch(self, question: str) -> list[Document]:
        q = fold(question)
        if ELSEWHERE.search(q) or CIRCLE.search(q):
            return []
        if AGENDA.search(q):
            return self._plenary()
        if DEPUTY.search(q) and not KIND.search(q) and not re.search(r"\b(?:votou|votaram|votacao)\b", q):
            return self._seats(question, q)
        if INITIATIVE.search(q):
            return self._bills(q)
        return []

    def _seats(self, question: str, q: str) -> list[Document]:
        groups, seated = self.deputies
        party = next((sigla for sigla, name in groups.items()
                      if fold(name) in q or re.search(rf"\b{re.escape(sigla)}\b", question)
                      or len(sigla) > 1 and re.search(rf"\b{re.escape(fold(sigla))}\b", q)),
                     next((sigla for word, sigla in ALIASES.items() if re.search(rf"\b{word}\b", q)), None))
        if not party and re.search(r"\b(?:ad|alianca democratica|cdu)\b", q):     # a coalition is no group
            return []
        circles = sorted({c for _, _, c in seated}, key=len, reverse=True)   # "Fora da Europa" before "Europa"
        circle = next((c for c in circles if re.search(rf"\b{re.escape(fold(c))}\b", q)), None)
        named = [d for d in seated if re.search(rf"\b{re.escape(fold(d[0]))}\b", q)]
        heading = f"Deputados em funções na {self.legislature} Legislatura"
        if named:
            lines = [f"{name}: grupo parlamentar {group}, círculo eleitoral de {c}." for name, group, c in named]
        else:
            chosen = [d for d in seated if circle in (None, d[2])]
            count = Counter(group for _, group, _ in chosen)
            lines = []
            if party:
                lines.append(f"{groups[party]} ({party}): {count[party]} deputado{'s' * (count[party] != 1)}.")
            if circle:
                heading += f", círculo eleitoral de {circle}"
                people = [f"{name} ({group})" for name, group, _ in chosen if party in (None, group)]
                lines.append(f"{len(chosen)} deputados eleitos por {circle}.")
                lines += ["; ".join(people[i:i + 10]) for i in range(0, len(people), 10)]
            lines.append(", ".join(f"{group}: {n}" for group, n in count.most_common()) + ".")
            lines.append(f"Total: {len(chosen)} deputados.")
        url = f"{self.site}/DeputadoGP/Paginas/Deputadoslista.aspx"
        return [Document(f"deputados:{circle}:{party}", heading, url, headed(heading, lines), "markdown")]

    def _bills(self, q: str) -> list[Document]:
        found, frequency = self.initiatives
        if kind := KIND.search(q):
            name = f"{'Proposta' if kind[1] == 'proposta' else 'Projeto'} de {'Lei' if kind[2] == 'lei' else 'Resolução'}"
            found = [i for i in found if i[1] == name]
        if re.search(r"\b(?:votou|votaram|votacao)\b", q):
            found = [i for i in found if i[10]]
        if number := NUMBER.search(q):
            chosen = [i for i in found if i[2] == number[2]][-self.pool:]
        else:
            words = stems(" ".join(w for w in re.findall(r"\w+", q)
                                   if w not in FRAME and w not in self.stopwords))
            total = len(self.initiatives[0])
            scored = []
            for i, ini in enumerate(found):
                match = words & ini[-1]
                if words and len(match) >= min(2, len(words)):
                    # of equal matches the one with more votes, then the newest
                    scored.append((sum(math.log(total / frequency[w]) for w in match), len(ini[10]), i))
            chosen = [found[i] for *_, i in sorted(scored, reverse=True)[:self.pool]]
        docs = []
        for ident, kind, nr, leg, session, title, author, entered, phase, when, votes, _ in chosen:
            label = f"{kind} n.º {nr}/{leg}/{session}.ª"
            lines = [f"Título: {title}", f"Autor: {author}",
                     f"Entrada: {day(entered)}. Última fase: {phase}, em {day(when)}."]
            # the vote on the whole text first, then the others with what each one was on
            ended = any(v[0] in FINAL for v in votes)
            for stage, subject, date_, result, unanimous, detail in sorted(votes, key=lambda v: v[0] not in FINAL):
                how = " por unanimidade." if unanimous else f". {detail}" if detail else "."
                on = f" ({subject})" if subject else ""
                other = "Outra votação, " if ended and stage not in FINAL else ""
                lines.append(f"{other}{stage}{on}, votação de {day(date_)}: {result}{how}")
            url = f"{self.site}/ActividadeParlamentar/Paginas/DetalheIniciativa.aspx?BID={ident}"
            docs.append(Document(ident, label, url, headed(label, lines), "markdown"))
        return docs

    def _plenary(self) -> list[Document]:
        today = datetime.fromtimestamp(self.now(), LISBON).date()
        url = f"{self.site}/ActividadeParlamentar/Paginas/Agenda.aspx"
        docs = []
        for when, subtitle, text, key in [m for m in self.agenda if m[0] >= today][:self.pool]:
            heading = f"Plenário da Assembleia da República de {when:%d/%m/%Y}"
            docs.append(Document(key, heading, url, headed(heading, [subtitle, *text.split("\n")]), "markdown"))
        return docs
