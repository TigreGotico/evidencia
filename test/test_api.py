import pytest
from fastapi.testclient import TestClient

from conftest import DOC, StubChat, StubDecision
from evidencia import Config, Evidencia
from evidencia.api import create_app
from evidencia.protocol import MAX_BATCH_REQUESTS

Q = "Qual é a capital de Portugal?"


def client_for(decision=None, chat=None, **cfg):
    engine = Evidencia(Config(**cfg), decision=decision or StubDecision(), chat=chat or StubChat())
    return TestClient(create_app(engine=engine))


@pytest.fixture
def client():
    c = client_for()
    assert c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC}).status_code == 200
    return c


def test_ingest_reports_passage_counts():
    c = client_for()
    r = c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    assert r.json() == {"collection": "geo", "source": "geo.txt", "passages": 4, "total": 4}
    assert c.get("/v1/collections").json() == {"geo": {"passages": 4, "sources": ["geo.txt"]}}


def test_answer_round_trip(client):
    r = client.post("/v1/answer", json={"collection": "geo", "question": Q})
    body = r.json()
    assert r.status_code == 200
    assert body["answer"] == "Lisboa."
    assert body["gates"] == "applied"
    assert [p["text"] for p in body["evidence"]] == ["Lisboa é a capital de Portugal desde o século XIII."]
    assert body["sufficient"] == {"p": 0.9, "threshold": 0.5, "passed": True}


def test_context_does_not_generate():
    chat = StubChat()
    c = client_for(chat=chat)
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    body = c.post("/v1/context", json={"collection": "geo", "question": Q}).json()
    assert body["abstain"] is False and len(body["evidence"]) == 1
    assert chat.prompts == []


def test_retrieve_scores_every_passage(client):
    body = client.post("/v1/retrieve", json={"collection": "geo", "question": Q, "k": 4}).json()
    assert body["gates"] == "applied"
    assert {p["p_select"] for p in body["passages"]} <= {0.9, 0.1}
    assert body["passages"][0]["p_select"] == 0.9


def test_check_grounding():
    c = client_for(decision=StubDecision(grounded=0.25))
    r = c.post("/v1/check/grounding", json={"question": Q, "evidence": ["Lisboa é a capital."], "answer": "Porto."})
    assert r.json() == {"p": 0.25, "threshold": 0.8, "passed": False}


def test_unknown_collection_is_404(client):
    assert client.post("/v1/answer", json={"collection": "nope", "question": Q}).status_code == 404
    assert client.delete("/v1/collections/nope").status_code == 404


def test_fail_closed_is_503_and_hides_the_cause(caplog):
    c = client_for(decision=StubDecision(down=True), fail_open=False)
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    r = c.post("/v1/answer", json={"collection": "geo", "question": Q})
    assert r.status_code == 503
    assert r.json() == {"detail": "decision backend unavailable", "error": {"message": "decision backend unavailable"}}
    assert "stub is down" in caplog.text


@pytest.mark.parametrize("path", ["/v1/answer", "/v1/context", "/v1/retrieve"])
def test_a_down_backend_is_503_by_default(path):
    c = client_for(decision=StubDecision(down=True))
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    r = c.post(path, json={"collection": "geo", "question": Q})
    assert r.status_code == 503
    assert r.json()["detail"] == "decision backend unavailable"


def test_a_backend_down_at_the_grounding_check_is_503_without_an_answer_by_default():
    c = client_for(decision=StubDecision(down_for={"grounded"}))
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    r = c.post("/v1/answer", json={"collection": "geo", "question": Q})
    assert r.status_code == 503
    assert "answer" not in r.json() and r.json()["detail"] == "decision backend unavailable"


def test_missing_generator_is_502_and_hides_the_cause(caplog):
    engine = Evidencia(Config(generator=None), decision=StubDecision())
    c = TestClient(create_app(engine=engine))
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    r = c.post("/v1/answer", json={"collection": "geo", "question": Q})
    assert r.status_code == 502
    assert r.json() == {"detail": "generator unavailable", "error": {"message": "generator unavailable"}}
    assert "no generator configured" in caplog.text


def test_bearer_auth():
    c = client_for(api_key="k1")
    doc = {"source": "geo.txt", "text": DOC}
    assert c.post("/v1/collections/geo/documents", json=doc).status_code == 401
    assert c.post("/v1/collections/geo/documents", json=doc,
                  headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.post("/v1/collections/geo/documents", json=doc,
                  headers={"Authorization": "Bearer k1"}).status_code == 200
    health = c.get("/health").json()
    assert health == {"status": "ok", "version": health["version"], "decision_reachable": True}
    assert c.get("/v1/status").status_code == 401


def test_url_ingest_is_off_by_default():
    r = client_for().post("/v1/collections/geo/documents", json={"source": "x", "url": "http://127.0.0.1:1/"})
    assert r.status_code == 403


def test_text_xor_url():
    c = client_for()
    assert c.post("/v1/collections/geo/documents", json={"source": "x"}).status_code == 422
    assert c.post("/v1/collections/geo/documents",
                  json={"source": "x", "text": "a", "url": "http://x"}).status_code == 422


def test_file_upload_detects_format_and_rejects_bad_text():
    c = client_for()
    r = c.post("/v1/collections/geo/files", files={"file": ("notas.md", b"# Notas\n\nLisboa tem sete colinas.")})
    assert r.json()["passages"] == 1
    assert c.get("/v1/collections").json()["geo"]["sources"] == ["notas.md"]
    r = c.post("/v1/collections/geo/files", files={"file": ("mau.txt", b"\xff\xfe\xfa")})
    assert r.status_code == 422
    r = c.post("/v1/collections/geo/files", files={"file": ("dados.bin", b"abc")})
    assert r.status_code == 422


def test_document_too_large_is_413():
    c = client_for(max_document_bytes=10)
    r = c.post("/v1/collections/geo/documents", json={"source": "x", "text": "a" * 11})
    assert r.status_code == 413


def test_delete_document(client):
    r = client.delete("/v1/collections/geo/documents/geo.txt")
    assert r.json() == {"collection": "geo", "source": "geo.txt", "removed": 4}
    assert client.delete("/v1/collections/geo/documents/geo.txt").status_code == 404


class Through:
    """A TestClient as the session of an HttpDecision: it takes follow_redirects, not requests' allow_redirects."""

    def __init__(self, client):
        self.client = client

    def post(self, url, allow_redirects, **kwargs):
        return self.client.post(url, follow_redirects=allow_redirects, **kwargs)


def test_systemone_passthrough_serves_another_instance():
    """A second instance with the HTTP backend can use the first one as its decision server."""
    from evidencia import HttpDecision
    front = client_for(decision=StubDecision(grounded=0.3), api_key="k")
    q = {"grounded": {"type": "noul", "instructions": "?"}}
    r = front.post("/v1/systemone", json={"state": {"answer": "x"}, "questions": q},
                   headers={"Authorization": "Bearer k"})
    assert r.json() == {"model": "kev-latest", "answers": {"grounded": {"type": "noul", "noul": 0.3}}}
    assert front.post("/v1/systemone", json={"state": {}, "questions": q}).status_code == 401
    assert front.post("/v1/systemone", json={"state": {}, "questions": {}},
                      headers={"Authorization": "Bearer k"}).status_code == 422
    remote = HttpDecision("http://testserver", key="k")
    remote.session = Through(front)
    assert remote.ask({"answer": "x"}, q) == {"grounded": {"type": "noul", "noul": 0.3}}


def test_systemone_batch_serves_another_instance_and_refuses_one_state_alone():
    from evidencia import HttpDecision
    from evidencia.decision import DecisionRejected
    decision = StubDecision()
    front = client_for(decision=decision, api_key="k")
    q = {"select": {"type": "noul", "instructions": "?"}}
    states = [{"passage": "capital"}, {"passage": "ENORME"}, {"passage": "rio"}]
    body = [{"state": state, "questions": q} for state in states]
    assert front.post("/v1/systemone/batch", json=body).status_code == 401
    auth = {"Authorization": "Bearer k"}
    r = front.post("/v1/systemone/batch", json=[body[0], {"questions": q}, *body[1:], {"state": "x", "questions": {}}],
                   headers=auth)
    invalid = {"status": 422, "message": "a System One request needs a state and at least one question"}
    assert r.status_code == 200 and r.json() == [
        {"model": "kev-latest", "answers": {"select": {"type": "noul", "noul": 0.9}}},
        invalid,
        {"status": 422, "message": "decision model rejected the request"},
        {"model": "kev-latest", "answers": {"select": {"type": "noul", "noul": 0.1}}},
        invalid]
    assert decision.batches == [3]
    assert front.post("/v1/systemone/batch", json=body[0], headers=auth).status_code == 422
    remote = HttpDecision("http://testserver", key="k")
    remote.session = Through(front)
    first, refused, last = remote.ask_many([(state, q) for state in states])
    assert (first["select"]["noul"], last["select"]["noul"]) == (0.9, 0.1)
    assert isinstance(refused, DecisionRejected)
    assert decision.batches == [3, 3]


def test_systemone_batch_takes_at_most_the_limit():
    decision = StubDecision()
    front = client_for(decision=decision)
    item = {"state": {"passage": "capital"}, "questions": {"select": {"type": "noul"}}}
    r = front.post("/v1/systemone/batch", json=[item] * MAX_BATCH_REQUESTS)
    assert r.status_code == 200 and len(r.json()) == MAX_BATCH_REQUESTS == 64
    r = front.post("/v1/systemone/batch", json=[item] * 65)
    assert r.status_code == 422 and "at most 64 items" in r.json()["detail"]
    assert len(r.content) < 300     # the refused list is not echoed
    assert decision.batches == [64]


@pytest.mark.parametrize("extra, status", [({"model": None}, 200), ({"model": 5}, 200), ({"questions": {}}, 422)])
def test_both_systemone_routes_accept_the_same_requests(extra, status):
    front = client_for()
    body = {"state": {"passage": "capital"}, "questions": {"select": {"type": "noul"}}, **extra}
    single = front.post("/v1/systemone", json=body)
    (item,) = front.post("/v1/systemone/batch", json=[body]).json()
    assert single.status_code == status == item.get("status", 200)
    if status == 200:
        assert single.json() == item and item["model"] == extra["model"]
    else:
        assert single.json()["detail"] == item["message"]


def test_upload_limit_counts_bytes_not_characters():
    c = client_for(max_document_bytes=100)
    data = ("Lisboa é a capital de Portugal. " * 21).encode()      # 672 bytes, 651 characters
    r = c.post("/v1/collections/geo/files", files={"file": ("a.txt", data)})
    assert r.status_code == 413
    assert "geo" not in c.get("/v1/collections").json()


def test_upload_at_the_limit_is_kept_whole():
    text = "Lisboa é a capital. " * 5
    c = client_for(max_document_bytes=len(text.encode()))
    r = c.post("/v1/collections/geo/files", files={"file": ("a.txt", text.encode())})
    assert r.status_code == 200
    body = c.post("/v1/retrieve", json={"collection": "geo", "question": "capital", "k": 1}).json()
    assert body["passages"][0]["text"] == text.strip()


def test_text_limit_counts_bytes_not_characters():
    c = client_for(max_document_bytes=10)
    assert c.post("/v1/collections/geo/documents", json={"source": "x", "text": "éééééé"}).status_code == 413


def test_malformed_pdf_is_422():
    r = client_for().post("/v1/collections/geo/files", files={"file": ("a.pdf", b"%PDF-1.4 broken")})
    assert r.status_code == 422


def test_refused_request_is_422_and_hides_the_cause(caplog):
    c = client_for(decision=StubDecision(reject={"grounded"}))
    r = c.post("/v1/check/grounding", json={"question": Q, "evidence": ["Lisboa."], "answer": "Lisboa."})
    assert r.status_code == 422 and r.json() == {"detail": "decision model rejected the request", "error": {"message": "decision model rejected the request"}}
    assert "state too long" in caplog.text
    q = {"grounded": {"type": "noul", "instructions": "?"}}
    assert c.post("/v1/systemone", json={"state": {}, "questions": q}).status_code == 422


def test_health_probes_the_backend_at_most_once_per_interval():
    class Counting(StubDecision):
        probes = 0

        def describe(self):
            Counting.probes += 1
            return super().describe()

    c = client_for(decision=Counting())
    for _ in range(20):
        assert c.get("/health").json()["status"] == "ok"
    assert Counting.probes == 1


def test_models_lets_another_instance_report_reachable():
    from evidencia import HttpDecision
    front = client_for(api_key="k")
    remote = HttpDecision("http://testserver", key="k")
    remote.session = front
    assert remote.describe()["reachable"] is True
    assert remote.describe()["serves"] == ["kev-latest"]


@pytest.fixture
def web():
    """A real HTTP server for URL ingestion: /big streams 1 MB, /moved redirects, /page is a small page."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/moved":
                self.send_response(302)
                self.send_header("location", "/page")
                self.end_headers()
                return
            if self.path == "/slowhead":
                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                for _ in range(40):
                    self.wfile.write(b"X-Wait: 1\r\n")
                    self.wfile.flush()
                    time.sleep(0.1)
                self.wfile.write(b"\r\nLisboa.")
                return
            if self.path == "/slow":
                self.send_response(200)
                self.send_header("content-type", "text/plain; charset=utf-8")
                self.end_headers()
                for _ in range(50):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.1)
                return
            body = b"x " * 500_000 if self.path == "/big" else "Lisboa é a capital.".encode()
            self.send_response(200)
            self.send_header("content-type", "text/html" if self.path == "/bare" else "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def test_url_ingest_limits_size_and_refuses_redirects(web):
    c = client_for(allow_url_ingest=True, max_document_bytes=1000)
    ingest = lambda path: c.post("/v1/collections/geo/documents", json={"source": path, "url": web + path})
    assert ingest("/page").json()["passages"] == 1
    assert ingest("/big").status_code == 413
    assert ingest("/moved").status_code == 422
    r = c.post("/v1/collections/geo/documents", json={"source": "x", "url": "http://127.0.0.1:1/"})
    assert r.status_code == 502 and r.json() == {"detail": "could not fetch the URL", "error": {"message": "could not fetch the URL"}}


def test_retrieve_marks_a_refused_passage_and_keeps_the_rest():
    c = client_for()
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    c.post("/v1/collections/geo/documents", json={"source": "huge.txt", "text": "ENORME capital " * 10})
    r = c.post("/v1/retrieve", json={"collection": "geo", "question": Q, "k": 8})
    assert r.status_code == 200 and r.json()["gates"] == "applied"
    by_source = {p["source"]: p["p_select"] for p in r.json()["passages"]}
    assert by_source["huge.txt"] is None and by_source["geo.txt"] is not None


def test_failed_first_document_leaves_no_empty_collection():
    c = client_for()
    assert c.post("/v1/collections/geo/documents", json={"source": "x", "text": "   "}).status_code == 422
    assert c.get("/v1/collections").json() == {}


def test_every_gated_response_carries_the_select_threshold(client):
    for path in ("/v1/context", "/v1/answer"):
        assert client.post(path, json={"collection": "geo", "question": Q}).json()["select_threshold"] == 0.5


def test_url_without_charset_is_utf8(web):
    c = client_for(allow_url_ingest=True)
    assert c.post("/v1/collections/geo/documents", json={"source": "p", "url": web + "/bare"}).status_code == 200
    body = c.post("/v1/retrieve", json={"collection": "geo", "question": "capital", "k": 1}).json()
    assert body["passages"][0]["text"] == "Lisboa é a capital."


def test_a_document_fetched_by_url_cites_its_url(web):
    c = client_for(allow_url_ingest=True)
    c.post("/v1/collections/geo/documents", json={"source": "page", "url": web + "/page"})
    body = c.post("/v1/retrieve", json={"collection": "geo", "question": "capital", "k": 1}).json()
    assert body["passages"][0]["url"] == web + "/page"


def test_a_request_body_larger_than_the_limit_is_refused_before_it_is_read():
    c = client_for(max_document_bytes=1000)
    r = c.post("/v1/answer", json={"collection": "geo", "question": "capital " * 400_000})
    assert r.status_code == 413


def test_a_question_longer_than_the_limit_is_422():
    c = client_for()
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    assert c.post("/v1/answer", json={"collection": "geo", "question": "a" * 2001}).status_code == 422
    assert c.post("/v1/check/grounding", json={"question": Q, "evidence": [DOC], "answer": "a" * 20_001}).status_code == 422


def test_a_url_that_trickles_is_stopped_at_the_fetch_deadline(web, monkeypatch):
    import time
    import evidencia.api
    monkeypatch.setattr(evidencia.api, "URL_FETCH_TIMEOUT", 0.5)
    c = client_for(allow_url_ingest=True)
    started = time.monotonic()
    r = c.post("/v1/collections/geo/documents", json={"source": "slow", "url": web + "/slow"})
    assert r.status_code == 502 and time.monotonic() - started < 2.0


def test_a_url_that_sends_its_headers_slowly_is_stopped_at_the_fetch_deadline(web, monkeypatch):
    import time
    import evidencia.api
    monkeypatch.setattr(evidencia.api, "URL_FETCH_TIMEOUT", 0.5)
    c = client_for(allow_url_ingest=True)
    started = time.monotonic()
    r = c.post("/v1/collections/geo/documents", json={"source": "slow", "url": web + "/slowhead"})
    assert r.status_code == 502 and time.monotonic() - started < 2.0


def test_a_body_without_a_length_is_refused():
    c = client_for()
    r = c.post("/v1/answer", content=iter([b'{"collection": "geo", ', b'"question": "capital"}']),
               headers={"content-type": "application/json"})
    assert r.status_code == 411


def test_a_document_removed_while_its_collection_is_dropped_is_404(client):
    def gone(name, source):
        raise KeyError(name)
    client.app.state.engine.remove_document = gone
    assert client.delete("/v1/collections/geo/documents/geo.txt").status_code == 404


def test_a_request_keeps_fewer_passages_with_its_own_top_k():
    c = client_for(decision=StubDecision(keyword="século"))     # two passages name a century
    c.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    assert len(c.post("/v1/context", json={"collection": "geo", "question": Q}).json()["evidence"]) == 2
    body = c.post("/v1/context", json={"collection": "geo", "question": Q, "top_k": 1}).json()
    assert len(body["evidence"]) == 1


def test_a_request_can_make_a_gate_stricter(client):
    body = client.post("/v1/answer", json={"collection": "geo", "question": Q, "grounded_threshold": 0.95}).json()
    assert (body["answer"], body["abstained_at"]) == (None, "grounded")
    assert body["grounded"] == {"p": 0.9, "threshold": 0.95, "passed": False}
    body = client.post("/v1/context", json={"collection": "geo", "question": Q, "sufficient_threshold": 0.95}).json()
    assert body["abstained_at"] == "sufficient" and body["sufficient"]["threshold"] == 0.95


def test_a_request_cannot_loosen_a_gate_unless_the_server_allows_it():
    strict = client_for(decision=StubDecision(grounded=0.6))
    strict.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    r = strict.post("/v1/answer", json={"collection": "geo", "question": Q, "grounded_threshold": 0.5})
    assert r.status_code == 422 and "allow_lower_thresholds" in r.json()["detail"]
    loose = client_for(decision=StubDecision(grounded=0.6), allow_lower_thresholds=True)
    loose.post("/v1/collections/geo/documents", json={"source": "geo.txt", "text": DOC})
    body = loose.post("/v1/answer", json={"collection": "geo", "question": Q, "grounded_threshold": 0.5}).json()
    assert body["answer"] == "Lisboa." and body["grounded"] == {"p": 0.6, "threshold": 0.5, "passed": True}


@pytest.mark.parametrize("field, value", [("top_k", 17), ("n_candidates", 65), ("max_rounds", 5)])
def test_a_request_stays_within_the_limits_of_the_server(client, field, value):
    r = client.post("/v1/context", json={"collection": "geo", "question": Q, field: value})
    assert r.status_code == 422 and field in r.json()["detail"]


@pytest.mark.parametrize("field, value", [("select_threshold", 1.5), ("top_k", 0), ("max_rounds", True)])
def test_a_request_setting_out_of_its_range_is_422(client, field, value):
    assert client.post("/v1/context", json={"collection": "geo", "question": Q, field: value}).status_code == 422


def test_the_stream_and_retrieve_use_the_request_settings(client):
    with client.stream("POST", "/v1/answer/stream",
                       json={"collection": "geo", "question": Q, "grounded_threshold": 0.95}) as r:
        text = r.read().decode()
    assert '"threshold": 0.95' in text and '"abstained_at": "grounded"' in text
    body = client.post("/v1/retrieve", json={"collection": "geo", "question": Q, "select_threshold": 0.95}).json()
    assert body["select_threshold"] == 0.95
