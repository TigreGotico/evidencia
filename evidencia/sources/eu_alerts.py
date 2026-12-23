"""Alerts of the Union about dangerous products (Safety Gate) and food (RASFF)."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from functools import cache
from importlib import resources

from evidencia.observability import ContextPool
from evidencia.sources.base import Document
from evidencia.sources.eu import ASKING, COUNTRIES, EuSource, asks, leftover
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import fold, number


# what is collected for recycling is no alert
WASTE = re.compile(r"\b(?:ecopontos?|reciclag\w+|lixo|residuos)\b")
PRODUCTS = re.compile(r"\bsafety gate\b|\brapex\b|\b(?:produtos?|brinquedos?)\b.*\b(?:perigos|retirad|recolh)|"
                      r"\b(?:perigos|recolh|retirad)\w*\b.*\b(?:produtos?|brinquedos?)\b|"
                      r"\balertas? (?:de |sobre )?(?:produtos?|brinquedos?|seguranca de produtos)")
FOOD = re.compile(r"\brasff\b|\balertas? (?:alimentar|de alimentos|sanitari)|"
                  r"\b(?:alimentos?|comida|produtos? alimentar)\w*\b.*\b(?:contaminad|retirad|recolh|perigos)|"
                  r"\b(?:salmonel|listeria)\w*\b.*\b(?:alerta|retirad|recolh|portugal)|"
                  r"\balertas?\b.*\b(?:salmonel|listeria)")
COUNTRY = "|".join(COUNTRIES)
# who notified an alert, where a product comes from and where it was sold; a country named otherwise stays in the
# question and no source can honour it
SCOPES = {
    "notified": re.compile(rf"\bnotificad[oa]s? (?:por|pela|pelo) ({COUNTRY})\b|\b({COUNTRY}) notificou\b"),
    "origin": re.compile(rf"\b(?:(?:com origem|de origem|produzid[oa]s?|fabricad[oa]s?|vind[oa]s?|provenientes?|"
                         rf"originari[oa]s?|importad[oa]s?) (?:em|de|da|do|na|no) (?:a |o )?({COUNTRY})|"
                         rf"(?:de origem )?(portugues(?:es|as?)?))\b"),
    "distributed": re.compile(rf"\b(?:(?:distribuid[oa]s?|vendid[oa]s?|comercializad[oa]s?|a venda) )?"
                              rf"(?:em|no mercado (?:de|do|da)) ({COUNTRY})\b"),
}
# the words of a question about alerts that name no category, food or place
ALERT_WORDS = (rf"{ASKING}|alertas?|produtos?|alimentar(?:es)?|alimentos?|comida|perig\w*|retirad\w*|recolh\w*|"
               r"contamin\w*|mercado|safety|gate|rapex|rasff|window|seguranca|sistema|rapido|notificac\w*|recentes?|"
               r"ultim[oa]s?|nov[oa]s?|serem|sao|ue|uniao|europa|europeu|europeia|quais|noticias?|lista")
FILLER = re.compile(ALERT_WORDS)


def scope(folded: str) -> tuple[str, str, str] | None:
    """The kind of link to a country, the country and the rest of the question; None for two links."""
    found = []
    for kind, pattern in SCOPES.items():
        if match := pattern.search(folded):
            name = next(g for g in match.groups() if g)
            found.append((kind, COUNTRIES.get(name, "Portugal"), match[0]))
            folded = folded.replace(match[0], " ")
    if len(found) > 1:
        return None
    kind, country, _ = found[0] if found else ("", "", "")
    return kind, country, folded


class SafetyGate(EuSource):
    """The weekly reports of Safety Gate, the Union's rapid alert system for dangerous non-food products."""
    name = "safety-gate"
    title = "Safety Gate"
    homepage = "https://ec.europa.eu/safety-gate-alerts/screen/webReport"
    licence = "European Commission Safety Gate terms; not cleared"
    commercial = False
    description = "Alerts about dangerous products in the last weekly reports, with the risk and the measures, in Portuguese."
    reports = "https://ec.europa.eu/safety-gate-alerts/api/download/weeklyReport/list/xml/pt"
    weeks = 4
    max_bytes = 3_000_000
    lists_ttl = cache_ttl = 6 * 3600.0

    def fetch(self, question: str) -> list[Document]:
        if not asks(PRODUCTS, question) or asks(WASTE, question):
            return []
        if (asked := scope(fold(question))) is None or asked[0] == "distributed":
            return []       # the weekly reports do not say where a product was sold
        kind, country, rest = asked
        words = leftover(rest, FILLER)
        since, alerts = self.alerts
        stems = [{w[:5] for w in re.findall(r"\w+", fold(category)) if len(w) > 4} for _, _, category, _ in alerts]
        # every other word of the question must name a category of these reports, such as "brinquedos"
        if any(len(w) <= 4 or not any(w[:5] in s for s in stems) for w in words):
            return []
        wanted = {w[:5] for w in words}
        found = [doc for (notified, origin, _, doc), s in zip(alerts, stems)
                 if (not wanted or wanted & s)
                 and (not kind or {"notified": notified, "origin": origin}[kind] == country)]
        if found or country != "Portugal":
            return found
        what = "notificado por Portugal" if kind == "notified" else "de um produto com origem em Portugal"
        about = f" com \"{' '.join(words)}\" na categoria" if words else ""
        return [Document("portugal", "Safety Gate, Portugal", self.homepage,
                         f"Os relatórios semanais do Safety Gate desde {since} não têm nenhum alerta {what}{about}.")]

    @refreshed
    def alerts(self) -> tuple[str, list[tuple[str, str, str, Document]]]:
        listed = ET.fromstring(self.get(self.reports))
        reports = list(listed.iterfind("weeklyReport"))[:self.weeks]
        with ContextPool(max(len(reports), 1)) as pool:
            details = list(pool.map(self.get, [report.findtext("URL") for report in reports]))
        found = [self.alert(n) for detail in details for n in ET.fromstring(detail).iterfind("notifications")]
        if not found:
            raise ValueError("no alert in the weekly reports")
        return reports[-1].findtext("publicationDate"), found

    def alert(self, n: ET.Element) -> tuple[str, str, str, Document]:
        """The country that notified the alert, the country of origin, the category and the passage."""
        def field(name: str) -> str:
            return " ".join((n.findtext(name) or "").split()).rstrip(".")
        case = field("caseNumber")
        labels = (("product", "Produto"), ("brand", "Marca"), ("name", "Nome"), ("type_numberOfModel", "Modelo"),
                  ("barcode", "Código de barras"), ("category", "Categoria"), ("riskType", "Risco"),
                  ("danger", "Perigo"), ("measures", "Medidas"), ("notifyingCountry", "País que notificou"),
                  ("countryOfOrigin", "País de origem"))
        text = f"Alerta {case} do Safety Gate, publicado em {field('publicationDate')}."
        text += "".join(f" {label}: {field(name)}." for name, label in labels if field(name))
        return (field("notifyingCountry"), field("countryOfOrigin"), field("category"),
                Document(case, f"{field('product')} {case}", field("reference"), text))


@cache
def foods() -> dict[str, str]:
    """The Portuguese words for foods and hazards, with the English word that RASFF subjects use."""
    return json.loads((resources.files("evidencia") / "locale" / "eu-foods.json").read_text(encoding="utf-8"))


class Rasff(EuSource):
    """The notifications of RASFF, the rapid alert system for food and feed, searched by food and by Portugal."""
    name = "rasff"
    title = "RASFF Window"
    homepage = "https://webgate.ec.europa.eu/rasff-window/screen/search"
    licence = "European Commission RASFF terms; not cleared"
    commercial = False
    description = ("Food alerts of the Union: notifications about a food or a hazard, and those of products that "
                   "came from Portugal or were distributed there. The subjects are in English.")
    api = "https://webgate.ec.europa.eu/rasff-window/backend/public/notification/search/consolidated/"
    portugal = 5029         # the id of Portugal in the country lists of RASFF
    pool = 20
    cache_ttl = 3600.0

    def fetch(self, question: str) -> list[Document]:
        if not asks(FOOD, question):
            return []
        # the search can be narrowed by origin and by distribution, and Portugal is the one country it has an id of
        if (asked := scope(fold(question))) is None:
            return []
        kind, country, rest = asked
        if kind == "notified" or country not in ("", "Portugal"):
            return []
        words = []
        for word, english in foods().items():     # foods come before hazards, and the search gets the first
            rest, count = re.subn(rf"\b{word}\b", " ", rest)
            if count and english not in words:
                words.append(english)
        if leftover(rest, FILLER):
            return []       # a food, a year or another word that the search cannot honour
        body = {"parameters": {"pageNumber": 1, "itemsPerPage": self.pool}}
        if words:
            body["subject"] = words[0]
        where = ""
        if kind == "origin":
            body["originCountry"], where = [self.portugal], " de produtos com origem em Portugal"
        elif kind == "distributed":
            body["distributionCountry"], where = [self.portugal], " de produtos distribuídos em Portugal"
        found = self.post_json(self.api, body)
        # the subject of the search is one word: the others are matched here, so no total is known for them all
        notices = [n for n in found["notifications"]
                   if all(re.search(rf"\b{w}", n["subject"], re.I) for w in words[1:])]
        if not notices:
            return []
        about = f" com \"{words[0]}\" no assunto" if words else ""
        docs = []
        if len(words) < 2:
            docs.append(Document("total", "RASFF", self.homepage,
                                 f"O RASFF, o sistema de alerta rápido da União Europeia para alimentos, tem "
                                 f"{number(found['totalElements'])} notificações{where}{about}. As mais recentes estão a "
                                 "seguir, em inglês, porque o RASFF não publica em português."))
        for n in notices:
            origins = ", ".join(c["organizationName"] for c in n.get("originCountries", []))
            text = (f"Alerta RASFF {n['reference']}, {n['ecValidationDate'][:10]}{where}: {n['subject']}. "
                    f"Categoria: {n['productCategory']['description']}. Classificação: "
                    f"{n['notificationClassification']['description']}. Risco: {n['riskDecision']['description']}. "
                    f"País que notificou: {n['notifyingCountry']['organizationName']}.")
            if origins:
                text += f" Origem: {origins}."
            url = f"https://webgate.ec.europa.eu/rasff-window/screen/notification/{n['notifId']}"
            docs.append(Document(n["reference"], f"RASFF {n['reference']}", url, text))
        return docs
