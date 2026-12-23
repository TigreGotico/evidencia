"""Document collections: chunking, and BM25 or hybrid retrieval."""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Callable, Iterable, Iterator, Sequence

import numpy as np
from ovos_document_chunkers import RegexParagraphSplitter
from ovos_document_chunkers.files import PDFParagraphSplitter

from evidencia.store import NoCollection, Store, cleaned, embedded

FORMATS = ("text", "markdown", "html", "pdf")
# a passage longer than this is split at word boundaries, so one paragraph cannot overflow the decision model
MAX_PASSAGE_CHARS = 1500
# reciprocal-rank-fusion constant: a passage ranked r by one retriever adds 1 / (RRF_K + r) to its score
RRF_K = 60
ROWS = "SELECT key, text, source, url FROM passages p JOIN documents d ON d.id = document WHERE"

# texts in, one L2-normalised row per text out
Embed = Callable[[Sequence[str]], np.ndarray]


@dataclass(frozen=True)
class Passage:
    id: str
    text: str
    source: str
    score: float = 0.0
    url: str = ""       # a citable address for the document, when it has one
    origin: str = ""    # the collection or remote source that returned the passage


class _HTMLText(HTMLParser):
    """The visible text of an HTML document, with a blank line at every block boundary."""
    BLOCKS = {"address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "figcaption", "footer",
              "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section",
              "table", "td", "th", "title", "tr", "ul"}
    HIDDEN = {"script", "style", "noscript", "template", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _html(text: str) -> Iterable[str]:
    parser = _HTMLText()
    parser.feed(text)
    parser.close()
    return RegexParagraphSplitter().chunk("".join(parser.parts))


def _bounded(text: str) -> Iterator[str]:
    """``text`` in pieces of at most MAX_PASSAGE_CHARS, split between words."""
    if len(text) <= MAX_PASSAGE_CHARS:
        yield text
        return
    piece = ""
    for word in text.split():
        for start in range(0, len(word), MAX_PASSAGE_CHARS):
            part = word[start:start + MAX_PASSAGE_CHARS]
            if piece and len(piece) + 1 + len(part) > MAX_PASSAGE_CHARS:
                yield piece
                piece = part
            else:
                piece = f"{piece} {part}" if piece else part
    if piece:
        yield piece


def _markdown(text: str) -> Iterable[str]:
    """Paragraphs of a Markdown document, each prefixed with the heading it sits under; nothing is dropped."""
    heading = ""
    for para in RegexParagraphSplitter().chunk(text):
        lines = para.strip().splitlines()
        while lines and lines[0].lstrip().startswith("#"):
            heading = lines.pop(0).lstrip("# ").strip()
        body = "\n".join(lines).strip()
        if body:
            yield f"{heading}\n{body}" if heading else body


def chunk(content: str | bytes, fmt: str) -> list[str]:
    """Split one document into paragraphs. ``content`` is the document itself, never a path or URL."""
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}; expected one of {FORMATS}")
    if fmt == "pdf":
        if not isinstance(content, bytes):
            raise ValueError("pdf content must be bytes")
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(content)
        try:
            chunks: Iterable[str] = list(PDFParagraphSplitter().chunk(f.name))
        except Exception as e:
            raise ValueError(f"could not read the pdf: {type(e).__name__}") from e
        finally:
            os.unlink(f.name)
    else:
        text = content.decode("utf-8") if isinstance(content, bytes) else content
        if fmt == "markdown":
            chunks = _markdown(text)
        elif fmt == "html":
            chunks = _html(text)
        else:
            chunks = RegexParagraphSplitter().chunk(text)
    texts = (cleaned(c) for c in chunks if c)
    return [piece for c in texts if c for piece in _bounded(c)]


def batches(rows, size: int = 256):
    """Groups of (first, passages, vectors) rows with ``size`` passages at most, or one larger row. Joining the vectors
    of small documents is faster than one call each, and copying those of a large document is slower."""
    batch, held = [], 0
    for row in rows:
        if batch and held + row[1] > size:
            yield batch
            batch, held = [], 0
        batch.append(row)
        held += row[1]
    if batch:
        yield batch


class Collection:
    """A named set of documents in ``store``, or in memory without one. With ``embed``, search fuses BM25 and
    embedding similarity by rank. The first document creates the collection."""

    def __init__(self, name: str, embed: Embed | None = None, store: Store | None = None):
        self.name = name
        self.embed = embed
        self.store = store or Store()
        self.id: int | None = None
        with self.store.read() as conn:
            self._find(conn)

    def _find(self, conn) -> int | None:
        """The id of the collection. It is kept once found, so a collection dropped and made again is another one."""
        if self.id is None:
            self.id = self.store.find(conn, self.name)
        return self.id

    @property
    def count(self) -> int:
        """The number of passages; 0 when the collection was dropped."""
        with self.store.read() as conn:
            return self._count(conn)

    def _count(self, conn) -> int:
        return conn.execute("SELECT coalesce(sum(passages), 0) FROM collections WHERE id = ?",
                            (self._find(conn),)).fetchone()[0]

    @property
    def passages(self) -> list[Passage]:
        """Every passage, in the order added."""
        with self.store.read() as conn:
            return [Passage(key, text, source, 0.0, url, self.name)
                    for key, text, source, url in conn.execute(f"{ROWS} collection = ? ORDER BY p.id",
                                                                 (self._find(conn),))]

    def add(self, content: str | bytes, source: str, fmt: str = "text", url: str = "") -> list[Passage]:
        """Add the passages of a document. Re-adding a source replaces it. NoCollection: the collection was dropped."""
        new = [Passage(id=hashlib.sha256(f"{source}\0{i}\0{c}".encode()).hexdigest()[:16], text=c, source=source,
                       url=url, origin=self.name)
               for i, c in enumerate(chunk(content, fmt))]
        if not new:
            raise ValueError(f"{source}: no text found")
        # outside the transaction, so other writes do not wait for the embedder
        vectors = embedded(self.embed, [p.text for p in new]) if self.embed else None
        with self.store.write() as conn:
            collection = self._find(conn) or self.store.create(conn, self.name)
            if not conn.execute("SELECT 1 FROM collections WHERE id = ?", (collection,)).fetchone():
                raise NoCollection(self.name)
            self.store.put(conn, collection, source, url, [(p.id, p.text) for p in new], vectors)
        self.id = collection
        return new

    def remove(self, source: str) -> int:
        with self.store.write() as conn:
            return self.store.delete(conn, self._find(conn), source)

    def search(self, query: str, k: int) -> list[Passage]:
        """The top ``k`` passages, best first.

        BM25 alone returns only passages that share a term with the query. Hybrid search also returns passages
        that are only similar in meaning, and its score is the fused rank score, not a BM25 score. Every passage
        has a similarity rank, and passages with equal scores come in the order they were added.
        """
        if k <= 0:
            return []
        query_vector = self.embed([query])[0] if self.embed else None
        with self.store.read() as conn:
            total = self._count(conn)
            if not total:
                return []
            ranked = self._by_words(conn, query, total if self.embed else min(k, total))
            if self.embed:
                ranked = self._fused(conn, ranked, query_vector, k)
            return [Passage(key, text, source, score, url, self.name)
                    for passage, score in ranked
                    for key, text, source, url in conn.execute(f"{ROWS} p.id = ?", (passage,))]

    def _by_words(self, conn, query: str, limit: int) -> list[tuple[int, float]]:
        """The ids and BM25 scores of the first ``limit`` passages that share a term with ``query``, best first."""
        # composed, so an accent does not split a word; a one-letter word is in nearly every passage. Inside quotes
        # FTS5 reads OR and NEAR as text, and a term holds no quote
        terms = [f'"{term}"' for term in re.findall(r"\b\w\w+\b", unicodedata.normalize("NFC", query))]
        if not terms:
            return []
        return conn.execute(f"SELECT rowid, -rank FROM fts_{self.id} WHERE fts_{self.id} MATCH ? "
                            "ORDER BY rank, rowid LIMIT ?", (" OR ".join(terms), limit)).fetchall()

    def _fused(self, conn, by_words: list[tuple[int, float]], query_vector, k: int) -> list[tuple[int, float]]:
        """The ids and fused rank scores of the top ``k`` of every passage, best first."""
        # sorted here, because SQLite would sort the vectors too
        rows = conn.execute("SELECT first, passages, vectors FROM documents WHERE collection = ?", (self.id,))
        ids, parts = [], []
        for batch in batches(rows):
            ids += [i for first, passages, _ in batch for i in range(first, first + passages)]
            blobs = [vectors for _, _, vectors in batch]
            if None in blobs:
                raise ValueError(f"{self.name}: a document was added without an embedder and has no vectors")
            # einsum, not @: BLAS rounds equal rows differently by their position, the matrix size and the thread count
            parts.append(np.einsum("ij,j->i", np.frombuffer(b"".join(blobs), "<f4").reshape(-1, len(query_vector)),
                                   query_vector))
        order = np.argsort(ids)
        ids = np.array(ids)[order]
        similar = np.argsort(-np.concatenate(parts)[order], kind="stable")
        fused = np.zeros(len(ids))
        fused[np.searchsorted(ids, [i for i, _ in by_words])] += 1 / (RRF_K + 1 + np.arange(len(by_words)))
        fused[similar] += 1 / (RRF_K + 1 + np.arange(len(ids)))
        return [(int(ids[i]), float(fused[i])) for i in np.argsort(-fused, kind="stable")[:k]]
