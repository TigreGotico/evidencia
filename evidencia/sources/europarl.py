"""The European Parliament: the members elected in Portugal, from its open data portal."""
from __future__ import annotations

import re
from datetime import date

from evidencia.sources.base import Document
from evidencia.sources.eu import EuSource
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import fold


MEPS = re.compile(r"(?!.*\bparlamento europeu dos jovens\b).*?(?:\beurodeputad|\bdeputad[oa]s?\b.*\bparlamento europeu\b|\bparlamento europeu\b.*"
                  r"\b(?:portugues|portugal|eleit)|\bmeps?\b.*\bportug)")
BODIES = {"COMMITTEE_PARLIAMENTARY_STANDING", "COMMITTEE_PARLIAMENTARY_SUB", "COMMITTEE_PARLIAMENTARY_SPECIAL",
          "EU_POLITICAL_GROUP", "NATIONAL_POLITICAL_GROUP"}
ROLES = {"MEMBER": "membro efetivo", "MEMBER_SUBSTITUTE": "suplente", "CHAIR": "presidente", "CHAIR_VICE": "vice-presidente"}


class Europarl(EuSource):
    """The members of the European Parliament elected in Portugal: party, political group and committees."""
    name = "parlamento-europeu"
    title = "Parlamento Europeu - Eurodeputados"
    homepage = "https://www.europarl.europa.eu"
    licence = "European Parliament open data terms; not cleared"
    commercial = False
    description = "The members of the European Parliament elected in Portugal, with party, group and committees."
    api = "https://data.europarl.europa.eu/api/v2"
    lists_ttl = cache_ttl = 86_400.0

    def fetch(self, question: str) -> list[Document]:
        return self.members if MEPS.match(fold(question)) else []

    def data(self, path: str, **params) -> list[dict]:
        found = self.get_json(f"{self.api}/{path}", format="application/ld+json", **params)["data"]
        if not found:
            raise ValueError(f"{path}: an empty list")
        return found

    @refreshed
    def members(self) -> list[Document]:
        listed = self.data("meps/show-current", **{"country-of-representation": "PT", "limit": 100})
        people = self.data("meps/" + ",".join(p["identifier"] for p in listed))
        today = date.today().isoformat()
        held = {p["identifier"]: [(m["organization"].split("/")[1], kind, m.get("role", "").split("/")[-1])
                                  for m in p["hasMembership"]
                                  if (kind := m.get("membershipClassification", "").split("/")[-1]) in BODIES
                                  and m.get("memberDuring", {}).get("endDate", today) >= today]
                for p in people}
        ids = sorted({body for memberships in held.values() for body, _, _ in memberships}, key=int)
        bodies = {body["identifier"]: body for body in self.data("corporate-bodies/" + ",".join(ids))}

        def name_of(body: str) -> str:
            found = bodies[body]
            return found.get("prefLabel", {}).get("pt") or found.get("altLabel", {}).get("pt") or found["label"]

        docs, roster = [], []
        for person in people:
            memberships = held[person["identifier"]]
            party = next((name_of(b) for b, kind, _ in memberships if kind == "NATIONAL_POLITICAL_GROUP"), "")
            group = next((name_of(b) for b, kind, _ in memberships if kind == "EU_POLITICAL_GROUP"), "")
            committees = [f"{name_of(b)} ({ROLES.get(role, role.lower())})" for b, kind, role in memberships
                          if kind.startswith("COMMITTEE")]
            name = person["label"]
            roster.append(f"{name} ({party or 'sem partido nacional'})")
            text = f"{name} é deputado ao Parlamento Europeu eleito por Portugal."
            if party:
                text += f" Partido nacional: {party}."
            if group:
                text += f" Grupo político no Parlamento Europeu: {group}."
            if committees:
                text += f" Comissões parlamentares: {'; '.join(committees)}."
            docs.append(Document(person["identifier"], name, f"https://www.europarl.europa.eu/meps/pt/{person['identifier']}",
                                 text))
        summary = (f"Portugal tem {len(people)} deputados ao Parlamento Europeu (eurodeputados) em funções, "
                   f"à data de {today}: {'; '.join(roster)}.")
        return [Document("total", "Eurodeputados eleitos por Portugal",
                         "https://www.europarl.europa.eu/meps/pt/search/advanced?countryCode=PT", summary)] + docs
