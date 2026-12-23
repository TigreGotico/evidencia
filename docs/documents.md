<!-- agent-hint: Backed by evidencia/index.py (chunk, _html, _markdown, _bounded, MAX_PASSAGE_CHARS, Collection, RRF_K), evidencia/store.py (SCHEMA, Store), evidencia/embeddings.py, Evidencia._novel in evidencia/pipeline.py, and the ingest routes in evidencia/api.py. The URL-ingest security statements must stay true: no redirects, a byte limit, off by default. HTML text extraction must never fetch or open anything. -->

# Documents

A collection is a named set of documents. evidencia splits each document into passages and indexes the passages with BM25, or with BM25 and embeddings together.

## Persistence

Set `data_dir` to keep collections on disk:

```toml
data_dir = "collections"
```

evidencia keeps every collection in one SQLite file, `evidencia.db`, in that folder. A change to a document is one transaction: when the service stops in the middle of it, the old document is still there. The cost of an added document depends on the document, not on the size of the collection. Without `data_dir`, collections are in memory and are lost when the service stops.

A relative `data_dir` is relative to the folder where the service starts.

- **Writable.** evidencia must be able to write the folder and the file, also when you only ask questions. A read-only `data_dir` stops the start.
- **Local disk only.** The file uses a write-ahead log, which a network filesystem does not support. The start stops when SQLite cannot turn the log on, but it cannot detect every network mount.
- **One instance.** Run one evidencia for each `data_dir`.
- **Size of the files.** `evidencia.db` does not shrink when you delete documents. SQLite uses the free space again. `evidencia.db-wal` holds the latest changes. When it passes 16 MB, evidencia empties it: new questions wait until the running searches end, for 1 second at most. When a search or a backup takes longer, the file grows, and evidencia tries again after each 16 MB.

With hybrid retrieval, the file also holds the embeddings of each document and the name of the embedder that made them. At start, evidencia embeds again the documents whose embedder, embedder settings or vector width are not those of the configuration. It saves each document on its own, so an interrupted start continues where it stopped. A key or token in `embedder_config` is not part of the embedder's settings, so a new key does not embed the documents again.

### Backup

Copy the collections with the SQLite command line, also while the service runs:

```bash
sqlite3 collections/evidencia.db ".backup backup.db"
```

Do not copy `evidencia.db` alone while the service runs. The latest changes can be in `evidencia.db-wal`.

### JSON collections

At start, evidencia imports each `<name>.json` collection file that it finds in `data_dir`, and renames it to `<name>.json.imported`. It renames a file that it cannot read to `<name>.json.corrupt`. When the collection is already in `evidencia.db`, evidencia does not import the file and renames it to `<name>.json.skipped`. It never replaces an earlier file: a second one gets the ending `.2`. It does not read `<name>.vectors.npz` files: it embeds the imported passages. You can delete the `.imported`, `.skipped` and `.vectors.npz` files after the import, and the `vectors` directory and `instance.id` file of a vector database.

## Formats

| Format | How evidencia splits it |
| --- | --- |
| `text` | One passage per paragraph. A blank line ends a paragraph |
| `markdown` | One passage per paragraph. Each passage starts with the heading that it is under |
| `html` | The visible text, with a paragraph break at each block element (`p`, `div`, `li`, `h1` and others). The content of `script`, `style`, `noscript`, `template` and `head` is not used |
| `pdf` | The text of the PDF, one passage per paragraph. Send a PDF as a file upload or as a URL, not as JSON text |

A passage is never longer than 1500 characters. evidencia splits a longer paragraph between words, so one paragraph cannot fill the decision model's context.

Document content is always treated as text. A document that contains a URL or a file path is indexed as that text. evidencia does not open or fetch it.

## Sources

Each document has a `source`, a name that you choose. A request with a known `source` replaces that document. Each passage has an `id` derived from its source, its position and its text.

In Python, `add_document()` also takes a `url`, the address of the original. Each passage of the document keeps it, and the response shows it next to the evidence. Documents added over HTTP have an empty `url`.

When two sources contain the same text, a search returns a passage for each source.

## Adding documents

Send text as JSON:

```bash
curl -s localhost:8080/v1/collections/docs/documents -H 'content-type: application/json' \
  -d '{"source": "notas.md", "format": "markdown", "text": "# Lisboa\n\nLisboa é a capital de Portugal."}'
```

Upload a file as multipart form data:

```bash
curl -s localhost:8080/v1/collections/docs/files -F file=@relatorio.pdf
```

evidencia finds the format of an upload from its extension: `.txt`, `.md`, `.markdown`, `.html`, `.htm` or `.pdf`. For another extension, add the form field `format`. The form field `source` sets the source name. The default source name is the file name. A text upload must be UTF-8.

## Size limit

`max_document_bytes` sets the largest document, in bytes. The default is 20,000,000. evidencia counts the bytes before it decodes the text. A larger document returns 413, and the collection does not change. A document with no text returns 422, and a collection that did not exist is not made.

## URL ingestion

```bash
curl -s localhost:8080/v1/collections/docs/documents -H 'content-type: application/json' \
  -d '{"source": "pagina", "format": "html", "url": "https://example.org/pagina.html"}'
```

URL ingestion is off by default. Set `allow_url_ingest = true` to turn it on. When it is on:

- evidencia does not follow redirects. A redirect returns 422. Give the final URL.
- The download stops at `max_document_bytes` and returns 413.
- A fetch that fails returns 502. The cause goes to the service log, not to the client.
- evidencia decodes the text with the character set that the server declares. When the server declares none, evidencia uses UTF-8.
- A URL can also point to a PDF. Set `format` to `pdf`.

The service can reach every host that it can see on its network, including internal hosts. Turn URL ingestion on only when you trust every client.

## Retrieval

By default, BM25 ranks the passages for each question. A passage that shares no word with the question is not returned. The words are compared without case. In the Latin script they are also compared without accents, so `Evora` finds `Évora`. In other scripts, an accent must be the same. A one-letter word of the question is not used.

The score is the `bm25()` of SQLite FTS5, with k1 = 1.2 and b = 0.75. A word that is in half of the passages or more has almost no weight, so in a small collection the word for its topic does not change the ranking much. [Evaluation](evaluation.md) holds the retrieval measurements.

The time of a search grows with the collection. On a laptop CPU, with 256-dimensional vectors and 20 passages in each document, a hybrid search took 0.05 to 0.3 seconds over 50,000 passages and 0.2 to 1 second over 200,000. A question with common words is slower, and so are many one-passage documents. Keep a collection under 200,000 passages.

Set `embedding_model` to turn on hybrid retrieval:

```toml
embedding_model = "minishlab/potion-multilingual-128M"
```

evidencia then ranks the passages twice: by BM25, and by the cosine similarity of their embeddings to the question. The similarity ranking holds every passage of the collection, whatever its size. It adds the two rankings with reciprocal-rank fusion. A passage in rank *r* of one ranking adds `1 / (60 + r)` to its score. Hybrid retrieval finds a passage that has the meaning of the question in other words, for example "população" for "habitantes". Every passage gets a score, so hybrid retrieval always returns candidates when the collection has passages. Passages with equal scores come in the order they were added.

The `hybrid` extra installs model2vec. The model is a static embedding model of about 500 MB. It runs on the CPU and needs no GPU. It downloads to the Hugging Face cache, and it loads when the service starts. A model that cannot load stops the start.

An added document is embedded once, and only its own passages are embedded. Questions to the collection continue while a document is embedded. They use the passages from before the document, until all of the document is saved.

### Embedding plugins

`embedder` names a text embeddings plugin instead of the built-in model2vec model. `embedder_config` holds the plugin's settings:

```toml
embedder = "ovos-m2v-embeddings-plugin"

[embedder_config]
model = "minishlab/potion-multilingual-128M"
```

`ovos-m2v-embeddings-plugin` comes with the `ovos-m2v-pipeline` package and runs a model2vec model in the same process. Install the package of the plugin in the same environment as evidencia. At start, evidencia embeds one text with the plugin. A plugin name that is not installed, or a plugin that cannot embed, stops the start. Set `embedder` or `embedding_model`, not both. evidencia sends each document to the plugin as one batch, and it normalises the vectors that come back.

The [gates](gates.md) then decide which passages to use.

## Near-duplicates

Copies of a page, quotes and reposts give many passages with almost the same text. Each one costs a select question, and they can fill the evidence with one fact.

Set `dedupe_threshold` to drop them:

```toml
embedding_model = "minishlab/potion-multilingual-128M"
dedupe_threshold = 0.95
```

evidencia compares the embedding of each candidate with the candidates before it in the same question. It drops a candidate when the cosine similarity is equal to or more than the threshold. The select gate does not score a dropped candidate, and `duplicates` in the `sources` report counts it. The setting needs `embedding_model` or `embedder`, and its value must be more than 0 and not more than 1. A value of 0.95 drops near-identical text only.

---
[← Chat models](generators.md) · [Home](index.md) · [Public sources →](sources.md)
