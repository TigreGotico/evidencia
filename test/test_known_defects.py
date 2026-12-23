"""Open defects, each as the behaviour its issue expects. A fix turns its test into a failure until the mark goes."""
import contextlib
import random
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import evidencia.api
import evidencia.decision
import evidencia.pipeline
from conftest import DOC, StubChat, StubDecision
from evidencia import Config, Evidencia, HttpDecision
from evidencia.index import Collection
from evidencia.store import Store
from test_api import client_for
from test_embedding_index import OTHER

ISSUE = "https://github.com/TigreGotico/evidencia/issues/"


class TruthfulGrounding(StubDecision):
    """Grounds an answer only when the evidence it is shown holds the fact."""

    def ask(self, state, questions):
        answers = super().ask(state, questions)
        if "grounded" in questions:
            answers["grounded"]["noul"] = 0.9 if any("século XIII" in e for e in state["evidence"]) else 0.1
        return answers


@pytest.mark.xfail(strict=True, reason=ISSUE + "24")
def test_an_answer_that_cites_the_wrong_passage_is_not_returned(make_engine):
    chat = StubChat("Lisboa é a capital desde o século XIII [2].")
    result = make_engine(decision=TruthfulGrounding(keyword="século"), chat=chat).answer(
        "Desde que século é Lisboa a capital?", "geo")
    assert "século XIII" in result["evidence"][0]["text"] and len(result["evidence"]) == 2
    assert (result["answer"], result["abstained_at"]) == (None, "grounded")


def test_an_answer_that_cites_the_supporting_passage_is_returned(make_engine):
    chat = StubChat("Lisboa é a capital desde o século XIII [1].")
    result = make_engine(decision=TruthfulGrounding(keyword="século"), chat=chat).answer(
        "Desde que século é Lisboa a capital?", "geo")
    assert "século XIII" in result["evidence"][0]["text"] and len(result["evidence"]) == 2
    assert (result["answer"], result["abstained_at"]) == (chat.reply, None)


def similar_in_order(texts):
    """A passage that ends in a higher number is less similar to the query, which ends in none."""
    angles = np.array([0.003 * int(t.split()[-1]) if t[-1].isdigit() else 0.0 for t in texts], dtype=np.float32)
    return np.stack([np.cos(angles), np.sin(angles)], axis=1)


def test_the_best_word_match_that_is_far_in_meaning_is_found_in_a_large_collection(tmp_path):
    # The best word match is the least similar of 1,000. Fused over every passage it ranks 6th. With the similarity
    # ranking cut anywhere from 140 to 999 passages, 10 weaker word matches among the 140 most similar push it out of
    # the first 10. The 15 stronger word matches are too far in meaning to pass it either way.
    best = "capital capital capital registo 999"
    words = dict.fromkeys(range(130, 140), "capital rio rio") | dict.fromkeys(range(984, 999), "capital capital rio")
    lines = [f"{words.get(i, 'rio rio rio')} registo {i}" for i in range(999)] + [best]
    for store in (Store(), Store(tmp_path, "angles", 2)):
        col = Collection("geo", similar_in_order, store)
        col.add("\n\n".join(lines), "registos.txt")
        assert col.count == 1000
        assert best in [p.text for p in col.search("capital", 10)]


class RareFirst:
    """An embedder for which the passage that starts with "raro" is the most similar to such a query."""
    id = "rare-first"

    def __init__(self, model):
        pass

    def load(self):
        return 2

    def __call__(self, texts):
        return np.array([[1, 0] if t.startswith("raro") else [0, 1] for t in texts], dtype=np.float32)


def used():
    """The bytes this process has passed to read and write calls, and its CPU seconds."""
    io = dict(line.split(": ") for line in Path("/proc/self/io").read_text().splitlines())
    return np.array([int(io["rchar"]) + int(io["wchar"]), time.process_time()])


def random_text(rng, words):
    return " ".join("".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=8)) for _ in range(words))


def stored_engine(path, **cfg):
    return Evidencia(Config(data_dir=str(path), **cfg), decision=StubDecision(), chat=StubChat(), sources={})


def cost_of_an_add(engine, passages):
    """The mean bytes and CPU seconds of an add, and of the search after it, in a collection of ``passages``."""
    rng = random.Random(passages)
    engine.add_document("geo", "\n\n".join(random_text(rng, 20) for _ in range(passages)), "geo.txt")
    add = search = np.zeros(2)
    for i in range(100):
        rare = f"raro{i}"
        before = used()
        engine.add_document("geo", f"{rare} {random_text(rng, 20)}", f"{i}.txt")
        between = used()
        assert [p.source for p in engine.collection("geo").search(rare, 1)] == [f"{i}.txt"]
        add, search = add + between - before, search + used() - between
    return add / 100, search / 100


@pytest.mark.parametrize("model", [None, "m"], ids=["bm25", "hybrid"])
def test_the_cost_of_an_added_document_does_not_grow_with_the_collection(tmp_path, monkeypatch, model):
    # random text, so compressing a rewritten file does not hide its size; a search after each add, so an index built
    # at search time counts. The collections differ 16 times in size
    monkeypatch.setattr(evidencia.pipeline, "Embedder", RareFirst)
    small, small_search = cost_of_an_add(stored_engine(tmp_path / "small", embedding_model=model), 500)
    large, large_search = cost_of_an_add(stored_engine(tmp_path / "large", embedding_model=model), 8000)
    assert (large < 3 * small).all(), (small, large)
    if model is None:       # a hybrid search reads every vector
        assert (large_search < 3 * small_search).all(), (small_search, large_search)


def test_documents_added_one_by_one_are_all_found_also_after_a_restart(tmp_path):
    engine = stored_engine(tmp_path)
    engine.add_document("geo", DOC, "geo.txt")
    engine.add_document("geo", OTHER, "outro.txt")
    for col in (engine.collection("geo"), stored_engine(tmp_path).collection("geo")):
        assert [p.source for p in col.search("templo romano", 1)] == ["outro.txt"]
        assert [p.source for p in col.search("capital Portugal", 1)] == ["geo.txt"]


@pytest.mark.xfail(strict=True, reason=ISSUE + "27")
def test_a_batch_of_states_goes_to_the_decision_server_in_one_request(monkeypatch):
    posts = []

    class Reply:
        status_code = 200

        def __init__(self, questions):
            self.questions = questions

        def raise_for_status(self):
            pass

        def json(self):
            return {"answers": {q: {"type": "noul", "noul": 0.5} for q in self.questions}}

    class Session:
        def post(self, url, json=None, data=None, **kwargs):
            posts.append(json or data)
            return Reply(json.get("questions", {}) if json else {})

    monkeypatch.setattr(evidencia.decision.requests, "Session", Session)
    items = [({"passage": f"trecho-{i}"}, {"select": {"type": "noul"}}) for i in range(8)]
    # the reply schema of a batch is the fix's to define, so only the requests are counted
    with contextlib.suppress(Exception):
        HttpDecision("http://decision").ask_many(items)
    assert len(posts) == 1
    assert all(f"trecho-{i}" in str(posts[0]) for i in range(8))


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Lisboa.")

    def log_message(self, *args):
        pass


class IPv6Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


@pytest.fixture
def loopback_urls():
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Page), IPv6Server(("::1", 0), Page)]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    v4, v6 = (server.server_address[1] for server in servers)
    yield [f"http://127.0.0.1:{v4}/x", f"http://localhost:{v4}/x", f"http://[::1]:{v6}/x"]
    for server in servers:
        server.shutdown()


class Reached(evidencia.api.curl.Session):
    """Answers each GET itself, for a host that no test can reach."""
    urls: list[str] = []

    def get(self, url, **kwargs):
        Reached.urls.append(url)
        return SimpleNamespace(status_code=200, content=b"Lisboa.", headers={})


def ingest_status(client, url):
    return client.post("/v1/collections/c/documents", json={"source": "x", "url": url}).status_code


@pytest.mark.xfail(strict=True, reason=ISSUE + "28")
def test_url_ingest_refuses_loopback_and_private_addresses(monkeypatch, loopback_urls):
    client = client_for(allow_url_ingest=True)
    statuses = {url: ingest_status(client, url) for url in loopback_urls}
    monkeypatch.setattr(evidencia.api.curl, "Session", Reached)
    statuses |= {url: ingest_status(client, url) for url in ("http://10.0.0.1/x", "http://192.168.0.1/x")}
    assert statuses == dict.fromkeys(statuses, 422)


def test_url_ingest_fetches_a_public_address(monkeypatch):
    monkeypatch.setattr(evidencia.api.curl, "Session", Reached)
    Reached.urls = []
    assert ingest_status(client_for(allow_url_ingest=True), "http://93.184.215.14/x") == 200
    assert Reached.urls == ["http://93.184.215.14/x"]
