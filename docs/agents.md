<!-- agent-hint: Backed by evidencia/mcp_server.py (build_server, mount, Service, INSTRUCTIONS), the /mcp settings in evidencia/config.py and the mcp command in evidencia/__main__.py. The tool list must match the @server.tool functions; test/test_mcp.py runs them over stdio and HTTP. The client configurations were run with Claude Code, OpenCode and mcp-remote; the opencode format is at opencode.ai/docs/mcp-servers. -->

# Agents

An AI agent, such as Claude Desktop, Claude Code or OpenCode, can use evidencia as a tool. The agent then answers from your documents and from the public sources, with the gates checked, and it can refuse when the evidence is not there.

There are three ways to connect an agent:

- **MCP over HTTP.** The service serves the Model Context Protocol at `/mcp`. An agent on any machine needs only the URL and the key.
- **MCP over stdio.** The agent app starts `evidencia mcp`, which sends each tool call to a running service. It needs evidencia installed on the agent's machine.
- **HTTP API.** Any program can call the [HTTP API](api.md). `GET /openapi.json` describes every endpoint, and many agent frameworks make tools from it.

Both MCP transports give the same tools.

## What the agent gets

| Tool | Does |
| --- | --- |
| `ask` | Answers a question with every gate checked. Gives the answer, the evidence with links, or the reason for a refusal |
| `find_evidence` | Gives the checked evidence for a question, without an answer. The agent writes the answer itself |
| `check_answer` | Checks an answer that the agent wrote against evidence. Gives the grounding probability |
| `list_collections` | Lists the collections and their documents |
| `list_sources` | Lists the public sources, their licences, and which are enabled |
| `add_document` | Adds a text, Markdown or HTML document to a collection |

Every tool result that can refuse says so. `ask` and `find_evidence` give `refused` and `abstained_at`, the gate that failed: `retrieve`, `select`, `sufficient` or `grounded`. `check_answer` gives `passed`, and `abstained_at: "grounded"` when the answer fails. Each passage has a number `n` and its `source`, and its `url` when it has one.

The server also gives the agent short instructions: a refusal means that the documents do not say, and the agent must not answer from memory instead.

## Before you start

On the machine of the service, install evidencia with the `mcp` extra, and start the service as in [Getting started](getting-started.md):

```bash
uv pip install --python .venv/bin/python --prerelease=allow -e ".[local,mcp]"
```

The service then serves `http://127.0.0.1:8080/mcp`. The setting `mcp = false` turns it off.

### Agents on other machines

1. Set `api_key` in the [configuration](configuration.md), or set `EVIDENCIA_API_KEY`.
2. Start the service on an address that the other machines can reach:

   ```bash
   EVIDENCIA_API_KEY=change-me evidencia serve --host 0.0.0.0
   ```

3. Give the agent the URL `http://<server>:8080/mcp` and the key.

The service has no TLS, so the key travels unencrypted over plain HTTP. Across an untrusted network, put a reverse proxy that terminates TLS in front of the service, and use its `https://` URL.

### Access rules

`/mcp` asks for the same `Authorization: Bearer <api_key>` header as the HTTP API, and returns the same 401 without it. Each tool call is checked with the key that the agent sent, and has the same limits, gates and metrics as the API call that it makes.

`/mcp` also checks two headers, as a protection against DNS rebinding:

| `mcp_allowed_hosts` | `api_key` | `Host` header that is accepted |
| --- | --- | --- |
| empty | not set | `127.0.0.1`, `localhost` or `[::1]`, each with a port |
| empty | set | any |
| set | either | the local names above, and the names in the list |

A request with an `Origin` header, which a browser sends, is accepted only from a local name or from a name in the list.

`mcp_allowed_hosts` holds `Host` values as a client sends them: `"evidencia.lan:*"` for a name with any port, `"evidencia.example.org"` for a name on the standard port. A service without a key that other machines use needs this list.

## Claude Code

Over HTTP:

```bash
claude mcp add --transport http evidencia http://127.0.0.1:8080/mcp --header "Authorization: Bearer change-me"
```

Leave out `--header` when the service has no `api_key`.

Over stdio:

```bash
claude mcp add evidencia -e EVIDENCIA_URL=http://127.0.0.1:8080 -e EVIDENCIA_API_KEY=change-me -- /home/you/evidencia/.venv/bin/evidencia mcp
```

Leave out `-e EVIDENCIA_API_KEY=change-me` when the service has no `api_key`.

Run `claude mcp list` to check that it connects.

## Claude Desktop

1. Open Claude Desktop. Go to **Settings**, then **Developer**, then **Edit Config**. This opens `claude_desktop_config.json`.
2. Add `evidencia` to `mcpServers`, with one of the two blocks below.
3. Close Claude Desktop fully and open it again. The tools appear in the tools menu of a new chat.

Over HTTP. The configuration file starts local programs only, so [mcp-remote](https://www.npmjs.com/package/mcp-remote), a third-party package that needs Node.js, connects it to the URL:

```json
{
  "mcpServers": {
    "evidencia": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://127.0.0.1:8080/mcp", "--header", "Authorization:${EVIDENCIA_AUTH}"],
      "env": {"EVIDENCIA_AUTH": "Bearer change-me"}
    }
  }
}
```

For an `http://` URL on another machine, add `"--allow-http"` to `args`. Leave out `--header`, its value and `env` when the service has no `api_key`.

Over stdio:

```json
{
  "mcpServers": {
    "evidencia": {
      "command": "/home/you/evidencia/.venv/bin/evidencia",
      "args": ["mcp"],
      "env": {"EVIDENCIA_URL": "http://127.0.0.1:8080", "EVIDENCIA_API_KEY": "change-me"}
    }
  }
}
```

Leave out `EVIDENCIA_API_KEY` when the service has no `api_key`.

## OpenCode

Add this to `opencode.json` in your project, or to the global OpenCode configuration.

Over HTTP:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "evidencia": {
      "type": "remote",
      "url": "http://127.0.0.1:8080/mcp",
      "headers": {"Authorization": "Bearer change-me"},
      "oauth": false,
      "enabled": true
    }
  }
}
```

Leave out `headers` when the service has no `api_key`.

Over stdio:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "evidencia": {
      "type": "local",
      "command": ["/home/you/evidencia/.venv/bin/evidencia", "mcp"],
      "enabled": true,
      "environment": {"EVIDENCIA_URL": "http://127.0.0.1:8080", "EVIDENCIA_API_KEY": "change-me"}
    }
  }
}
```

Leave out `EVIDENCIA_API_KEY` when the service has no `api_key`. Run `opencode mcp list` to check that it connects.

## Other MCP clients

A client that supports streamable HTTP takes the URL `http://<server>:8080/mcp` and the header `Authorization: Bearer <api_key>`.

A client that starts a stdio server takes the command `evidencia` with the argument `mcp`. The command reads two settings:

| Option | Variable | Default | Meaning |
| --- | --- | --- | --- |
| `--url` | `EVIDENCIA_URL` | `http://127.0.0.1:8080` | Address of the running service |
| `--key` | `EVIDENCIA_API_KEY` | none | The service's `api_key`, when it has one |

The stdio configurations use the full path of the command, which `realpath .venv/bin/evidencia` shows. Replace `/home/you/evidencia/.venv/bin/evidencia` with your path.

## Try it

Ask the agent a question and name the tool, for example:

> Usa a ferramenta ask do evidencia, com a coleção docs, para responder: qual é a capital de Portugal?

The agent calls `ask`, and shows the answer with its evidence. For a question that the documents do not answer, `ask` returns `refused: true` with `abstained_at`, and the agent says that the documents do not say.

## When the tools fail

The tool result is an error with the cause:

| Error | Fix |
| --- | --- |
| `cannot reach the evidencia service at http://127.0.0.1:8080; is it running?` | Start the service, or give the right `--url` |
| The client cannot connect, and the server answers 401 | Send the service's `api_key` in the `Authorization` header |
| The server answers 421 `Invalid Host header` | Add the name that the client uses to `mcp_allowed_hosts`, or set `api_key` and leave the list empty |
| The server answers 403 `Invalid Origin header` | Add the name of the web page to `mcp_allowed_hosts` |
| The server answers 404 at `/mcp` | Install the `mcp` extra on the service, and do not set `mcp = false` |
| `evidencia returned 401: invalid or missing bearer token` | Set `EVIDENCIA_API_KEY` to the service's `api_key` |
| `evidencia returned 404: no collection 'docs'` | Add a document to that collection first, or call `list_collections` |
| `evidencia returned 502: ...` | The chat model failed. Refer to [Chat models](generators.md). `find_evidence` still works |

---
[← Public sources](sources.md) · [Home](index.md) · [Demo page →](demo.md)
