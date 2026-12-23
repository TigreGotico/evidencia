"""Collections, documents, passages and vectors in one SQLite file, or in memory without a path.

The BM25 index is one FTS5 table per collection, because FTS5 scores a word against its whole table: in a shared
table, one collection would change the ranking of another. A document's vectors are one blob in its own row. Every
change to a document is one transaction, so its passages, index entries and vectors are always of the same version.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import unicodedata
import weakref
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Callable, Iterator, Sequence

import numpy as np

LOG = logging.getLogger("evidencia")
FILE = "evidencia.db"
VERSION = 1
BUSY_TIMEOUT = 30.0     # seconds to wait for a write of another process, such as a backup tool
WAL_LIMIT = 16_000_000  # bytes of write-ahead log after which a write empties it
READERS_TIMEOUT = 1.0   # seconds that new searches wait for the running ones to end, so that the log can be emptied

SCHEMA = f"""
BEGIN IMMEDIATE;
CREATE TABLE collections(
  id       INTEGER PRIMARY KEY AUTOINCREMENT,   -- never reused: it names the FTS table
  name     TEXT NOT NULL UNIQUE,
  passages INTEGER NOT NULL DEFAULT 0);
CREATE TABLE documents(
  id         INTEGER PRIMARY KEY,
  collection INTEGER NOT NULL REFERENCES collections ON DELETE CASCADE,
  source     TEXT NOT NULL,
  url        TEXT NOT NULL,
  first      INTEGER NOT NULL,                  -- its passage ids are first .. first + passages - 1
  passages   INTEGER NOT NULL,
  embedder   TEXT,                              -- the id of the embedder that made the vectors
  vectors    BLOB,                              -- passages x width, little-endian float32
  UNIQUE(collection, source));
CREATE TABLE passages(
  id       INTEGER PRIMARY KEY,
  document INTEGER NOT NULL REFERENCES documents ON DELETE CASCADE,
  key      TEXT NOT NULL,                       -- Passage.id
  text     TEXT NOT NULL);
CREATE INDEX passages_document ON passages(document);
PRAGMA user_version = {VERSION};
COMMIT;
"""


def embedded(embed: Callable[[Sequence[str]], np.ndarray], texts: Sequence[str]) -> bytes:
    """The vectors of ``texts`` as stored in a document's row."""
    rows = embed(texts)
    if len(rows) != len(texts):
        raise ValueError(f"the embedder returned {len(rows)} rows for {len(texts)} passages")
    return np.asarray(rows, dtype="<f4").tobytes()


def cleaned(text: str) -> str:
    """``text`` without NUL characters and with composed accents: in the index, either would split a word."""
    return unicodedata.normalize("NFC", text.replace("\0", "")).strip()


class NoCollection(KeyError):
    """The collection does not exist, or was dropped."""


class Store:
    def __init__(self, path: str | os.PathLike | None = None, embedder_id: str | None = None,
                 width: int | None = None):
        self.embedder_id = embedder_id
        self.width = width
        self.file = None
        if path is not None:
            Path(path).mkdir(parents=True, exist_ok=True)
            self.file = (Path(path) / FILE).resolve()       # SQLite keeps the log beside the target of a link
            for needed in (Path(path), self.file.parent, self.file):
                if needed.exists() and not os.access(needed, os.W_OK):
                    raise RuntimeError(f"data_dir {path} must be writable: evidencia cannot write {needed}")
        self._lock = threading.Lock()       # held by each write, and by each read of a store in memory
        self._reads = threading.Condition()
        self._reading = 0                   # open reads of the file
        self._emptying = False              # new reads wait
        self._empty_at = WAL_LIMIT          # the size of the log at which a write empties it
        self._writer = self._connect()
        weakref.finalize(self, self._writer.close)
        if not self._writer.execute("SELECT 1 FROM pragma_module_list WHERE name = 'fts5'").fetchone():
            raise RuntimeError(f"SQLite {sqlite3.sqlite_version} of this Python has no FTS5")
        version, = self._writer.execute("PRAGMA user_version").fetchone()
        if version not in (0, VERSION):     # before the first statement that writes to the file
            raise RuntimeError(f"{self.file} has format {version}; this evidencia reads format {VERSION}")
        if self.file:
            mode, = self._writer.execute("PRAGMA journal_mode = WAL").fetchone()
            if mode != "wal":
                raise RuntimeError(f"{self.file}: SQLite cannot use a write-ahead log here; data_dir must be on a "
                                   "local disk")
        self._writer.executescript("PRAGMA synchronous = NORMAL; PRAGMA foreign_keys = ON; "
                                   f"PRAGMA journal_size_limit = {WAL_LIMIT};")
        if version == 0:
            self._writer.executescript(SCHEMA)
        if self.file:
            for old in sorted(Path(path).glob("*.json")):
                self._import(old)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.file or ":memory:", timeout=BUSY_TIMEOUT, isolation_level=None,
                               check_same_thread=False)

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """One transaction: committed at the end of the block, or rolled back when the block raises."""
        with self._lock:
            with self._writer:
                self._writer.execute("BEGIN IMMEDIATE")
                yield self._writer
            if self.file:
                try:
                    self._empty_log()
                except (sqlite3.Error, OSError) as e:       # the write is committed, so it did not fail
                    LOG.warning("the write-ahead log of %s cannot be emptied: %s", self.file, e)

    def _empty_log(self) -> None:
        """Truncate a write-ahead log that is too large. SQLite can do so only when no read is open, and searches that
        overlap leave no such moment, so new reads wait for the open ones to end."""
        size = os.path.getsize(f"{self.file}-wal")
        if size <= self._empty_at:
            return
        self._empty_at = size + WAL_LIMIT       # unless it is emptied: each try holds the searches back
        with self._reads:
            self._emptying = True
            try:
                if self._reads.wait_for(lambda: not self._reading, READERS_TIMEOUT):
                    # no wait for a reader in another process, such as a backup
                    self._writer.execute("PRAGMA busy_timeout = 0")
                    busy, _, _ = self._writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    if not busy:
                        self._empty_at = WAL_LIMIT
            finally:
                self._emptying = False
                self._reads.notify_all()
                self._writer.execute(f"PRAGMA busy_timeout = {int(BUSY_TIMEOUT * 1000)}")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """One snapshot. A read of a file does not wait for a write. Do not open one inside another."""
        if self.file is None:
            with self._lock:
                yield self._writer
            return
        with self._reads:
            self._reads.wait_for(lambda: not self._emptying)
            self._reading += 1
        try:
            with closing(self._connect()) as conn:
                conn.execute("PRAGMA query_only = ON")
                conn.execute("BEGIN")
                yield conn
        finally:
            with self._reads:
                self._reading -= 1
                self._reads.notify_all()

    def collections(self) -> dict[str, dict]:
        """The passage count and the sources of every collection, by name."""
        out: dict[str, dict] = {}
        with self.read() as conn:
            for name, passages, source in conn.execute("SELECT name, c.passages, source FROM collections c LEFT JOIN "
                                                       "documents ON collection = c.id ORDER BY c.id, source"):
                sources = out.setdefault(name, {"passages": passages, "sources": []})["sources"]
                sources += [] if source is None else [source]
        return out

    def find(self, conn: sqlite3.Connection, name: str) -> int | None:
        row = conn.execute("SELECT id FROM collections WHERE name = ?", (name,)).fetchone()
        return row and row[0]

    def create(self, conn: sqlite3.Connection, name: str) -> int:
        collection = conn.execute("INSERT INTO collections(name) VALUES (?)", (name,)).lastrowid
        conn.execute(f"CREATE VIRTUAL TABLE fts_{collection} USING "
                     "fts5(text, content='', tokenize='unicode61 remove_diacritics 2')")
        return collection

    def drop(self, name: str) -> None:
        with self.write() as conn:
            collection = self.find(conn, name)
            if collection is None:
                raise NoCollection(name)
            conn.execute(f"DROP TABLE fts_{collection}")
            conn.execute("DELETE FROM collections WHERE id = ?", (collection,))

    def put(self, conn: sqlite3.Connection, collection: int, source: str, url: str, passages: list[tuple[str, str]],
            vectors: bytes | None = None) -> None:
        """Add or replace a document of (key, text) passages."""
        self.delete(conn, collection, source)
        conn.execute("UPDATE collections SET passages = passages + ? WHERE id = ?", (len(passages), collection))
        first, = conn.execute("SELECT coalesce(max(id), 0) + 1 FROM passages").fetchone()
        document = conn.execute(
            "INSERT INTO documents(collection, source, url, first, passages, embedder, vectors) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (collection, source, url, first, len(passages), self.embedder_id if vectors else None, vectors)).lastrowid
        conn.executemany("INSERT INTO passages(id, document, key, text) VALUES (?, ?, ?, ?)",
                         ((i, document, key, text) for i, (key, text) in enumerate(passages, first)))
        conn.execute(f"INSERT INTO fts_{collection}(rowid, text) SELECT id, text FROM passages WHERE document = ?",
                     (document,))

    def delete(self, conn: sqlite3.Connection, collection: int | None, source: str) -> int:
        """Delete a document and return its number of passages, 0 when there is none."""
        row = conn.execute("SELECT id, passages FROM documents WHERE collection = ? AND source = ?",
                           (collection, source)).fetchone()
        if row is None:
            return 0
        document, passages = row
        # FTS5 keeps no text, so it needs the text of the rows it forgets, before they go
        conn.execute(f"INSERT INTO fts_{collection}(fts_{collection}, rowid, text) "
                     "SELECT 'delete', id, text FROM passages WHERE document = ?", (document,))
        conn.execute("DELETE FROM documents WHERE id = ?", (document,))
        conn.execute("UPDATE collections SET passages = passages - ? WHERE id = ?", (passages, collection))
        return passages

    def embed_stale(self, embed: Callable[[Sequence[str]], np.ndarray]) -> None:
        """Embed the documents without vectors of this embedder and width, each in its own transaction, so an
        interrupted start continues where it stopped."""
        with self.read() as conn:
            stale = conn.execute("SELECT id FROM documents WHERE embedder IS NOT ? "
                                 "OR length(vectors) != 4 * ? * passages", (self.embedder_id, self.width)).fetchall()
        for document in stale:
            with self.read() as conn:
                texts = [text for text, in conn.execute("SELECT text FROM passages WHERE document = ? ORDER BY id",
                                                        document)]
            vectors = embedded(embed, texts)
            with self.write() as conn:
                conn.execute("UPDATE documents SET embedder = ?, vectors = ? WHERE id = ?",
                             (self.embedder_id, vectors, *document))

    def _import(self, path: Path) -> None:
        """Copy a collection from its own JSON file, the format before this store, and set the file aside."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            name, documents = data["name"], {}
            name.encode()       # as below, an error here and not in the transaction
            for p in data["passages"]:
                text, url = cleaned(p["text"]), p.get("url") or ""
                # a value that is not text, or that UTF-8 cannot hold, is an error here and not in the transaction
                "".join((p["source"], p["id"], url, text)).encode()
                if text:
                    documents.setdefault(p["source"], (url, []))[1].append((p["id"], text))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            LOG.error("collection file %s cannot be read (%s); moved to %s", path, e, _set_aside(path, ".corrupt"))
            return
        with self.write() as conn:
            known = self.find(conn, name) is not None
            if not known:
                collection = self.create(conn, name)
                for source, (url, passages) in documents.items():
                    self.put(conn, collection, source, url, passages)
        aside = _set_aside(path, ".skipped" if known else ".imported")
        if known:
            LOG.warning("collection %r is already in %s; %s is not imported, and moved to %s", name, self.file, path,
                        aside)


def _set_aside(path: Path, suffix: str) -> Path:
    """Rename ``path`` to a free name with ``suffix``."""
    target, n = path.with_name(path.name + suffix), 1
    while target.exists():
        n += 1
        target = path.with_name(f"{path.name}{suffix}.{n}")
    return path.rename(target)
