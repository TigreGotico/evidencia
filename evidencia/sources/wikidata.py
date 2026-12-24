"""Wikidata: structured facts as sentences."""
from __future__ import annotations

import re

from evidencia.sources.base import Document, RemoteSource


class Wikidata(RemoteSource):
    """Structured facts. Each item found becomes sentences of the form "property: value"."""
    name = "wikidata"
    title = "Wikidata"
    homepage = "https://www.wikidata.org"
    licence = "CC0 1.0"
    description = "Structured facts about people, places and things, with Portuguese labels."
    api = "https://www.wikidata.org/w/api.php"
    max_properties = 30
    max_values = 3
    skipped_types = {"external-id", "commonsMedia", "url", "globe-coordinate", "geo-shape", "tabular-data",
                     "math", "musical-notation", "wikibase-lexeme", "wikibase-form", "wikibase-sense"}

    def fetch(self, question: str) -> list[Document]:
        found = self.get_json(self.api, action="query", list="search", srsearch=self.query(question),
                         srlimit=self.pool, srprop="", format="json", formatversion=2)
        ids = [hit["title"] for hit in found["query"]["search"] if re.fullmatch(r"Q\d+", hit["title"])]
        if names := self.names(question):
            # the item of the Wikipédia article with a name in the question, as for MediaWiki above
            titled = self.get_json(self.api, action="wbgetentities", sites="ptwiki", titles="|".join(names[:self.pool]),
                                   props="info", format="json")
            ids = [qid for qid in titled.get("entities", {}) if re.fullmatch(r"Q\d+", qid)] + ids
        ids = list(dict.fromkeys(ids))[:self.pool]
        if not ids:
            return []
        entities = self.entities(ids, "labels|descriptions|claims")
        referenced = {ref for e in entities.values() for ref in self._references(e)}
        labels = {k: self._label(v) for k, v in self.entities(sorted(referenced)[:200], "labels").items()}
        return [doc for qid in ids if qid in entities and (doc := self.document(entities[qid], labels))]

    def entities(self, ids: list[str], props: str) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for start in range(0, len(ids), 50):
            data = self.get_json(self.api, action="wbgetentities", ids="|".join(ids[start:start + 50]), props=props,
                            languages="pt|pt-br|mul", format="json")
            out.update({k: v for k, v in data.get("entities", {}).items() if "missing" not in v})
        return out

    def _label(self, entity: dict, field: str = "labels") -> str:
        values = entity.get(field, {})
        # "mul" is a label that every language shares, such as the name of a person
        return (values.get("pt") or values.get("pt-br") or values.get("mul") or {}).get("value", "")

    def _values(self, entity: dict):
        """The properties with a value to state, each with its values, the preferred one first. A deprecated value
        is wrong or out of date, so it is left out."""
        kept = []
        for prop, claims in entity.get("claims", {}).items():
            claims = [c for c in claims if c.get("rank") != "deprecated" and c["mainsnak"].get("snaktype") == "value"
                      and c["mainsnak"].get("datatype") not in self.skipped_types]
            if claims:
                claims.sort(key=lambda c: c.get("rank") != "preferred")
                kept.append((prop, [c["mainsnak"] for c in claims[:self.max_values]]))
        return kept[:self.max_properties]

    def _references(self, entity: dict):
        for prop, snaks in self._values(entity):
            yield prop
            for snak in snaks:
                value = snak["datavalue"]["value"]
                if snak["datavalue"]["type"] == "wikibase-entityid":
                    yield value["id"]
                elif snak["datavalue"]["type"] == "quantity" and value.get("unit", "1") != "1":
                    yield value["unit"].rsplit("/", 1)[-1]

    def _render(self, snak: dict, labels: dict[str, str]) -> str:
        kind, value = snak["datavalue"]["type"], snak["datavalue"]["value"]
        if kind == "wikibase-entityid":
            return labels.get(value["id"], "")
        if kind == "quantity":
            amount = value["amount"].lstrip("+")
            unit = labels.get(value.get("unit", "1").rsplit("/", 1)[-1], "") if value.get("unit", "1") != "1" else ""
            return f"{amount} {unit}".strip()
        if kind == "time":
            # precision 9 or less is a year or coarser, 10 a month, 11 a day
            date = value["time"].lstrip("+").split("T")[0]
            if date.startswith("-"):
                return date
            precision = value.get("precision", 11)
            return date[:4] if precision <= 9 else date[:7] if precision == 10 else date
        if kind == "monolingualtext":
            return value["text"]
        return value if isinstance(value, str) else ""

    def document(self, entity: dict, labels: dict[str, str]) -> Document | None:
        label = self._label(entity)
        if not label:
            return None
        description = self._label(entity, "descriptions")
        head = f"{label}: {description}." if description else f"{label}."
        facts = [f"{label}, {labels[prop]}: {', '.join(v for v in map(lambda s: self._render(s, labels), snaks) if v)}."
                 for prop, snaks in self._values(entity) if labels.get(prop)]
        facts = [f for f in facts if not f.endswith(": .")]
        # groups of eight facts, each group a paragraph that starts with what the item is
        paragraphs = [head + "\n" + "\n".join(facts[i:i + 8]) for i in range(0, len(facts), 8)] or [head]
        return Document(entity["id"], label, f"https://www.wikidata.org/wiki/{entity['id']}", "\n\n".join(paragraphs))
