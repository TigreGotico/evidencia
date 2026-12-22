# AGENTS.md

evidencia is a retrieval-augmented generation service with three decision gates: select, sufficient and grounded. It gives no answer when a gate fails.

## Map

| Path | Content |
| :--- | :--- |
| `evidencia/config.py` | settings, defaults and environment variables |
| `evidencia/api.py` | HTTP routes |
| `evidencia/pipeline.py`, `gates.py`, `decision.py` | the gate loop and the decision backends |
| `evidencia/sources.py` | the public sources |
| `evidencia/index.py`, `embeddings.py`, `store.py` | retrieval and persistence |
| `evidencia/generators.py` | chat model presets |
| `evidencia/mcp_server.py` | the MCP tools |
| `evidencia/_vendor/kev/` | vendored inference modules, unchanged |
| `scripts/`, `eval/`, `benchmarks/` | measurement scripts, cases and result files |
| `docs/` | user documentation, reading order in `docs/index.md` |

## Setup and tests

```bash
uv venv -p 3.12 .venv
uv pip install --python .venv/bin/python --prerelease=allow -e ".[test]"
.venv/bin/python -m pytest -q test/
```

## Rules

- Every fact in `docs/` matches the code. The hidden comment at the top of each page names the code behind it.
- `test/test_docs_evaluation.py` checks each table cell of `docs/evaluation.md` against `benchmarks/*.json`.
- Do not edit the files in `evidencia/_vendor/kev/`.
- Never edit `evidencia/version.py`.
