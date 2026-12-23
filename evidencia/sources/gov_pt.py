"""gov.pt: the public services portal."""
from __future__ import annotations

from urllib.parse import urljoin

from evidencia.observability import ContextPool
from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.text import plain


class GovPt(RemoteSource):
    """The public services portal: services, practical guides and news, found by the search of the portal."""
    name = "gov.pt"
    title = "gov.pt"
    homepage = "https://www.gov.pt"
    licence = "gov.pt terms of use; no reuse licence stated"
    commercial = False
    description = ("Public services for citizens and companies, practical guides, news, public bodies, and service "
                   "desks such as employment centres and Lojas do Cidadão, with address and opening hours.")
    api = "https://www.gov.pt/api/post-search-result"
    pool = 6
    searches = 6

    def fetch(self, question: str) -> list[Document]:
        # the portal finds only pages with every word, and a question often holds a word that no page has, such as
        # "peço" or "horário"; so the search also runs on each run of adjacent words, longest first
        terms = self.terms(question)
        runs = [terms[i:i + size] for size in range(len(terms), 0, -1) for i in range(len(terms) - size + 1)]
        queries = [" ".join(run) for run in runs][:self.searches]
        if not queries:
            return []
        with ContextPool(len(queries)) as pool:
            hits = {hit["_id"]: hit for found in pool.map(self.query, queries) for hit in found}
        return [doc for hit in hits.values() if (doc := self.document(hit))]

    def query(self, value: str) -> list[dict]:
        # the request of the search box on www.gov.pt; the portal publishes no contract for it
        params = {"size": str(self.pool), "start": "0", "hasThemes": False, "hasSubThemes": False, "value": value,
                  "category": ""}
        data = self.post_json(self.api, {"method": "POST", "body": {"id": "geral_search_template", "params": params}})
        return data["hits"]["hits"]

    def document(self, hit: dict) -> Document | None:
        found = hit["_source"]
        title = (found.get("title") or "").strip()
        if not title:
            return None
        paragraphs = []
        if address := found.get("mainAddress") or {}:
            # a service desk: its description is the same text for every desk of the body that runs it
            place = ", ".join(" ".join(str(address[k]).split()) for k in ("address", "postalCode") if address.get(k))
            hours = " ".join((found.get("openingHours") or "").split()).rstrip(".")
            # one paragraph, so the passage that says where a desk is also says when it is open
            paragraphs.append(" ".join(filter(None, (f"{title} fica em {place}." if place else "",
                                                     f"Horário de {title}: {hours}." if hours else ""))))
        elif found.get("category") == "Entidades":
            facts = {c.get("name"): c.get("value") for c in found.get("categories") or []}
            area = f" da área {facts['Areas']}" if facts.get("Areas") else ""
            district = f", no distrito de {facts['Distritos']}" if facts.get("Distritos") else ""
            paragraphs.append(f"{title} é uma entidade pública{area}{district}.")
            if found.get("website"):
                paragraphs.append(f"O sítio de {title} é {found['website']}.")
        else:
            paragraphs.append(plain(found.get("description") or ""))
        text = "\n\n".join(p for p in paragraphs if p)
        if not text:
            return None
        published = (found.get("publicationDate") or "")[:10]
        # a news item says "today" and "this year", so its title carries the day it was published
        heading = f"{title}, {published}" if published else title
        url = urljoin(self.homepage + "/", found.get("url") or "")
        return Document(hit["_id"], heading, url, f"# {heading}\n\n{text}", "markdown")
