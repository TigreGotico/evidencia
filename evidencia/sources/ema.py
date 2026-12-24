"""The European Medicines Agency: what a medicine authorised in the Union is, with its Portuguese summary."""
from __future__ import annotations

import re

import requests

from evidencia.index import chunk
from evidencia.sources.base import Document
from evidencia.sources.eu import EuSource
from evidencia.sources.refresh import refreshed
from evidencia.sources.text import fold


# the medicines of animals have their own list, and "o Ema" is a person
ASKED = re.compile(r"(?!.*\b(?:cao|gato|animal|animais|veterinari[oa]s?)\b).*?(?:"
                   r"\b(?:da|na|pela|segundo a|diz a) ema\b|\bagencia europeia (?:do|de) medicamentos?\b|\bepar\b|"
                   r"\b(?:medicamento|vacina|farmaco)\b.*\b(?:autoriza|aprova|resumo|indica|para que serve)|"
                   r"\b(?:para que serve|o que e)\b.*\b(?:medicamento|vacina)\b)")
STATUS = {"Authorised": "autorizado", "Withdrawn": "retirado do mercado", "Suspended": "suspenso",
          "Refused": "autorização recusada", "Application withdrawn": "pedido de autorização retirado pela empresa",
          "Opinion": "com parecer da agência, sem decisão da Comissão Europeia", "Lapsed": "autorização caducada",
          "Expired": "autorização expirada", "Revoked": "autorização revogada",
          "Withdrawn from rolling review": "retirado da avaliação contínua"}
# the lines that each page of a summary repeats below and above the text
FOOTER = re.compile(r"(?:Official address|Address for visits|Send us a question|Telephone \+|An agency of the European|"
                    r"© European Medicines Agency|EMADOC|EMEA/H/|EMA/\d|(?:Página|Page) \d+/\d+).*")
UPDATED = re.compile(r"(?:atualizado pela última vez em|last updated)\s+(\d\d-\d{4})")


class Ema(EuSource):
    """The human medicines that the European Medicines Agency assesses, named in the question, with the summary
    that the agency writes for the public."""
    name = "ema"
    title = "Agência Europeia de Medicamentos"
    homepage = "https://www.ema.europa.eu/pt"
    licence = "EMA legal notice; not cleared"
    commercial = False
    description = ("Medicines authorised in the Union, by name: status, active substance, holder and the public "
                   "summary in Portuguese.")
    medicines_url = "https://www.ema.europa.eu/en/documents/report/medicines-output-medicines_json-report_en.json"
    summary = "https://www.ema.europa.eu/{lang}/documents/overview/{slug}-epar-medicine-overview_{lang}.pdf"
    max_bytes = 20_000_000
    pool = 2
    lists_ttl = cache_ttl = 86_400.0

    @refreshed
    def medicines(self) -> dict[str, dict]:
        listed = [m for m in self.get_json(self.medicines_url)["data"] if m["category"] == "Human"]
        # a name can be listed twice, such as an authorised medicine and a refused one: the authorised entry is kept
        found = {fold(m["name_of_medicine"]): m
                 for m in sorted(listed, key=lambda m: m["medicine_status"] == "Authorised")}
        if not found:
            raise ValueError("no human medicine in the list")
        return found

    def fetch(self, question: str) -> list[Document]:
        if not ASKED.match(fold(question)):
            return []
        folded = fold(question)
        words = set(re.findall(r"\w+", folded))
        named = [m for name, m in self.medicines.items()
                 if (name in words or " " in name and name in folded)][:self.pool]
        return [doc for m in named for doc in self.medicine(m)]

    def medicine(self, m: dict) -> list[Document]:
        name, url = m["name_of_medicine"], m["medicine_url"]
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        status = STATUS[m["medicine_status"]]
        facts = f"{name}, medicamento de uso humano na União Europeia: estado {status}."
        if m.get("active_substance"):
            facts += f" Substância ativa: {m['active_substance']}."
        if m.get("marketing_authorisation_developer_applicant_holder"):
            facts += f" Titular: {m['marketing_authorisation_developer_applicant_holder']}."
        if m.get("marketing_authorisation_date"):
            facts += f" Data da autorização: {m['marketing_authorisation_date']}."
        facts += f" Informação atualizada pela EMA em {m['last_updated_date']}."
        docs = [Document(slug, name, url.replace("/en/", "/pt/"), facts)]
        for lang, note in (("pt", ""), ("en", " (não há versão em português, o texto é o inglês)")):
            address = self.summary.format(lang=lang, slug=slug)
            try:
                body = self.get(address)
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 404:
                    continue
                raise
            # every paragraph is kept: a short one can be a warning
            paragraphs = [" ".join(line for line in p.split("\n") if not FOOTER.match(line.strip()))
                          for p in chunk(body, "pdf", min_words=0)]
            paragraphs = [" ".join(p.split()) for p in paragraphs]
            updated = UPDATED.search(" ".join(paragraphs))
            date = (f"resumo de {updated[1]}" if updated
                    else f"resumo sem data; ficha atualizada em {m['last_updated_date']}")
            head = f"{name}, resumo da EMA para o público, {date}{note}:"
            docs.append(Document(f"{slug}-{lang}", f"{name}, resumo", address,
                                 "\n\n".join(f"{head}\n{p}" for p in paragraphs if any(map(str.isalpha, p)))))
            break
        return docs
