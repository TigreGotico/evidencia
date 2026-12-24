"""The evidencia MCP tools: over stdio for a running service, and over HTTP at ``/mcp`` on the service itself."""
from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx2
from fastapi import FastAPI
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.responses import Response

from evidencia import __version__
from evidencia.config import Config

INSTRUCTIONS = """evidencia answers questions in European Portuguese from documents and public Portuguese sources,
and refuses when the evidence does not support an answer. Use `ask` for a checked answer, `find_evidence` to get
the passages and write the answer yourself, then `check_answer` to test that answer against the passages.
`refused: true` is a refusal and `abstained_at` names the gate that failed: tell the user the documents do not say,
and do not answer from memory."""
# the Host values that the MCP package allows for a server on the local machine
LOCAL_HOSTS = ["127.0.0.1:*", "localhost:*", "[::1]:*"]

Question = Annotated[str, Field(description="The question, in European Portuguese, at most 2000 characters")]
CollectionName = Annotated[str | None, Field(description="A local document collection to search, from list_collections")]
SourceNames = Annotated[list[str] | None, Field(description="Public sources to search: names that list_sources "
                                                            "gives as enabled")]


class ServiceError(RuntimeError):
    """The service could not be reached, or it refused the request. The message says which and why."""


class Service:
    """The evidencia HTTP API. ``http`` is an ``httpx2.AsyncClient``."""

    def __init__(self, url: str, key: str | None = None, http: httpx2.AsyncClient | None = None,
                 timeout: float = 300.0):
        self.url = url.rstrip("/")
        self.headers = {"authorization": f"Bearer {key}"} if key else {}
        self.http = http or httpx2.AsyncClient(timeout=timeout, follow_redirects=True)

    async def call(self, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> Any:
        """``headers`` replaces the headers made from ``key``."""
        try:
            resp = await self.http.request(method, f"{self.url}{path}", json=body,
                                           headers=self.headers if headers is None else headers)
        except httpx2.ConnectError:
            raise ServiceError(f"cannot reach the evidencia service at {self.url}; is it running?") from None
        except httpx2.HTTPError as e:
            raise ServiceError(f"the evidencia service at {self.url} did not answer: {e}") from None
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail")
            except ValueError:
                detail = resp.text
            raise ServiceError(f"evidencia returned {resp.status_code}: {detail}")
        try:
            return resp.json()
        except ValueError:
            raise ServiceError(f"{self.url}{path} returned a reply that is not JSON: {resp.text[:200]}") from None


def _passages(evidence: list[dict]) -> list[dict]:
    return [{"n": n, **{key: p[key] for key in ("text", "source", "url", "origin", "p_select")
                        if p.get(key) not in (None, "")}} for n, p in enumerate(evidence, 1)]


def _question(question: str, collection: str | None, sources: list[str] | None) -> dict:
    return {"question": question, "collection": collection, "sources": sources or []}


def build_server(service: Service) -> MCPServer:
    server = MCPServer(name="evidencia", version=__version__, instructions=INSTRUCTIONS)

    async def call(ctx: Context, method: str, path: str, body: dict | None = None) -> Any:
        request, headers = ctx.request_context.request, None
        if request is not None:     # over HTTP the caller's own token is checked, never one of the server
            given = request.headers.get("authorization")
            headers = {"authorization": given.encode("latin-1")} if given else {}
        try:
            return await service.call(method, path, body, headers)
        except ServiceError as e:
            raise ToolError(str(e)) from None

    @server.tool()
    async def list_collections(ctx: Context) -> dict:
        """The local document collections, with their passage counts and document names."""
        return await call(ctx, "GET", "/v1/collections")

    @server.tool()
    async def list_sources(ctx: Context) -> list[dict]:
        """The public sources this service knows, with their licences. Only those with `enabled` true can be used."""
        return (await call(ctx, "GET", "/v1/sources"))["sources"]

    @server.tool()
    async def ask(ctx: Context, question: Question, collection: CollectionName = None,
                  sources: SourceNames = None) -> dict:
        """Answer a question from a collection, from public sources, or both, with each gate checked.
        Name a collection, at least one source, or both.

        `refused` true means there is no answer: `answer` is null, `abstained_at` names the gate that failed
        (retrieve, select, sufficient or grounded) and `message` says so in Portuguese. Each [n] in the answer
        cites the evidence with that `n`; give its `url`, or else its `source`, as the citation. `gates` other
        than "applied" means the answer was not fully checked.
        """
        result = await call(ctx, "POST", "/v1/answer", _question(question, collection, sources))
        return {"refused": result["abstained_at"] is not None, "answer": result["answer"],
                "abstained_at": result["abstained_at"], "message": result["message"],
                "evidence": _passages(result["evidence"]), "grounded": result["grounded"], "gates": result["gates"]}

    @server.tool()
    async def find_evidence(ctx: Context, question: Question, collection: CollectionName = None,
                            sources: SourceNames = None) -> dict:
        """The passages that answer a question, without writing an answer. Write the answer from these only, and
        cite the `url`, or else the `source`, of each passage you use. Name a collection, at least one source,
        or both.

        `refused` true means the evidence does not suffice, even when passages are listed: do not answer from
        them. `abstained_at` names the gate that failed: retrieve (nothing found), select (no passage is
        relevant) or sufficient (the passages do not answer the question). `gates` "unavailable" means the
        passages were not checked.
        """
        result = await call(ctx, "POST", "/v1/context", _question(question, collection, sources))
        return {"refused": result["abstained_at"] is not None, "abstained_at": result["abstained_at"],
                "evidence": _passages(result["evidence"]), "sufficient": result["sufficient"], "gates": result["gates"]}

    @server.tool()
    async def check_answer(
            ctx: Context, question: Question,
            evidence: Annotated[list[str], Field(description="The text of each passage the answer relies on")],
            answer: Annotated[str, Field(description="The answer to check, without [n] citation marks")]) -> dict:
        """Whether every fact in `answer` is supported by `evidence`. `passed` false means do not give the answer;
        `abstained_at` is then "grounded", the gate that failed."""
        verdict = await call(ctx, "POST", "/v1/check/grounding",
                             {"question": question, "evidence": evidence, "answer": answer})
        return {**verdict, "abstained_at": None if verdict["passed"] else "grounded"}

    @server.tool()
    async def add_document(
            ctx: Context,
            collection: Annotated[str, Field(description="The collection to add to; it is made if needed")],
            source: Annotated[str, Field(description="A name for the document; sending it again replaces it")],
            text: Annotated[str, Field(description="The whole content of the document")],
            format: Annotated[Literal["text", "markdown", "html"], Field(description="How `text` is marked up")] = "text",
    ) -> dict:
        """Add a document to a collection of the service, which changes what later questions find."""
        return await call(ctx, "POST", f"/v1/collections/{quote(collection, safe='')}/documents",
                          {"source": source, "text": text, "format": format})

    return server


class _Handover(Response):
    """A response that an ASGI app writes itself, so that a route and its dependencies can stand in front of it."""

    def __init__(self, app):
        self.app, self.background = app, None

    async def __call__(self, scope, receive, send):
        await self.app(scope, receive, send)


def mount(app: FastAPI, config: Config, auth: Any, max_body: int) -> None:
    """Serve the tools over streamable HTTP at ``/mcp``, behind ``auth``. Each tool call is a request to ``app``
    itself, in process, so it meets the same checks and metrics as any other."""
    server = build_server(Service("http://evidencia",
                                  http=httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app))))
    hosts = LOCAL_HOSTS + config.mcp_allowed_hosts
    # without a token, only the Host check stops a web page that rebinds its name to this service
    security = TransportSecuritySettings(
        validate_host=bool(config.mcp_allowed_hosts) or not config.api_key, allowed_hosts=hosts,
        allowed_origins=[f"{scheme}://{host}" for scheme in ("http", "https") for host in hosts])
    server.streamable_http_app(stateless_http=True, transport_security=security, max_request_body_size=max_body)
    app.router.lifespan_context = lambda _: server.session_manager.run()

    @app.api_route("/mcp", methods=["GET", "POST", "DELETE"], dependencies=[auth], include_in_schema=False)
    async def mcp():
        return _Handover(server.session_manager.handle_request)
