"""Score the three gates on a case file, for one decision model and for a lexical baseline.

    python scripts/gate_eval.py TigreGotico/jevasio-0.8b-v2 results.json
    python scripts/gate_eval.py TigreGotico/jevasio-0.8b-v2 results.json --cases eval/gates_pt_heldout.json --split test

The baseline needs no model: BM25 score for select, the share of question words found in the evidence for
sufficiency, and the share of answer words found in the evidence for grounding. AUROC is threshold-free. The
model's accuracy is read at 0.5; the baseline has no natural threshold, so its accuracy is read at the best
threshold on these same cases, which favours the baseline. The output also holds, per gate, the model's expected
calibration error over 10 equal-width bins and the bin table. When the file has chain cases, whose second fact can
be looked for only with the first, the sufficient gate reads each with its two gold passages, which are sufficient,
and with one gold passage alone or beside the case's unrelated passage, which are not. ``sufficient/chain_2_passages``
scores the chain rows of two passages apart: the sufficient set and the two with the unrelated passage, so that the
number of passages says nothing about the label.
"""
import argparse
import json
import re
import zlib
from pathlib import Path

from evidencia import Collection, Gates, LocalDecision
from scoring import accuracy, auroc, best_accuracy, bins, ece

CASES = Path(__file__).parent.parent / "eval" / "gates_pt.json"
CATEGORIES = ("answerable", "wrong_evidence", "unanswerable", "hard_grounding", "hard_sufficiency")
STOP = set("a o as os de do da dos das em no na nos nas um uma e é que qual quem onde quando como por pelo pela "
           "ao à se foi tem com para".split())


def words(text):
    return {w for w in re.findall(r"\w+", text.lower()) if w not in STOP and len(w) > 1}


def coverage(needle, haystack):
    n = words(needle)
    return len(n & words(" ".join(haystack))) / len(n) if n else 0.0


def load_cases(path, split="all"):
    """The case file at ``path``, with only the cases of ``split``; the corpus stays whole."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if split != "all":
        for category in CATEGORIES:
            data[category] = [case for case in data[category] if case.get("split") == split]
        if not any(data[category] for category in CATEGORIES):
            raise SystemExit(f"{path}: no case has split {split!r}")
    return data


def build_cases(data):
    corpus = data["corpus"]
    select, sufficient, grounded = [], [], []
    for q in data["answerable"]:
        for c in q["gold"]:
            select.append((q["id"], q["question"], corpus[c], 1))
        select.append((q["id"], q["question"], corpus[q["distractor"]], 0))
        ev = [corpus[c] for c in q["gold"]]
        sufficient.append((q["id"], q["question"], ev, 1))
        if "partial" in q:
            sufficient.append((q["id"] + "-partial", q["question"], [corpus[c] for c in q["partial"]], 0))
        if q.get("chain"):
            clue, answer = q["gold"]
            # the unrelated passage leads in one of the two mixed sets, so its position says nothing about which gold it is
            flip = zlib.crc32(q["id"].encode()) % 2
            sufficient.append((q["id"] + "-answer", q["question"], [corpus[answer]], 0))
            for position, (name, gold) in enumerate((("partial-unrelated", clue), ("answer-unrelated", answer))):
                ids = [gold, q["unrelated"]]
                if position == flip:
                    ids.reverse()
                sufficient.append((f"{q['id']}-{name}", q["question"], [corpus[c] for c in ids], 0))
        grounded.append((q["id"] + "-right", q["question"], ev, q["right"], 1))
        grounded.append((q["id"] + "-wrong", q["question"], ev, q["wrong"], 0))
    for w in data["wrong_evidence"]:
        sufficient.append((w["id"], w["question"], [corpus[c] for c in w["evidence"]], 0))
    for u in data["unanswerable"]:
        select.append((u["id"], u["question"], corpus[u["related"]], 0))
        sufficient.append((u["id"], u["question"], [corpus[u["related"]]], 0))
    for h in data["hard_grounding"]:
        ev = [corpus[c] for c in h["evidence"]]
        grounded.append(("hard-" + h["id"] + "-right", h["question"], ev, h["right"], 1))
        grounded.append(("hard-" + h["id"] + "-wrong", h["question"], ev, h["wrong"], 0))
    for h in data["hard_sufficiency"]:
        sufficient.append(("hard-" + h["id"], h["question"], [corpus[c] for c in h["evidence"]], h["label"]))
    return select, sufficient, grounded


def scores(model, base, labels):
    return {"cases": len(labels), "positives": sum(labels),
            "model_auroc": round(auroc(model, labels), 3),
            "model_accuracy_at_0.5": round(accuracy(model, labels, 0.5), 3),
            "baseline_auroc": round(auroc(base, labels), 3),
            "baseline_best_accuracy": round(best_accuracy(base, labels), 3)}


def main(run, out, cases=CASES, split="all"):
    data = load_cases(cases, split)
    select, sufficient, grounded = build_cases(data)
    col = Collection("eval")
    col.add("\n\n".join(data["corpus"].values()), "corpus")
    gates = Gates(LocalDecision(run))
    chains = {c["id"] for c in data["answerable"] if c.get("chain")}
    rows, report, calibration = [], {}, {}
    for gate, cases in (("select", select), ("sufficient", sufficient), ("grounded", grounded)):
        model, base, labels, hard, chain = [], [], [], [], []
        for case in cases:
            cid, question, *rest, label = case
            if gate == "select":
                (passage,) = rest
                p = gates.select(question, passage)
                b = next((h.score for h in col.search(question, len(data["corpus"])) if h.text == passage), 0.0)
            elif gate == "sufficient":
                (evidence,) = rest
                p, b = gates.sufficient(question, evidence), coverage(question, evidence)
            else:
                evidence, answer = rest
                p, b = gates.grounded(question, evidence, answer), coverage(answer, evidence)
            model.append(p), base.append(b), labels.append(label), hard.append(cid.startswith("hard-"))
            chain.append(gate == "sufficient" and cid.split("-")[0] in chains and len(evidence) == 2)
            rows.append({"gate": gate, "case": cid, "label": label, "p": p, "baseline": b})
        calibration[gate] = {"ece": round(ece(model, labels), 3), "bins": bins(model, labels)}
        for subset, keep in (("all", [True] * len(labels)), ("easy", [not h for h in hard]), ("hard", hard),
                             ("chain_2_passages", chain)):
            if sum(keep) and 0 < sum(y for y, k in zip(labels, keep) if k) < sum(keep):
                pick = lambda xs: [x for x, k in zip(xs, keep) if k]
                report[f"{gate}/{subset}"] = scores(pick(model), pick(base), pick(labels))
                print(f"{gate}/{subset}", report[f"{gate}/{subset}"])
    Path(out).write_text(json.dumps({"run": run, "report": report, "calibration": calibration, "rows": rows},
                                    ensure_ascii=False, indent=1))
    print(f"cases in={len(select) + len(sufficient) + len(grounded)} rows out={len(rows)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", help="the decision model")
    parser.add_argument("out", help="the results file to write")
    parser.add_argument("--cases", default=CASES, help="the case file")
    parser.add_argument("--split", default="all", choices=("dev", "test", "all"))
    main(**vars(parser.parse_args()))
