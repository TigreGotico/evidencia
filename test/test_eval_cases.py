"""The committed case files are sound, and every check of scripts/check_cases.py goes red on a broken copy."""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import gate_eval  # noqa: E402
from check_cases import main, unique_keys  # noqa: E402
from gate_eval import build_cases, load_cases  # noqa: E402
from scoring import accuracy, auroc, best_accuracy, bins, ece  # noqa: E402

from evidencia.index import chunk  # noqa: E402

OLD, HELD_OUT = ROOT / "eval/gates_pt.json", ROOT / "eval/gates_pt_heldout.json"
DATA = json.loads(HELD_OUT.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", [OLD, HELD_OUT])
def test_committed_file_passes(path, capsys):
    assert main(path) == 0
    assert "errors=0" in capsys.readouterr().out


def test_held_out_split_follows_the_article_title():
    for source in DATA["sources"].values():
        share = int(hashlib.sha256(source["title"].encode()).hexdigest(), 16) % 100
        assert source["split"] == ("dev" if share < 40 else "test")


def test_held_out_passages_are_indexed_as_they_are():
    """The lexical baseline finds a passage by its text, so chunking must not change it."""
    assert chunk("\n\n".join(DATA["corpus"].values()), "text") == list(DATA["corpus"].values())


def other_split_passage(data, case):
    return next(p for p, s in data["sources"].items() if s["split"] != case["split"])


def repeat_id(data):
    data["unanswerable"][1]["id"] = data["unanswerable"][0]["id"]


def unknown_passage(data):
    data["answerable"][0]["distractor"] = "nowhere"


def article_in_two_splits(data):
    titles = [s["title"] for s in data["sources"].values()]
    source = next(s for s in data["sources"].values() if titles.count(s["title"]) > 1)
    source["split"] = "dev" if source["split"] == "test" else "test"


def case_mixes_splits(data):
    case = data["answerable"][0]
    case["distractor"] = other_split_passage(data, case)


def passage_without_source(data):
    del data["sources"][next(iter(data["sources"]))]


def repeated_passage_text(data):
    first, second, *_ = data["corpus"]
    data["corpus"][second] = data["corpus"][first]


def repeated_question(data):
    data["unanswerable"][0]["question"] = data["answerable"][0]["question"].upper()


def right_equals_wrong(data):
    data["hard_grounding"][0]["wrong"] = data["hard_grounding"][0]["right"]


def first_chain(data):
    return next(c for c in data["answerable"] if c.get("chain"))


def chain_with_one_gold_passage(data):
    first_chain(data)["gold"].pop()


def chain_with_the_same_passage_twice(data):
    case = first_chain(data)
    case["gold"][1] = case["gold"][0]


def chain_without_partial(data):
    del first_chain(data)["partial"]


def chain_with_two_partials(data):
    case = first_chain(data)
    case["partial"] = list(case["gold"])


def chain_with_the_answer_as_partial(data):
    case = first_chain(data)
    case["partial"] = case["gold"][1:]


def chain_without_unrelated(data):
    del first_chain(data)["unrelated"]


def chain_with_a_list_of_unrelated(data):
    case = first_chain(data)
    case["unrelated"] = [case["unrelated"]]


def unrelated_from_a_gold_article(data):
    case = first_chain(data)
    gold = data["sources"][case["gold"][0]]["title"]
    other = next(p for p, s in data["sources"].items() if s["title"] == gold and p not in case["gold"])
    case["unrelated"] = other


def unrelated_from_the_other_split(data):
    case = first_chain(data)
    case["unrelated"] = other_split_passage(data, case)


def distractor_in_gold(data):
    case = data["answerable"][0]
    case["distractor"] = case["gold"][0]


def partial_equal_to_gold(data):
    case = data["answerable"][0]
    case["partial"] = list(case["gold"])


def empty_partial(data):
    data["answerable"][0]["partial"] = []


def partial_outside_gold(data):
    case = data["answerable"][0]
    case["partial"] = [case["distractor"]]


def title_in_two_splits_in_another_case(data):
    titles = [s["title"] for s in data["sources"].values()]
    source = next(s for s in data["sources"].values() if titles.count(s["title"]) > 1)
    source["title"] = f" {source['title'].upper()} "
    source["split"] = "dev" if source["split"] == "test" else "test"


def source_without_title(data):
    del data["sources"][next(iter(data["sources"]))]["title"]


def empty(category, key):
    def breakage(data):
        data[category][0][key] = [] if key in ("gold", "evidence") else " "
    return breakage


def missing(category, key):
    def breakage(data):
        del data[category][0][key]
    return breakage


def missing_table(data):
    del data["unanswerable"]


def id_like_a_row_id(data):
    data["wrong_evidence"][0]["id"] = data["answerable"][0]["id"] + "-partial"


def bad_label(data):
    data["hard_sufficiency"][0]["label"] = 2


def boolean_label(data):
    data["hard_sufficiency"][0]["label"] = True


def empty_category(data):
    data["wrong_evidence"] = []


def empty_split(data):
    data["unanswerable"] = [c for c in data["unanswerable"] if c["split"] != "dev"]


@pytest.mark.parametrize("breakage, message", [
    (repeat_id, "the id repeats"),
    (unknown_passage, "unknown passage nowhere"),
    (article_in_two_splits, "is in two splits"),
    (case_mixes_splits, "is not in split"),
    (passage_without_source, "no source"),
    (repeated_passage_text, "its text repeats"),
    (repeated_question, "the question repeats"),
    (right_equals_wrong, "right equals wrong"),
    (chain_with_one_gold_passage, "a chain needs"),
    (chain_with_the_same_passage_twice, "a chain needs"),
    (chain_without_partial, "a chain needs"),
    (chain_with_two_partials, "a chain needs"),
    (chain_with_the_answer_as_partial, "a chain needs two gold"),
    (chain_without_unrelated, "one unrelated passage"),
    (chain_with_a_list_of_unrelated, "one unrelated passage"),
    (unrelated_from_a_gold_article, "from the article of a gold passage"),
    (unrelated_from_the_other_split, "is not in split"),
    (distractor_in_gold, "the distractor is a gold passage"),
    (partial_equal_to_gold, "proper non-empty subset"),
    (empty_partial, "proper non-empty subset"),
    (partial_outside_gold, "proper non-empty subset"),
    (title_in_two_splits_in_another_case, "is in two splits"),
    (source_without_title, "its source has no title"),
    (empty("answerable", "gold"), "empty gold"),
    (empty("wrong_evidence", "evidence"), "empty evidence"),
    (empty("unanswerable", "question"), "empty question"),
    (empty("answerable", "right"), "empty right"),
    (empty("hard_grounding", "wrong"), "empty wrong"),
    (missing("hard_sufficiency", "label"), "no label"),
    (missing("answerable", "right"), "no right"),
    (missing("hard_grounding", "wrong"), "no wrong"),
    (missing("unanswerable", "related"), "no related"),
    (missing("answerable", "distractor"), "no distractor"),
    (missing("answerable", "labelled_by"), "no labelled_by"),
    (missing("hard_grounding", "second_label"), "no second_label"),
    (missing("wrong_evidence", "split"), "no split"),
    (missing_table, "no 'unanswerable' table"),
    (id_like_a_row_id, "collide with a generated row id"),
    (bad_label, "label 2"),
    (boolean_label, "label True"),
    (empty_category, "no wrong_evidence case"),
    (empty_split, "no unanswerable case in split dev"),
])
def test_check_goes_red(breakage, message, tmp_path, capsys):
    data = copy.deepcopy(DATA)
    breakage(data)
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert main(path) == 1
    out = capsys.readouterr().out
    assert message in out, out[:500]


def test_a_repeated_json_key_is_an_error():
    with pytest.raises(ValueError, match="repeated key 'p1'"):
        json.loads('{"p1": "a", "p1": "b"}', object_pairs_hook=unique_keys)


def test_a_file_that_is_not_json_fails_without_a_traceback(tmp_path, capsys):
    path = tmp_path / "cases.json"
    path.write_text('{"corpus": {}, "corpus": {}}', encoding="utf-8")
    assert main(path) == 1
    assert "repeated key 'corpus'" in capsys.readouterr().out


def test_split_selects_cases_and_keeps_the_corpus():
    data = load_cases(HELD_OUT, "dev")
    assert data["corpus"] == DATA["corpus"]
    assert {c["split"] for c in data["hard_sufficiency"]} == {"dev"}
    counts = [len(build_cases(load_cases(HELD_OUT, s))[0]) for s in ("dev", "test", "all")]
    assert counts[0] + counts[1] == counts[2]
    with pytest.raises(SystemExit):
        load_cases(OLD, "dev")


class ScoreByLength:
    """A stand-in for Gates that needs no model."""
    def __init__(self, decision):
        pass

    def select(self, question, passage):
        return len(passage) / 2000

    def sufficient(self, question, evidence):
        return len(evidence) / 10

    def grounded(self, question, evidence, answer):
        return len(answer) / 1000


HAND_MADE = {
    "corpus": {p: f"texto {p}" for p in ("a", "b", "c", "d", "e", "f")},
    "answerable": [
        {"id": "q1", "question": "Um?", "gold": ["a"], "distractor": "b", "right": "Sim.", "wrong": "Não."},
        {"id": "q2", "question": "Dois?", "gold": ["c", "d"], "partial": ["c"], "unrelated": "e",
         "distractor": "b", "right": "Sim.", "wrong": "Não.", "chain": True},
    ],
    "wrong_evidence": [{"id": "w1", "question": "Três?", "evidence": ["a"]}],
    "unanswerable": [{"id": "u1", "question": "Quatro?", "related": "a"}],
    "hard_grounding": [{"id": "g1", "question": "Cinco?", "evidence": ["a"], "right": "Sim.", "wrong": "Não."}],
    "hard_sufficiency": [{"id": "s1", "question": "Seis?", "evidence": ["a"], "label": 1}],
}


def test_a_hand_made_file_expands_to_these_rows(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(HAND_MADE), encoding="utf-8")
    assert main(path) == 0
    expanded = zip(("select", "sufficient", "grounded"), build_cases(HAND_MADE), strict=True)
    assert [(row[0], gate, row[-1]) for gate, rows in expanded for row in rows] == [
        ("q1", "select", 1), ("q1", "select", 0),
        ("q2", "select", 1), ("q2", "select", 1), ("q2", "select", 0),
        ("u1", "select", 0),
        ("q1", "sufficient", 1),
        ("q2", "sufficient", 1), ("q2-partial", "sufficient", 0), ("q2-answer", "sufficient", 0),
        ("q2-partial-unrelated", "sufficient", 0), ("q2-answer-unrelated", "sufficient", 0),
        ("w1", "sufficient", 0), ("u1", "sufficient", 0), ("hard-s1", "sufficient", 1),
        ("q1-right", "grounded", 1), ("q1-wrong", "grounded", 0),
        ("q2-right", "grounded", 1), ("q2-wrong", "grounded", 0),
        ("hard-g1-right", "grounded", 1), ("hard-g1-wrong", "grounded", 0),
    ]


@pytest.mark.parametrize("split", ["dev", "test"])
def test_neither_count_nor_position_gives_the_chain_subset_away(split, tmp_path, monkeypatch):
    monkeypatch.setattr(gate_eval, "Gates", ScoreByLength)
    monkeypatch.setattr(gate_eval, "LocalDecision", lambda run: None)
    gate_eval.main("no-model", tmp_path / "out.json", HELD_OUT, split)
    out = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    data = load_cases(HELD_OUT, split)
    chains = {c["id"]: c for c in data["answerable"] if c.get("chain")}
    rows = [row for row in build_cases(data)[1] if row[0].split("-")[0] in chains and len(row[2]) == 2]
    assert out["report"]["sufficient/chain_2_passages"]["cases"] == len(rows) == 3 * len(chains)
    labels = [row[-1] for row in rows]
    # the sufficient set holds a gold in both places, so each place alone scores 0.75 at best and the two must be equal
    for place in (0, 1):
        gold = [row[2][place] in [data["corpus"][p] for p in chains[row[0].split("-")[0]]["gold"]] for row in rows]
        assert auroc(gold, labels) == pytest.approx(0.75, abs=0.1)


def test_a_dev_run_scores_only_dev_rows_with_the_model(tmp_path, monkeypatch):
    monkeypatch.setattr(gate_eval, "Gates", ScoreByLength)
    monkeypatch.setattr(gate_eval, "LocalDecision", lambda run: None)
    gate_eval.main("no-model", tmp_path / "out.json", HELD_OUT, "dev")
    out = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    select, sufficient, grounded = build_cases(load_cases(HELD_OUT, "dev"))
    assert [(r["gate"], r["case"]) for r in out["rows"]] == [
        (gate, row[0]) for gate, rows in (("select", select), ("sufficient", sufficient), ("grounded", grounded))
        for row in rows]
    assert [r["p"] for r in out["rows"] if r["gate"] == "select"] == [len(row[2]) / 2000 for row in select]
    scored = [len(row[2]) / 2000 for row in select], [row[-1] for row in select]
    assert out["report"]["select/all"]["model_auroc"] == round(auroc(*scored), 3)
    assert out["report"]["select/all"]["model_accuracy_at_0.5"] == round(accuracy(*scored, 0.5), 3)
    dev = {c["id"] for name in gate_eval.CATEGORIES for c in DATA[name] if c["split"] == "dev"}
    assert {r["case"].removeprefix("hard-").split("-")[0] for r in out["rows"]} == dev
    assert set(out["calibration"]) == {"select", "sufficient", "grounded"}
    assert sum(b["count"] for b in out["calibration"]["select"]["bins"]) == len(select)


@pytest.mark.parametrize("path, chain_rows", [(OLD, None), (HELD_OUT, 120)])
def test_chain_rows_are_a_subset_of_the_sufficient_gate_only(path, chain_rows, tmp_path, monkeypatch):
    monkeypatch.setattr(gate_eval, "Gates", ScoreByLength)
    monkeypatch.setattr(gate_eval, "LocalDecision", lambda run: None)
    gate_eval.main("no-model", tmp_path / "out.json", path)
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))["report"]
    chains = {name: scores["cases"] for name, scores in report.items() if name.endswith("/chain_2_passages")}
    assert chains == ({"sufficient/chain_2_passages": chain_rows} if chain_rows else {})


def test_auroc_counts_pairs_and_halves_ties():
    # positives 0.9 and 0.4, negatives 0.4 and 0.1: three pairs won and one tied, of four
    assert auroc([0.9, 0.4, 0.4, 0.1], [1, 1, 0, 0]) == 0.875


def test_accuracy_at_a_threshold_and_at_the_best_one():
    scores, labels = [0.9, 0.6, 0.4, 0.1], [1, 0, 1, 0]
    assert accuracy(scores, labels, 0.5) == 0.5
    assert best_accuracy(scores, labels) == 0.75


def test_a_probability_at_the_threshold_counts_as_positive():
    assert accuracy([0.5], [1], 0.5) == 1.0


def test_the_best_threshold_can_lie_above_every_score():
    assert best_accuracy([0.2, 0.4], [0, 0]) == 1.0


@pytest.mark.parametrize("score", [auroc, best_accuracy, bins, ece])
def test_scores_and_labels_pair_up(score):
    with pytest.raises(ValueError):
        score([0.9, 0.1, 0.5], [1, 0])


def test_bins_hold_their_lower_edge_and_the_last_one_holds_1():
    table = bins([0.0, 0.1, 0.15, 1.0], [0, 1, 0, 1])
    assert [b["count"] for b in table] == [1, 2, 0, 0, 0, 0, 0, 0, 0, 1]
    assert table[1] == {"low": 0.1, "high": 0.2, "count": 2, "mean_probability": 0.125, "share_positive": 0.5}
    assert table[2]["mean_probability"] is None and table[2]["share_positive"] is None


def test_ece_weighs_each_bin_gap_by_its_count():
    # bin 0.2: mean 0.25, share 0.5, two cases; bin 0.9: mean 0.95, share 1, two cases
    assert ece([0.2, 0.3 - 1e-9, 0.9, 1.0], [0, 1, 1, 1]) == pytest.approx((2 * 0.25 + 2 * 0.05) / 4)
