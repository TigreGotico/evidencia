"""EU law and case law from the CELLAR repository of the Publications Office, in Portuguese."""
from __future__ import annotations

import json
import re
from datetime import date
from functools import cache
from importlib import resources

import requests

from evidencia.sources.base import Document
from evidencia.sources.eu import CELLAR, LANGUAGE, XSD_STRING, EuSource, lines
from evidencia.sources.refresh import Refreshed
from evidencia.sources.text import fold


EURLEX = "https://eur-lex.europa.eu/legal-content/PT/TXT/?uri=CELEX:"
ACT_CELEX = re.compile(r"\b3(?:19|20)\d\d[rld]\d{4}\b")
NUMBERED = re.compile(r"\b(regulamento|diretiva|directiva|decisao)(?: de execucao| delegad[oa])?\s*(\((?:ue|ce|cee)\))?"
                      r"\s*(n\.?\s*[ºo]\.?\s*)?(\d{1,4})/(\d{2,4})(/(?:ue|ce|cee)\b)?")
ITEM = r"\d{1,3}\b(?:\.?[ºo°](?![a-z]))?(?:-[a-z]\b)?"
# one number or a list, such as "artigos 15.º e 17.º" or "considerandos 26 a 28"
NUMBERS = re.compile(rf"\b(artigo|art\.|considerando)s?\s*\(?({ITEM}(?:\s*(?:,|\be\b|\ba\b)\s*(?:[ao]\s+)?{ITEM})*)")
NUMBER = re.compile(r"\s*(?:(\be\b|\ba\b|,)\s*)?(?:[ao]\s+)?(\d+)\.?(?:[ºo°](?![a-z]))?(?:-([a-z])\b)?")
ANNEX = re.compile(r"\banexos?\b")
RECITALS = re.compile(r"\bconsiderandos?\b")
# "transporte" is not one of these
TRANSPOSITION = re.compile(r"\btranspo(?:r\b|e\b|em\b|s\w*|sic\w+|nha\w*)|\btranspus\w+")
# a diretiva of one of these bodies is not an act of the Union
NATIONAL = re.compile(r"\b(?:erse|pgr|procuradoria|anacom|cnpd|cmvm|asae|banco de portugal|entidade reguladora)\b")
HEADING = re.compile(r"(?:Artigo|Article) (\d+)\.?\s?[ºo°]?(?:-([A-Z]))?")
END = re.compile(r"(?:ANEXO|ANNEX|CAPÍTULO|CHAPTER|SECÇÃO|SECTION|TÍTULO|TITLE|PARTE|Feito (?:em|no|na)|Done at|"
                 r"Secção \d|Section \d)\b")
BLOCK = 1400        # characters of one passage of an article, under the longest passage a collection keeps


@cache
def registry() -> dict:
    """The acts and treaties that people name, from ``locale/eu-acts.json``."""
    return json.loads((resources.files("evidencia") / "locale" / "eu-acts.json").read_text(encoding="utf-8"))


def named(question: str, entries: list[dict]) -> list[dict]:
    """The registry entries whose alias is in the question."""
    folded = fold(question)
    return [e for e in entries if any(re.search(rf"(?<![\w/]){re.escape(a)}(?![\w/])", folded) for a in e["aliases"])]


def celex_numbers(question: str) -> dict[str, str]:
    """The acts that the question names by CELEX number, by number such as "Diretiva (UE) 2019/1023", or by name.
    A number that can be read two ways gives both acts, each with the number as written, which the title of the
    act must hold; every other act has ""."""
    folded = fold(question)
    found = {m.upper(): "" for m in ACT_CELEX.findall(folded)}
    for kind, union, numero, first, second, suffix in NUMBERED.findall(folded):
        marked = union or suffix
        # Portugal has its own regulamentos and decisões, so these need a mark of the Union
        if kind in ("regulamento", "decisao") and not marked:
            continue
        year_first = not numero and (1952 <= int(first) <= 2100 or len(first) == 2)
        readings, written = [(first, second) if year_first else (second, first)], ""
        if union in ("(ce)", "(cee)") and len(second) == 4 and 1952 <= int(second) < 2015:
            # before 2015 the form of a regulation is number/year
            readings = [(second, first)]
            if len(first) == 4 and 1952 <= int(first) <= 2100:
                readings.append((first, second))
                written = f"{first}/{second}"
        # a directive of the Union is year/number: a national one, such as "n.º 1/2019", is not
        elif kind.startswith("dire") and not marked and (not year_first or NATIONAL.search(folded)):
            continue
        letter = {"regulamento": "R", "decisao": "D"}.get(kind, "L")
        for year, number in readings:
            year = int(year) if len(year) == 4 else 1900 + int(year)
            found[f"3{year}{letter}{int(number):04d}"] = written
    for act in named(question, registry()["acts"]):
        found.setdefault(act["celex"], "")
    return found


def numbers(folded: str, kind: str) -> list[str]:
    """The articles ("artigo") or recitals ("considerando") that the question asks for, in order; a range such as
    "15 a 17" gives each of them."""
    out: list[str] = []
    for found, listed in NUMBERS.findall(folded):
        if found.startswith("art") != (kind == "artigo"):
            continue
        for join, value, letter in NUMBER.findall(listed):
            if join == "a" and out and out[-1].isdigit() and not letter and int(out[-1]) < int(value) <= int(out[-1]) + 20:
                out += [str(n) for n in range(int(out[-1]) + 1, int(value))]
            out.append(value + (f"-{letter.upper()}" if letter else ""))
    return list(dict.fromkeys(out))


def articles(text: list[str]) -> dict[str, list[str]]:
    """The lines of each article of an act, by number, such as "8" or "8-A". Where the page marks its articles,
    an article ends where its mark ends; else at the next heading, annex or signature."""
    out: dict[str, list[str]] = {}
    current = None
    marked = any(line.startswith("\x00art ") for line in text)
    for line in text:
        if line.startswith("\x00"):
            current = line[5:] if line.startswith("\x00art ") else None
            if current:
                out[current] = []
        elif marked:
            # the heading of the article itself is not part of its text
            if current and (out[current] or not HEADING.fullmatch(line)):
                out[current].append(line)
        elif heading := HEADING.fullmatch(line):
            current = heading[1] + (f"-{heading[2]}" if heading[2] else "")
            out[current] = []
        elif END.match(line):
            current = None
        elif current:
            out[current].append(line)
    return out


def recitals(text: list[str]) -> dict[str, list[str]]:
    """The lines of each recital of an act, by number: the marked ones, or the numbered paragraphs between
    "Considerando o seguinte" and the enacting words. Recitals that carry no number are not read."""
    out: dict[str, list[str]] = {}
    current = None
    listed = False
    for line in text:
        if line.startswith("\x00"):
            current = line[5:] if line.startswith("\x00rct ") else None
            listed = False
            if current:
                out[current] = []
            continue
        if re.match(r"(?i)(?:considerando o seguinte|whereas)\b", line):
            listed = True
        elif re.match(r"(?:ADOP?TAR?AM|HA(?:S|VE) ADOPTED)\b", line):
            listed, current = False, None
        elif listed and (number := re.match(r"\((\d+)\) ", line)):
            current = number[1]
            out[current] = [line]
        elif current:
            out[current].append(line)
    return out


def names_act(text: list[str], celex: str) -> bool:
    """True when the head of the page names the act: its consolidation stamp, its CELEX number, or the number in
    its title."""
    head = text[:60]
    for line in head:
        if stamp := re.search(r"\b0(\d{4}[RLD]\d{4})\b", line):
            return stamp[1] == celex[1:]
    if any(celex in line for line in head):
        return True
    year, number = celex[1:5], str(int(celex[6:]))
    forms = {f"{a}/{b}" for y in (year, year[2:]) for a, b in ((y, number), (number, y))}
    for line in head:
        if title := re.search(r"(?i)\b(?:regulamento|diretiva|directiva|decisão|regulation|directive|decision)\b"
                              r"\D*?(\d{1,4}/\d{2,4})", line):
            return title[1] in forms
    return False


def blocks(head: str, body: list[str]) -> str:
    """The lines of an article as paragraphs of at most BLOCK characters, each under the same heading."""
    out = [[]]
    for line in body:
        if out[-1] and sum(map(len, out[-1])) + len(line) > BLOCK:
            out.append([])
        out[-1].append(line)
    return "\n\n".join("\n".join([head, *block]) for block in out)


class EurLex(EuSource):
    """Acts of the Union and articles of the treaties, quoted from the Portuguese text, with the national measures
    that transpose a directive into Portuguese law. An act is the consolidated version in force, when it has one."""
    name = "eur-lex"
    title = "EUR-Lex"
    homepage = "https://eur-lex.europa.eu"
    licence = "Commission Decision 2011/833/EU; consolidated texts CC BY 4.0"
    description = ("European Union law in Portuguese: an act by its name, number or CELEX number, an article quoted "
                   "exactly with the date of the act, the treaties, and the Portuguese laws that transpose a directive.")
    pool = 2
    max_bytes = 6_000_000
    cache_ttl = lists_ttl = 86_400.0

    def fetch(self, question: str) -> list[Document]:
        folded = fold(question)
        if ANNEX.search(folded):
            return []
        acts = celex_numbers(question)
        if RECITALS.search(folded):
            asked = numbers(folded, "considerando")
            return [doc for celex, written in list(acts.items())[:self.pool] for doc in self.recital(celex, asked, written)]
        asked = numbers(folded, "artigo")
        docs = []
        for treaty in named(question, registry()["treaties"]):
            if asked and not any("-" in a for a in asked):
                found = [self.treaty(treaty, a) for a in asked]
                docs += [doc for part in found for doc in part] if all(found) else []
        for celex, written in list(acts.items())[:self.pool]:
            if TRANSPOSITION.search(folded) and not asked:
                docs += self.transposition(celex)
            else:
                docs += self.act(celex, asked, written)
        return docs

    def text(self, celex: str, language: str) -> list[str] | None:
        """The lines of the text in that language, or None when CELLAR has no such text."""
        try:
            page = self.get(CELLAR + celex, headers={"Accept": "application/xhtml+xml, text/html",
                                                     "Accept-Language": language})
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise
        return lines(page.decode("utf-8"))

    def treaty(self, treaty: dict, article: str) -> list[Document]:
        celex = f"{treaty['celex']}{int(article):03d}"
        text = self.text(celex, "por")
        if text is None:
            return []
        found = articles(text)
        if article not in found:
            raise ValueError(f"{celex}: no heading of the article in the text")
        head = f"{treaty['name']}, artigo {article}.º, versão consolidada de 2016:"
        return [Document(celex, f"{treaty['name']}, artigo {article}.º", EURLEX + celex, blocks(head, found[article]))]

    def metadata(self, celex: str) -> dict[str, str] | None:
        """The date of the act, its titles and its latest consolidated version that is in force today."""
        newest = f"0{celex[1:]}-{date.today():%Y%m%d}"
        rows = self.sparql(
            f'select ?c (min(?d) as ?date) (sample(?pt) as ?title) (sample(?en) as ?english) (max(?cc) as ?cons) where {{ '
            f'values ?c {{"{celex}"{XSD_STRING}}} ?w cdm:resource_legal_id_celex ?c ; cdm:work_date_document ?d . '
            f'optional {{ ?p cdm:expression_belongs_to_work ?w ; cdm:expression_uses_language {LANGUAGE.format("POR")} ; '
            f'cdm:expression_title ?pt }} '
            f'optional {{ ?e cdm:expression_belongs_to_work ?w ; cdm:expression_uses_language {LANGUAGE.format("ENG")} ; '
            f'cdm:expression_title ?en }} '
            f'optional {{ ?k cdm:act_consolidated_consolidates_resource_legal ?w ; cdm:resource_legal_id_celex ?cc . '
            f'filter(strstarts(str(?cc), "0{celex[1:]}-") && str(?cc) <= "{newest}") }} }} group by ?c')
        return rows[0] if rows else None

    def version(self, celex: str, cons: str) -> tuple[str, str, dict[str, list[str]]]:
        """The CELEX number of the text that is used, its language and its articles: the consolidated version before
        the original, and Portuguese before English."""
        def read(source) -> tuple[str, str, dict[str, list[str]]]:
            for language in ("por", "eng"):
                for number in filter(None, (cons, celex)):
                    if (text := self.text(number, language)) is not None:
                        if not names_act(text, celex):
                            raise ValueError(f"{number}: the text is of another act")
                        if not (found := articles(text)):
                            raise ValueError(f"{number}: no article heading in the text")
                        return number, language, found
            raise ValueError(f"{celex}: CELLAR has no text in Portuguese or English")
        # only the acts of the registry are kept, so the memory they take is bounded
        if any(act["celex"] == celex for act in registry()["acts"]):
            return self._lists.setdefault(celex, Refreshed()).get(self, celex, read)
        return read(self)

    def about(self, celex: str, written: str) -> tuple[dict[str, str], str, str] | None:
        """The data of the act, its title and its short name; None when there is no such act, or when its title
        does not hold the number ``written``."""
        meta = self.metadata(celex)
        if meta is None:
            return None
        title = meta.get("title") or meta["english"]
        if written and not re.search(rf"(?<![\d/]){written}(?![\d/])", title):
            return None
        nickname = next((a["name"] for a in registry()["acts"] if a["celex"] == celex), "")
        short = title.split(",")[0] + (f" ({nickname})" if nickname and nickname not in title.split(",")[0] else "")
        return meta, title, short

    def act(self, celex: str, asked: list[str], written: str = "") -> list[Document]:
        if (about := self.about(celex, written)) is None:
            return []
        meta, title, short = about
        cons = meta.get("cons", "")
        number, language, found = self.version(celex, cons)
        if not all(a in found for a in asked):
            return []
        if number != celex:
            version = f"ato de {meta['date']}, versão consolidada de {stamp(number)}"
        elif cons:
            missing = "não tem em português" + (" nem em inglês" if language == "eng" else "")
            version = (f"ato de {meta['date']}, texto original; há uma versão consolidada de {stamp(cons)}, "
                       f"que o CELLAR {missing}")
        else:
            version = f"ato de {meta['date']}, texto original sem alterações consolidadas"
        if language == "eng":
            version += "; não há versão em português, o texto é o inglês"
        url = EURLEX + number
        if language == "eng":
            url = url.replace("/PT/", "/EN/")
        docs = [Document(f"{celex}-{key}", f"{short}, artigo {key}", url,
                         blocks(f"{short}, artigo {key}.º, {version}:", found[key]))
                for key in (asked or found) if found[key]]
        if not asked:
            docs.insert(0, Document(celex, short, url, f"{title}\n{short}: {version}."))
        return docs

    def recital(self, celex: str, asked: list[str], written: str = "") -> list[Document]:
        """The recitals asked for, from the text of the act as published, which is the one that has them."""
        if not asked or (about := self.about(celex, written)) is None:
            return []
        meta, _, short = about
        language = "por"
        if (text := self.text(celex, language)) is None:
            language = "eng"
            if (text := self.text(celex, language)) is None:
                return []
        if not names_act(text, celex):
            raise ValueError(f"{celex}: the text is of another act")
        found = recitals(text)
        if not all(n in found for n in asked):
            return []
        note = f"ato de {meta['date']}, texto publicado"
        if language == "eng":
            note += "; não há versão em português, o texto é o inglês"
        url = (EURLEX if language == "por" else EURLEX.replace("/PT/", "/EN/")) + celex
        return [Document(f"{celex}-considerando-{n}", f"{short}, considerando {n}", url,
                         blocks(f"{short}, considerando {n}, {note}:", found[n])) for n in asked]

    def transposition(self, celex: str) -> list[Document]:
        """The measures that Portugal notified as the transposition of the directive, all of them."""
        rows = self.sparql(
            f'select ?m (min(?d) as ?date) (sample(?t) as ?title) where {{ ?a cdm:resource_legal_id_celex "{celex}"{XSD_STRING} . '
            f'?m cdm:measure_national_implementing_implements_resource_legal ?a ; '
            f'cdm:measure_national_implementing_implemented_by_country '
            f'<http://publications.europa.eu/resource/authority/country/PRT> . '
            f'optional {{ ?m cdm:work_date_document ?d }} '
            f'?e cdm:expression_belongs_to_work ?m ; cdm:expression_title ?t . }} group by ?m order by desc(?date)')
        url = f"https://eur-lex.europa.eu/legal-content/PT/NIM/?uri=CELEX:{celex}"
        docs, seen = [], set()
        for row in rows:
            if row["title"] not in seen:
                seen.add(row["title"])
                docs.append(Document(row["m"], f"Transposição de {celex}, {row.get('date', '')}", url,
                                     f"Medida nacional de Portugal que transpõe o ato {celex} da União Europeia: "
                                     f"{row['title']}"))
        if docs:
            docs.insert(0, Document("total", f"Transposição de {celex}", url,
                                    f"Portugal notificou {len(docs)} medidas nacionais de transposição do ato {celex} "
                                    "da União Europeia."))
        return docs


def stamp(number: str) -> str:
    """The date in the CELEX number of a consolidated version."""
    day = number.rsplit("-", 1)[1]
    return f"{day[:4]}-{day[4:6]}-{day[6:]}"


CASE = re.compile(r"\b([ct])\s?[-‑–]\s?(\d{1,4})/(\d\d)\b")
RULING = re.compile(r"(?:declara|decide|rules):$")


class Curia(EuSource):
    """Judgments of the Court of Justice and the General Court, by case number."""
    name = "curia"
    title = "Tribunal de Justiça da União Europeia"
    homepage = "https://curia.europa.eu"
    licence = "Commission Decision 2011/833/EU"
    description = "Judgments of the EU courts by case number, such as C-131/12: parties, subject and ruling."
    max_bytes = 6_000_000
    pool = 2
    cache_ttl = 86_400.0

    def fetch(self, question: str) -> list[Document]:
        folded = fold(question)
        # a case that the asker calls their own is one of a national court
        cases = {} if re.search(r"\b(?:meu|minha)\b", folded) else dict.fromkeys(CASE.findall(folded))
        docs = []
        for court, number, short in list(cases)[:self.pool]:
            year = 1900 + int(short) if int(short) >= 52 else 2000 + int(short)
            docs += self.judgment(f"6{year}{court.upper()}J{int(number):04d}", f"{court.upper()}-{number}/{short}")
        return docs

    def judgment(self, celex: str, case: str) -> list[Document]:
        rows = self.sparql(
            f'select ?date ?title ?english where {{ ?w cdm:resource_legal_id_celex "{celex}"{XSD_STRING} ; '
            f'cdm:work_date_document ?date . '
            f'optional {{ ?p cdm:expression_belongs_to_work ?w ; cdm:expression_uses_language {LANGUAGE.format("POR")} ; '
            f'cdm:expression_title ?title }} '
            f'optional {{ ?e cdm:expression_belongs_to_work ?w ; cdm:expression_uses_language {LANGUAGE.format("ENG")} ; '
            f'cdm:expression_title ?english }} }} limit 1')
        if not rows:
            return []
        row = rows[0]
        language = "por" if "title" in row else "eng"
        parts = (row["title"] if language == "por" else row["english"]).split("#")
        note = "" if language == "por" else " (não há versão em português, o texto é o inglês)"
        url = EURLEX.replace("/PT/", "/PT/" if language == "por" else "/EN/") + celex
        head = f"Processo {case}, {row['date']}{note}:"
        text = blocks(head, [part.strip() for part in parts if part.strip()])
        try:
            page = self.get(CELLAR + celex, headers={"Accept": "application/xhtml+xml, text/html",
                                                     "Accept-Language": language})
        except requests.HTTPError as e:
            if e.response is None or e.response.status_code != 404:
                raise
        else:
            body = lines(page.decode("utf-8"))
            if start := next((i for i in range(len(body) - 1, -1, -1) if RULING.search(body[i])), None):
                ruling = []
                for line in body[start + 1:]:
                    if re.match(r"(?:Assinaturas|Proferido|Signatures|Delivered|\*)", line):
                        break
                    ruling.append(line)
                text += "\n\n" + blocks(f"Processo {case}, decisão do Tribunal{note}:", ruling)
        return [Document(celex, f"Processo {case}", url, text)]
