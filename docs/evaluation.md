<!-- agent-hint: Backed by eval/gates_pt.json, scripts/gate_eval.py and scripts/parity.py. The result tables are outputs of gate_eval.py on that case file; re-run the script and replace the tables together when the cases, the gate questions or a model change. Never edit a number by hand. -->

# Evaluation

The gate thresholds decide how often evidencia answers and how often it is wrong. Measure them on questions like the ones that your users ask. This page describes the case file and the two scripts in the repository.

## The case file

`eval/gates_pt.json` holds pt-PT cases over a corpus of 12 short passages about Portugal. One person labelled the cases from the passage text. No second person reviewed them.

| Gate | Cases | Built from |
| --- | --- | --- |
| Select | 42 | The passage that answers each question, a related passage that does not, and passages for unanswerable questions |
| Sufficient | 40 | Full evidence, partial evidence for two-step questions, wrong evidence, unanswerable questions, and hard cases |
| Grounded | 44 | A right and a wrong answer for each question, and hard cases |

The hard cases defeat word overlap. The wrong answers use words from the evidence, the unanswerable questions use mostly words that the evidence contains, and the answerable questions are paraphrased.

## Gate scores

```bash
.venv/bin/python scripts/gate_eval.py TigreGotico/jevasio-0.8b-v2 results.json
```

The script runs every case through the local backend and writes each probability to `results.json`. It reports AUROC, which does not depend on a threshold, and the accuracy at 0.5. It also scores a baseline that uses no model: the BM25 score for select, and the share of question or answer words that occur in the evidence for the other gates. The baseline accuracy is read at its best threshold on the same cases, which helps the baseline.

AUROC on `eval/gates_pt.json`:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/gates-auroc-dark.svg">
  <img alt="AUROC by gate on eval/gates_pt.json. On the hard grounding cases Jevásio-0.8B-v2 scores 0.953, Kev-0.8B 0.781 and the word-overlap baseline 0.500; on the easy cases the baseline is as good as a model." src="img/gates-auroc.svg">
</picture>

`img/plot_gates.py` makes this figure from `benchmarks/jevasio-0.8b-v2.json` and `benchmarks/kev-0.8b.json`.

| Gate, subset | Cases | Jevásio-0.8B-v2 | Kev-0.8B | Baseline |
| --- | --- | --- | --- | --- |
| Select, all | 42 | 0.978 | 0.921 | 0.909 |
| Sufficient, easy | 30 | 0.951 | 0.821 | 0.973 |
| Sufficient, hard | 10 | 0.840 | 0.960 | 0.060 |
| Grounded, easy | 28 | 0.995 | 0.913 | 1.000 |
| Grounded, hard | 16 | 0.953 | 0.781 | 0.500 |

On the easy cases, word overlap is as good as a model. On the hard cases, word overlap fails, and the models stay useful.

## Choosing the grounded threshold

Jevásio ranks the grounding cases well, but it gives high probabilities to some wrong answers. The threshold decides how many of them pass. On the 44 grounding cases, 22 right and 22 wrong:

| Threshold | Jevásio: wrong answers passed | Jevásio: right answers blocked | Kev: wrong answers passed | Kev: right answers blocked |
| --- | --- | --- | --- | --- |
| 0.5 | 10 | 0 | 8 | 2 |
| 0.7 | 5 | 0 | 5 | 5 |
| 0.8 | 3 | 0 | 3 | 9 |
| 0.9 | 3 | 0 | 0 | 16 |

These counts come from the same cases that they describe, so they overstate how well a threshold works on new questions. Use them to choose a starting point, then measure on your own cases.

Both models can call partial evidence sufficient for a question that needs two facts. More retrieval rounds do not help when the first round already passes.

## Judging offline

`scripts/e2e_eval.py` runs the held-out cases through the whole pipeline and needs a judge for each draft. Do not let the chat model that wrote the drafts be that judge: it tends to accept its own mistakes. A judge of the same size on the same machine is often not available, so judging is a separate step.

```bash
.venv/bin/python scripts/e2e_eval.py --split test --config evidencia.toml --judge none --out gated.json
.venv/bin/python scripts/e2e_eval.py --export-judging gated.json --out sheet.jsonl
.venv/bin/python scripts/e2e_eval.py --import-judging gated.json --verdicts verdicts.jsonl --judge-name "who judged"
```

The run without a judge reports refusals, rejected decisions and errors. It leaves out the answer rate, the wrong answers and the figures on what the chat model declined.

Each line of the sheet has an `id`, the `question`, the `reference` answer, the `passages` and the `draft`. It does not say whether the gates were on, which model wrote the draft or what a gate decided, and the lines are shuffled. To judge several runs together, merge their sheets with `sort -u a.jsonl b.jsonl > sheet.jsonl`, which also mixes the runs.

The judge writes one line per draft, `{"id": "...", "verdict": "..."}`. For an answerable question the verdict is `correct`, `partial`, `wrong` or `declined`. For a question with a `null` reference it is `wrong`, when the draft asserts an answer, or `declined`. `judge_error` marks a draft that the judge could not grade.

The import takes the verdicts of one run. It refuses an id that the run does not have, two verdicts that differ for one id and a draft without a verdict. From merged sheets, keep for each run the lines whose id is in its own sheet. The results file records the judge name and the SHA-256 of the verdict file.

## Regression rows

`eval/regressions_pt.json` holds answers from live runs that the gates passed and should have stopped, with the evidence and the draft as the run returned them. Claude Opus 5.5 set the labels from the evidence text. No person reviewed them. The rows are not part of the case file and do not change the tables above.

```bash
.venv/bin/python scripts/regressions.py TigreGotico/jevasio-0.8b-v2
```

The script prints each row with the probability of its gate, and `right` when the gate decides as the label says at the default threshold:

| Row | Gate | Jevásio-0.8B-v2 | Result at the default threshold |
| --- | --- | --- | --- |
| "Como peço o subsídio de desemprego?" with evidence about the subsequent benefit | sufficient | 0.973 | Passes at 0.5. The model calls the evidence sufficient |
| "Quantos habitantes tem Ponta Delgada?" with an answer that calls 2011 the latest count | grounded | 0.753 | Stopped at 0.8 |

## Backend parity

```bash
.venv/bin/python scripts/parity.py dump  http://127.0.0.1:8008 server.json
.venv/bin/python scripts/parity.py check TigreGotico/jevasio-0.8b-v2 server.json fp32
```

`dump` sends fixed requests to a System One server and stores its answers. `check` sends the same requests to the local backend and compares the probabilities. It exits with an error when a probability differs by more than 0.02. With Kev-0.8B in fp32, the local backend and the reference server agree to four decimals. In bf16, they differ by less than 0.01, because the reference server uses CUDA graphs and the local backend does not.

---
[← Python](python.md) · [Home](index.md) · [Troubleshooting →](troubleshooting.md)
