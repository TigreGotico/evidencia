"""Lexical retrieval quality of Collection.search without an embedder against SQLite FTS5.

    python scripts/retrieval_eval.py benchmarks/retrieval-dev.json --split dev

The questions are the answerable cases of a split case file, and the passages to find are their gold passages. The
systems are ``today`` (evidencia.Collection.search), ``fts5`` (bm25() of FTS5 that folds accents), ``fts5_accents``
(the same, keeping them) and ``fts5_idf`` (``fts5`` with the IDF of ``today``). ``corpus`` puts the passages of the
split in one collection. ``topics`` gives each question the passages of the split that share a topic with its gold
passages, a small collection like that of a remote source. Each question is also asked without its accents. A
question counts for recall@k when every gold passage is in the top k, and for any_recall@k when one is. MRR is over
the first gold passage. Each difference from ``today`` has a paired 95 % bootstrap interval. The rule holds for a
system when its recall@8 on the questions as written is at most 1 point below ``today`` on both setups.
"""
import argparse
import hashlib
import json
import math
import platform
import re
import sqlite3
import statistics
import subprocess
import unicodedata
from importlib.metadata import version
from pathlib import Path

import numpy as np

from evidencia import Collection
from gate_eval import load_cases

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "eval" / "gates_pt_heldout.json"
CUTS = (8, 16)
RESAMPLES = 2000


def require_fts5():
    try:
        sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
    except sqlite3.OperationalError as e:
        raise SystemExit(f"SQLite {sqlite3.sqlite_version} of this Python has no FTS5: {e}")


def code_sha():
    """The last commit that changed the measured package, which must have no uncommitted change."""
    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True,
                              text=True).stdout.strip()
    if git("status", "--porcelain", "--", "evidencia"):
        raise SystemExit("evidencia/ has uncommitted changes")
    return git("log", "-1", "--format=%H", "--", "evidencia")


def query_terms(query):
    """The words of two or more characters in ``query``, composed, so an accent does not split a word."""
    return re.findall(r"\b\w\w+\b", unicodedata.normalize("NFC", query))


def quoted(term):
    # a term holds no quote, and inside quotes FTS5 reads OR, NEAR and * as text
    return f'"{term}"'


def strip_accents(text):
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in decomposed if not unicodedata.combining(c)))


def fts_index(texts, diacritics=2):
    """An FTS5 table of ``texts``; the rowid is the position in the list."""
    db = sqlite3.connect(":memory:")
    db.execute(f"CREATE VIRTUAL TABLE fts USING fts5(text, content='', "
               f"tokenize='unicode61 remove_diacritics {diacritics}')")
    db.executemany("INSERT INTO fts(rowid, text) VALUES (?, ?)", enumerate(texts))
    return db


def fts_search(db, query):
    """Every position that shares a term with ``query``, best bm25() first."""
    terms = query_terms(query)
    if not terms:
        return []
    return [row for row, in db.execute("SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY rank, rowid",
                                       (" OR ".join(map(quoted, terms)),))]


def idf_search(db, passages, query):
    """``fts_search`` with the IDF of bm25s, ln(1 + x), in place of the one of bm25(), ln(x) floored at 1e-6."""
    scores = {}
    for term in query_terms(query):
        hits = db.execute("SELECT rowid, -rank FROM fts WHERE fts MATCH ?", (quoted(term),)).fetchall()
        x = (passages - len(hits) + 0.5) / (len(hits) + 0.5)
        fts5_idf = math.log(x) if x > 1 else 1e-6
        for row, score in hits:
            scores[row] = scores.get(row, 0.0) + score * math.log1p(x) / fts5_idf
    return sorted(scores, key=lambda row: (-scores[row], row))


def systems(texts):
    """Each system as a function from a query to the positions in ``texts``, best first."""
    collection = Collection("eval")
    collection.add("\n\n".join(texts), "corpus")
    if [p.text for p in collection.passages] != texts:
        raise SystemExit("chunking changed the passages")
    position = {text: i for i, text in enumerate(texts)}
    folded, unfolded = fts_index(texts), fts_index(texts, 0)
    return {"today": lambda q: [position[p.text] for p in collection.search(q, len(texts))],
            "fts5": lambda q: fts_search(folded, q),
            "fts5_accents": lambda q: fts_search(unfolded, q),
            "fts5_idf": lambda q: idf_search(folded, len(texts), q)}


def question_metrics(ranked, gold):
    """The metrics of one question; ``ranked`` holds the returned ids, best first."""
    out = {}
    for k in CUTS:
        found = set(ranked[:k]) & set(gold)
        out[f"recall@{k}"] = float(len(found) == len(set(gold)))
        out[f"any_recall@{k}"] = float(bool(found))
    out["mrr"] = next((1 / rank for rank, item in enumerate(ranked, 1) if item in gold), 0.0)
    return out


def paired_interval(system, baseline, seed=0):
    """The mean of ``system - baseline`` over the questions, and its 95 % percentile bootstrap interval."""
    diff = np.asarray(system, float) - np.asarray(baseline, float)
    means = diff[np.random.default_rng(seed).integers(0, len(diff), (RESAMPLES, len(diff)))].mean(axis=1)
    low, high = np.percentile(means, (2.5, 97.5))
    return {"delta": float(diff.mean()), "low": float(low), "high": float(high)}


def collections_of(data, split, setup):
    """The questions of ``split``, grouped by the passage ids of the collection that each one is asked of."""
    sources = data["sources"]
    ids = [p for p in data["corpus"] if sources[p]["split"] == split]
    groups = {}
    for question in data["answerable"]:
        topics = {sources[p]["topic"] for p in question["gold"]}
        members = tuple(ids) if setup == "corpus" else tuple(p for p in ids if sources[p]["topic"] in topics)
        groups.setdefault(members, []).append(question)
    return groups


def evaluate(data, split):
    report = {}
    for setup in ("corpus", "topics"):
        groups = collections_of(data, split, setup)
        rows = {}       # query form -> system -> one dict of metrics per question
        for members, questions in groups.items():
            for name, search in systems([data["corpus"][p] for p in members]).items():
                for form, rewrite in (("as_written", str), ("without_accents", strip_accents)):
                    for q in questions:
                        ranked = [members[i] for i in search(rewrite(q["question"]))]
                        rows.setdefault(form, {}).setdefault(name, []).append(question_metrics(ranked, q["gold"]))
        sizes = [len(members) for members in groups]
        report[setup] = {"collections": len(groups),
                         "passages": {"min": min(sizes), "median": statistics.median(sizes), "max": max(sizes)},
                         "questions": sum(map(len, groups.values()))}
        for form, by_system in rows.items():
            report[setup][form] = {
                name: {metric: statistics.fmean(r[metric] for r in results) for metric in results[0]}
                for name, results in by_system.items()}
            report[setup][form]["minus_today"] = {
                name: {metric: paired_interval([r[metric] for r in results], [r[metric] for r in by_system["today"]])
                       for metric in results[0]}
                for name, results in by_system.items() if name != "today"}
    return report


def rule(report):
    """For each FTS5 system, whether recall@8 is at most 1 point below ``today`` on every setup."""
    names = report["corpus"]["as_written"]["minus_today"]
    return {name: all(setup["as_written"]["minus_today"][name]["recall@8"]["delta"] >= -0.01
                      for setup in report.values()) for name in names}


def main(out, split, cases=CASES):
    require_fts5()
    report = evaluate(load_cases(cases, split), split)
    result = {"code_sha": code_sha(), "split": split, "cases": Path(cases).name,
              "cases_sha256": hashlib.sha256(Path(cases).read_bytes()).hexdigest(),
              "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
              "bm25s": version("bm25s"), "bootstrap": {"resamples": RESAMPLES, "seed": 0},
              "rule": rule(report), "setups": report}
    Path(out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(f"{'setup':8}{'questions':17}{'system':14}{'recall@8':>9}{'recall@16':>11}{'mrr':>7}")
    for setup, block in report.items():
        for form in ("as_written", "without_accents"):
            for name, m in block[form].items():
                if name != "minus_today":
                    print(f"{setup:8}{form:17}{name:14}{m['recall@8']:9.3f}{m['recall@16']:11.3f}{m['mrr']:7.3f}")
    print("rule:", result["rule"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", help="the results file to write")
    parser.add_argument("--split", required=True, choices=("dev", "test"))
    parser.add_argument("--cases", default=CASES, help="the case file")
    main(**vars(parser.parse_args()))
