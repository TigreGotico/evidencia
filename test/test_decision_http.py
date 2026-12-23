import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from evidencia import DecisionUnavailable, Gates, HttpDecision
from evidencia.decision import BATCH, DecisionRejected
from evidencia.gates import load_locale
from evidencia.protocol import BatchReply, BatchRequest, Reply, Request


@pytest.fixture
def server():
    """A real HTTP server that records each request and replies with ``state["reply"]``."""
    state = {"requests": [], "reply": (200, {"answers": {}}), "key": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            state["requests"].append({"path": self.path, "auth": self.headers.get("authorization"), "body": body})
            if state["key"] and self.headers.get("authorization") != f"Bearer {state['key']}":
                return self._send(401, {"detail": "unauthorized"})
            self._send(*state["reply"])

        def do_GET(self):
            self._send(200, {"models": [{"name": "kev-latest", "run": "TigreGotico/jevasio-0.8b-v2"}]})

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()


def test_request_body_matches_the_system_one_schema(server):
    server["reply"] = (200, {"answers": {"select": {"type": "noul", "noul": 0.73}}})
    gates = Gates(HttpDecision(server["url"], model="kev-latest"))
    assert gates.select("Qual é a capital?", "Lisboa é a capital.") == 0.73
    (req,) = server["requests"]
    assert req["path"] == "/v1/systemone"
    assert req["auth"] is None
    assert req["body"] == {"state": {"question": "Qual é a capital?", "passage": "Lisboa é a capital."},
                           "model": "kev-latest",
                           "questions": {"select": load_locale("pt-PT")["select"]}}
    assert req["body"]["questions"]["select"]["type"] == "noul"
    assert set(req["body"]["questions"]["select"]["criteria"]) == {"true", "false"}


def test_bearer_key_is_sent(server):
    server["key"] = "s3cret"
    server["reply"] = (200, {"answers": {"q": {"type": "noul", "noul": 0.5}}})
    HttpDecision(server["url"], key="s3cret").ask({"x": 1}, {"q": {"type": "noul", "instructions": "?"}})
    assert server["requests"][0]["auth"] == "Bearer s3cret"


def test_wrong_key_is_unavailable_not_an_answer(server):
    server["key"] = "s3cret"
    with pytest.raises(DecisionUnavailable) as e:
        HttpDecision(server["url"], key="wrong").ask({}, {"q": {"type": "noul", "instructions": "?"}})
    assert e.value.__cause__.response.status_code == 401


def test_missing_answer_is_unavailable(server):
    server["reply"] = (200, {"answers": {"other": {"type": "noul", "noul": 0.5}}})
    with pytest.raises(DecisionUnavailable, match="no answer"):
        HttpDecision(server["url"]).ask({}, {"q": {"type": "noul", "instructions": "?"}})


def test_answer_without_probability_is_unavailable(server):
    server["reply"] = (200, {"answers": {"select": {"type": "choice", "choice": "a"}}})
    with pytest.raises(DecisionUnavailable, match="noul"):
        Gates(HttpDecision(server["url"])).select("q", "p")


def test_unreachable_server_is_unavailable():
    with pytest.raises(DecisionUnavailable):
        HttpDecision("http://127.0.0.1:9", timeout=2).ask({}, {"q": {"type": "noul", "instructions": "?"}})


def test_describe_reports_the_served_model(server):
    info = HttpDecision(server["url"]).describe()
    assert info["reachable"] is True and info["serves"] == ["TigreGotico/jevasio-0.8b-v2"]
    assert HttpDecision("http://127.0.0.1:9", timeout=2).describe()["reachable"] is False


@pytest.mark.parametrize("status", [400, 413, 422])
def test_refused_content_is_rejected_not_unavailable(server, status):
    from evidencia.decision import DecisionRejected
    server["reply"] = (status, {"detail": "state exceeds 8192 tokens"})
    with pytest.raises(DecisionRejected) as e:
        HttpDecision(server["url"]).ask({"x": 1}, {"g": {"type": "noul", "instructions": "?"}})
    assert not isinstance(e.value, DecisionUnavailable)     # an outage would let fail_open drop the gates


@pytest.mark.parametrize("status", [401, 404, 500, 503])
def test_backend_faults_stay_unavailable(server, status):
    server["reply"] = (status, {"detail": "x"})
    with pytest.raises(DecisionUnavailable):
        HttpDecision(server["url"]).ask({"x": 1}, {"g": {"type": "noul", "instructions": "?"}})


def test_local_backend_that_cannot_load_is_unavailable():
    from evidencia import LocalDecision

    class Broken(LocalDecision):
        def _load(self):
            raise OSError("no such checkpoint")

    backend = Broken("nobody/nothing")
    q = {"select": load_locale("pt-PT")["select"]}
    with pytest.raises(DecisionUnavailable, match="no such checkpoint"):
        backend.ask({"question": "q", "passage": "p"}, q)
    assert backend.describe()["reachable"] is False


def test_local_backend_without_torch_is_unavailable(monkeypatch):
    from evidencia import LocalDecision

    monkeypatch.setitem(sys.modules, "torch", None)     # as when the local extra is not installed
    monkeypatch.delitem(sys.modules, "evidencia._vendor.kev.model", raising=False)
    backend = LocalDecision("nobody/nothing")
    with pytest.raises(DecisionUnavailable, match="torch"):
        backend.ask({"question": "q", "passage": "p"}, {"select": load_locale("pt-PT")["select"]})
    assert backend.describe()["reachable"] is False


@pytest.mark.parametrize("reply", [{"answers": [{"noul": 0.9}]}, {"answers": None}, [{"noul": 0.9}],
                                   {"answers": {"select": 0.9}}])
def test_a_reply_of_the_wrong_shape_is_unavailable(reply, monkeypatch):
    from evidencia.decision import DecisionUnavailable, HttpDecision
    decision = HttpDecision("http://decision")

    class Reply:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return reply
    monkeypatch.setattr(decision.session, "post", lambda *a, **k: Reply())
    with pytest.raises(DecisionUnavailable):
        decision.ask({"question": "q", "passage": "p"}, {"select": {}})


def noul(p):
    return {"model": "kev-latest", "answers": {"select": {"type": "noul", "noul": p}}}


def by_length(item):
    """A probability that names its passage, and a refusal for the passage "longa"."""
    passage = item["state"]["passage"]
    if passage == "longa":
        return {"status": 422, "message": "state too long"}
    return noul(len(passage) / 100)


@pytest.fixture
def batch_server():
    """A real HTTP server with the batch route. ``state["batch"]`` makes the batch reply from the request items;
    without one the batch path returns ``state["no_route"]``."""
    state = {"posts": [], "batch": lambda items: [by_length(item) for item in items], "no_route": 404,
             "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            state["posts"].append((self.path, body))
            status = state["status"]
            if self.path == "/v1/systemone/batch":
                if state["batch"] is None:
                    status, reply = state["no_route"], {"detail": "Not Found"}
                else:
                    for item in BatchRequest.model_validate(body).root:
                        Request.model_validate(item)
                    reply = state["batch"](body)
            else:
                reply = by_length(body)
                if "status" in reply:
                    status = reply["status"]
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()


def select_items(passages):
    q = {"select": load_locale("pt-PT")["select"]}
    return [({"question": "q", "passage": p}, q) for p in passages]


def test_many_select_questions_go_to_the_server_at_once_and_keep_their_order(batch_server):
    passages = ["a" * n for n in range(1, 8)]
    answers = HttpDecision(batch_server["url"]).ask_many(select_items(passages))
    assert [a["select"]["noul"] for a in answers] == [n / 100 for n in range(1, 8)]
    ((path, body),) = batch_server["posts"]
    assert path == "/v1/systemone/batch"
    assert body == [{"state": state, "model": "kev-latest", "questions": q}
                    for state, q in select_items(passages)]


@pytest.mark.parametrize("n, sizes", [(BATCH, [BATCH]), (2 * BATCH + 3, [BATCH, BATCH, 3]), (0, [])])
def test_more_states_than_one_batch_holds_go_in_several_and_keep_their_order(batch_server, n, sizes):
    answers = HttpDecision(batch_server["url"]).ask_many(select_items("a" * i for i in range(1, n + 1)))
    assert [a["select"]["noul"] for a in answers] == [i / 100 for i in range(1, n + 1)]
    assert [len(body) for _, body in batch_server["posts"]] == sizes


def test_a_refused_item_of_a_batch_refuses_that_state_only(batch_server):
    answers = HttpDecision(batch_server["url"]).ask_many(select_items(["a", "longa", "aaa"]))
    assert isinstance(answers[1], DecisionRejected) and "state too long" in str(answers[1])
    assert [answers[0]["select"]["noul"], answers[2]["select"]["noul"]] == [0.01, 0.03]


@pytest.mark.parametrize("status", [400, 422])
def test_a_refused_batch_refuses_every_state_and_is_not_an_outage(batch_server, status):
    batch_server["status"] = status
    answers = HttpDecision(batch_server["url"]).ask_many(select_items(["a", "aa"]))
    assert [type(a) for a in answers] == [DecisionRejected, DecisionRejected]
    assert [path for path, _ in batch_server["posts"]] == ["/v1/systemone/batch"]


@pytest.mark.parametrize("passages", [["a", "longa", "aaa"], ["longa", "longa"]])
def test_a_batch_too_large_as_a_whole_is_asked_state_by_state_once(batch_server, passages):
    batch_server.update(batch=None, no_route=413)
    decision = HttpDecision(batch_server["url"], workers=1)
    for _ in range(2):
        answers = decision.ask_many(select_items(passages))
        assert [a["select"]["noul"] if isinstance(a, dict) else None for a in answers] == \
            [None if p == "longa" else len(p) / 100 for p in passages]
    paths = [path for path, _ in batch_server["posts"]]
    assert paths == 2 * (["/v1/systemone/batch"] + ["/v1/systemone"] * len(passages))


def test_the_wait_for_a_batch_reply_grows_with_its_states(batch_server, monkeypatch):
    def slow(items):
        time.sleep(0.05 * len(items))
        return [by_length(item) for item in items]

    batch_server["batch"] = slow
    decision = HttpDecision(batch_server["url"], timeout=0.3)
    sent, post = [], decision.session.post
    monkeypatch.setattr(decision.session, "post", lambda url, **k: sent.append(k["timeout"]) or post(url, **k))
    answers = decision.ask_many(select_items("a" * n for n in range(1, BATCH + 1)))     # 0.8 s for the reply
    assert [a["select"]["noul"] for a in answers] == [n / 100 for n in range(1, BATCH + 1)]
    assert sent == [(0.3, 0.3 * BATCH)]


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_unavailable_and_does_not_turn_the_batch_route_off(status):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["content-length"]))
            seen.append(self.path)
            if self.path == "/login":
                return self.do_GET()
            # a body that would pass for an answer, so only the status can refuse it
            data = json.dumps([noul(0.5)] if "batch" in self.path else noul(0.5)).encode()
            self.send_response(status)
            self.send_header("location", "/login")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.send_response(405)
            self.send_header("content-length", "0")
            self.end_headers()

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        decision = HttpDecision(f"http://127.0.0.1:{httpd.server_port}", timeout=5)
        for _ in range(2):
            with pytest.raises(DecisionUnavailable, match=str(status)):
                decision.ask_many(select_items(["a"]))
        with pytest.raises(DecisionUnavailable, match=str(status)):
            decision.ask(*select_items(["a"])[0])
    finally:
        httpd.shutdown()
    assert seen == ["/v1/systemone/batch"] * 2 + ["/v1/systemone"]


def test_a_single_reply_may_hold_other_fields(server):
    server["reply"] = (200, {**noul(0.4), "usage": {"output_tokens": 3}})
    assert HttpDecision(server["url"]).ask(*select_items(["a"])[0])["select"]["noul"] == 0.4


@pytest.mark.parametrize("reply", [
    lambda items: [noul(0.5)],                                              # too short
    lambda items: [noul(0.5)] * 3,                                          # too long
    lambda items: noul(0.5),                                                # not a list
    lambda items: [noul(0.5), {"answers": None}],
    lambda items: [noul(0.5), {"answers": {"other": {"noul": 0.5}}}],
    lambda items: [noul(0.5), {"status": 500, "message": "out of memory"}],  # a fault, not a refusal
    lambda items: [noul(0.5), {**noul(0.5), "status": 500}],                 # an answer and an error
    lambda items: [noul(0.5), {**noul(0.5), "status": 422, "message": "x"}],
])
def test_a_batch_reply_of_the_wrong_shape_is_unavailable(batch_server, reply):
    batch_server["batch"] = reply
    with pytest.raises(DecisionUnavailable):
        HttpDecision(batch_server["url"]).ask_many(select_items(["a", "aa"]))


@pytest.mark.parametrize("status", [401, 500, 503])
def test_a_failing_batch_route_is_unavailable_and_has_no_fallback(batch_server, status):
    batch_server["status"] = status
    with pytest.raises(DecisionUnavailable):
        HttpDecision(batch_server["url"]).ask_many(select_items(["a", "aa"]))
    assert [path for path, _ in batch_server["posts"]] == ["/v1/systemone/batch"]


def test_an_unreachable_server_fails_the_batch():
    with pytest.raises(DecisionUnavailable):
        HttpDecision("http://127.0.0.1:9", timeout=2).ask_many(select_items(["a", "aa"]))


@pytest.mark.parametrize("status", [404, 405])
def test_a_server_without_the_batch_route_gets_single_requests_and_is_asked_for_it_once(batch_server, status, caplog):
    batch_server.update(batch=None, no_route=status)
    decision = HttpDecision(batch_server["url"], workers=4)
    passages = ["a" * n for n in range(1, BATCH + 3)] + ["longa"]
    for _ in range(2):
        answers = decision.ask_many(select_items(passages))
        assert [a["select"]["noul"] for a in answers[:-1]] == [n / 100 for n in range(1, BATCH + 3)]
        assert isinstance(answers[-1], DecisionRejected)
    paths = [path for path, _ in batch_server["posts"]]
    assert paths[0] == "/v1/systemone/batch" and paths[1:] == ["/v1/systemone"] * (2 * len(passages))
    assert [r.levelname for r in caplog.records if "/v1/systemone/batch" in r.getMessage()] == ["WARNING"]


def test_concurrent_first_batches_without_the_route_log_one_warning(caplog):
    from http.server import ThreadingHTTPServer
    together = threading.Barrier(2, timeout=10)     # both batches are sent before either learns of the 404

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            status, reply = 404, {}
            if self.path == "/v1/systemone/batch":
                together.wait()
            else:
                status, reply = 200, by_length(body)
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        decision = HttpDecision(f"http://127.0.0.1:{httpd.server_port}", timeout=15)
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(decision.ask_many, [select_items(["a"]), select_items(["aa"])]))
    finally:
        httpd.shutdown()
    assert [r[0]["select"]["noul"] for r in replies] == [0.01, 0.02]
    assert [r.levelname for r in caplog.records if "/v1/systemone/batch" in r.getMessage()] == ["WARNING"]


def test_single_requests_go_to_the_server_at_once():
    """Without a batch route, ``workers`` requests are in flight together."""
    from http.server import ThreadingHTTPServer
    together = threading.Barrier(4, timeout=10)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            status, reply = 404, {}
            if self.path == "/v1/systemone":
                together.wait()
                status, reply = 200, by_length(body)
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        decision = HttpDecision(f"http://127.0.0.1:{httpd.server_port}", workers=4, timeout=15)
        answers = decision.ask_many(select_items(["a", "aa", "aaa", "aaaa"]))
    finally:
        httpd.shutdown()
    assert [a["select"]["noul"] for a in answers] == [0.01, 0.02, 0.03, 0.04]


def test_the_documented_examples_are_valid_wire_messages():
    text = (Path(__file__).parents[1] / "docs" / "decision-models.md").read_text(encoding="utf-8")
    examples = [json.loads(block.split("```")[0]) for block in text.split("```json\n")[1:]]
    for model, example in zip((Request, Reply, BatchRequest, BatchReply), examples, strict=True):
        model.model_validate(example)
    for item in examples[2]:
        Request.model_validate(item)


def test_the_local_backend_scores_many_states_in_one_pass_and_refuses_only_the_long_one(monkeypatch):
    """The model calls are fakes: the real batch was compared with single calls on the checkpoint itself."""
    import types
    from evidencia import LocalDecision
    from evidencia.decision import DecisionRejected

    class Fake(LocalDecision):
        passes = []

        def _load(self):
            return "tok", "model"

        def _batch_probs(self, model, encs):
            self.passes.append(len(encs))
            return [[[1 - e["p"], e["p"]]] for e in encs]

    def admit(model, tok, rec):
        text = str(rec)
        if "longa" in text:
            raise ValueError("state too long")
        return {"p": 0.25 if "um" in text else 0.75}

    monkeypatch.setitem(sys.modules, "evidencia._vendor.kev.model", types.SimpleNamespace(admit=admit))
    q = {"select": load_locale("pt-PT")["select"]}
    backend = Fake("nobody/nothing")
    answers = backend.ask_many([({"question": "q", "passage": p}, q) for p in ["um", "longa", "dois"]])
    assert isinstance(answers[1], DecisionRejected)
    assert [answers[0]["select"]["noul"], answers[2]["select"]["noul"]] == [0.25, 0.75]
    assert Fake.passes == [2]
