"""scripts/retrieval_eval.py and scripts/ingest_bench.py: metrics, the FTS5 query and the cost record."""
import hashlib
import json
import sqlite3
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import ingest_bench  # noqa: E402
import retrieval_eval  # noqa: E402
from retrieval_eval import (collections_of, fts_index, fts_search, idf_search, paired_interval,  # noqa: E402
                            query_terms, question_metrics, rule, strip_accents)


def test_sqlite_has_fts5():
    sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")


def test_missing_fts5_stops_the_script(monkeypatch):
    class NoFts5:
        def execute(self, sql):
            raise sqlite3.OperationalError("no such module: fts5")

    monkeypatch.setattr(retrieval_eval.sqlite3, "connect", lambda path: NoFts5())
    with pytest.raises(SystemExit, match="no FTS5"):
        retrieval_eval.require_fts5()


def test_recall_with_two_gold_passages():
    ranked = ["a", "g1", "b", "c", "d", "e", "f", "h", "g2"]       # g2 is ninth
    assert question_metrics(ranked, ["g1", "g2"]) == {
        "recall@8": 0.0, "any_recall@8": 1.0, "recall@16": 1.0, "any_recall@16": 1.0, "mrr": 0.5}
    assert question_metrics(["a"], ["g1", "g2"]) == {
        "recall@8": 0.0, "any_recall@8": 0.0, "recall@16": 0.0, "any_recall@16": 0.0, "mrr": 0.0}


def test_tied_passages_rank_in_their_order_and_mrr_reads_that_rank():
    db = fts_index(["gato preto", "gato preto", "cão"])
    assert fts_search(db, "gato") == idf_search(db, 3, "gato") == [0, 1]
    assert question_metrics(fts_search(db, "gato"), [1])["mrr"] == 0.5


@pytest.mark.parametrize("query, terms", [
    ('"Lisboa" AND (gato* OR NEAR(a b)) -cão', ["Lisboa", "AND", "gato", "OR", "NEAR", "cão"]),
    ("é a o", []),
    (unicodedata.normalize("NFD", "Évora e São João"), ["Évora", "São", "João"]),
])
def test_query_terms(query, terms):
    assert query_terms(query) == terms


@pytest.mark.parametrize("query", ['"', '"gato', "gato*", "NEAR(gato cão)", "gato AND", "-gato", "text:gato", "é a"])
def test_no_query_is_read_as_fts5_syntax(query):
    db = fts_index(["o gato é preto", "a casa"])
    assert fts_search(db, query) == ([0] if "gato" in query else [])


def test_operators_and_prefixes_are_words():
    db = fts_index(["near or and", "gatos", "gato"])
    assert fts_search(db, "NEAR") == [0]
    assert fts_search(db, "gat*") == []


def test_one_letter_words_match_nothing():
    assert fts_search(fts_index(["a casa é azul"]), "é a") == []


def test_accents_fold_only_when_asked():
    assert strip_accents("Évora, São João: ação") == "Evora, Sao Joao: acao"
    texts = ["a cidade de Évora"]
    assert fts_search(fts_index(texts), "evora") == [0]
    assert fts_search(fts_index(texts, 0), "evora") == []
    assert fts_search(fts_index(texts, 0), unicodedata.normalize("NFD", "Évora")) == [0]


def test_idf_fallback_counts_a_word_that_most_passages_hold():
    # "porto" is in two of three passages and "lisboa" only in a long one
    db = fts_index(["porto", "porto porto porto porto", "lisboa" + " x" * 20])
    assert all(score < 1e-5 for score, in db.execute("SELECT -rank FROM fts WHERE fts MATCH 'porto'"))
    assert fts_search(db, "porto lisboa") == [2, 1, 0]
    # by hand, k1 = 1.2, b = 0.75 and ln(1 + x): 0.877, 0.737 and 0.620
    assert idf_search(db, 3, "porto lisboa") == [1, 0, 2]


def test_interval_is_paired():
    same = [0.0, 1.0] * 50
    assert paired_interval(same, same) == {"delta": 0.0, "low": 0.0, "high": 0.0}
    out = paired_interval([1.0] * 10 + same, [0.0] * 10 + same)
    assert out["delta"] == pytest.approx(10 / 110)
    assert 0 < out["low"] < out["delta"] < out["high"] < 0.2
    assert out == paired_interval([1.0] * 10 + same, [0.0] * 10 + same)


def test_topic_collections_stay_in_the_split():
    data = {"corpus": dict.fromkeys(["a", "b", "c", "d", "e"], "x"),
            "sources": {p: {"split": s, "topic": t} for p, s, t in
                        [("a", "dev", "art"), ("b", "dev", "war"), ("c", "test", "art"), ("d", "dev", "art"),
                         ("e", "dev", "sea")]},
            "answerable": [{"gold": ["a"]}, {"gold": ["a", "b"]}]}
    assert list(collections_of(data, "dev", "topics")) == [("a", "d"), ("a", "b", "d")]
    assert list(collections_of(data, "dev", "corpus")) == [("a", "b", "d", "e")]


@pytest.mark.parametrize("deltas, holds", [((0.0, -0.01), True), ((0.2, -0.0101), False), ((-0.02, 0.0), False)])
def test_rule_needs_every_setup(deltas, holds):
    report = {setup: {"as_written": {"minus_today": {"fts5": {"recall@8": {"delta": d}}}}}
              for setup, d in zip(("corpus", "topics"), deltas)}
    assert rule(report) == {"fts5": holds}


def test_main_scores_each_system(tmp_path, capsys):
    """One question per topic, each made to split the systems; the reciprocal ranks below are counted by hand."""
    topics = {
        # "porto" is in most passages of its topic: the floored IDF of bm25() puts the long gold passage first
        "idf": ("porto lisboa", ["lisboa" + " xx" * 20, "porto", "porto porto porto porto"]),
        # today does not count one-letter words in the length of a passage, so the gold one is the shortest
        "length": ("gato", ["gato a a a a a a", "gato cao", "sol", "mar", "rio"]),
        "accent_in_question": ("Évora", ["Evora"]),
        "accent_in_passage_1": ("Óbidos", ["Óbidos"]),
        "accent_in_passage_2": ("Águeda", ["Águeda"]),
    }
    data = {"corpus": {}, "sources": {}, "answerable": [], "wrong_evidence": [], "unanswerable": [],
            "hard_grounding": [], "hard_sufficiency": []}
    for topic, (question, passages) in topics.items():
        for i, text in enumerate(passages):
            data["corpus"][f"{topic}{i}"] = text
            data["sources"][f"{topic}{i}"] = {"split": "dev", "topic": topic}
        data["answerable"].append({"question": question, "gold": [f"{topic}0"], "split": "dev"})
    cases, out = tmp_path / "cases.json", tmp_path / "out.json"
    cases.write_text(json.dumps(data), encoding="utf-8")

    retrieval_eval.main(out, "dev", cases)

    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["cases_sha256"] == hashlib.sha256(cases.read_bytes()).hexdigest()
    root = Path(__file__).resolve().parent.parent
    assert result["code_sha"] == subprocess.check_output(
        ["git", "-C", str(root), "log", "-1", "--format=%H", "--", "evidencia"], text=True).strip()
    small = result["setups"]["topics"]
    assert (small["collections"], small["questions"], result["setups"]["corpus"]["collections"]) == (5, 5, 1)
    reciprocal_ranks = {                        # idf, length, then the three accent questions
        "as_written": {"today": (1 / 3, 1, 0, 1, 1), "fts5": (1, .5, 1, 1, 1),
                       "fts5_accents": (1, .5, 0, 1, 1), "fts5_idf": (1 / 3, .5, 1, 1, 1)},
        "without_accents": {"today": (1 / 3, 1, 1, 0, 0), "fts5": (1, .5, 1, 1, 1),
                            "fts5_accents": (1, .5, 1, 0, 0), "fts5_idf": (1 / 3, .5, 1, 1, 1)},
    }
    for form, by_system in reciprocal_ranks.items():
        for name, ranks in by_system.items():
            found = sum(map(bool, ranks)) / 5
            assert small[form][name] == pytest.approx({
                "recall@8": found, "any_recall@8": found, "recall@16": found, "any_recall@16": found,
                "mrr": sum(ranks) / 5}), (form, name)
    assert small["without_accents"]["minus_today"]["fts5"]["recall@8"]["delta"] == pytest.approx(0.4)
    assert "topics  without_accents  today             0.600      0.600  0.467" in capsys.readouterr().out.splitlines()


def test_counters_leave_out_their_own_read():
    idle = ingest_bench.since(ingest_bench.counters(), ingest_bench.counters())
    assert list(idle[:2]) == [0, 0]


def test_ingest_records_each_block(tmp_path):
    out = ingest_bench.run(tmp_path, 25, 8, 10, 60, ingest_bench.embed)
    assert out["complete"] and out["documents_added"] == 25
    assert [(b["documents"], b["through"]) for b in out["blocks"]] == [(10, 10), (10, 20), (5, 25)]
    first, last = out["blocks"][0]["add"], out["blocks"][1]["add"]
    # the JSON store rewrites the collection on every add
    assert last["written_bytes"] > 2 * first["written_bytes"] > 0
    assert out["blocks"][1]["search"]["written_bytes"] < first["written_bytes"]
    assert out["blocks"][1]["search"]["read_bytes"] == 0


def test_ingest_says_when_the_time_limit_stopped_it(tmp_path):
    out = ingest_bench.run(tmp_path, 25, 8, 10, 0)
    assert not out["complete"] and out["documents_added"] == 0
