"""Open data catalogues: dados.gov.pt and the CKAN and Opendatasoft portals."""
from __future__ import annotations

from evidencia.sources.base import Document, RemoteSource
from evidencia.sources.text import number, plain


class DadosGov(RemoteSource):
    """The national open data portal: the datasets that match the question, with publisher and licence."""
    name = "dados.gov.pt"
    title = "dados.gov.pt"
    homepage = "https://dados.gov.pt"
    licence = "per dataset, given in each passage"
    commercial = False
    description = "Open datasets of public bodies: what each dataset holds, who publishes it, its licence and formats."
    api = "https://dados.gov.pt/api/1/datasets/"
    pool = 5

    def fetch(self, question: str) -> list[Document]:
        data = self.get_json(self.api, q=" ".join(self.terms(question)), page_size=self.pool)
        return [doc for dataset in data.get("data", []) if (doc := self.document(dataset))]

    def document(self, dataset: dict) -> Document | None:
        title = (dataset.get("title") or "").strip()
        if not title:
            return None
        licence = dataset.get("license")
        return Document(dataset["id"], title, dataset.get("page") or "", catalogue_entry(
            title, (dataset.get("organization") or {}).get("name"), None if licence in ("notspecified", "unknown") else licence,
            dataset.get("resources", []), dataset.get("last_update"), dataset.get("description")), "markdown")


def catalogue_entry(title: str, publisher: str | None, licence: str | None, resources: list[dict], updated: str | None,
                    description: str | None, extra: str = "") -> str:
    """The passage of one dataset in a catalogue: who publishes it, its licence, formats and last update."""
    about = f"Conjunto de dados publicado por {publisher or 'um publicador sem nome'}. Licença: {licence or 'não indicada'}."
    if formats := sorted({r["format"].lower() for r in resources if r.get("format")}):
        about += f" Formatos: {', '.join(formats)}."
    if updated := (updated or "")[:10]:
        about += f" Última atualização: {updated}."
    about += extra
    text = "\n\n".join(p for p in (about, plain(description or "")) if p)
    return f"# {title}\n\n{text}"


class Ckan(RemoteSource):
    """A CKAN open data portal: the datasets that match the question, with publisher and licence."""
    licence = "per dataset, given in each passage"
    commercial = False
    pool = 5

    def fetch(self, question: str) -> list[Document]:
        found = self.get_json(f"{self.homepage}/api/3/action/package_search", q=self.query(question), rows=self.pool)
        return [self.document(p) for p in found["result"]["results"] if (p.get("title") or "").strip()]

    def document(self, package: dict) -> Document:
        title = package["title"].strip()
        return Document(package["id"], title, f"{self.homepage}/dataset/{package['name']}", catalogue_entry(
            title, (package.get("organization") or {}).get("title"), package.get("license_title"),
            package.get("resources", []), package.get("metadata_modified"), package.get("notes")), "markdown")


class CascaisDados(Ckan):
    name = "dadosabertos.cascais.pt"
    title = "Dados Abertos Cascais"
    homepage = "https://dadosabertos.cascais.pt"
    description = "Open datasets of the municipality of Cascais: what each holds, its licence and formats."


class AguedaDados(Ckan):
    name = "dadosabertos.cm-agueda.pt"
    title = "Dados Abertos Águeda"
    homepage = "https://dadosabertos.cm-agueda.pt"
    description = "Open datasets of the municipality of Águeda: what each holds, its licence and formats."


class PortoDados(Ckan):
    name = "dadosabertos.cm-porto.pt"
    title = "Dados Abertos Porto"
    homepage = "https://dadosabertos.cm-porto.pt"
    description = "Open datasets of the municipality of Porto: what each holds, its licence and formats."

    def query(self, question: str) -> str:
        # the free-text search of this portal finds no dataset, and a search by field works
        return " OR ".join(f"{field}:{word}" for word in super().query(question).split() for field in ("title", "notes"))


class Opendatasoft(RemoteSource):
    """An Opendatasoft portal: the datasets that match the question, with publisher, licence and record count."""
    licence = "per dataset, given in each passage"
    commercial = False
    pool = 5

    def fetch(self, question: str) -> list[Document]:
        query = self.query(question).replace('"', " ")
        found = self.get_json(f"{self.homepage}/api/explore/v2.1/catalog/datasets", where=f'search("{query}")',
                              limit=self.pool)
        return [doc for dataset in found.get("results", []) if (doc := self.document(dataset))]

    def document(self, dataset: dict) -> Document | None:
        meta = (dataset.get("metas") or {}).get("default") or {}
        if not (title := (meta.get("title") or "").strip()):
            return None
        count = meta.get("records_count")
        extra = f" Tem {number(int(count))} registos." if count is not None else ""
        return Document(dataset["dataset_id"], title, f"{self.homepage}/explore/dataset/{dataset['dataset_id']}/",
                        catalogue_entry(title, meta.get("publisher"), meta.get("license"), [], meta.get("modified"),
                                        meta.get("description"), extra), "markdown")


class SnsTransparencia(Opendatasoft):
    name = "transparencia.sns.gov.pt"
    title = "SNS Transparência"
    homepage = "https://transparencia.sns.gov.pt"
    description = ("Datasets of the national health service: what each holds, such as emergency visits or waiting "
                   "times, its publisher and its number of records. It does not give the numbers.")
