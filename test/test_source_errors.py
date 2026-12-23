"""An outage of a source and a fault are two conditions, and neither takes the request down."""
import json
import logging
import threading
import time

import numpy as np
import pytest
import requests
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from conftest import DOC, StubChat, StubDecision
from evidencia import Config, Evidencia
from evidencia.api import create_app
from evidencia.sources import (ArquivoPt, CarrisMetropolitana, DadosGov, DnsPt, Gleif, Ipma, RtpNoticias, SourceFault, SourceUnavailable, Wikipedia,
                               build_sources)
from test_gov_sources import RSS, cm_route
from test_sources import STOPWORDS, FakeHttp, wiki_route

DEEP = b"[" * 100_000
LONG_LABEL = f"{'a' * 64}.pt"


def client_with(*sources):
    engine = Evidencia(Config(), decision=StubDecision(), chat=StubChat(), sources={s.name: s for s in sources})
    client = TestClient(create_app(engine=engine))
    assert client.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC}).status_code == 200
    return client


def errors_of(source, question, *others):
    """The error of each source in the reply to /v1/retrieve."""
    client = client_with(source, *others)
    response = client.post("/v1/retrieve", json={"question": question, "collection": "geo",
                                                 "sources": [s.name for s in (source, *others)]})
    assert response.status_code == 200 and response.json()["passages"]
    return [s["error"] for s in response.json()["sources"]][1:]


def logged(caplog):
    return [r for r in caplog.records if r.levelno == logging.ERROR]


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    return now


class Whois:
    def __init__(self, reply):
        self.blocks = [reply]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def sendall(self, data):
        pass

    def recv(self, size):
        return self.blocks.pop() if self.blocks else b""


def whois(reply):
    source = DnsPt(None, STOPWORDS)
    source.connect = lambda server, timeout: Whois(reply)
    return source


def test_a_parser_error_is_a_fault_logged_with_its_traceback_and_does_not_pause(monkeypatch, caplog):
    def page(self, pageid):
        None.get("extract")     # runs on a ContextPool thread
    monkeypatch.setattr(Wikipedia, "page", page)
    source = Wikipedia(FakeHttp(wiki_route), STOPWORDS)
    before = REGISTRY.get_sample_value("evidencia_source_faults_total", {"source": "pt.wikipedia"}) or 0
    for question in ("Lisboa", "Porto", "Faro", "Braga", "Beja"):
        with pytest.raises(SourceFault, match="AttributeError"):
            source.search(question, 2)
    assert len(logged(caplog)) == 5 and logged(caplog)[0].exc_info[1].__cause__.__traceback__
    health = source.health()
    assert (health["faults"], health["failures"], health["paused_for_s"], health["fetches"]) == (5, 0, 0, 5)
    assert health["last_error"] is None
    # the innermost line inside the package, not the one of this test
    assert health["last_fault"].startswith("pt.wikipedia: AttributeError at sources/mediawiki.py:")
    assert REGISTRY.get_sample_value("evidencia_source_faults_total", {"source": "pt.wikipedia"}) - before == 5


def test_the_line_of_a_fault_is_in_the_package_when_the_standard_library_raised():
    source = RtpNoticias(FakeHttp(lambda url, params: RSS), STOPWORDS)
    source.fetch = lambda question: json.loads(5)
    with pytest.raises(SourceFault):
        source.search("Lisboa", 2)
    assert source.health()["last_fault"].startswith("rtp-noticias: TypeError at sources/base.py:")


@pytest.mark.parametrize("error", [KeyError, TypeError, AttributeError, ValueError, ZeroDivisionError, OverflowError,
                                   RecursionError, NotImplementedError])
def test_a_bug_before_the_request_is_a_fault_and_the_request_is_answered(monkeypatch, caplog, error):
    def terms(self, question):
        raise error("bug")
    monkeypatch.setattr(Wikipedia, "terms", terms)
    monkeypatch.setattr(Wikipedia, "names", lambda self, question: [])
    source = Wikipedia(FakeHttp(wiki_route), STOPWORDS)
    assert errors_of(source, "Qual é a capital?") == ["fault"]
    assert [r.exc_info[1].__cause__.__class__ for r in logged(caplog)] == [error]
    assert (source.health()["faults"], source.health()["failures"]) == (1, 0)
    assert "capital" not in source.health()["last_fault"]


def test_an_interrupt_is_not_a_fault():
    source = Wikipedia(FakeHttp(wiki_route), STOPWORDS)

    class Interrupt(BaseException):
        pass

    def fetch(question):
        raise Interrupt
    source.fetch = fetch
    with pytest.raises(Interrupt):
        source.search("Lisboa", 2)
    assert source.health()["faults"] == 0


def test_a_question_that_cannot_be_put_in_a_request_leaves_the_source_unavailable():
    assert errors_of(whois(b""), f"Qual é a capital de {LONG_LABEL}?") == ["unavailable"]


@pytest.mark.parametrize("transport", ["requests", "curl_cffi"])
def test_a_redirect_to_an_invalid_url_is_unavailable(transport):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://[invalid/")
            self.end_headers()

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        source = build_sources(["dados.gov.pt"], "test", STOPWORDS, "pt-PT", 5, transport=transport)["dados.gov.pt"]
        source.api = f"http://127.0.0.1:{server.server_address[1]}/"
        assert errors_of(source, "Qual é a capital?") == ["unavailable"]
        assert source.health()["faults"] == 0
    finally:
        server.shutdown()


@pytest.mark.parametrize("reply", [b"<html>not json", b"\xff\xfe\x00"])
def test_a_reply_that_cannot_be_decoded_is_unavailable_and_not_a_fault(reply):
    source = Wikipedia(FakeHttp(lambda url, params: reply), STOPWORDS)
    with pytest.raises(SourceUnavailable) as e:
        source.search("Lisboa", 2)
    assert not isinstance(e.value, SourceFault)
    assert (source.health()["failures"], source.health()["faults"]) == (1, 0)


def test_a_fault_neither_counts_towards_a_pause_nor_ends_a_run_of_outages():
    reply = [requests.ConnectionError("down")]
    source = Wikipedia(FakeHttp(lambda url, params: reply[0]), STOPWORDS)
    for question, answer in (("Lisboa", None), ("Porto", None), ("Faro", {"error": 1}), ("Braga", None)):
        reply[0] = requests.ConnectionError("down") if answer is None else answer
        assert source.health()["paused_for_s"] == 0
        with pytest.raises(SourceUnavailable):
            source.search(question, 2)
    assert source.health()["paused_for_s"] == 60 and source.health()["consecutive_failures"] == 3


def hostile_feed(date):
    return RSS.replace(RSS[RSS.index(b"<pubDate>") + 9:RSS.index(b"</pubDate>")], date)


@pytest.mark.parametrize("source, question", [
    (lambda: RtpNoticias(FakeHttp(lambda url, params: hostile_feed(b"Mon, 1 Jan 99999999999999999999 00:00:00 GMT")),
                         STOPWORDS), "Qual é a capital?"),
    (lambda: CarrisMetropolitana(FakeHttp(
        lambda url, params: b'[{"active_period": [{"start": 1, "end": 1e999}], "informed_entity": '
                            b'[{"route_id": "3210"}]}]' if url.endswith("/alerts") else cm_route(url, params)),
        STOPWORDS), "Há alertas na linha 3210 da capital?"),
    (lambda: Wikipedia(FakeHttp(lambda url, params: DEEP), STOPWORDS), "Qual é a capital?"),
], ids=["rss-year", "carris-end", "deep-json"])
def test_a_hostile_reply_is_a_fault_and_the_other_sources_answer(source, question):
    other = Wikipedia(FakeHttp(wiki_route), STOPWORDS)
    other.name = "other"
    assert errors_of(source(), question, other) == ["fault", None]


@pytest.mark.parametrize("bad", [{}, {"data": None}, {"data": [1]},
                                 b'{"data": [{"classWindSpeed": 1e999, "descClassWindSpeedDailyPT": "x"}]}', DEEP],
                         ids=["no-data", "null", "number", "overflow", "deep"])
def test_a_kept_list_survives_a_fault_and_is_not_read_again_at_once(clock, caplog, bad):
    reply = [{"data": [{"classWindSpeed": "1", "descClassWindSpeedDailyPT": "Fraco"}]}]
    http = FakeHttp(lambda url, params: reply[0])
    source = Ipma(http, STOPWORDS)
    kept = source.wind_classes
    reply[0] = bad
    clock[0] += source.lists_ttl
    for _ in range(5):
        assert source.wind_classes == kept
    assert len(http.calls) == 2
    health = source.health()
    assert (health["faults"], health["failures"], health["paused_for_s"]) == (1, 0, 0)
    assert len(logged(caplog)) == 1


@pytest.mark.parametrize("same_question", [True, False])
def test_readers_of_one_faulting_fetch_count_and_log_it_once(monkeypatch, caplog, same_question):
    def slow(url, params):
        time.sleep(0.3)
        return RSS

    def item(*args):
        raise KeyError("title")
    monkeypatch.setattr("evidencia.sources.rss.Document", item)
    http = FakeHttp(slow)
    source = RtpNoticias(http, STOPWORDS)
    errors = []

    def ask(i):
        try:
            source.search("Notícia?" if same_question else f"Notícia {i}?", 2)
        except Exception as e:
            errors.append(type(e))
    threads = [threading.Thread(target=ask, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [SourceFault] * 20 and len(http.calls) == 1
    assert source.health()["faults"] == 1 and len(logged(caplog)) == 1


@pytest.mark.parametrize("reply, error, failures, faults", [
    (b"", SourceUnavailable, 1, 0),
    (b"WHOIS LIMIT EXCEEDED\n", SourceUnavailable, 1, 0),
    (b"Domain: x\n" * 3, SourceUnavailable, 1, 0),        # over the cap
    (b"unexpected banner", SourceFault, 0, 1),
], ids=["empty", "limit", "cap", "unknown"])
def test_a_whois_reply_with_no_record(reply, error, failures, faults):
    source = whois(reply)
    source.max_bytes = 25
    with pytest.raises(SourceUnavailable) as e:
        source.search("sapo.pt?", 2)
    assert type(e.value) is error
    assert (source.health()["failures"], source.health()["faults"]) == (failures, faults)


def wiki_reply(**changed):
    page = {"pageid": 1, "title": "Lisboa", "extract": "Lisboa é a capital.", "fullurl": "https://pt.wikipedia.org"}
    return lambda url, params: {"query": {"pages": [page | changed], "search": [{"pageid": 1}]}}


def arquivo_reply(url, params):
    if url == ArquivoPt.api:
        return {"response_items": [{"title": ["a"], "linkToArchive": "https://arquivo.pt/wayback/1/a",
                                    "linkToExtractedText": "https://arquivo.pt/textextracted?a"}]}
    return "Lisboa é a capital.".encode()


def gleif_reply(url, params):
    return {"data": [{"id": "x", "attributes": {"lei": "x", "entity": {"legalName": {"name": {"a": 1}}}}}]}


def dados_reply(page):
    return lambda url, params: (b'{"data": [{"id": "1", "title": "Capital", "description": "Lisboa capital", "page": '
                                + page + b"}]}")


@pytest.mark.parametrize("source", [
    lambda: Gleif(FakeHttp(gleif_reply), STOPWORDS),
    lambda: ArquivoPt(FakeHttp(arquivo_reply), STOPWORDS),
    lambda: Wikipedia(FakeHttp(wiki_reply(title=["a"])), STOPWORDS),
    lambda: Wikipedia(FakeHttp(wiki_reply(fullurl="https://\ud800")), STOPWORDS),
    lambda: DadosGov(FakeHttp(dados_reply(b"NaN")), STOPWORDS),
    lambda: DadosGov(FakeHttp(dados_reply(b"1e999")), STOPWORDS),
    lambda: DadosGov(FakeHttp(dados_reply(rb'"\ud800"')), STOPWORDS),
], ids=["gleif-object", "arquivo-list", "wiki-list", "wiki-surrogate", "nan", "overflow", "dados-surrogate"])
def test_a_reply_that_cannot_make_a_passage_is_a_fault(source):
    broken, other = source(), Wikipedia(FakeHttp(wiki_route), STOPWORDS)
    other.name = "other"
    question = "Qual é a capital, segundo a Empresa Lisboa?"
    assert errors_of(broken, question, other) == ["fault", None]
    assert (broken.health()["faults"], broken.health()["failures"]) == (1, 0)

    def refuse(constant):
        raise ValueError(constant)
    stream = client_with(broken, other).post("/v1/answer/stream",
                                             json={"question": question, "sources": [broken.name, "other"]}).text
    events = [json.loads(line[6:], parse_constant=refuse) for line in stream.splitlines() if line.startswith("data: ")]
    assert [s["error"] for s in events[-1]["sources"]] == ["fault", None]


def test_a_catalogue_entry_with_a_null_page_is_a_passage():
    source = DadosGov(FakeHttp(dados_reply(b"null")), STOPWORDS)
    assert source.search("capital", 1)[0].url == ""


def test_a_dead_embedder_fails_the_request_and_no_source():
    down = [True]

    def embed(texts):
        if down[0]:
            raise requests.ConnectionError("embedding server down")
        return np.ones((len(texts), 3), dtype=np.float32) / 3 ** 0.5
    sources = [Wikipedia(FakeHttp(wiki_route), STOPWORDS, embed=embed) for _ in range(2)]
    sources[1].name = "other"
    client = client_with(*sources)
    body = {"sources": [s.name for s in sources]}
    for question in ("Lisboa", "Porto", "Faro", "Braga"):
        assert client.post("/v1/retrieve", json=body | {"question": question}).status_code == 500
    for source in sources:
        health = source.health()
        assert (health["failures"], health["faults"], health["consecutive_failures"], health["paused_for_s"]) \
            == (0, 0, 0, 0)
    down[0] = False
    response = client.post("/v1/retrieve", json=body | {"question": "Lisboa"})
    assert [s["error"] for s in response.json()["sources"]] == [None, None]


def test_a_value_error_of_ours_in_the_send_is_a_fault_with_its_traceback(caplog):
    source = Wikipedia(FakeHttp(lambda url, params: ValueError("ours")), STOPWORDS)
    with pytest.raises(SourceFault, match="ours"):
        source.search("Lisboa", 2)
    assert logged(caplog)[0].exc_info[1].__cause__.__traceback__
    assert (source.health()["faults"], source.health()["failures"]) == (1, 0)


@pytest.mark.parametrize("path, body", [
    ("/v1/retrieve", {"question": "capital \ud800", "collection": "geo"}),
    ("/v1/context", {"question": "capital \ud800", "collection": "geo"}),
    ("/v1/answer", {"question": "capital \ud800", "collection": "geo"}),
    ("/v1/answer/stream", {"question": "capital \ud800", "collection": "geo"}),
    ("/v1/vector_stores/geo/search", {"query": "capital \ud800"}),
    ("/v1/vector_stores/geo/search", {"query": ["capital", "\ud800"]}),
    ("/v1/check/grounding", {"question": "capital \ud800", "evidence": ["Lisboa."], "answer": "Lisboa."}),
])
def test_a_question_with_half_a_surrogate_pair_is_refused(path, body):
    client = client_with(Wikipedia(FakeHttp(wiki_route), STOPWORDS))
    response = client.post(path, content=json.dumps(body), headers={"content-type": "application/json"})
    assert response.status_code == 422 and "unicode string" in json.dumps(response.json())
