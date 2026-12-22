# evidencia

<!-- agent-hint
covers: what evidencia is, the gate loop and the page list
source: evidencia/pipeline.py, evidencia/config.py
generated: no
verify: diff <(ls docs/*.md | xargs -n1 basename | grep -v '^index.md$' | sort) <(grep -oE '^\| \[[^]]*\]\([a-z-]*\.md\)' docs/index.md | sed 's/.*(\(.*\))/\1/' | sort) && python -c 'import re; t=open("docs/index.md", encoding="utf-8").read(); from evidencia.config import Config, DecisionConfig; from evidencia.sources import CATALOG; assert DecisionConfig().run.split("/")[1] == re.findall(r"The default decision model is (\S+)\. Its", t)[-1].lower().replace("á", "a"); assert Config().generator == re.findall(r"The default chat model is (\w+)", t)[-1].lower(); assert len(CATALOG) == 21 and "twenty-one public" in t'
see: ../README.md
note: keep the page list in the same order as the footers
-->

evidencia answers questions from your documents and from public Portuguese sources, only when a decision model says that the evidence supports the answer. It is a Python package, an HTTP service, a demo page and an MCP server. It is an in-house research service for European Portuguese (pt-PT).

The decision model answers three yes/no questions:

1. **Select.** Does this passage help to answer the question?
2. **Sufficient.** Is the selected evidence enough to answer? If not, evidencia retrieves more passages and asks again.
3. **Grounded.** Is every fact in the generated answer supported by the evidence?

When a gate fails, evidencia does not answer. Each response gives the probability and the threshold of each gate that ran, so you can audit every decision.

```mermaid
flowchart LR
    Q[Question] --> R[Retrieve]
    C[(Collections)] --> R
    S[Public sources] --> R
    R --> SEL{Select}
    SEL --> SUF{Sufficient}
    SUF -- no, widen --> R
    SUF -- no, last round --> A1[Abstain]
    SUF -- yes --> G[Chat model writes the answer]
    G --> GR{Grounded}
    GR -- no --> A2[Abstain]
    GR -- yes --> ANS[Answer with citations]
```

The default decision model is Jevásio-0.8B-v2. Its licence is CC BY-NC-SA 4.0, so a deployment with the default model is for research and non-commercial use only. Refer to [Decision models](decision-models.md). The default chat model is AMALIA, served by llama.cpp. Refer to [Chat models](generators.md).

## Pages

Read the pages in this order. Each page links to the next one at its end.

| Page | Contents |
| --- | --- |
| [Step-by-step setup](setup.md) | A guided install for readers who do not program |
| [Getting started](getting-started.md) | Install, start the service, ask a first question |
| [Gates](gates.md) | How the three gates decide, the retrieval rounds, and what each abstention means |
| [Decision models](decision-models.md) | The models, their licences, and the HTTP and in-process backends |
| [Chat models](generators.md) | AMALIA, Claude, OpenAI, OpenRouter, OpenCode, Ollama and API keys |
| [Documents](documents.md) | Formats, passages, persistence, hybrid retrieval and near-duplicates |
| [Public sources](sources.md) | The twenty-one public sources, their licences, and how they are searched |
| [Agents](agents.md) | Connect Claude Desktop, Claude Code or OpenCode through MCP |
| [Demo page](demo.md) | The web page that shows each gate decide |
| [HTTP API](api.md) | Every endpoint, with request and response examples |
| [Vendor APIs](vendor-apis.md) | The OpenAI vector store search |
| [Configuration](configuration.md) | Every setting and environment variable |
| [Deployment](deployment.md) | Every deployment option, containers, authentication and health checks |
| [Observability](observability.md) | Request ids, text and JSON logs, and the Prometheus metrics |
| [Python](python.md) | Use evidencia as a library |
| [Evaluation](evaluation.md) | The pt-PT gate cases and the measurement scripts |
| [Troubleshooting](troubleshooting.md) | Each error message and its fix |

---
[Step-by-step setup →](setup.md)
