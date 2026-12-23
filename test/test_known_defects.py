"""Open defects, each as the behaviour its issue expects. A fix turns its test into a failure until the mark goes."""
import contextlib
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import evidencia.api
import evidencia.decision
import evidencia.index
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
    memory = Collection("geo", embed=similar_in_order)
    memory.add("\n\n".join(lines), "registos.txt")
    Store(tmp_path, "angles", 2).save(memory)
    stored = Store(tmp_path, "angles", 2).load(similar_in_order)["geo"]
    for col in (memory, stored):
        assert len(col.passages) == 1000
        assert best in [p.text for p in col.search("capital", 10)]


def bytes_written():
    """The bytes this process has passed to write calls."""
    return int(Path("/proc/self/io").read_text().split("wchar: ")[1].split()[0])


def stored_engine(path):
    return Evidencia(Config(data_dir=str(path)), decision=StubDecision(), chat=StubChat(), sources={})


@pytest.mark.xfail(strict=True, reason=ISSUE + "26")
def test_adding_a_document_does_not_index_or_write_the_earlier_ones_again(monkeypatch, tmp_path):
    indexed = []

    class CountingBM25(evidencia.index.BM25CorpusSolver):
        def load_corpus(self, corpus):
            indexed.extend(corpus)
            super().load_corpus(corpus)

    monkeypatch.setattr(evidencia.index, "BM25CorpusSolver", CountingBM25)
    large = "\n\n".join(f"registo {i} " + "palavra " * 20 for i in range(2000))
    engine = stored_engine(tmp_path)
    _, first = engine.add_document("geo", large, "geo.txt")
    indexed.clear()
    before = bytes_written()
    engine.add_document("geo", OTHER, "outro.txt")
    written = bytes_written() - before
    assert (len({p.text for p in first} & set(indexed)), written < len(large) // 2) == (0, True)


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
