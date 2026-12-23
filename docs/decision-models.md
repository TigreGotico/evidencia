<!-- agent-hint: Backed by evidencia/protocol.py (the wire models), evidencia/decision.py (HttpDecision, LocalDecision, BATCH), the /v1/systemone routes in evidencia/api.py and DecisionConfig in evidencia/config.py. The licence statements are legal facts: never soften the non-commercial terms of Jevásio. The grounding probabilities in the comparison table come from a measured probe; re-measure before changing them. -->

# Decision models

The decision model answers the gate questions. evidencia works with any model that uses the System One request shape, through one of two backends:

- **Local:** the model runs inside the evidencia process. This needs the `local` extra.
- **HTTP:** evidencia sends the questions to a decision server.

## Models

| Model | Licence | Use |
| --- | --- | --- |
| [Jevásio-0.8B-v2](https://huggingface.co/TigreGotico/jevasio-0.8b-v2) | CC BY-NC-SA 4.0 | Default. Trained on pt-PT decisions. Research and non-commercial use only |
| [Kev-0.8B](https://huggingface.co/jaredpalmer/kev-0.8b) | Apache-2.0 | Commercial use is allowed. Trained on English decisions |

The licence of the model applies to what you do with it. A deployment with Jevásio is for research and non-commercial use only. To use Kev, set `decision.run = "jaredpalmer/kev-0.8b"`.

Kev-0.8B is weaker at the grounded gate, mainly when the evidence is short. With the evidence "Lisboa é a capital de Portugal." and the question "Qual é a capital de Portugal?", the two models give these grounding probabilities, in fp32:

| Answer | Jevásio-0.8B-v2 | Kev-0.8B |
| --- | --- | --- |
| "Lisboa." | 0.996 | 0.960 |
| "O Porto." | 0.101 | 0.876 |
| "Porto, inventado." | 0.008 | 0.841 |
| "Coimbra." | 0.028 | 0.873 |

On this example, only a Kev threshold above 0.876 blocks the wrong answers. On the evaluation cases, a Kev threshold of 0.9 blocks every wrong answer, and 16 of 22 right answers too. If you use Kev, measure the grounded threshold on your own questions first. Refer to [Evaluation](evaluation.md).

## The System One request shape

A request holds a state and one or more typed questions. evidencia asks one `noul` (yes/no) question per request:

```json
{
  "state": {"question": "Qual é a capital de Portugal?", "evidence": ["Lisboa é a capital de Portugal."], "answer": "Lisboa."},
  "model": "kev-latest",
  "questions": {
    "grounded": {
      "type": "noul",
      "instructions": "A resposta é suportada pela evidência? ...",
      "criteria": {"true": "...", "false": "..."}
    }
  }
}
```

The response maps each question to its answer:

```json
{"model": "kev-latest", "answers": {"grounded": {"type": "noul", "noul": 0.9959}}}
```

`noul` must be a number from 0 to 1. evidencia treats any other value as a malformed reply.

### Batch requests

The select gate asks one question about each passage. evidencia sends them to `POST /v1/systemone/batch` as a list of single requests, at most 16 in each call. This is the number of states in one forward pass of the local model. A batch request:

```json
[
  {
    "state": {"question": "Qual é a capital de Portugal?", "passage": "Lisboa é a capital de Portugal."},
    "model": "kev-latest",
    "questions": {"select": {"type": "noul", "instructions": "..."}}
  },
  {
    "state": {"question": "Qual é a capital de Portugal?", "passage": "..."},
    "model": "kev-latest",
    "questions": {"select": {"type": "noul", "instructions": "..."}}
  }
]
```

The reply is a list of the same length, in the order of the requests. Each item is a reply, or an error object for a request that the server refuses:

```json
[
  {"model": "kev-latest", "answers": {"select": {"type": "noul", "noul": 0.9312}}},
  {"status": 422, "message": "decision model rejected the request"}
]
```

`status` is 400, 413 or 422, and the error applies to its request only. A server that cannot answer a request for another reason fails the whole call with an error status. A reply item with a field that is not shown here is malformed. The reply is positional, so evidencia cannot detect a server that reorders it.

A batch request holds at most 64 requests; the service returns 422 to a longer list. The wait for the reply is `decision.timeout` for each state in the batch.

An error status for the whole call has these effects:

| Status | Effect |
| --- | --- |
| 404 or 405 | The server has no batch route. See below |
| 413 | evidencia sends each state of this batch alone, once, to `/v1/systemone`. Later batches use the batch route |
| 400 or 422 | Each state of the batch is refused |
| A redirect or any other status | The backend is unavailable. evidencia does not follow redirects |

A server does not have to provide the batch route. When the batch path returns 404 or 405, evidencia logs one warning. Then it sends one `/v1/systemone` request for each state, up to `decision.workers` at a time, until it restarts.

The models of the wire format are in `evidencia/protocol.py`.

## Local backend

```toml
[decision]
backend = "local"
run = "TigreGotico/jevasio-0.8b-v2"   # a Hugging Face model id, or a local checkpoint directory
device = "auto"                        # auto, cpu, cuda or mps
```

- The model loads on the first gate question, not when the service starts.
- `device = "auto"` uses CUDA when it is available and the CPU when it is not.
- The default precision is bf16 on CUDA and fp32 on other devices. Set `decision.dtype` to `bf16` or `fp32` to choose.
- If the model cannot load, the backend is unavailable. After that first failed load, `/health` reports `degraded`. The next question tries to load the model again.

The inference code is four modules of [Kev](https://github.com/jaredpalmer/kev) in `evidencia/_vendor/kev/`, under the Apache License 2.0. They run on plain PyTorch, without CUDA graphs or fused kernels.

## HTTP backend

```toml
[decision]
backend = "http"
url = "http://127.0.0.1:8008"   # the server root
key = "secret"                  # optional bearer token
model = "kev-latest"            # model name sent in each request
timeout = 30                    # seconds for each state in a request
```

evidencia sends the select questions to `POST {url}/v1/systemone/batch`, each other question to `POST {url}/v1/systemone`, and `GET {url}/v1/models` for health checks. The server decides which checkpoint answers.

evidencia sorts the server's replies as follows:

| Reply | Treated as |
| --- | --- |
| 200 with an answer for every question | An answer |
| 400, 413 or 422, for a call or for one item of a batch | A refusal. The gate that asked abstains. For a whole batch call, see [Batch requests](#batch-requests). Refer to [Gates](gates.md) |
| A redirect, any other error status, no connection, a timeout, or a malformed body, such as a batch reply of the wrong length | The backend is unavailable. `fail_open` applies |

## One instance as the backend of another

An evidencia instance serves its own decision model on `POST /v1/systemone` and `POST /v1/systemone/batch`, and names it on `GET /v1/models`. A second instance can use the first as its HTTP backend:

```toml
[decision]
backend = "http"
url = "http://gpu-host:8080"
key = "the first instance's api_key"
```

The first instance needs `decision.backend = "local"`. This puts the model on one machine with a GPU and lets other instances share it.

---
[← Gates](gates.md) · [Home](index.md) · [Chat models →](generators.md)
