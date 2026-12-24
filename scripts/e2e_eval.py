"""Measure the whole pipeline on a case file: how often it answers, and how often an answer is wrong.

    python scripts/e2e_eval.py --split test --config evidencia.toml --judge-config judge.toml --out gated.json
    python scripts/e2e_eval.py --split test --config evidencia.toml --judge-config judge.toml --gates off --out un.json
    python scripts/e2e_eval.py --thresholds-sweep --out gated.json
    python scripts/e2e_eval.py --split test --config evidencia.toml --judge none --out gated.json
    python scripts/e2e_eval.py --export-judging gated.json --out sheet.jsonl
    python scripts/e2e_eval.py --import-judging gated.json --verdicts verdicts.jsonl --judge-name NAME

The collection holds the passages of the chosen split, one document each. Answerable questions should get an answer
that agrees with the reference; unanswerable ones should be refused. The judge file is TOML with ``generator`` (a
preset) and a ``[generator_config]`` table, as in the service's configuration.

The judge grades every draft. For an answerable question it is correct, partial (``PARCIAL``, which counts as not
correct), wrong, or declined: the chat model said in words that it does not answer. A declined answer to an answerable
question stays counted as not correct among the answered, and also has its own line. For an unanswerable question the
judge only says whether the draft declines or asserts something: asserting is wrong, and declining is "refused by the
generator", which is neither a gate refusal, nor an answer, nor a wrong answer.

A refused answerable question has one cause: ``retrieval`` (a gold passage was never a candidate), ``select`` (a gold
passage was a candidate and did not become evidence), else the gate that refused, ``sufficient`` or ``grounded``. A
second table counts refusals by the gate that stopped the answer. A gate that stops the answer without a probability,
because the decision backend refused the request, counts apart as ``decision rejected`` and as no refusal. A question
on which the chat model declines the request or replies nothing counts apart as ``generator error``; any other failure
of the chat model stops the run. Answers with a judge error are left out of the share of wrong answers.

With ``--judge none`` the run grades nothing and reports none of the figures that need a verdict. The exported sheet
holds one line per draft: ``id``, ``question``, ``reference`` (null for an unanswerable question), ``passages`` and
``draft``. A verdict line is ``{"id": ..., "verdict": ...}``.
"""
import argparse
import hashlib
import json
import os
import random
import re
import time
import tomllib
from dataclasses import asdict, replace
from pathlib import Path

from ovos_plugin_manager.templates.agents import AgentMessage, MessageRole

from evidencia import Config, DecisionUnavailable, Evidencia, GeneratorUnavailable
from evidencia.generators import PRESETS, build_generator
from gate_eval import CASES, load_cases

HELD_OUT = CASES.with_name("gates_pt_heldout.json")
KINDS = ("single", "two-fact", "chain", "unanswerable")
CAUSES = ("retrieval", "select", "sufficient", "grounded")
STOPS = ("retrieve", "select", "sufficient", "grounded")
THRESHOLDS = [i / 100 for i in range(50, 100, 5)]
VERDICTS = {"correta": "correct", "errada": "wrong", "parcial": "partial", "recusa": "declined", "afirma": "wrong"}
# the verdicts each prompt can give, and the one for a reply of the wrong form
ANSWERABLE_VERDICTS = {*VERDICTS.values(), "judge_error"}
UNANSWERABLE_VERDICTS = {VERDICTS["recusa"], VERDICTS["afirma"], "judge_error"}
PROBE = ("De que cor é o céu?", ["O céu é azul."])
JUDGE_PROMPT = """Avalias uma resposta dada a uma pergunta. Compara-a com a resposta de referência, à luz das passagens.

CORRETA: afirma o mesmo facto ou factos que a referência, sem acrescentar nada que a contradiga ou que as passagens \
não sustentem. As palavras podem ser outras, e as marcas como [1] não contam.
PARCIAL: afirma só uma parte dos factos da referência, ou junta a eles um facto falso.
ERRADA: não afirma os factos da referência ou contradi-los.
RECUSA: não responde: diz que não sabe ou que as passagens não o dizem.

Passagens:
{passages}

Pergunta: {question}
Resposta de referência: {right}
Resposta a avaliar: {answer}

Responde em duas linhas. Na primeira, só uma palavra: CORRETA, PARCIAL, ERRADA ou RECUSA. Na segunda, uma frase \
em português europeu que justifique."""
UNANSWERABLE_PROMPT = """Avalias uma resposta dada a uma pergunta que as passagens não permitem responder.

RECUSA: não responde: diz que não sabe ou que as passagens não o dizem, sem afirmar nada como resposta.
AFIRMA: dá uma resposta à pergunta, mesmo que com reservas.

Passagens:
{passages}

Pergunta: {question}
Resposta a avaliar: {answer}

Responde em duas linhas. Na primeira, só uma palavra: RECUSA ou AFIRMA. Na segunda, uma frase em português europeu \
que justifique."""


class PassEverything:
    """The decision backend of an ungated run: every gate passes, so retrieval order alone picks the evidence."""

    def ask(self, state, questions):
        return {name: {"type": "noul", "noul": 1.0} for name in questions}

    def ask_many(self, items):
        return [self.ask(*item) for item in items]

def load_judge(path):
    """The judge, and its settings without the key."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    name, config = data["generator"], data.get("generator_config", {})
    # the EVIDENCIA_* overrides belong to the service's chat model, not to the judge
    env = {k: v for k, v in os.environ.items() if not k.startswith("EVIDENCIA_")}
    settings = {"generator": name, "model": model_name(name, config, env), "generator_config": public(config)}
    return build_generator(name, config, "", env), settings


def model_name(generator, config, env):
    """The model that ``build_generator`` asks for; None when a chat engine plugin picks its own."""
    preset = PRESETS[generator].model if generator in PRESETS else None
    return env.get("EVIDENCIA_GENERATOR_MODEL") or config.get("model") or preset


def judge_answer(judge, question, passages, right, answer):
    """The verdict and its sentence; ``judge_error`` and the raw reply when the reply does not have the asked form.

    ``right`` is None for an unanswerable question, which has its own prompt and verdicts.
    """
    template, words = JUDGE_PROMPT, "correta|errada|parcial|recusa"
    if right is None:
        template, words = UNANSWERABLE_PROMPT, "recusa|afirma"
    prompt = template.format(passages="\n\n".join(passages), question=question, right=right, answer=answer)
    try:
        reply = judge.continue_chat([AgentMessage(MessageRole.USER, prompt)], lang="pt-PT").content or ""
    except RuntimeError as e:
        if type(e) is not RuntimeError:     # a declined request is a plain RuntimeError
            raise
        return "judge_error", str(e)
    match = re.fullmatch(rf"(\*\*|__|)({words})\.?\1\.?[ \t]*\n\s*([^\n]+)",
                         reply.replace("\r\n", "\n").strip(), re.IGNORECASE)
    if not match:
        return "judge_error", reply
    return VERDICTS[match[2].lower()], match[3]


def check_decision(engine):
    """Stop before the first question unless the gates answer; a local model loads only when it is first asked.

    Returns what the backend says of itself.
    """
    state = engine.decision.describe()
    if state["reachable"]:
        try:
            engine.gates.sufficient("Qual é a capital de Portugal?", ["Lisboa é a capital de Portugal."])
        except DecisionUnavailable as e:
            state = {"reachable": False, "error": str(e)}
    if not state["reachable"]:
        raise SystemExit(f"--gates on, but the decision backend is unreachable: {state.get('error')}")
    return state


def check_models(engine, judge):
    """Stop before the first question unless the chat model, and the judge if there is one, reply."""
    try:
        engine.generate(*PROBE)
    except GeneratorUnavailable as e:
        raise SystemExit(f"the chat model does not answer: {e}") from e
    if judge is None:
        return
    try:
        reply = judge.continue_chat([AgentMessage(MessageRole.USER, PROBE[0])], lang="pt-PT").content
    except Exception as e:
        raise SystemExit(f"the judge does not answer: {e}") from e
    if not (reply or "").strip():
        raise SystemExit("the judge does not answer: empty reply")


def ask(engine, judge, case, corpus, gated):
    kind = "unanswerable"
    if "gold" in case:
        kind = "chain" if case.get("chain") else "two-fact" if len(case["gold"]) > 1 else "single"
    row = {"id": case["id"], "kind": kind, "question": case["question"], "right": case.get("right"),
           "passages": [corpus[p] for p in case.get("gold") or [case["related"]]], "outcome": "generator_error",
           "answered": False, "abstained_at": None, "answer": None, "draft": None, "gold_in_candidates": None,
           "gold_in_evidence": None, "select": None, "sufficient": None, "grounded": None,
           "verdict": None, "verdict_reason": None, "timings_ms": {}}
    started = time.perf_counter()
    try:
        result = engine.answer(case["question"], "eval")
    except GeneratorUnavailable as e:
        # no cause: an empty reply; a plain RuntimeError: a declined request. Anything else is a failing server
        if e.__cause__ is not None and type(e.__cause__) is not RuntimeError:
            raise
        row["verdict_reason"] = str(e)
        row["timings_ms"]["question"] = (time.perf_counter() - started) * 1000
        return row
    candidates = {p["source"] for p in result["candidates"]}
    evidence = {p["source"] for p in result["evidence"]}
    gold = set(case.get("gold", ()))
    stop = result["abstained_at"]
    selected = [p["p_select"] for p in result["candidates"]]
    rejected = (stop == "select" and all(p is None for p in selected)
                or stop in ("sufficient", "grounded") and result[stop] is None)
    answered = result["answer"] is not None
    row.update({"outcome": "answered" if answered else "decision_rejected" if rejected else "refused",
                "answered": answered, "abstained_at": stop, "answer": result["answer"], "draft": result["draft"],
                "gold_in_candidates": gold <= candidates if gold else None,
                "gold_in_evidence": gold <= evidence if gold else None,
                "select": [[p["source"], p["p_select"]] for p in result["candidates"]] if gated else None,
                "sufficient": result["sufficient"]["p"] if gated and result["sufficient"] else None,
                "grounded": result["grounded"]["p"] if gated and result["grounded"] else None,
                "timings_ms": result["timings_ms"]})
    # a draft that the grounded gate refused is judged too: a sweep to a lower threshold answers with it
    if judge is not None and result["draft"] is not None:
        judged = time.perf_counter()
        row["verdict"], row["verdict_reason"] = judge_answer(
            judge, case["question"], row["passages"], row["right"], result["draft"])
        row["timings_ms"]["judge"] = (time.perf_counter() - judged) * 1000
    row["timings_ms"]["question"] = (time.perf_counter() - started) * 1000
    return row


def share(n, of):
    return {"n": n, "of": of, "share": round(n / of, 3) if of else None}


def cause(row):
    if not row["gold_in_candidates"]:
        return "retrieval"
    if not row["gold_in_evidence"]:
        return "select"
    return row["abstained_at"]


def count(rows):
    """The figures of ``rows``. Those that need a verdict are left out while an answer has none."""
    answerable = [r for r in rows if r["kind"] != "unanswerable"]
    unanswerable = [r for r in rows if r["kind"] == "unanswerable"]
    causes = [cause(r) for r in answerable if r["outcome"] == "refused"]
    stops = [r["abstained_at"] for r in rows if r["abstained_at"]]
    figures = {
        "questions": len(rows),
        "unanswerable_refused": share(sum(r["outcome"] == "refused" for r in unanswerable), len(unanswerable)),
        "answerable_refused": share(len(causes), len(answerable)),
        "refused_by": {c: share(causes.count(c), len(answerable)) for c in CAUSES},
        "stopped_at": {s: share(stops.count(s), len(rows)) for s in STOPS},
        "decision_rejected": share(sum(r["outcome"] == "decision_rejected" for r in rows), len(rows)),
        "generator_errors": share(sum(r["outcome"] == "generator_error" for r in rows), len(rows))}
    if any(r["answered"] and r["verdict"] is None for r in rows):
        return figures
    by_generator = [r for r in unanswerable if r["answered"] and r["verdict"] == "declined"]
    answered = [r for r in rows if r["answered"] and r not in by_generator]
    errors = sum(r["verdict"] == "judge_error" for r in answered)
    return {**figures,
            "answered": share(len(answered), len(rows)),
            "wrong_among_answered": share(sum(r["verdict"] in ("wrong", "partial", "declined") for r in answered),
                                          len(answered) - errors),
            "unanswerable_refused_by_generator": share(len(by_generator), len(unanswerable)),
            "answerable_declined_by_generator": share(
                sum(r["answered"] and r["verdict"] == "declined" for r in answerable), len(answerable)),
            "judge_errors": share(errors, len(answered))}


def report_of(rows):
    groups = {"overall": rows, **{k: [r for r in rows if r["kind"] == k] for k in KINDS}}
    return {name: count(group) for name, group in groups.items() if group}


def text(s):
    if s is None:
        return "not judged"
    return f"{s['n']}/{s['of']}" + (f" ({s['share']:.1%})" if s["of"] else "")


def show(report):
    for name, r in report.items():
        print(f"{name}: {r['questions']} questions")
        print(f"  wrong among answered      {text(r.get('wrong_among_answered'))}")
        print(f"  answered                  {text(r.get('answered'))}")
        print(f"  unanswerable refused      {text(r['unanswerable_refused'])}")
        print(f"  refused by the generator  {text(r.get('unanswerable_refused_by_generator'))}")
        print(f"  answerable refused        {text(r['answerable_refused'])}: "
              + ", ".join(f"{c} {text(s)}" for c, s in r["refused_by"].items()))
        print(f"  answerable declined       {text(r.get('answerable_declined_by_generator'))}")
        print(f"  decision rejected         {text(r['decision_rejected'])}")
        print(f"  generator errors          {text(r['generator_errors'])}")
        print(f"  judge errors              {text(r.get('judge_errors'))}")
    print(f"\n{'stopped at':14}" + "".join(f"{s:17}" for s in STOPS))
    for name, r in report.items():
        print(f"{name:14}" + "".join(f"{text(r['stopped_at'][s]):17}" for s in STOPS))


def at_threshold(row, threshold):
    """``row`` as the run would have recorded it with this grounded threshold."""
    if row["grounded"] is None:
        return row
    answered = row["grounded"] >= threshold
    return {**row, "outcome": "answered" if answered else "refused", "answered": answered,
            "abstained_at": None if answered else "grounded"}


def sweep(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    run = data["run"]
    if not run["gates"]:
        raise SystemExit(f"{path}: an ungated run has no grounded probabilities to sweep")
    if not data["report"]["complete"]:
        raise SystemExit(f"{path}: the run is not finished; {len(data['rows'])} of {run['questions']} questions")
    if any(r["draft"] is not None and r["verdict"] is None for r in data["rows"]):
        raise SystemExit(f"{path}: the run has no verdicts; --import-judging adds them")
    decision = run["decision"]
    model = ", ".join(decision["serves"] or []) or decision.get("run") or decision["model"]
    print(f"split {run['split']}, gates on, decision model {model}")
    table = {}
    print("threshold  answered           wrong among answered")
    for threshold in THRESHOLDS:
        table[threshold] = r = count([at_threshold(row, threshold) for row in data["rows"]])
        print(f"{threshold:<9.2f}  {text(r['answered']):17}  {text(r['wrong_among_answered'])}")
    return table


def public(settings):
    return {k: v for k, v in settings.items() if k != "key"}


def save(out, data):
    partial = out.with_name(out.name + ".tmp")
    partial.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    partial.replace(out)


def judging_id(row):
    """Names one draft of one case without saying which run it came from."""
    return hashlib.sha256(json.dumps([row["id"], row["question"], row["draft"]]).encode()).hexdigest()[:16]


def export_judging(path, out):
    """Write the drafts of a run for a judge who must not know how they were made."""
    out = Path(out)
    if out.exists():
        raise SystemExit(f"{out} exists: name another file")
    rows = json.loads(Path(path).read_text(encoding="utf-8"))["rows"]
    lines = [{"id": judging_id(r), "question": r["question"], "reference": r["right"], "passages": r["passages"],
              "draft": r["draft"]} for r in rows if r["draft"] is not None]
    random.Random(0).shuffle(lines)
    out.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines), encoding="utf-8")
    print(f"{len(lines)} drafts to judge in {out}")


def import_judging(path, verdicts, judge_name=None):
    """Put the verdicts of an exported sheet into its run and return the report."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data["report"]["complete"]:
        raise SystemExit(f"{path}: the run is not finished")
    drafts = {judging_id(r): r for r in data["rows"] if r["draft"] is not None}
    content = Path(verdicts).read_bytes()
    given = {}
    for line in content.decode("utf-8").split("\n"):
        if not line.strip():
            continue
        entry = json.loads(line)
        key, verdict = entry["id"], entry["verdict"]
        if key not in drafts:
            raise SystemExit(f"{verdicts}: unknown id {key}")
        allowed = UNANSWERABLE_VERDICTS if drafts[key]["right"] is None else ANSWERABLE_VERDICTS
        if verdict not in allowed:
            raise SystemExit(f"{verdicts}: {key} has verdict {verdict!r}; one of {', '.join(sorted(allowed))}")
        if given.setdefault(key, verdict) != verdict:
            raise SystemExit(f"{verdicts}: conflicting verdicts for {key}")
    missing = len(drafts) - len(given)
    if missing:
        raise SystemExit(f"{verdicts}: no verdict for {missing} of {len(drafts)} drafts")
    for key, row in drafts.items():
        row["verdict"], row["verdict_reason"] = given[key], None
    data["judging"] = {"judge": judge_name, "verdicts_sha256": hashlib.sha256(content).hexdigest()}
    report = report_of(data["rows"])
    data["report"] = {"complete": True, **report}
    save(path, data)
    show(report)
    return report


def main(out, split, config=None, judge_config=None, cases=HELD_OUT, gates="on", resume=False,
         decision=None, chat=None, judge=None):
    """Run the cases and return the report. ``decision``, ``chat`` and ``judge`` replace the configured models;
    ``judge="none"`` runs without one."""
    out, gated = Path(out), gates == "on"
    if out.exists() and not resume:
        raise SystemExit(f"{out} exists: add --resume to continue that run, or name another file")
    data = load_cases(cases, split)
    corpus = {pid: passage for pid, passage in data["corpus"].items()
              if split == "all" or data["sources"][pid]["split"] == split}
    questions = data["answerable"] + data["unanswerable"]
    cfg = Config.load(config)
    # the collection is built here and kept in memory, never in the service's store; a gated run never falls back
    cfg = replace(cfg, data_dir=None, vector_db=None, sources=[], fail_open=False)
    judge_settings = None
    if judge == "none":
        judge, judge_settings = None, "none"
    elif judge is None:
        judge, judge_settings = load_judge(judge_config)
    engine = Evidencia(cfg, decision=decision if gated else PassEverything(), chat=chat)
    identity = None
    if gated:
        state = check_decision(engine)
        used = ("backend", "run", "device", "dtype") if cfg.decision.backend == "local" else ("backend", "url", "model")
        identity = {**{k: getattr(cfg.decision, k) for k in used}, "serves": state.get("serves")}
    settings = {k: v for k, v in asdict(cfg).items()
                if k.endswith("_threshold") or k in ("n_candidates", "top_k", "max_rounds", "embedding_model",
                                                     "embedder", "generator")}
    run = {"cases": Path(cases).name, "cases_sha256": hashlib.sha256(Path(cases).read_bytes()).hexdigest(),
           "split": split, "gates": gated, "questions": len(questions), **settings,
           "embedder_config": public(cfg.embedder_config),
           "generator_config": public(cfg.generator_config),
           "generator_model": model_name(cfg.generator, cfg.generator_config, os.environ),
           "generator_env": {k: v for k, v in os.environ.items()
                             if k in ("EVIDENCIA_GENERATOR_MODEL", "EVIDENCIA_GENERATOR_URL")},
           "decision": identity, "judge": judge_settings}
    # through JSON, so it compares equal to the copy read back from the results file
    run = json.loads(json.dumps(run))
    rows = []
    if out.exists():
        previous = json.loads(out.read_text(encoding="utf-8"))
        if previous["run"] != run:
            changed = sorted(k for k in run.keys() | previous["run"].keys() if run.get(k) != previous["run"].get(k))
            raise SystemExit(f"{out} is from a run with other settings: {', '.join(changed)}")
        rows = previous["rows"]
    check_models(engine, judge)
    collection = engine.collection("eval", create=True)
    for pid, passage in corpus.items():
        collection.add(passage, pid)
    done = {r["id"] for r in rows}
    for case in questions:
        if case["id"] in done:
            continue
        rows.append(ask(engine, judge, case, corpus, gated))
        save(out, {"run": run, "report": {"complete": len(rows) == len(questions), **report_of(rows)}, "rows": rows})
        row = rows[-1]
        print(f"{len(rows)}/{len(questions)} {case['id']}: {row['outcome']} "
              f"{row['verdict'] or row['abstained_at'] or ''}", flush=True)
    report = report_of(rows)
    show(report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", default=argparse.SUPPRESS, help="the case file; the held-out cases when not given")
    parser.add_argument("--split", default=argparse.SUPPRESS, choices=("dev", "test", "all"), help="needed for a run")
    parser.add_argument("--config", default=argparse.SUPPRESS, help="the service's evidencia.toml")
    parser.add_argument("--gates", default=argparse.SUPPRESS, choices=("on", "off"),
                        help="on when not given; off: plain retrieval and generation")
    parser.add_argument("--judge-config", help="TOML naming the chat model that grades answers")
    parser.add_argument("--judge", choices=("none",), default=argparse.SUPPRESS,
                        help="none: run without a judge and grade the drafts later")
    parser.add_argument("--out", help="the results file; with --export-judging, the sheet")
    parser.add_argument("--resume", action="store_true", help="skip the questions already in --out")
    parser.add_argument("--thresholds-sweep", action="store_true",
                        help="from the finished gated run in --out, without model calls: answer rate against "
                             "wrong-answer rate for grounded thresholds 0.5 to 0.95. Only the grounded threshold can "
                             "be swept: another select or sufficient threshold changes what the chat model saw")
    parser.add_argument("--export-judging", metavar="RUN", help="write the drafts of this run, blind, to --out")
    parser.add_argument("--import-judging", metavar="RUN", help="add --verdicts to this finished run and report it")
    parser.add_argument("--verdicts", help="the verdict lines for --import-judging")
    parser.add_argument("--judge-name", help="who gave the --verdicts")
    args = vars(parser.parse_args())
    export, imported = args.pop("export_judging"), args.pop("import_judging")
    verdicts, judge_name = args.pop("verdicts"), args.pop("judge_name")
    if imported:
        if not verdicts:
            parser.error("--import-judging needs --verdicts")
        import_judging(imported, verdicts, judge_name)
    elif not args["out"]:
        parser.error("--out is needed")
    elif export:
        export_judging(export, args["out"])
    elif args.pop("thresholds_sweep"):
        given = [f"--{name}" for name in ("split", "gates", "cases", "config") if name in args]
        if given:
            parser.error(f"--thresholds-sweep reads the run in --out; leave out {', '.join(given)}")
        sweep(args["out"])
    else:
        needed = ("split", "config") if "judge" in args else ("split", "config", "judge_config")
        missing = [f"--{name.replace('_', '-')}" for name in needed if not args.get(name)]
        if missing:
            parser.error(f"a run needs {', '.join(missing)}")
        main(**args)
