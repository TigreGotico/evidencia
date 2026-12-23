"""The SQLite store: one version of a document at a time, whatever fails, and one collection apart from another."""
import gc
import itertools
import json
import os
import random
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import numpy as np
import pytest
from fastapi.testclient import TestClient

import evidencia.store
from conftest import DOC, StubChat, StubDecision
from evidencia import Config, Evidencia
from evidencia import pipeline as pipeline_module
from evidencia.api import create_app
from evidencia.index import Collection
from evidencia.store import FILE, NoCollection, Store
from test_embedding_index import OTHER, CountingEmbedder, bm25, engine, scattered, vectors

WORDS = ["lisboa", "porto", "évora", "faro", "tejo", "douro", "serra", "praia", "templo", "ponte"]


@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path):
    return Store(tmp_path if request.param == "file" else None, "scattered", 8)


def assert_in_step(store):
    """The counters, the passages, the index and the vectors of every document agree."""
    with store.read() as conn:
        for collection, passages in conn.execute("SELECT id, passages FROM collections").fetchall():
            documents = conn.execute("SELECT id, first, passages, length(vectors) FROM documents WHERE collection = ?",
                                     (collection,)).fetchall()
            ids = []
            for document, first, count, size in documents:
                own = [i for i, in conn.execute("SELECT id FROM passages WHERE document = ? ORDER BY id", (document,))]
                assert own == list(range(first, first + count))
                assert size in (None, count * 8 * 4)
                ids += own
            assert passages == len(ids)
            assert [i for i, in conn.execute(f"SELECT rowid FROM fts_{collection}")] == sorted(ids)
        assert conn.execute("SELECT count(*) FROM passages").fetchone() == conn.execute(
            "SELECT coalesce(sum(passages), 0) FROM collections").fetchone()


@pytest.mark.parametrize("embed", [None, scattered], ids=["bm25", "hybrid"])
def test_after_any_changes_a_search_is_that_of_a_fresh_store(store, embed):
    rng = random.Random(1)
    col = Collection("geo", embed, store)
    kept = {}
    for _ in range(120):
        source = f"{rng.randrange(12)}.txt"
        if rng.random() < 0.3:
            removed = kept.pop(source, None)
            assert col.remove(source) == (len(removed.split("\n\n")) if removed else 0)
        else:
            kept.pop(source, None)      # a replaced document comes last
            kept[source] = "\n\n".join(" ".join(rng.choices(WORDS, k=rng.randint(2, 9)))
                                       for _ in range(rng.randint(1, 4)))
            col.add(kept[source], source)
    assert_in_step(store)
    fresh = Collection("geo", embed)
    for source, text in kept.items():
        fresh.add(text, source)
    assert col.passages == fresh.passages
    for query in WORDS + ["lisboa porto tejo", "serra da ponte"]:
        assert col.search(query, 100) == fresh.search(query, 100)


def test_another_collection_does_not_change_the_scores(store):
    col = Collection("geo", None, store)
    col.add(DOC, "geo.txt")
    before = col.search("capital de Portugal", 10)
    other = Collection("outra", None, store)
    other.add("\n\n".join(["A capital."] * 50 + ["Portugal " * 40]), "outra.txt")
    assert col.search("capital de Portugal", 10) == before != []
    assert {p.source for p in other.search("capital de Portugal", 100)} == {"outra.txt"}


def wide(texts):
    """A pseudo-random row of 256 values per text."""
    rows = np.stack([np.random.default_rng(list(t.encode())).normal(size=256) for t in texts]).astype(np.float32)
    return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def test_equal_passages_in_documents_of_different_sizes_come_in_the_order_added(store):
    col = Collection("geo", wide, store)
    rng = random.Random(3)
    expected = []
    for i in range(10):
        others = [" ".join(rng.choices(WORDS, k=6)) for _ in range(rng.randrange(40))]
        place = rng.randint(0, len(others))
        col.add("\n\n".join(others[:place] + ["o mesmo trecho"] + others[place:]), f"{i}.txt")
        expected.append(f"{i}.txt")
    hits = col.search("pergunta", 1000)
    assert [p.source for p in hits if p.text == "o mesmo trecho"] == expected
    ranks = [i for i, p in enumerate(hits) if p.text == "o mesmo trecho"]
    assert ranks == list(range(ranks[0], ranks[0] + 10))        # no other passage between two of them


@pytest.mark.parametrize("sizes", [[1, 2, 3], [1, 500, 2, 100]])      # passages of each document, in turn
def test_one_document_or_many_give_the_same_scores(store, sizes):
    rng = random.Random(4)
    texts = [" ".join(rng.choices(WORDS, k=5)) for _ in range(500)]     # some are equal
    texts += texts[:103]
    whole, split = Collection("um", wide, store), Collection("muitos", wide, store)
    whole.add("\n\n".join(texts), "geo.txt")
    start = 0
    for size in itertools.cycle(sizes):
        if start >= len(texts):
            break
        split.add("\n\n".join(texts[start:start + size]), f"{start}.txt")
        start += size
    for query in ("lisboa", "pergunta", "serra da ponte"):
        found = [[(p.text, p.score) for p in col.search(query, 603)] for col in (whole, split)]
        assert found[0] == found[1] and len(found[0]) == 603


def test_word_scores_are_those_of_bm25():
    texts = ["templo romano de diana", "templo", "templo antigo antigo junto do rio", "ponte antigo"]
    col = Collection("geo")
    col.add("\n\n".join(texts), "geo.txt")
    for query in ("templo", "templo antigo", "templo diana templo"):     # "templo" is in most passages
        expected = {text: score for text, score in zip(texts, bm25(query, texts)) if score}
        hits = col.search(query, 4)
        assert {p.text: p.score for p in hits} == pytest.approx(expected)
        assert [p.text for p in hits] == sorted(expected, key=expected.get, reverse=True)


@pytest.mark.parametrize("query, found", [
    ('"', 0), ("*", 0), ("-", 0), ("^", 0), ("NEAR(", 0), ("__", 0), ("é a o", 0), ("", 0), ("\0", 0),
    ('"templo"', 1), ("templo*", 1), ("temp*", 0), ("text:templo", 1), ("-templo", 1), ("templo AND NOT romano", 1),
    ("templo OR", 1), ("NEAR(templo romano, 2)", 1), ("templo_romano", 1), ("O'templo", 1), ("TEMPLO", 1),
    ("Evora", 1), ("Évora", 1), (unicodedata.normalize("NFD", "Évora"), 1), ("évorá", 1)])
@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_a_question_is_words_never_query_syntax(query, found, form):
    col = Collection("geo")
    col.add(unicodedata.normalize(form, "Évora é a cidade e tem um templo romano.\n\nFaro fica a sul."), "geo.txt")
    assert len(col.search(query, 10)) == found


class Failed(Exception):
    pass


@pytest.mark.parametrize("statement", ["DELETE FROM documents", "INSERT INTO documents", "INSERT INTO passages",
                                       "INSERT INTO fts_1(rowid"])
def test_a_write_that_fails_leaves_the_old_document(store, statement):
    col = Collection("geo", scattered, store)
    col.add(DOC, "geo.txt")
    before = col.search("capital de Portugal", 10)

    class Failing:
        """The writer, until it is given ``statement``."""
        def execute(self, sql, *args):
            if sql.startswith(statement):
                raise Failed
            return store._writer.execute(sql, *args)

        def executemany(self, sql, rows):
            if sql.startswith(statement):
                raise Failed
            return store._writer.executemany(sql, rows)

    with pytest.raises(Failed), store.write():
        store.put(Failing(), col.id, "geo.txt", "", [("k", "capital nova")], bytes(32))
    assert_in_step(store)
    assert col.search("capital de Portugal", 10) == before
    col.add(OTHER, "geo.txt")
    assert {p.text for p in col.passages} == set(OTHER.split("\n\n"))


KILLED = """
import sys, time
from evidencia.index import Collection
from evidencia.store import Store
store = Store(sys.argv[1])
def pause(statement):
    if statement.startswith(sys.argv[2]):
        print("reached", flush=True)
        time.sleep(60)
store._writer.set_trace_callback(pause)
Collection("geo", store=store).add(sys.stdin.read(), "geo.txt")
"""


@pytest.mark.parametrize("statement", ["INSERT INTO documents", "COMMIT"])
def test_a_process_killed_in_the_middle_of_an_ingest_leaves_the_old_document(tmp_path, statement):
    col = Collection("geo", store=Store(tmp_path))
    col.add(DOC, "geo.txt")
    before = col.search("capital de Portugal", 10)
    # larger than the page cache of SQLite, so part of the transaction is on disk when the process dies
    large = "\n\n".join(f"capital {i} " + "palavra " * 150 for i in range(5000))
    child = subprocess.Popen([sys.executable, "-c", KILLED, str(tmp_path), statement], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    child.stdin.write(large)
    child.stdin.close()
    assert child.stdout.readline() == "reached\n"
    if statement == "COMMIT":
        assert (tmp_path / f"{FILE}-wal").stat().st_size > 1_000_000
    os.kill(child.pid, signal.SIGKILL)
    assert child.wait(10) == -signal.SIGKILL
    child.stdout.close()
    restarted = Store(tmp_path)
    assert_in_step(restarted)
    col = Collection("geo", store=restarted)
    assert col.search("capital de Portugal", 10) == before
    col.add(OTHER, "geo.txt")
    assert col.count == 2


def test_parallel_first_adds_make_one_collection(store):
    start = threading.Barrier(8)

    def add(i):
        col = Collection("geo", scattered, store)
        start.wait()
        col.add(f"texto {i}\n\nlisboa {i}", f"{i % 6}.txt")      # the last two replace a document of the others
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(add, range(8)))
    assert list(store.collections()) == ["geo"]
    col = Collection("geo", scattered, store)
    assert col.count == 12 and len(col.search("lisboa", 100)) == 12
    assert {tuple(p.text.split()[1] for p in col.passages if p.source == f"{i}.txt") for i in range(6)} <= {
        (str(i), str(i)) for i in range(8)}
    assert_in_step(store)


def test_a_search_during_writes_sees_one_version_of_the_document(store):
    col = Collection("geo", scattered, store)

    def write(version):
        col.add("\n\n".join(f"lisboa versao{version} trecho{i}" for i in range(20)), "geo.txt")
    write(0)
    done = threading.Event()
    seen = []

    def search():
        while not done.is_set():
            hits = col.search("lisboa", 100)
            seen.append(({p.text.split()[1] for p in hits}, len(hits)))
    with ThreadPoolExecutor(3) as pool:
        searches = [pool.submit(search) for _ in range(3)]
        for version in range(1, 40):
            write(version)
        done.set()
        for s in searches:
            s.result()
    assert {(len(versions), count) for versions, count in seen} == {(1, 20)}


def test_a_search_of_a_file_does_not_wait_for_an_open_write(tmp_path):
    store = Store(tmp_path)
    col = Collection("geo", store=store)
    col.add(DOC, "geo.txt")
    before = col.search("capital", 10)
    found = []
    with store.write() as conn:
        store.put(conn, col.id, "geo.txt", "", [("k", "capital nova")])
        worker = threading.Thread(target=lambda: found.append(col.search("capital", 10)))
        worker.start()
        worker.join(5)
        assert found == [before]
    assert [p.text for p in col.search("capital", 10)] == ["capital nova"]


def test_a_dropped_collection_does_not_come_back_under_its_name(store):
    old = Collection("geo", None, store)
    old.add(DOC, "geo.txt")
    store.drop("geo")
    assert (old.search("capital", 5), old.passages, old.count, old.remove("geo.txt")) == ([], [], 0, 0)
    new = Collection("geo", None, store)
    new.add(OTHER, "outro.txt")
    assert new.id != old.id
    assert new.search("capital", 5) == old.search("romano", 5) == []
    with pytest.raises(NoCollection, match="geo"):
        old.add(DOC, "geo.txt")
    assert {p.source for p in new.passages} == {"outro.txt"}
    with pytest.raises(NoCollection, match="nada"):
        store.drop("nada")
    assert_in_step(store)


def test_a_document_that_ends_after_its_collection_was_dropped_is_a_404(monkeypatch):
    class Dropping(CountingEmbedder):
        def __call__(self, texts):
            if "tarde" in texts:
                service.drop_collection("geo")
            return super().__call__(texts)
    monkeypatch.setattr(pipeline_module, "Embedder", Dropping)
    service = Evidencia(Config(embedding_model="m"), decision=StubDecision(), chat=StubChat(), sources={})
    client = TestClient(create_app(engine=service))
    url = "/v1/collections/geo/documents"
    assert client.post(url, json={"source": "a", "text": DOC}).json()["total"] == 4
    assert client.post(url, json={"source": "b", "text": "tarde"}).status_code == 404
    assert client.get("/v1/collections").json() == {}


def test_a_document_larger_than_sqlite_can_store_is_a_422():
    service = Evidencia(Config(), decision=StubDecision(), chat=StubChat(), sources={})
    service.store._writer.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
    client = TestClient(create_app(engine=service))
    url = "/v1/collections/geo/documents"
    assert client.post(url, json={"source": "a", "text": "palavra " * 180}).status_code == 422
    assert client.post(url, json={"source": "b", "text": "palavra"}).json()["total"] == 1


def test_a_collection_that_is_not_used_any_more_closes_its_memory():
    col = Collection("geo")
    conn = col.store._writer
    del col
    gc.collect()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")


def old_file(path, name="geo", passages=None):
    if passages is None:
        passages = [{"id": f"{source}-{i}", "text": text, "source": source, "score": 0.0, "url": url, "origin": name}
                    for source, text, url in (("outro.txt", OTHER, ""), ("geo.txt", DOC, "https://example.org/geo"))
                    for i, text in enumerate(text.split("\n\n"))]
    path.write_text(json.dumps({"name": name, "lang": "pt-PT", "passages": passages}), encoding="utf-8")
    return passages


def test_a_json_collection_is_imported_once_and_embedded(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_module, "Embedder", CountingEmbedder)
    path = tmp_path / "geo.json"
    passages = old_file(path)
    old_file(tmp_path / "vazia.json", "vazia", [])
    text = path.read_text(encoding="utf-8")
    first = engine(tmp_path)
    assert first.collections == {"geo": {"passages": 6, "sources": ["geo.txt", "outro.txt"]},
                                 "vazia": {"passages": 0, "sources": []}}
    col = first.collection("geo")
    assert [(p.id, p.text, p.source, p.url, p.origin) for p in col.passages] == [
        (p["id"], p["text"], p["source"], p["url"], "geo") for p in passages]
    assert len(vectors(col)) == 6 and len(first.embed.texts) == 6
    assert (tmp_path / "geo.json.imported").read_text(encoding="utf-8") == text and not path.exists()
    # as after a process killed between the import and the rename
    col.remove("outro.txt")
    path.write_text(text, encoding="utf-8")
    second = engine(tmp_path)
    assert second.collection("geo").count == 4 and second.embed.texts == [] and not path.exists()
    assert (tmp_path / "geo.json.skipped").read_text(encoding="utf-8") == text


def test_collections_of_an_older_version_run_in_between_are_all_kept(tmp_path):
    path = tmp_path / "geo.json"
    for i in range(3):      # each time an older version ran on the directory and wrote the file again
        old_file(path, passages=[{"id": str(i), "text": f"versão {i}", "source": "a"}])
        store = Store(tmp_path)
        if i == 0:
            store.drop("geo")       # so the second file is imported too, and the third is not
    assert [p.text for p in Collection("geo", store=store).passages] == ["versão 1"]
    kept = {p.name: json.loads(p.read_text())["passages"][0]["text"] for p in tmp_path.glob("geo.json*")}
    assert kept == {"geo.json.imported": "versão 0", "geo.json.imported.2": "versão 1",
                    "geo.json.skipped": "versão 2"}


GOOD = {"id": "1", "text": "Lisboa", "source": "a.txt", "url": ""}


def test_an_import_reads_a_null_url_as_none_given(tmp_path):
    old_file(tmp_path / "geo.json", passages=[{**GOOD, "url": None}])
    assert [(p.text, p.url) for p in Collection("geo", store=Store(tmp_path)).passages] == [("Lisboa", "")]


@pytest.mark.parametrize("name, passage", [
    (None, GOOD), (5, GOOD), ("a\ud800", GOOD), *(("mau", {**GOOD, key: value}) for key, value in [
        ("source", None), ("source", 5), ("source", "a\ud800"), ("source", ["a"]), ("id", None), ("id", 5),
        ("text", None), ("text", "a\ud800"), ("url", {"a": 1}), ("url", "a\ud800")])])
def test_a_json_collection_with_a_value_that_is_not_text_does_not_stop_the_start(tmp_path, name, passage):
    (tmp_path / "a.json").write_text(json.dumps({"name": name, "passages": [GOOD, passage]}))
    old_file(tmp_path / "b.json", "bom", [GOOD])
    assert Store(tmp_path).collections() == {"bom": {"passages": 1, "sources": ["a.txt"]}}
    assert (tmp_path / "a.json.corrupt").exists() and not (tmp_path / "a.json").exists()


@pytest.mark.parametrize("embedding_model", [None, "m"], ids=["bm25", "hybrid"])
def test_an_import_removes_nul_characters_and_passages_of_nothing_else(tmp_path, monkeypatch, embedding_model):
    monkeypatch.setattr(pipeline_module, "Embedder", CountingEmbedder)
    old_file(tmp_path / "geo.json", passages=[
        {"id": str(i), "text": text, "source": source} for i, (source, text) in enumerate([
            ("a.txt", "Faro fica no Algarve.\0"), ("a.txt", "\0 \0"), ("a.txt", "Lis\0boa é a capital."),
            ("nulos.txt", "\0")])])
    service = Evidencia(Config(data_dir=str(tmp_path), embedding_model=embedding_model), decision=StubDecision(),
                        chat=StubChat(), sources={})
    assert service.collections == {"geo": {"passages": 2, "sources": ["a.txt"]}}
    col = service.collection("geo")
    assert [(p.id, p.text) for p in col.passages] == [("0", "Faro fica no Algarve."), ("2", "Lisboa é a capital.")]
    assert "Lisboa é a capital." in [p.text for p in col.search("Lisboa", 2)]
    assert "Faro fica no Algarve." in [p.text for p in col.search("Algarve", 2)]


def connect_with(monkeypatch, connect):
    monkeypatch.setattr(evidencia.store.sqlite3, "connect", connect)


def test_a_data_directory_that_cannot_hold_a_write_ahead_log_stops_the_start(tmp_path, monkeypatch):
    real = sqlite3.connect
    # this VFS has no shared memory, as a network filesystem has none
    connect_with(monkeypatch,
                 lambda path, *args, **kwargs: real(f"file:{path}?vfs=unix-none", *args, uri=True, **kwargs))
    with pytest.raises(RuntimeError, match="local disk"):
        Store(tmp_path)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to any directory")
@pytest.mark.parametrize("read_only", [".", FILE])
def test_a_read_only_data_directory_stops_the_start(tmp_path, read_only):
    Collection("geo", store=Store(tmp_path)).add(DOC, "geo.txt")
    gc.collect()
    (tmp_path / read_only).chmod(0o500)
    try:
        with pytest.raises(RuntimeError, match=f"data_dir {tmp_path} must be writable"):
            Store(tmp_path)
    finally:
        (tmp_path / read_only).chmod(0o700)


def test_a_python_without_fts5_stops_the_start(monkeypatch):
    class Without(sqlite3.Connection):
        def execute(self, sql, *args):
            return super().execute(sql.replace("fts5", "no_such_module"), *args)
    real = sqlite3.connect
    connect_with(monkeypatch, lambda *args, **kwargs: real(*args, factory=Without, **kwargs))
    with pytest.raises(RuntimeError, match="has no FTS5"):
        Store()


def test_a_file_of_another_format_stops_the_start_and_is_not_changed(tmp_path):
    with closing(sqlite3.connect(tmp_path / FILE)) as conn:
        conn.execute("CREATE TABLE futura(x)")
        conn.execute("PRAGMA user_version = 99")
    before = (tmp_path / FILE).read_bytes()
    with pytest.raises(RuntimeError, match="format 99"):
        Store(tmp_path)
    assert (tmp_path / FILE).read_bytes() == before


def test_searches_that_overlap_do_not_let_the_log_grow(tmp_path, monkeypatch):
    limit = 1_000_000
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", limit)
    store = Store(tmp_path, "wide", 256)
    col = Collection("geo", wide, store)
    rng = random.Random(6)
    col.add("\n\n".join(" ".join(rng.choices(WORDS, k=20)) for _ in range(1000)), "geo.txt")
    wal = tmp_path / f"{FILE}-wal"
    done = threading.Event()
    searches = [0] * 6

    def search(i):
        while not done.is_set():
            assert len(col.search("lisboa", 5)) == 5
            searches[i] += 1

    def ingest():
        sizes, progress = [], []
        for i in range(150):
            col.add(" ".join(rng.choices(WORDS, k=2000)), f"{i % 50}.txt")
            sizes.append(wal.stat().st_size)
            if i % 50 == 49:
                progress.append(list(searches))
        return sizes, progress
    # daemon threads, so that a deadlock fails the test and does not hang it
    result = []
    workers = [threading.Thread(target=search, args=(i,), daemon=True) for i in range(6)]
    adding = threading.Thread(target=lambda: result.append(ingest()), daemon=True)
    for t in [*workers, adding]:
        t.start()
    adding.join(60)
    done.set()
    for t in workers:
        t.join(10)
    assert result and not any(t.is_alive() for t in workers), "deadlock"
    sizes, progress = result[0]
    assert max(sizes) <= limit
    # every searcher went on during every third of the ingest
    assert all(b > a for before, after in zip([[0] * 6, *progress], progress) for a, b in zip(before, after)), progress


def test_a_search_that_does_not_end_delays_a_write_only_for_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", 1)
    monkeypatch.setattr(evidencia.store, "READERS_TIMEOUT", 0.2)
    store = Store(tmp_path)
    col = Collection("geo", store=store)
    col.add(DOC, "geo.txt")
    wal = tmp_path / f"{FILE}-wal"
    assert wal.stat().st_size == 0
    with store.read():
        worker = threading.Thread(target=col.add, args=(OTHER, "outro.txt"), daemon=True)
        worker.start()
        worker.join(5)
        assert not worker.is_alive() and wal.stat().st_size > 0
    assert col.count == 6
    col.remove("outro.txt")
    assert wal.stat().st_size == 0


def test_a_search_that_does_not_end_slows_few_writes_and_searches(tmp_path, monkeypatch):
    limit = 500_000
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", limit)
    monkeypatch.setattr(evidencia.store, "READERS_TIMEOUT", 0.5)
    store = Store(tmp_path)
    col = Collection("geo", store=store)
    col.add(DOC, "geo.txt")
    done, searches, adds = threading.Event(), [], []

    def timed(times, call, *args):
        started = time.monotonic()
        call(*args)
        times.append(time.monotonic() - started)

    def search():
        while not done.is_set():
            timed(searches, col.search, "capital", 5)
    worker = threading.Thread(target=search, daemon=True)
    with store.read() as conn:
        conn.execute("SELECT * FROM collections").fetchall()        # the snapshot starts here
        worker.start()
        for i in range(60):
            timed(adds, col.add, " ".join(random.Random(i).choices(WORDS, k=2000)), f"{i}.txt")
    done.set()
    worker.join(10)
    tries = (tmp_path / f"{FILE}-wal").stat().st_size // limit
    assert 1 <= tries < 15
    for times in (adds, searches):
        assert sum(t > 0.4 for t in times) <= tries + 3        # three for a busy machine


def test_a_log_that_another_process_reads_is_not_emptied_at_each_write(tmp_path, monkeypatch):
    limit = 500_000
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", limit)
    store, statements = Store(tmp_path), []
    col = Collection("geo", store=store)
    col.add(DOC, "geo.txt")
    store._writer.set_trace_callback(statements.append)
    wal = tmp_path / f"{FILE}-wal"
    with closing(sqlite3.connect(tmp_path / FILE)) as other:
        other.execute("BEGIN")
        other.execute("SELECT * FROM collections").fetchall()
        for i in range(60):
            col.add(" ".join(random.Random(i).choices(WORDS, k=2000)), f"{i}.txt")
        size = wal.stat().st_size
    assert 1 <= sum("wal_checkpoint" in s for s in statements) <= size // limit
    while wal.stat().st_size >= size:       # emptied once the reader is gone
        i += 1
        assert i < 200
        col.add(" ".join(random.Random(i).choices(WORDS, k=2000)), f"{i}.txt")
    assert wal.stat().st_size <= limit


def test_a_write_waits_for_that_of_another_process_after_the_log_was_emptied(tmp_path, monkeypatch):
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", 1)
    col = Collection("geo", store=Store(tmp_path))
    col.add(DOC, "geo.txt")
    with closing(sqlite3.connect(tmp_path / FILE, isolation_level=None, check_same_thread=False)) as other:
        other.execute("BEGIN IMMEDIATE")
        release = threading.Timer(0.5, other.execute, ("ROLLBACK",))
        release.start()
        col.add(OTHER, "outro.txt")
        release.join()
    assert col.count == 6


def test_a_read_that_raises_is_not_counted_as_open(tmp_path, monkeypatch):
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", 1)
    store = Store(tmp_path)
    with pytest.raises(ZeroDivisionError), store.read():
        1 / 0
    Collection("geo", store=store).add(DOC, "geo.txt")
    assert (tmp_path / f"{FILE}-wal").stat().st_size == 0


@pytest.mark.parametrize("exists", [True, False])
def test_a_database_file_can_be_a_link(tmp_path, monkeypatch, caplog, exists):
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", 1)
    data, disk = tmp_path / "data", tmp_path / "disk"
    data.mkdir()
    disk.mkdir()
    if exists:
        Collection("geo", store=Store(disk)).add(DOC, "geo.txt")
        gc.collect()
        (disk / FILE).rename(disk / "outro.db")
    (data / FILE).symlink_to(disk / "outro.db")
    old_file(data / "bom.json", "bom", [GOOD])
    store = Store(data)
    Collection("geo", store=store).add(OTHER, "outro.txt")
    assert (disk / "outro.db-wal").stat().st_size == 0
    store.drop("geo")
    assert store.collections() == {"bom": {"passages": 1, "sources": ["a.txt"]}} and not caplog.records


def test_a_reader_of_another_process_does_not_delay_a_write(tmp_path, monkeypatch):
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", 1)
    store = Store(tmp_path)
    col = Collection("geo", store=store)
    col.add(DOC, "geo.txt")
    with closing(sqlite3.connect(tmp_path / FILE)) as other:        # not counted, as one in another process
        other.execute("BEGIN")
        other.execute("SELECT * FROM collections").fetchall()
        started = time.monotonic()
        col.add(OTHER, "outro.txt")
        assert time.monotonic() - started < 5 and col.count == 6


def test_a_log_that_cannot_be_emptied_stops_neither_writes_nor_searches(tmp_path, monkeypatch, caplog):
    class NoCheckpoint(sqlite3.Connection):
        def execute(self, sql, *args):
            if "wal_checkpoint" in sql:
                raise sqlite3.OperationalError("disk I/O error")
            return super().execute(sql, *args)
    real = sqlite3.connect
    connect_with(monkeypatch, lambda *args, **kwargs: real(*args, factory=NoCheckpoint, **kwargs))
    monkeypatch.setattr(evidencia.store, "WAL_LIMIT", 1)
    col = Collection("geo", store=Store(tmp_path))
    col.add(DOC, "geo.txt")     # it is saved, so the add does not fail
    assert "cannot be emptied: disk I/O error" in caplog.text
    found = []
    worker = threading.Thread(target=lambda: found.append(col.count), daemon=True)
    worker.start()
    worker.join(5)
    assert found == [4]


@pytest.mark.parametrize("embed", [None, scattered], ids=["bm25", "hybrid"])
def test_a_handle_made_before_the_first_document_sees_the_collection(store, embed):
    early, reading, removing = (Collection("geo", embed, store) for _ in range(3))
    Collection("geo", embed, store).add("alpha beta", "a.txt")
    assert [p.text for p in early.search("alpha", 5)] == ["alpha beta"]
    assert [p.text for p in reading.passages] == ["alpha beta"] and Collection("geo", embed, store).count == 1
    assert removing.remove("a.txt") == 1


def test_a_word_with_accents_of_any_script_is_found_in_either_form():
    text = "Η Αθήνα είναι πρωτεύουσα."
    for stored in ("NFC", "NFD"):
        for asked in ("NFC", "NFD"):
            col = Collection("geo")
            col.add(unicodedata.normalize(stored, text), "geo.txt")
            assert [p.text for p in col.search(unicodedata.normalize(asked, "Αθήνα"), 1)] == [text]


def test_a_hybrid_search_says_that_a_document_has_no_vectors(store):
    Collection("geo", None, store).add(DOC, "geo.txt")
    col = Collection("geo", scattered, store)
    col.add(OTHER, "outro.txt")
    with pytest.raises(ValueError, match="has no vectors"):
        col.search("capital", 5)


def test_a_long_question_is_searched():
    col = Collection("geo")
    col.add(DOC, "geo.txt")
    question = " ".join(f"x{i}" for i in range(400)) + " capital"
    assert [p.text for p in col.search(question, 5)] == ["Lisboa é a capital de Portugal desde o século XIII."]


class KeyErrorEmbedder(CountingEmbedder):
    def __call__(self, texts):
        raise KeyError("data")


def test_a_key_error_of_the_embedder_is_not_a_missing_collection(monkeypatch):
    monkeypatch.setattr(pipeline_module, "Embedder", KeyErrorEmbedder)
    service = Evidencia(Config(embedding_model="m"), decision=StubDecision(), chat=StubChat(), sources={})
    client = TestClient(create_app(engine=service), raise_server_exceptions=False)
    assert client.post("/v1/collections/geo/documents", json={"source": "a", "text": DOC}).status_code == 500


@pytest.mark.parametrize("route", ["retrieve", "context", "answer", "answer/stream"])
def test_a_collection_dropped_after_the_request_was_checked_is_a_404(monkeypatch, route):
    service = Evidencia(Config(), decision=StubDecision(), chat=StubChat(), sources={})
    service.add_document("geo", DOC, "geo.txt")
    targets = service.targets

    def dropping(*args):
        found = targets(*args)
        monkeypatch.setattr(service, "targets", targets)
        service.drop_collection("geo")
        return found
    monkeypatch.setattr(service, "targets", dropping)
    client = TestClient(create_app(engine=service), raise_server_exceptions=False)
    reply = client.post(f"/v1/{route}", json={"question": "capital", "collection": "geo"})
    if route == "answer/stream":
        data = json.dumps({"status": 404, "detail": "no collection 'geo'"})
        assert reply.text == f"event: error\ndata: {data}\n\n"
    else:
        assert (reply.status_code, reply.json()["detail"]) == (404, "no collection 'geo'")
