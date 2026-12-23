"""Embedders by plugin, the incremental index, and the vectors kept on disk."""
import hashlib
import math
import random
import re
import threading
import time

import numpy as np
import pytest

from conftest import DOC, StubChat, StubDecision
from evidencia import Config, Evidencia
from evidencia import embeddings as embeddings_module
from evidencia import pipeline as pipeline_module
from evidencia.index import Collection

OTHER = "Évora tem um templo romano.\n\nFaro fica no Algarve."


class CountingEmbedder:
    """A deterministic embedder that records every text it embeds."""

    def __init__(self, model):
        self.id = f"counting:{model}"
        self.texts = []
        self.loads = 0

    width = 3

    def load(self):
        self.loads += 1
        return self.width

    def __call__(self, texts):
        self.texts += list(texts)
        rows = [[len(t) % 7 + 1.0, t.count("a") + 1.0, 1.0] for t in texts]
        v = np.array(rows, dtype=np.float32)
        return v / np.linalg.norm(v, axis=1, keepdims=True)


@pytest.fixture
def counting(monkeypatch):
    made = []

    def make(model):
        made.append(CountingEmbedder(model))
        return made[-1]
    monkeypatch.setattr(pipeline_module, "Embedder", make)
    return made


def engine(tmp_path, **cfg):
    return Evidencia(Config(data_dir=str(tmp_path), embedding_model="m", **cfg), decision=StubDecision(),
                     chat=StubChat(), sources={})


def test_an_add_embeds_only_the_new_passages():
    embed = CountingEmbedder("m")
    col = Collection("geo", embed=embed)
    col.add(DOC, "geo.txt")
    embed.texts.clear()
    col.add(OTHER, "outro.txt")
    assert embed.texts == ["Évora tem um templo romano.", "Faro fica no Algarve."]


def test_a_removed_source_leaves_no_vectors_and_search_still_matches_the_passages():
    embed = CountingEmbedder("m")
    col = Collection("geo", embed=embed)
    col.add(DOC, "geo.txt")
    col.add(OTHER, "outro.txt")
    col.remove("geo.txt")
    embed.texts.clear()
    assert len(col.vectors) == len(col.passages) == 2
    fresh = Collection("geo", embed=CountingEmbedder("m"))
    fresh.add(OTHER, "outro.txt")
    assert np.allclose(col.vectors, fresh.vectors)
    assert [p.text for p in col.search("Faro Algarve", 2)] == [p.text for p in fresh.search("Faro Algarve", 2)]


def test_a_restart_loads_the_stored_vectors_and_embeds_nothing(tmp_path, counting):
    first = engine(tmp_path)
    first.add_document("geo", DOC, "geo.txt")
    before = first.collection("geo").search("capital de Portugal", 4)
    second = engine(tmp_path)
    assert counting[-1].texts == []
    assert second.collection("geo").search("capital de Portugal", 4) == before
    assert counting[-1].texts == ["capital de Portugal"]


def test_the_model_loads_at_start_even_when_no_text_needs_embedding(tmp_path, counting):
    engine(tmp_path).add_document("geo", DOC, "geo.txt")
    engine(tmp_path)
    assert counting[-1].loads == 1 and counting[-1].texts == []


def test_a_model_that_cannot_load_stops_the_start_when_the_vectors_are_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_module, "Embedder", CountingEmbedder)
    engine(tmp_path).add_document("geo", DOC, "geo.txt")

    class Offline(CountingEmbedder):
        def load(self):
            raise OSError("LocalEntryNotFoundError: cannot reach the Hub")
    monkeypatch.setattr(pipeline_module, "Embedder", Offline)
    with pytest.raises(OSError, match="cannot reach the Hub"):
        engine(tmp_path)


def test_a_different_embedder_re_embeds_on_restart(tmp_path, counting):
    engine(tmp_path).add_document("geo", DOC, "geo.txt")
    Evidencia(Config(data_dir=str(tmp_path), embedding_model="outro"), decision=StubDecision(), chat=StubChat(),
              sources={})
    assert len(counting[-1].texts) == 4


def test_vectors_that_do_not_match_the_passages_are_rebuilt(tmp_path, counting):
    engine(tmp_path).add_document("geo", DOC, "geo.txt")
    (vectors,) = tmp_path.glob("*.vectors.npz")
    stored = dict(np.load(vectors))
    with open(vectors, "wb") as f:
        np.savez(f, **{**stored, "vectors": np.zeros((2, 3), dtype=np.float32)})
    engine(tmp_path)
    assert len(counting[-1].texts) == 4


def test_a_dropped_collection_leaves_no_vector_file(tmp_path, counting):
    e = engine(tmp_path)
    e.add_document("geo", DOC, "geo.txt")
    assert list(tmp_path.glob("*.vectors.npz"))
    e.drop_collection("geo")
    assert list(tmp_path.iterdir()) == []


class SlowEmbedder(CountingEmbedder):
    def __init__(self):
        super().__init__("lento")
        self.embedding, self.release = threading.Event(), threading.Event()

    def __call__(self, texts):
        if len(texts) > 1:      # a document, not a query
            self.embedding.set()
            self.release.wait(5)
        return super().__call__(texts)


def test_a_search_does_not_wait_for_an_add_that_is_embedding():
    embed = SlowEmbedder()
    col = Collection("geo", embed=embed)
    embed.release.set()
    col.add(DOC, "geo.txt")
    embed.release.clear()
    embed.embedding.clear()
    worker = threading.Thread(target=col.add, args=(OTHER, "outro.txt"))
    worker.start()
    assert embed.embedding.wait(5)
    started = time.monotonic()
    hits = col.search("capital de Portugal", 10)
    waited = time.monotonic() - started
    embed.release.set()
    worker.join(5)
    assert waited < 1.0
    # the search ran on the index from before the add
    assert {h.source for h in hits} == {"geo.txt"} and len(hits) == 4
    assert {p.source for p in col.passages} == {"geo.txt", "outro.txt"}


def test_a_new_collection_is_embedded_outside_the_engine_lock(tmp_path, monkeypatch):
    embed = SlowEmbedder()
    monkeypatch.setattr(pipeline_module, "Embedder", lambda model: embed)
    e = engine(tmp_path)
    worker = threading.Thread(target=e.add_document, args=("geo", DOC, "geo.txt"))
    worker.start()
    assert embed.embedding.wait(5)
    started = time.monotonic()
    snapshot = e.collections_snapshot()
    waited = time.monotonic() - started
    embed.release.set()
    worker.join(5)
    assert waited < 1.0 and snapshot == {}
    assert len(e.collection("geo").passages) == 4


class FakeTextEmbedder:
    """The OPM TextEmbedder surface that evidencia uses."""
    instances = []

    def __init__(self, config=None):
        self.config = config or {}
        self.batches = []
        FakeTextEmbedder.instances.append(self)

    def get_embeddings_batch(self, texts):
        self.batches.append(list(texts))
        return [np.array([3.0, 4.0, float(len(t))], dtype=np.float32) for t in texts]


def test_an_embedder_plugin_is_loaded_by_name_and_called_once_per_batch(monkeypatch):
    names = []
    monkeypatch.setattr(embeddings_module, "load_text_embeddings_plugin",
                        lambda name: names.append(name) or FakeTextEmbedder)
    embed = embeddings_module.PluginEmbedder("ovos-fake-embeddings-plugin", {"model": "x"})
    vectors = embed(["um", "dois"])
    assert names == ["ovos-fake-embeddings-plugin"]
    assert FakeTextEmbedder.instances[-1].config == {"model": "x"}
    assert FakeTextEmbedder.instances[-1].batches == [["um", "dois"]]
    assert vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0)
    assert np.allclose(vectors[0], np.array([3, 4, 2]) / np.sqrt(29))


def test_an_unknown_embedder_plugin_stops_the_start(monkeypatch):
    monkeypatch.setattr(embeddings_module, "load_text_embeddings_plugin", lambda name: None)
    with pytest.raises(ValueError, match="ovos-nada-plugin"):
        embeddings_module.PluginEmbedder("ovos-nada-plugin", {})


def test_the_embedder_id_names_the_plugin_and_its_config(monkeypatch):
    monkeypatch.setattr(embeddings_module, "load_text_embeddings_plugin", lambda name: FakeTextEmbedder)
    a = embeddings_module.PluginEmbedder("p", {"model": "x"})
    b = embeddings_module.PluginEmbedder("p", {"model": "y"})
    assert a.id != b.id and a.id.startswith("p:")
    assert embeddings_module.Embedder("minishlab/potion").id == "model2vec:minishlab/potion"


def test_embedder_and_embedding_model_are_not_both_set():
    with pytest.raises(ValueError, match="embedder or embedding_model"):
        Config(embedder="ovos-fake-embeddings-plugin", embedding_model="m")


def test_dedupe_accepts_an_embedder_plugin():
    assert Config(dedupe_threshold=0.9, embedder="ovos-fake-embeddings-plugin").embedder_config == {}


def test_vectors_from_a_crash_between_the_two_writes_are_not_loaded(tmp_path, counting):
    e = engine(tmp_path)
    e.add_document("geo", "alpha bravo charlie.", "doc")
    old_json = (tmp_path / "geo.json").read_text()
    e.add_document("geo", "delta echo foxtrot.", "doc")
    (tmp_path / "geo.json").write_text(old_json)     # the vector file was replaced, the JSON was not
    restarted = engine(tmp_path)
    assert counting[-1].texts == ["alpha bravo charlie."]
    col = restarted.collection("geo")
    assert np.allclose(col.vectors, CountingEmbedder("m")(["alpha bravo charlie."]))


def test_vectors_rebuilt_at_start_are_saved_for_the_next_start(tmp_path, counting):
    Evidencia(Config(data_dir=str(tmp_path)), decision=StubDecision(), chat=StubChat(),
              sources={}).add_document("geo", DOC, "geo.txt")      # BM25 only: no vectors on disk
    engine(tmp_path)
    assert len(counting[-1].texts) == 4
    engine(tmp_path)
    assert counting[-1].texts == []


def test_stored_vectors_of_another_width_are_rebuilt(tmp_path, counting, monkeypatch):
    engine(tmp_path).add_document("geo", DOC, "geo.txt")

    class Wider(CountingEmbedder):
        width = 4

        def __call__(self, texts):
            v = super().__call__(texts)
            return np.hstack([v, np.zeros((len(v), 1), dtype=np.float32)])
    monkeypatch.setattr(pipeline_module, "Embedder", Wider)
    col = engine(tmp_path).collection("geo")
    assert col.vectors.shape == (4, 4)
    assert col.search("capital de Portugal", 1)


def test_an_embedder_that_returns_the_wrong_number_of_rows_leaves_the_collection_as_it_was():
    class Short(CountingEmbedder):
        def __call__(self, texts):
            return super().__call__(texts)[:-1] if len(texts) > 1 else super().__call__(texts)
    col = Collection("geo", embed=CountingEmbedder("m"))
    col.add(DOC, "geo.txt")
    col.embed = Short("m")
    with pytest.raises(ValueError, match="rows"):
        col.add(OTHER, "outro.txt")
    assert len(col.passages) == len(col.vectors) == 4


def test_a_configured_embedder_plugin_is_what_the_engine_uses(tmp_path, monkeypatch):
    monkeypatch.setattr(embeddings_module, "load_text_embeddings_plugin", lambda name: FakeTextEmbedder)
    e = Evidencia(Config(data_dir=str(tmp_path), embedder="ovos-fake-embeddings-plugin",
                         embedder_config={"model": "x"}), decision=StubDecision(), chat=StubChat(), sources={})
    e.add_document("geo", DOC, "geo.txt")
    plugin = FakeTextEmbedder.instances[-1]
    assert plugin.config == {"model": "x"}
    assert [len(b) for b in plugin.batches] == [1, 4]       # the probe at start, then the document
    assert e.collection("geo").vectors.shape == (4, 3)


def test_an_embedder_plugin_that_cannot_embed_stops_the_start(monkeypatch):
    class Broken(FakeTextEmbedder):
        def get_embeddings_batch(self, texts):
            raise OSError("LocalEntryNotFoundError: cannot reach the Hub")
    monkeypatch.setattr(embeddings_module, "load_text_embeddings_plugin", lambda name: Broken)
    with pytest.raises(OSError, match="cannot reach the Hub"):
        Evidencia(Config(embedder="ovos-fake-embeddings-plugin"), decision=StubDecision(), chat=StubChat(),
                  sources={})


def test_the_api_key_is_not_part_of_the_embedder_id(monkeypatch):
    monkeypatch.setattr(embeddings_module, "load_text_embeddings_plugin", lambda name: FakeTextEmbedder)
    a = embeddings_module.PluginEmbedder("p", {"model": "x", "key": "old"})
    b = embeddings_module.PluginEmbedder("p", {"model": "x", "key": "new"})
    assert a.id == b.id


def scattered(texts):
    """A pseudo-random row per text, so the similarity order has nothing to do with the words."""
    rows = np.array([np.random.default_rng(list(hashlib.sha256(t.encode()).digest()[:8])).normal(size=8)
                     for t in texts], dtype=np.float32)
    return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def brute_force(query, texts, embed):
    """Every text with its fused score, best first: BM25 (k1 1.5, b 0.75) and cosine rank, added as 1 / (60 + rank)."""
    tokens = [re.findall(r"\b\w\w+\b", t.lower()) for t in texts]
    n = len(texts)
    mean = sum(map(len, tokens)) / n
    words = [0.0] * n
    for term in query.split():
        holding = sum(term in doc for doc in tokens)
        idf = math.log(1 + (n - holding + 0.5) / (holding + 0.5))
        for i, doc in enumerate(tokens):
            words[i] += idf * doc.count(term) / (doc.count(term) + 1.5 * (0.25 + 0.75 * len(doc) / mean))
    q = embed([query])[0]
    cosine = [float(np.dot(row, q)) for row in embed(texts)]
    fused = [0.0] * n
    for scores, hits in ((words, [i for i in range(n) if words[i] > 0]), (cosine, range(n))):
        for rank, i in enumerate(sorted(hits, key=lambda i: (-scores[i], i)), 1):
            fused[i] += 1 / (60 + rank)
    return [(texts[i], fused[i]) for i in sorted(range(n), key=lambda i: (-fused[i], i))]


def test_a_large_collection_is_ranked_as_by_brute_force():
    pick = random.Random(25)
    texts = []
    for i in range(1000):
        words = ["capital"] * pick.choice((0, 0, 1, 2, 3)) + ["porto"] * pick.choice((0, 0, 0, 1, 2))
        texts.append(" ".join(words + ["rio"] * pick.randrange(1, 7) + [f"registo{i}"]))
    col = Collection("geo", embed=scattered)
    col.add("\n\n".join(texts), "registos.txt")
    for query in ("capital porto", "serra"):
        expected = brute_force(query, texts, scattered)
        assert [(p.text, p.score) for p in col.search(query, 1000)] == expected
        assert [(p.text, p.score) for p in col.search(query, 7)] == expected[:7]


def one_direction(texts):
    return np.ones((len(texts), 1), dtype=np.float32)


def test_equal_words_and_equal_meaning_come_in_the_order_added():
    texts = [f"capital registo{i}" for i in range(300)]
    col = Collection("geo", embed=one_direction)
    col.add("\n\n".join(texts), "registos.txt")
    assert [p.text for p in col.search("capital", 300)] == texts
    assert [p.text for p in col.search("serra", 300)] == texts


def test_equal_fused_scores_come_in_the_order_added():
    def crossed(texts):
        """Against the word order: the passage that ends in "b" is the most similar to the query."""
        angles = np.array([0.2 if t.endswith(" a") else 0.1 if t.endswith(" b") else 0.0 for t in texts])
        return np.stack([np.cos(angles), np.sin(angles)], axis=1).astype(np.float32)

    by_words, by_meaning = "capital capital a", "capital rio b"
    for first, second in ((by_words, by_meaning), (by_meaning, by_words)):
        col = Collection("geo", embed=crossed)
        col.add(f"{first}\n\n{second}", "registos.txt")
        hits = col.search("capital", 2)
        assert hits[0].score == hits[1].score
        assert [p.text for p in hits] == [first, second]


def test_identical_passages_come_in_the_order_added():
    row, query = (np.random.default_rng(seed).normal(size=256) for seed in (3, 103))

    def embed(texts):
        rows = np.array([query if t == "pergunta" else row for t in texts], dtype=np.float32)
        return rows / np.linalg.norm(rows, axis=1, keepdims=True)

    col = Collection("geo", embed=embed)
    for i in range(10):
        col.add("o mesmo paragrafo de texto", f"src{i}")
    assert [p.source for p in col.search("pergunta", 10)] == [f"src{i}" for i in range(10)]


def test_two_groups_of_equal_similarity_each_keep_the_order_added():
    def two_groups(texts):
        return np.array([[1, 0] if t == "pergunta" or t.startswith("a ") else [0.6, 0.8] for t in texts],
                        dtype=np.float32)

    texts = [f"{'ab'[i % 2]} registo{i}" for i in range(600)]
    col = Collection("geo", embed=two_groups)
    col.add("\n\n".join(texts), "registos.txt")
    assert [p.text for p in col.search("pergunta", 600)] == texts[::2] + texts[1::2]


def test_many_tied_fused_scores_each_keep_the_order_added():
    def against_the_words(texts):
        """The passage with the most words, so the last by words, is the most similar to the query."""
        angles = np.array([0.0 if t == "capital" else 0.001 * (200 - int(t.split()[-1])) for t in texts])
        return np.stack([np.cos(angles), np.sin(angles)], axis=1).astype(np.float32)

    texts = ["capital " + "rio " * i + f"x {i}" for i in range(200)]
    col = Collection("geo", embed=against_the_words)
    col.add("\n\n".join(texts), "registos.txt")
    hits = col.search("capital", 200)
    tied = [(a, b) for a, b in zip(hits, hits[1:]) if a.score == b.score]
    assert len(tied) == 100
    assert all(texts.index(a.text) < texts.index(b.text) for a, b in tied)


def test_word_search_returns_the_first_added_of_equal_scores():
    texts = [f"capital registo{i}" for i in range(300)]
    col = Collection("geo")
    col.add("\n\n".join(texts), "registos.txt")
    assert [p.text for p in col.search("capital", 4)] == texts[:4]
