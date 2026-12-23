# Vendor APIs

<!-- agent-hint
covers: the OpenAI vector store search that evidencia serves
source: evidencia/api.py
generated: no
verify: grep -qF '@app.post("/v1/vector_stores/{collection}/search"' evidencia/api.py && sed '1,/^--[>]$/d' docs/vendor-apis.md | grep -F '`POST /v1/vector_stores/{collection}/search`' >/dev/null && ! sed '1,/^--[>]$/d' docs/vendor-apis.md | grep -oE '`[A-Za-z_][A-Za-z0-9_./{}-]*`' | tr -d '`' | sort -u | grep -vxE 'filters|ranking_options|rewrite_query|ovos-openai-.*|vector_store_id' | while read -r t; do git grep -qwF -e "$t" . ':!*.md' || echo "$t"; done | grep .
see: api.md
note: test/test_openai_compat.py runs this route with the official openai SDK
-->

A client that speaks the OpenAI vector store API can search an evidencia collection with no code of its own. evidencia answers the search with the passages that pass the select gate, so OpenAI RAG tools can use it.

## Vector store search

`POST /v1/vector_stores/{collection}/search` of evidencia answers the OpenAI vector store search. Use the evidencia service as the base URL, `http://<host>:8080/v1`, and the evidencia `api_key` as the API key.

The vector store is a collection. The body holds `query`, a string or a list of strings, and `max_num_results`, from 1 to 50 (default 10). It can also hold `sources` and the per-request settings. evidencia runs the select and sufficient gates, as `/v1/context` does:

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8080/v1", api_key="<api_key>")
page = client.vector_stores.search("docs", query="Qual é a capital de Portugal?", max_num_results=5)
for hit in page.data:
    print(hit.score, hit.filename, hit.content[0].text)
```

| Field of a result | Value |
| --- | --- |
| `file_id`, `filename` | The source name of the document |
| `score` | The select probability |
| `content` | One text part with the passage |
| `attributes` | `passage_id`, `url` and `origin`, the collection or public source |

evidencia ignores `filters`, `ranking_options` and `rewrite_query`. The results are the evidence passages, at most `max_num_results`. When the evidence is not enough to answer, the page has no results, and its `evidencia` field gives `abstained` and `abstained_at`. When the decision backend is unavailable, the search returns 503, also with `fail_open` true, because a search result has no field that says no gate checked it.

`ovos-openai-rag-memory-plugin`, from the [`ovos-openai-plugin`](https://github.com/OpenVoiceOS/ovos-openai-plugin) package, works with this route: set its `api_url` to `http://<host>:8080/v1` and its `vector_store_id` to the collection. The other OpenAI routes, such as the vector store file uploads, are not served. Add documents through the [HTTP API](api.md#documents).

| Status | Cause |
| --- | --- |
| 401 | The API key is wrong |
| 404 | The collection does not exist |
| 422 | A setting or the query is not valid |
| 503 | The decision backend is unavailable |

The other statuses are the same as on `/v1/answer`. Refer to [HTTP API](api.md#errors).

An error body has the reason in `detail` and in `error.message`, as on the other routes, so the openai SDK shows it. Refer to [HTTP API](api.md#errors) for the errors that have only `detail`.

---
[← HTTP API](api.md) · [Home](index.md) · [Configuration →](configuration.md)
