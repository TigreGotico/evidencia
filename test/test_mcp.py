import asyncio
import json
import socket
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager

import httpx2
import pytest
import uvicorn
from mcp import Client, ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from conftest import DOC, StubChat, StubDecision
from evidencia import Config, Evidencia
from evidencia.api import create_app
from evidencia.mcp_server import Service, ServiceError, build_server

Q = "Qual é a capital de Portugal?"
CHECK = {"question": Q, "evidence": ["Lisboa é a capital de Portugal."], "answer": "Lisboa."}
TOOLS = ["add_document", "ask", "check_answer", "find_evidence", "list_collections", "list_sources"]
INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "t", "version": "1"}}}
ACCEPT = {"accept": "application/json, text/event-stream"}
# "stdio" is the bridge; over HTTP, "legacy" opens with initialize and "auto" is the newest protocol of the package
TRANSPORTS = ["stdio", "legacy", "auto"]


@asynccontextmanager
async def running(app):
    """``app`` on a free port."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


def service(decision=None, **cfg):
    """The application with stub models and one document that has a URL."""
    engine = Evidencia(Config(**cfg), decision=decision or StubDecision(), chat=StubChat("Lisboa [1]."), sources={})
    engine.add_document("geo", DOC, "geo.txt", url="https://example.pt/geo")
    return create_app(engine=engine)


@asynccontextmanager
async def agent(url, transport, key=None):
    """An MCP client of the service at ``url``."""
    if transport == "stdio":
        params = StdioServerParameters(command=sys.executable, args=["-m", "evidencia", "mcp", "--url", url]
                                       + (["--key", key] if key else []))
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
    else:
        headers = {"authorization": f"Bearer {key}"} if key else {}
        async with httpx2.AsyncClient(headers=headers, timeout=60) as http:
            async with Client(streamable_http_client(f"{url}/mcp", http_client=http), mode=transport) as client:
                yield client


def text_of(result):
    return "".join(getattr(c, "text", "") for c in result.content)


def call(app, transport, calls, key=None):
    async def go():
        async with running(app) as url, agent(url, transport, key) as client:
            return [await client.call_tool(name, args) for name, args in calls]
    return asyncio.run(go())


def test_both_transports_list_the_same_tools_with_every_argument_described():
    async def go():
        seen = []
        async with running(service()) as url:
            for transport in TRANSPORTS:
                async with agent(url, transport) as client:
                    seen.append({t.name: (t.description, t.input_schema) for t in (await client.list_tools()).tools})
        return seen

    stdio, legacy, auto = asyncio.run(go())
    assert sorted(stdio) == TOOLS
    assert stdio == legacy == auto
    for name, (description, schema) in stdio.items():
        assert description, name
        assert all(p.get("description") for p in schema["properties"].values()), name


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_an_agent_asks_through_mcp_with_its_key(transport):
    asked, checked, listed, sources = call(service(api_key="segredo"), transport, [
        ("ask", {"question": Q, "collection": "geo"}), ("check_answer", CHECK), ("list_collections", {}),
        ("list_sources", {})], key="segredo")
    assert not any(r.is_error for r in (asked, checked, listed, sources)), text_of(asked)
    answer = json.loads(text_of(asked))
    assert answer["answer"] == "Lisboa [1]." and answer["refused"] is False and answer["abstained_at"] is None
    assert answer["evidence"][0] == {"n": 1, "text": "Lisboa é a capital de Portugal desde o século XIII.",
                                     "source": "geo.txt", "url": "https://example.pt/geo", "origin": "geo",
                                     "p_select": 0.9}
    assert json.loads(text_of(checked)) == {"p": 0.9, "threshold": 0.8, "passed": True, "abstained_at": None}
    assert json.loads(text_of(listed))["geo"]["sources"] == ["geo.txt"]


@pytest.mark.parametrize("decision, gate", [(StubDecision(sufficient=0.1), "sufficient"),
                                            (StubDecision(keyword="nada"), "select")])
def test_a_refusal_names_the_gate_that_failed(decision, gate):
    asked, found = call(service(decision), "auto", [("ask", {"question": Q, "collection": "geo"}),
                                                    ("find_evidence", {"question": Q, "collection": "geo"})])
    asked, found = json.loads(text_of(asked)), json.loads(text_of(found))
    assert asked["refused"] is True and asked["answer"] is None and asked["abstained_at"] == gate
    assert asked["message"]
    assert found["refused"] is True and found["abstained_at"] == gate


def test_an_unsupported_answer_fails_the_grounded_gate():
    checked, asked = call(service(StubDecision(grounded=0.1)), "auto",
                          [("check_answer", CHECK), ("ask", {"question": Q, "collection": "geo"})])
    assert json.loads(text_of(checked)) == {"p": 0.1, "threshold": 0.8, "passed": False, "abstained_at": "grounded"}
    assert json.loads(text_of(asked))["refused"] is True


@pytest.mark.parametrize("authorization", [None, "Bearer errado", "segredo", "Basic segredo"])
def test_without_the_key_mcp_refuses_as_the_answer_route_does(authorization):
    async def go():
        headers = {"authorization": authorization} if authorization else {}
        async with running(service(api_key="segredo")) as url, httpx2.AsyncClient(headers=headers) as http:
            expected = await http.post(f"{url}/v1/answer", json={"question": Q, "collection": "geo"})
            return expected, [await http.request(method, f"{url}/mcp", headers=ACCEPT,
                                                 json=INITIALIZE if method == "POST" else None)
                              for method in ("POST", "GET", "DELETE")]

    expected, replies = asyncio.run(go())
    assert expected.status_code == 401
    for reply in replies:
        assert (reply.status_code, reply.json()) == (401, expected.json())


@pytest.mark.parametrize("transport", ["legacy", "auto"])
def test_an_mcp_client_without_the_key_cannot_connect(transport):
    async def go():
        async with running(service(api_key="segredo")) as url:
            for key in (None, "errado"):
                with pytest.raises(Exception):
                    async with agent(url, transport, key) as client:
                        await client.list_tools()

    asyncio.run(go())


@pytest.mark.parametrize("caller", [None, "errado"])
def test_over_http_the_key_of_the_caller_is_used_never_that_of_the_server(caller):
    """The tools served with a server that holds the right key, and nothing in front of them."""
    async def go():
        async with running(service(api_key="segredo")) as api:
            tools = build_server(Service(api, "segredo")).streamable_http_app(stateless_http=True)
            async with running(tools) as url, agent(url, "auto", caller) as client:
                return await client.call_tool("list_collections", {})

    result = asyncio.run(go())
    assert result.is_error and "401" in text_of(result)


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_a_service_error_is_a_tool_error_with_the_cause(transport):
    (result,) = call(service(StubDecision(down=True), fail_open=False), transport,
                     [("ask", {"question": Q, "collection": "geo"})])
    assert result.is_error and "503: decision backend unavailable" in text_of(result)


def test_a_wrong_key_and_a_stopped_service_are_tool_errors_over_stdio():
    (denied,) = call(service(api_key="segredo"), "stdio", [("list_collections", {})], key="errado")
    assert denied.is_error and "401" in text_of(denied)

    async def down():
        async with agent("http://127.0.0.1:9", "stdio") as client:
            return await client.call_tool("list_collections", {})

    result = asyncio.run(down())
    assert result.is_error and "cannot reach the evidencia service" in text_of(result)


def test_a_document_added_over_mcp_is_found_and_may_be_larger_than_the_package_limit():
    text = "A capital do Brasil é Brasília.\n\n" + "palavra " * 700_000     # above the 4 MiB of the mcp package
    added, listed = call(service(), "auto", [
        ("add_document", {"collection": "novo", "source": "br.txt", "text": text}), ("list_collections", {})])
    assert not added.is_error, text_of(added)
    assert "br.txt" in json.loads(text_of(listed))["novo"]["sources"]


def test_twenty_calls_run_at_once_and_the_service_still_answers():
    release, entered = threading.Event(), []

    class Held(StubDecision):
        def ask(self, state, questions):
            entered.append(1)
            assert release.wait(30)
            return super().ask(state, questions)

    async def go():
        async with running(service(Held(), api_key="segredo")) as url, agent(url, "auto", "segredo") as client:
            calls = asyncio.gather(*(client.call_tool("check_answer", CHECK) for _ in range(20)))
            for _ in range(200):
                if len(entered) == 20:
                    break
                await asyncio.sleep(0.05)
            inside = len(entered)
            async with httpx2.AsyncClient(timeout=5) as http:
                metrics = await http.get(f"{url}/metrics", headers={"authorization": "Bearer segredo"})
            release.set()
            return inside, metrics.status_code, await calls

    inside, status, results = asyncio.run(go())
    assert (inside, status) == (20, 200)
    assert [json.loads(text_of(r))["passed"] for r in results] == [True] * 20


def test_a_tool_call_is_counted_as_the_request_it_makes():
    async def go():
        async with running(service()) as url, agent(url, "auto") as client:
            async with httpx2.AsyncClient() as http:
                before = (await http.get(f"{url}/metrics")).text
                await client.call_tool("check_answer", CHECK)
                return before, (await http.get(f"{url}/metrics")).text

    def count(text, route):
        line = f'evidencia_requests_total{{method="POST",route="{route}",status="200"}} '
        return sum(float(x.removeprefix(line)) for x in text.splitlines() if x.startswith(line))

    before, after = asyncio.run(go())
    assert count(after, "/v1/check/grounding") - count(before, "/v1/check/grounding") == 1
    assert count(after, "/mcp") > count(before, "/mcp")


@pytest.mark.parametrize("cfg, headers, status", [
    ({}, {}, 200),
    ({}, {"host": "rebound.example:8080"}, 421),
    ({}, {"origin": "http://rebound.example"}, 403),
    ({}, {"host": "evidencia.lan:8080"}, 421),
    ({"mcp_allowed_hosts": ["evidencia.lan:*"]}, {"host": "evidencia.lan:8080"}, 200),
    ({"mcp_allowed_hosts": ["evidencia.lan:*"]}, {"origin": "http://evidencia.lan:8080"}, 200),
    ({"api_key": "k"}, {"host": "evidencia.lan:8080"}, 200),
    ({"api_key": "k"}, {"origin": "http://rebound.example"}, 403),
    ({"api_key": "k", "mcp_allowed_hosts": ["evidencia.lan"]}, {"host": "rebound.example"}, 421),
    ({"api_key": "k", "mcp_allowed_hosts": ["evidencia.lan"]}, {"host": "evidencia.lan"}, 200),
    ({"mcp": False}, {}, 404),
])
def test_mcp_checks_the_host_and_origin(cfg, headers, status):
    async def go():
        async with running(service(**cfg)) as url, httpx2.AsyncClient() as http:
            auth = {"authorization": "Bearer k"} if "api_key" in cfg else {}
            return await http.post(f"{url}/mcp", json=INITIALIZE, headers={**ACCEPT, **auth, **headers})

    assert asyncio.run(go()).status_code == status


def test_the_allowed_hosts_must_be_a_list():
    with pytest.raises(ValueError, match="mcp_allowed_hosts"):
        Config(mcp_allowed_hosts="evidencia.lan")


def test_the_service_runs_without_the_mcp_extra():
    code = """
import sys
sys.modules["mcp"] = None
from fastapi.testclient import TestClient
from evidencia import Config, Evidencia
from evidencia.api import create_app
with TestClient(create_app(engine=Evidencia(Config(generator=None), sources={}))) as http:
    assert http.get("/v1/collections").status_code == 200
    assert http.post("/mcp", json={}).status_code == 404
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=120, text=True)
    assert out.returncode == 0, out.stderr


def test_the_mcp_command_writes_nothing_but_protocol_to_stdout():
    """Each stdout line of an MCP stdio server must be a JSON-RPC message; a log line there breaks strict clients."""
    out = subprocess.run([sys.executable, "-c", "import evidencia, evidencia.mcp_server, evidencia.__main__"],
                         capture_output=True, timeout=60)
    assert out.returncode == 0 and out.stdout == b""


def test_a_timeout_and_a_reply_that_is_not_json_are_service_errors():
    def reply(request):
        if request.url.path == "/slow":
            raise httpx2.ReadTimeout("read timed out")
        return httpx2.Response(200, text="<html>proxy page</html>")

    api = Service("http://x", http=httpx2.AsyncClient(transport=httpx2.MockTransport(reply)))
    with pytest.raises(ServiceError, match="did not answer"):
        asyncio.run(api.call("GET", "/slow"))
    with pytest.raises(ServiceError, match="not JSON"):
        asyncio.run(api.call("GET", "/health"))
