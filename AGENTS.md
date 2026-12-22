# AGENTS.md

<!-- agent-hint
covers: the purpose, the repository map, setup, tests and rules
source: evidencia/, test/, pyproject.toml
generated: no
verify: ! grep -oE '^\| `[^|]*' AGENTS.md | grep -oE '`[^`]+`' | tr -d '`' | while read -r f; do test -e "$f" || test -e "evidencia/$f" || echo "$f"; done | grep .
see: docs/index.md
-->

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

- Every fact in `docs/` matches the code. The hidden comment below the title of each page names the code behind it, and its `verify` command fails when the page and the code differ.
- `test/test_docs_evaluation.py` checks the AUROC table, the threshold table and the figure of `docs/evaluation.md` against `benchmarks/*.json`. The `verify` command of that page checks the case counts and the regression rows.
- Do not edit the files in `evidencia/_vendor/kev/`.
- Never edit `evidencia/version.py`.
