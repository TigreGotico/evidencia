"""Open defects, each as the behaviour its issue expects. A fix turns its test into a failure until the mark goes."""
import contextlib
import ipaddress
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
import evidencia.index
from conftest import DOC, StubChat, StubDecision
from evidencia import Config, Evidencia, HttpDecision
from evidencia.index import Collection
from test_api import client_for
from test_embedding_index import OTHER
from test_vector_db import with_db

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
    angles = np.array([0.005 * int(t.split()[-1]) if t[-1].isdigit() else 0.0 for t in texts], dtype=np.float32)
    return np.stack([np.cos(angles), np.sin(angles)], axis=1)


@pytest.mark.xfail(strict=True, reason=ISSUE + "25")
def test_the_best_word_match_that_is_far_in_meaning_is_found_in_a_large_collection():
    # the best word match is the least similar of 300; 20 weaker word matches are among the 200 most similar
    best = "capital capital capital registo 299"
    lines = [f"{'capital' if 150 <= i < 170 else 'rio'} registo {i}" for i in range(299)] + [best]
    memory = Collection("geo", embed=similar_in_order)
    stored, _, _ = with_db(similar_in_order)
    for col in (memory, stored):
        col.add("\n\n".join(lines), "registos.txt")
    assert len(memory.passages) == len(stored.passages) == 300
    assert best in [p.text for p in memory.search("capital", 10)]
    assert best in [p.text for p in stored.search("capital", 10)]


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


def resolves_to(monkeypatch, **hosts):
    """Makes each named host of the example domain resolve to the addresses given for it."""
    real = socket.getaddrinfo

    def getaddrinfo(host, port, *args, **kwargs):
        if host.removesuffix(".example") not in hosts:
            return real(host, port, *args, **kwargs)
        return [info for address in hosts[host.removesuffix(".example")]
                for info in real(address, port, *args, **kwargs)]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


class Redirecting(Reached):
    """Redirects the first URL of ``moves`` and every URL it leads to; answers the others."""
    moves: dict[str, str] = {}
    pins: list[list[str]] = []

    def get(self, url, **kwargs):
        Redirecting.pins.append(self.curl_options[evidencia.api.CurlOpt.RESOLVE])
        reply = super().get(url, **kwargs)
        if url in Redirecting.moves:
            reply.status_code, reply.headers = 302, {"location": Redirecting.moves[url]}
        return reply


@pytest.fixture
def web_double(monkeypatch):
    monkeypatch.setattr(evidencia.api.curl, "Session", Redirecting)
    Reached.urls, Redirecting.moves, Redirecting.pins = [], {}, []
    return Redirecting


def refused(url, **cfg):
    r = client_for(allow_url_ingest=True, **cfg).post("/v1/collections/c/documents", json={"source": "x", "url": url})
    return r.status_code == 422 and "allow_private_url_ingest" in r.json()["detail"]


@pytest.mark.parametrize("host", [
    "172.16.0.1", "172.31.255.254", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1", "240.0.0.1",
    "2130706433", "127.1", "[::]", "[::ffff:127.0.0.1]", "[::ffff:10.0.0.1]", "[fc00::1]", "[fe80::1]", "[ff02::1]",
    "[64:ff9b::a00:1]", "[::ffff:224.0.0.1]",
    "[fec0::1]", "[2002:7f00:1::1]", "192.0.0.8", "[3fff::1]",
    "user:password@127.0.0.1", "93.184.215.14@127.0.0.1",
])
def test_url_ingest_refuses_an_address_that_is_not_public(web_double, host):
    assert refused(f"http://{host}/x")
    assert web_double.urls == []


@pytest.mark.parametrize("addresses", [["10.1.2.3"], ["93.184.215.14", "127.0.0.1"], ["::1"]])
def test_url_ingest_refuses_a_name_with_any_private_address(monkeypatch, web_double, addresses):
    resolves_to(monkeypatch, internal=addresses)
    assert refused("https://internal.example/x")
    assert web_double.urls == []


@pytest.mark.parametrize("location", ["http://127.0.0.1/x", "//127.0.0.1/x", "http://internal.example/x"])
def test_url_ingest_refuses_a_redirect_to_a_private_address(monkeypatch, web_double, location):
    resolves_to(monkeypatch, public=["93.184.215.14"], internal=["192.168.1.1"])
    web_double.moves = {"http://public.example/a": "http://public.example/b", "http://public.example/b": location}
    assert refused("http://public.example/a")
    assert web_double.urls == ["http://public.example/a", "http://public.example/b"]


def test_url_ingest_fetches_a_public_name_pinned_to_the_checked_addresses(monkeypatch, web_double):
    resolves_to(monkeypatch, public=["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"])
    assert ingest_status(client_for(allow_url_ingest=True), "https://public.example/x") == 200
    assert web_double.pins == [["*:443:93.184.215.14,[2606:2800:21f:cb07:6820:80da:af6b:8b2c]"]]


def test_url_ingest_connects_to_the_resolved_address_without_a_proxy(monkeypatch, loopback_urls):
    # curl cannot look .example names up, so only the pinned address can answer
    resolves_to(monkeypatch, pinned=["127.0.0.1"])
    for name in ("http_proxy", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    monkeypatch.delenv("no_proxy", raising=False)
    client = client_for(allow_url_ingest=True, allow_private_url_ingest=True)
    assert ingest_status(client, loopback_urls[0].replace("127.0.0.1", "pinned.example")) == 200


def test_url_ingest_hands_curl_the_url_as_it_was_checked(web_double):
    assert ingest_status(client_for(allow_url_ingest=True), "http://93.184.215.14\t/x?q=1#part") == 200
    assert web_double.urls == ["http://93.184.215.14/x?q=1"]


@pytest.mark.parametrize("url", ["file://localhost/etc/hostname", "ftp://93.184.215.14/x", "93.184.215.14/x",
                                 "http://[/x", "http://93.184.215.14:99999/x"])
def test_url_ingest_takes_only_valid_http_urls(web_double, url):
    client = client_for(allow_url_ingest=True, allow_private_url_ingest=True)
    assert ingest_status(client, url) == 422
    assert web_double.urls == []


def test_a_request_cannot_allow_private_addresses_for_itself(web_double):
    body = {"source": "x", "url": "http://127.0.0.1/x", "allow_private_url_ingest": True}
    assert client_for(allow_url_ingest=True).post("/v1/collections/c/documents", json=body).status_code == 422
    assert web_double.urls == []


@pytest.mark.parametrize("host", ["[2002:7f00:1::1]", "[2001:0:4136:e378:8000:63bf:80ff:fffe]"])
def test_url_ingest_refuses_loopback_carried_in_an_address_that_python_calls_global(monkeypatch, web_double, host):
    # as older Python releases do for 6to4 and Teredo
    monkeypatch.setattr(ipaddress.IPv6Address, "is_global", property(lambda self: True))
    assert refused(f"http://{host}/x")
    assert web_double.urls == []


@pytest.mark.parametrize("redirected", [False, True])
def test_url_ingest_refuses_a_host_with_two_at_signs(monkeypatch, web_double, redirected):
    resolves_to(monkeypatch, public=["93.184.215.14"])
    url = "http://a@b@public.example/x"
    if redirected:
        web_double.moves = {"http://public.example/a": url}
        url = "http://public.example/a"
    r = client_for(allow_url_ingest=True).post("/v1/collections/c/documents", json={"source": "x", "url": url})
    assert (r.status_code, r.json()["detail"]) == (422, "the URL is not valid")
    assert web_double.urls == ([url] if redirected else [])


def test_url_ingest_answers_502_to_any_curl_error(monkeypatch):
    class Broken(Reached):
        def get(self, url, **kwargs):
            raise evidencia.api.CurlError("broken")

    monkeypatch.setattr(evidencia.api.curl, "Session", Broken)
    assert ingest_status(client_for(allow_url_ingest=True), "http://93.184.215.14/x") == 502


@pytest.mark.parametrize("redirects, status", [(5, 200), (6, 422)])
def test_url_ingest_follows_at_most_five_redirects(web_double, redirects, status):
    urls = [f"http://93.184.215.14/{i}" for i in range(redirects + 1)]
    web_double.moves = dict(zip(urls, urls[1:]))
    assert ingest_status(client_for(allow_url_ingest=True), urls[0]) == status


@pytest.mark.parametrize("first_hop, timeouts", [(3, [28, 23, 18]), (40, [28, 0.001, 0.001])])
def test_url_ingest_has_one_deadline_for_lookups_and_redirects(monkeypatch, web_double, first_hop, timeouts):
    clock, given = [0.0], []
    resolves_to(monkeypatch, public=["93.184.215.14"])
    resolve = socket.getaddrinfo

    def slow_lookup(*args, **kwargs):
        clock[0] += 2
        return resolve(*args, **kwargs)

    class Slow(web_double):
        def get(self, url, **kwargs):
            given.append(kwargs["timeout"])
            clock[0] += first_hop if len(given) == 1 else 3
            return super().get(url, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", slow_lookup)
    monkeypatch.setattr(evidencia.api, "time", SimpleNamespace(monotonic=lambda: clock[0], perf_counter=time.perf_counter))
    monkeypatch.setattr(evidencia.api.curl, "Session", Slow)
    urls = [f"http://public.example/{i}" for i in range(3)]
    web_double.moves = dict(zip(urls, urls[1:]))
    assert ingest_status(client_for(allow_url_ingest=True), urls[0]) == 200
    assert given == timeouts
