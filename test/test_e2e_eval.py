"""scripts/e2e_eval.py with stub decision, chat and judge models."""
import hashlib
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests

from conftest import StubChat, StubDecision
from evidencia import DecisionUnavailable, GeneratorUnavailable
from evidencia.decision import DecisionRejected

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from e2e_eval import (PROBE, count, export_judging, import_judging, judge_answer, load_judge, main,  # noqa: E402
                      report_of, sweep)

CORPUS = {"p1": "Lisboa é a capital de Portugal.", "p2": "O Porto fica no norte do país."}
ANSWERABLE = {"id": "a1", "question": "Qual é a capital de Portugal?", "gold": ["p1"], "right": "Lisboa."}
TWO_FACT = {"id": "a2", "question": "Qual é a capital e onde fica o Porto?", "gold": ["p1", "p2"],
            "right": "Lisboa; no norte."}
UNANSWERABLE = {"id": "u1", "question": "Quantos habitantes tem a capital?", "related": "p1"}
CORRECT = "CORRETA\nDiz o mesmo."
ASSERTS = "AFIRMA\nDá um número."
DECLINES = "RECUSA\nDiz que não sabe."


class Judge(StubChat):
    """Answers each of the two prompts with its own reply."""

    def __init__(self, answerable=CORRECT, unanswerable=ASSERTS):
        super().__init__()
        self.answerable, self.unanswerable = answerable, unanswerable

    def continue_chat(self, messages, **kwargs):
        self.reply = self.unanswerable if "não permitem responder" in messages[-1].content else self.answerable
        if messages[-1].content == PROBE[0]:
            self.reply = CORRECT
        return super().continue_chat(messages, **kwargs)


class FailsOn(StubChat):
    """Replies ``Lisboa.``, except to a prompt that holds ``question``: there it raises or replies ``outcome``."""

    def __init__(self, question, outcome):
        super().__init__()
        self.question, self.outcome = question, outcome

    def continue_chat(self, messages, **kwargs):
        self.reply = "Lisboa."
        if self.question in messages[-1].content:
            if isinstance(self.outcome, BaseException):
                raise self.outcome
            self.reply = self.outcome
        return super().continue_chat(messages, **kwargs)


class Rejects(StubDecision):
    """The backend refuses every request of one gate, select included."""

    def __init__(self, gate):
        super().__init__()
        self.gate = gate
        self.let_through = int(gate == "sufficient")    # the preflight of a gated run asks this gate once

    def ask(self, state, questions):
        if self.gate in questions:
            if not self.let_through:
                raise DecisionRejected("state too long")
            self.let_through -= 1
        return super().ask(state, questions)


class Serves(StubDecision):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def describe(self):
        return {"backend": "http", "reachable": True, "serves": [self.model]}


@pytest.fixture
def run(tmp_path):
    def make(answerable=(ANSWERABLE,), unanswerable=(UNANSWERABLE,), judge=None, **kwargs):
        cases = tmp_path / "cases.json"
        cases.write_text(json.dumps({"corpus": CORPUS, "answerable": list(answerable),
                                     "unanswerable": list(unanswerable), "wrong_evidence": [],
                                     "hard_grounding": [], "hard_sufficiency": []}), encoding="utf-8")
        out = kwargs.pop("out", tmp_path / "out.json")
        kwargs.setdefault("decision", StubDecision())
        kwargs.setdefault("chat", StubChat())
        kwargs.setdefault("split", "all")
        main(out, cases=cases, judge=judge or Judge(), **kwargs)
        return json.loads(Path(out).read_text(encoding="utf-8"))
    return make


def row(kind, answered, verdict=None, at=None, candidates=True, evidence=True, outcome=None):
    return {"kind": kind, "answered": answered, "verdict": verdict, "abstained_at": at,
            "outcome": outcome or ("answered" if answered else "refused"),
            "gold_in_candidates": candidates, "gold_in_evidence": evidence}


def test_counts_on_hand_made_rows():
    rows = [row("single", True, "correct"), row("single", True, "wrong"), row("two-fact", True, "partial"),
            row("chain", True, "judge_error"), row("unanswerable", True, "wrong"), row("unanswerable", False),
            row("unanswerable", False), row("single", False, at="select", candidates=False, evidence=False),
            row("single", False, at="sufficient", evidence=False), row("two-fact", False, at="sufficient"),
            row("two-fact", False, at="grounded"), row("two-fact", False, at="grounded")]
    report = report_of(rows)
    overall = report["overall"]
    assert overall["questions"] == 12
    assert overall["answered"] == {"n": 5, "of": 12, "share": 0.417}
    assert overall["wrong_among_answered"] == {"n": 3, "of": 4, "share": 0.75}
    assert overall["unanswerable_refused"] == {"n": 2, "of": 3, "share": 0.667}
    assert overall["answerable_refused"] == {"n": 5, "of": 9, "share": 0.556}
    assert {c: s["n"] for c, s in overall["refused_by"].items()} == {
        "retrieval": 1, "select": 1, "sufficient": 1, "grounded": 2}
    assert overall["judge_errors"] == {"n": 1, "of": 5, "share": 0.2}
    assert report["unanswerable"]["wrong_among_answered"] == {"n": 1, "of": 1, "share": 1.0}
    assert report["two-fact"]["questions"] == 4
    assert {g: s["n"] for g, s in overall["stopped_at"].items()} == {
        "retrieve": 0, "select": 1, "sufficient": 2, "grounded": 2}
    assert count([])["wrong_among_answered"] == {"n": 0, "of": 0, "share": None}


def test_ungated_run_answers_the_unanswerable_question_and_counts_it_wrong(run):
    judge = Judge()
    data = run(gates="off", decision=StubDecision(sufficient=0.0, grounded=0.0), judge=judge)
    unanswerable = data["rows"][1]
    assert unanswerable["answered"] and unanswerable["verdict"] == "wrong" and unanswerable["grounded"] is None
    assert data["report"]["unanswerable"]["wrong_among_answered"] == {"n": 1, "of": 1, "share": 1.0}
    assert data["report"]["overall"]["unanswerable_refused"] == {"n": 0, "of": 1, "share": 0.0}
    assert len(judge.prompts) == 3      # the preflight and both drafts


@pytest.mark.parametrize("cause,case,decision", [
    ("retrieval", {**ANSWERABLE, "question": "Xyzzy plugh?"}, StubDecision()),
    ("select", TWO_FACT, StubDecision(sufficient=0.1)),
    ("sufficient", ANSWERABLE, StubDecision(sufficient=0.1)),
    ("grounded", ANSWERABLE, StubDecision(grounded=0.1)),
])
def test_refusal_is_attributed_to_its_cause(run, cause, case, decision):
    report = run(answerable=[case], unanswerable=[], decision=decision)["report"]["overall"]
    assert report["answerable_refused"]["n"] == 1
    assert {c: s["n"] for c, s in report["refused_by"].items() if s["n"]} == {cause: 1}


def test_resume_asks_only_the_questions_without_a_row(run, tmp_path):
    second = {**ANSWERABLE, "id": "a3", "question": "Que cidade é a capital?"}
    with pytest.raises(KeyboardInterrupt):
        run(answerable=[ANSWERABLE, second], unanswerable=[], chat=FailsOn(second["question"], KeyboardInterrupt()))
    unfinished = json.loads((tmp_path / "out.json").read_text())
    assert [r["id"] for r in unfinished["rows"]] == ["a1"] and unfinished["report"]["complete"] is False
    with pytest.raises(SystemExit, match="not finished"):
        sweep(tmp_path / "out.json")
    chat, judge = StubChat(), Judge()
    data = run(answerable=[ANSWERABLE, second], unanswerable=[], chat=chat, judge=judge, resume=True)
    assert [r["id"] for r in data["rows"]] == ["a1", "a3"] and data["report"]["complete"] is True
    assert len(chat.prompts) == len(judge.prompts) == 2     # the preflight and the second question
    with pytest.raises(SystemExit, match="add --resume"):
        run(answerable=[ANSWERABLE, second], unanswerable=[])
    with pytest.raises(SystemExit, match="other settings"):
        run(answerable=[ANSWERABLE, second], unanswerable=[], gates="off", resume=True)


@pytest.mark.parametrize("changed,before,after", [
    ("split", {"split": "all"}, {"split": "dev"}),
    ("cases_sha256", {}, {"answerable": [{**ANSWERABLE, "right": "É Lisboa."}]}),
    ("decision", {}, {"config": "[decision]\nurl = 'http://127.0.0.1:1'\n"}),
    ("decision", {"decision": Serves("um")}, {"decision": Serves("dois")}),
])
def test_resume_is_refused_when_the_run_is_not_the_same(tmp_path, changed, before, after):
    # every case is in dev, so the two splits differ in name only
    cases = tmp_path / "cases.json"

    def once(answerable=(ANSWERABLE,), config="", split="all", decision=None, resume=False):
        cases.write_text(json.dumps({"corpus": CORPUS, "sources": {p: {"split": "dev"} for p in CORPUS},
                                     "answerable": [{**c, "split": "dev"} for c in answerable], "unanswerable": [],
                                     "wrong_evidence": [], "hard_grounding": [], "hard_sufficiency": []}))
        (tmp_path / "evidencia.toml").write_text(config)
        main(tmp_path / "out.json", split, cases=cases, config=tmp_path / "evidencia.toml", resume=resume,
             decision=decision or StubDecision(), chat=StubChat(), judge=Judge())

    once(**before)
    once(**before, resume=True)
    with pytest.raises(SystemExit, match=f"other settings: {changed}$"):
        once(**{**before, **after}, resume=True)


def test_stored_identity_of_an_http_backend_has_no_local_settings(run):
    identity = run(decision=Serves("um"))["run"]["decision"]
    assert identity == {"backend": "http", "url": "http://127.0.0.1:8008", "model": "kev-latest", "serves": ["um"]}


def test_the_judge_sees_the_passages_and_the_reference(run):
    judge = Judge()
    run(answerable=[TWO_FACT], unanswerable=[], judge=judge, gates="off")
    prompt = judge.prompts[-1]
    assert CORPUS["p1"] in prompt and CORPUS["p2"] in prompt and TWO_FACT["right"] in prompt


def test_split_limits_the_collection_and_the_cases(run, tmp_path):
    cases = tmp_path / "split.json"
    corpus = {"p1": CORPUS["p1"], "p9": "Madrid é a capital de Espanha."}
    cases.write_text(json.dumps({
        "corpus": corpus, "sources": {"p1": {"split": "dev"}, "p9": {"split": "test"}},
        "answerable": [{**ANSWERABLE, "split": "dev"},
                       {"id": "t1", "question": "Qual é a capital de Espanha?", "gold": ["p9"], "right": "Madrid.",
                        "split": "test"}],
        "unanswerable": [], "wrong_evidence": [], "hard_grounding": [], "hard_sufficiency": []}))
    main(tmp_path / "dev.json", "dev", cases=cases, decision=StubDecision(), chat=StubChat(), judge=Judge())
    rows = json.loads((tmp_path / "dev.json").read_text())["rows"]
    assert [r["id"] for r in rows] == ["a1"]
    assert [pid for pid, _ in rows[0]["select"]] == ["p1"]


def test_the_kind_comes_from_the_case(tmp_path):
    held_out = json.loads((ROOT / "eval" / "gates_pt_heldout.json").read_text(encoding="utf-8"))
    chain = next(c for c in held_out["answerable"] if c.get("chain"))
    cases = tmp_path / "kinds.json"
    cases.write_text(json.dumps({
        "corpus": {**CORPUS, **{p: held_out["corpus"][p] for p in chain["gold"]}},
        "answerable": [ANSWERABLE, TWO_FACT, chain], "unanswerable": [UNANSWERABLE], "wrong_evidence": [],
        "hard_grounding": [], "hard_sufficiency": []}))
    main(tmp_path / "out.json", "all", cases=cases, gates="off", chat=StubChat(), judge=Judge())
    rows = json.loads((tmp_path / "out.json").read_text())["rows"]
    assert [r["kind"] for r in rows] == ["single", "two-fact", "chain", "unanswerable"]


@pytest.mark.parametrize("outcome", ["", RuntimeError("the model declined the request")])
def test_a_declined_or_empty_reply_is_a_generator_error_and_the_run_goes_on(run, outcome):
    second = {**ANSWERABLE, "id": "a3", "question": "Que cidade é a capital?"}
    data = run(answerable=[ANSWERABLE, second], unanswerable=[], chat=FailsOn(ANSWERABLE["question"], outcome))
    assert [r["outcome"] for r in data["rows"]] == ["generator_error", "answered"]
    overall = data["report"]["overall"]
    assert overall["generator_errors"] == {"n": 1, "of": 2, "share": 0.5}
    assert overall["answerable_refused"]["n"] == 0 and overall["answered"]["n"] == 1


@pytest.mark.parametrize("error", [requests.ConnectionError("refused"), requests.ReadTimeout("slow")])
def test_a_failing_chat_server_stops_the_run(run, error):
    with pytest.raises(GeneratorUnavailable):
        run(chat=FailsOn(ANSWERABLE["question"], error))


def test_a_declining_answer_is_judged_and_counted_apart(run):
    judge = Judge(answerable=DECLINES, unanswerable=DECLINES)
    data = run(gates="off", judge=judge)
    assert [r["verdict"] for r in data["rows"]] == ["declined", "declined"]
    overall = data["report"]["overall"]
    assert overall["unanswerable_refused_by_generator"] == {"n": 1, "of": 1, "share": 1.0}
    assert overall["unanswerable_refused"]["n"] == 0
    assert overall["answerable_declined_by_generator"] == {"n": 1, "of": 1, "share": 1.0}
    assert overall["answered"] == {"n": 1, "of": 2, "share": 0.5}
    assert overall["wrong_among_answered"] == {"n": 1, "of": 1, "share": 1.0}


@pytest.mark.parametrize("gate", ["select", "sufficient", "grounded"])
def test_a_rejected_decision_is_not_a_refusal(run, gate):
    data = run(decision=Rejects(gate))
    assert [r["outcome"] for r in data["rows"]] == ["decision_rejected"] * 2
    overall = data["report"]["overall"]
    assert overall["unanswerable_refused"]["n"] == 0 and overall["answerable_refused"]["n"] == 0
    assert overall["decision_rejected"] == {"n": 2, "of": 2, "share": 1.0}
    assert overall["stopped_at"][gate]["n"] == 2


@pytest.mark.parametrize("reply", ["", "CORRETA", "A resposta está correta.\nSim.", "Veredicto: CORRETA\nSim.",
                                   "CORRETA ou PARCIAL\nNão sei.", "CORRETA\nSim.\nMais.", "**CORRETA\nSim.",
                                   "AFIRMA\nSim."])
def test_unparseable_judge_reply_is_a_judge_error(run, reply):
    assert judge_answer(StubChat(reply), "q", ["p"], "r", "a")[0] == "judge_error"
    report = run(unanswerable=[], judge=Judge(answerable=reply))["report"]["overall"]
    assert report["judge_errors"] == {"n": 1, "of": 1, "share": 1.0}
    assert report["wrong_among_answered"] == {"n": 0, "of": 0, "share": None}


@pytest.mark.parametrize("reply", ["  CORRETA  \nSim.  ", "CORRETA\r\nSim.", "Correta.\nSim.", "**CORRETA**\nSim.",
                                   "**Correta.**\nSim.", "**CORRETA**.\nSim.", "__CORRETA__\nSim.\n"])
def test_judge_reply_variants_are_read(reply):
    assert judge_answer(StubChat(reply), "q", ["p"], "r", "a") == ("correct", "Sim.")


def test_a_judge_that_declines_one_item_is_a_judge_error():
    declines = FailsOn("q", RuntimeError("the model declined the request"))
    assert judge_answer(declines, "q", ["p"], "r", "a")[0] == "judge_error"


@pytest.mark.parametrize("decision", [StubDecision(down=True), StubDecision(down_for=["sufficient"])])
def test_unreachable_decision_backend_stops_a_gated_run_before_any_question(run, tmp_path, decision):
    chat = StubChat()
    with pytest.raises(SystemExit, match="unreachable"):
        run(decision=decision, chat=chat)
    assert not chat.prompts and not (tmp_path / "out.json").exists()


def test_gated_run_fails_closed_whatever_the_config_says(run, tmp_path):
    config = tmp_path / "evidencia.toml"
    config.write_text("fail_open = true\n")
    chat = StubChat()
    with pytest.raises(DecisionUnavailable):
        run(config=config, decision=StubDecision(down_for=["grounded"]), chat=chat)


def test_sweep_uses_the_recorded_grounded_probability(run, tmp_path, capsys):
    run(decision=StubDecision(grounded=0.7), judge=Judge(answerable="ERRADA\nNão."))
    capsys.readouterr()
    table = sweep(tmp_path / "out.json")
    # the stub backend lists no served model: the header names the model each request asks for
    assert "split all, gates on, decision model kev-latest\n" in capsys.readouterr().out
    assert list(table) == [0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95]
    # the run refused both at 0.8; at 0.7 and below both drafts are answers
    assert table[0.7]["answered"]["n"] == 2
    assert table[0.7]["wrong_among_answered"] == {"n": 2, "of": 2, "share": 1.0}
    assert table[0.75]["answered"]["n"] == 0
    assert table[0.75]["refused_by"]["grounded"]["n"] == 1
    run(gates="off", out=tmp_path / "off.json")
    with pytest.raises(SystemExit, match="ungated"):
        sweep(tmp_path / "off.json")


def test_service_overrides_do_not_reach_the_judge(tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCIA_GENERATOR_MODEL", "other-model")
    monkeypatch.setenv("EVIDENCIA_GENERATOR_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("EVIDENCIA_GENERATOR_KEY", "other-key")
    path = tmp_path / "judge.toml"
    path.write_text('generator = "llama.cpp"\n[generator_config]\nmodel = "judge-model"\n'
                    'api_url = "http://127.0.0.1:2/v1"\nkey = "judge-key"\n')
    judge, settings = load_judge(path)
    assert (judge.model, judge.url, judge.key) == ("judge-model", "http://127.0.0.1:2/v1/chat/completions", "judge-key")
    assert settings == {"generator": "llama.cpp", "model": "judge-model",
                        "generator_config": {"model": "judge-model", "api_url": "http://127.0.0.1:2/v1"}}


JUDGED = ("answered", "wrong_among_answered", "unanswerable_refused_by_generator",
          "answerable_declined_by_generator", "judge_errors")
SEVERAL = [{**ANSWERABLE, "id": f"a{i}", "question": f"Qual é a capital de Portugal, pergunta {i}?"}
           for i in range(1, 7)]


def lines(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").split("\n") if line]


def write_verdicts(path, entries):
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    return path


def test_a_run_without_a_judge_grades_nothing(run, capsys):
    chat = StubChat()
    data = run(judge="none", chat=chat)
    assert len(chat.prompts) == 3       # the preflight and both drafts: the writer grades nothing
    assert [r["verdict"] for r in data["rows"]] == [None, None]
    assert [r["right"] for r in data["rows"]] == ["Lisboa.", None]
    assert data["rows"][0]["passages"] == [CORPUS["p1"]]
    assert all("judge" not in r["timings_ms"] for r in data["rows"])
    assert data["run"]["judge"] == "none"
    for group in ("overall", "single", "unanswerable"):
        assert not set(JUDGED) & set(data["report"][group])
    assert data["report"]["overall"]["unanswerable_refused"] == {"n": 0, "of": 1, "share": 0.0}
    assert "wrong among answered      not judged" in capsys.readouterr().out


def test_a_run_without_a_judge_cannot_be_swept(run, tmp_path):
    run(judge="none", decision=StubDecision(grounded=0.1))
    with pytest.raises(SystemExit, match="no verdicts"):
        sweep(tmp_path / "out.json")


def test_the_sheet_does_not_tell_how_a_draft_was_made(run, tmp_path):
    for name, gates in (("on", "on"), ("off", "off")):
        run(answerable=SEVERAL, judge="none", gates=gates, out=tmp_path / f"{name}.json")
        export_judging(tmp_path / f"{name}.json", tmp_path / f"{name}.jsonl")
    # the same drafts from a gated and an ungated run give the same sheet, byte for byte
    assert (tmp_path / "on.jsonl").read_bytes() == (tmp_path / "off.jsonl").read_bytes()
    sheet = lines(tmp_path / "on.jsonl")
    assert all(list(line) == ["id", "question", "reference", "passages", "draft"] for line in sheet)
    cases = [*SEVERAL, UNANSWERABLE]
    assert len(sheet) == len(cases) and not {line["id"] for line in sheet} & {c["id"] for c in cases}
    order = [line["question"] for line in sheet]
    assert sorted(order) == sorted(c["question"] for c in cases) and order != [c["question"] for c in cases]
    with pytest.raises(SystemExit, match="exists"):
        export_judging(tmp_path / "on.json", tmp_path / "on.jsonl")
    # another draft of the same case is another line to judge
    run(answerable=SEVERAL, judge="none", chat=StubChat("Porto."), out=tmp_path / "other.json")
    export_judging(tmp_path / "other.json", tmp_path / "other.jsonl")
    assert not {line["id"] for line in lines(tmp_path / "other.jsonl")} & {line["id"] for line in sheet}


def test_imported_verdicts_reproduce_the_inline_run(run, tmp_path):
    cases = [ANSWERABLE, TWO_FACT, {**ANSWERABLE, "id": "a3", "question": "Que cidade é a capital?"}]

    class Mixed(Judge):
        def continue_chat(self, messages, **kwargs):
            prompt = messages[-1].content
            self.answerable = CORRECT if ANSWERABLE["question"] in prompt else \
                "PARCIAL\nFalta um." if TWO_FACT["question"] in prompt else "talvez"
            return super().continue_chat(messages, **kwargs)

    # the grounded gate refuses every draft at 0.8, so the drafts are judged for the sweep
    for grounded in (0.9, 0.7):
        inline = run(answerable=cases, judge=Mixed(), decision=StubDecision(grounded=grounded),
                     out=tmp_path / f"inline{grounded}.json")
        offline = tmp_path / f"offline{grounded}.json"
        run(answerable=cases, judge="none", decision=StubDecision(grounded=grounded), out=offline)
        export_judging(offline, tmp_path / f"sheet{grounded}.jsonl")
        by_question = {r["question"]: r["verdict"] for r in inline["rows"]}
        verdicts = write_verdicts(tmp_path / "verdicts.jsonl", [
            {"id": line["id"], "verdict": by_question[line["question"]]}
            for line in lines(tmp_path / f"sheet{grounded}.jsonl")])
        report = import_judging(offline, verdicts, "somebody")
        saved = json.loads(offline.read_text(encoding="utf-8"))
        assert saved["report"] == inline["report"] and report == report_of(inline["rows"])
        assert [r["verdict"] for r in saved["rows"]] == ["correct", "partial", "judge_error", "wrong"]
        assert saved["judging"] == {"judge": "somebody",
                                    "verdicts_sha256": hashlib.sha256(verdicts.read_bytes()).hexdigest()}
        assert sweep(offline) == sweep(tmp_path / f"inline{grounded}.json")


@pytest.mark.parametrize("spoil,message", [
    (lambda good: [*good, {"id": "0" * 16, "verdict": "correct"}], "unknown id 0000000000000000"),
    (lambda good: [*good, {**good[0], "verdict": "wrong"}], "conflicting verdicts for"),
    (lambda good: good[:1], "no verdict for 1 of 2 drafts"),
    (lambda good: [], "no verdict for 2 of 2 drafts"),
    (lambda good: [{**good[0], "verdict": "maybe"}, good[1]], "has verdict 'maybe'"),
    (lambda good: [good[0], {**good[1], "verdict": "correct"}], "has verdict 'correct'"),
])
def test_bad_verdicts_are_refused_and_change_nothing(run, tmp_path, spoil, message):
    out = tmp_path / "out.json"
    run(judge="none")
    export_judging(out, tmp_path / "sheet.jsonl")
    # the answerable draft first, the unanswerable one second
    sheet = sorted(lines(tmp_path / "sheet.jsonl"), key=lambda line: line["reference"] is None)
    good = [{"id": line["id"], "verdict": "declined"} for line in sheet]
    before = out.read_bytes()
    with pytest.raises(SystemExit, match=message):
        import_judging(out, write_verdicts(tmp_path / "verdicts.jsonl", spoil(good)))
    assert out.read_bytes() == before
    # a verdict repeated as it was is no conflict
    import_judging(out, write_verdicts(tmp_path / "verdicts.jsonl", [*good, good[0]]))


def test_an_unfinished_run_takes_no_verdicts(run, tmp_path):
    second = {**ANSWERABLE, "id": "a3", "question": "Que cidade é a capital?"}
    with pytest.raises(KeyboardInterrupt):
        run(answerable=[ANSWERABLE, second], unanswerable=[], judge="none",
            chat=FailsOn(second["question"], KeyboardInterrupt()))
    export_judging(tmp_path / "out.json", tmp_path / "sheet.jsonl")
    verdicts = write_verdicts(tmp_path / "verdicts.jsonl",
                              [{"id": line["id"], "verdict": "correct"} for line in lines(tmp_path / "sheet.jsonl")])
    with pytest.raises(SystemExit, match="not finished"):
        import_judging(tmp_path / "out.json", verdicts)


def test_command_line_offline_judging(cli, tmp_path):
    # the run names no judge file, and a judge server that would fail is never asked
    done = cli(*cli.run[:-2], "--judge", "none", "--out", "out.json", judge="down")
    assert done.returncode == 0, done.stderr
    done = cli("--export-judging", "out.json", "--out", "sheet.jsonl")
    assert done.returncode == 0, done.stderr
    write_verdicts(tmp_path / "verdicts.jsonl", [
        {"id": line["id"], "verdict": "wrong" if line["reference"] is None else "correct"}
        for line in lines(tmp_path / "sheet.jsonl")])
    done = cli("--import-judging", "out.json", "--verdicts", "verdicts.jsonl", "--judge-name", "somebody")
    assert done.returncode == 0, done.stderr
    assert "wrong among answered      1/2 (50.0%)" in done.stdout
    done = cli("--import-judging", "out.json")
    assert done.returncode == 2 and "needs --verdicts" in done.stderr


class Models(BaseHTTPRequestHandler):
    """A decision server and two chat models on one port; a chat model named ``down`` answers 500."""

    def log_message(self, *args):
        pass

    def reply(self, body, status=200):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply({"models": [{"name": "kev-latest", "run": "served-checkpoint"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path == "/v1/systemone":
            return self.reply({"answers": {q: {"type": "noul", "noul": 0.9} for q in body["questions"]}})
        if body["model"] == "down":
            return self.reply({}, 500)
        prompt = body["messages"][-1]["content"]
        text = "Lisboa."
        if body["model"] == "judge-model":
            text = ASSERTS if "não permitem responder" in prompt else CORRECT
        self.reply({"choices": [{"message": {"content": text}}]})


@pytest.fixture
def cli(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Models)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps({"corpus": CORPUS, "answerable": [ANSWERABLE], "unanswerable": [UNANSWERABLE],
                                 "wrong_evidence": [], "hard_grounding": [], "hard_sufficiency": []}))

    def call(*args, chat="chat-model", judge="judge-model"):
        for name, model, key in (("evidencia", chat, "chat-secret"), ("judge", judge, "judge-secret")):
            extra = f'[decision]\nurl = "{url}"\nkey = "decision-secret"\n' if name == "evidencia" else ""
            (tmp_path / f"{name}.toml").write_text(
                f'generator = "llama.cpp"\n[generator_config]\nmodel = "{model}"\napi_url = "{url}/v1"\n'
                f'key = "{key}"\n{extra}')
        env = {k: v for k, v in os.environ.items() if not k.startswith("EVIDENCIA_")}
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "e2e_eval.py"), *args], cwd=tmp_path, env=env,
                              capture_output=True, text=True, timeout=120)

    call.run = ["--split", "all", "--cases", "cases.json", "--config", "evidencia.toml",
                "--judge-config", "judge.toml"]
    yield call
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("gates", ["on", "off"])
def test_command_line_run(cli, tmp_path, gates):
    done = cli(*cli.run, "--gates", gates, "--out", "out.json")
    assert done.returncode == 0, done.stderr
    assert "refused by the generator" in done.stdout and "stopped at" in done.stdout
    saved = (tmp_path / "out.json").read_text()
    assert "secret" not in saved
    run = json.loads(saved)["run"]
    assert (run["generator_model"], run["judge"]["model"]) == ("chat-model", "judge-model")
    swept = cli("--thresholds-sweep", "--out", "out.json")
    if gates == "off":
        assert swept.returncode != 0 and "ungated" in swept.stderr
    else:
        assert run["decision"]["serves"] == ["served-checkpoint"]
        assert "split all, gates on, decision model served-checkpoint\nthreshold" in swept.stdout, swept.stdout


@pytest.mark.parametrize("option", [["--split", "test"], ["--gates", "on"], ["--cases", "cases.json"],
                                    ["--config", "evidencia.toml"]])
def test_command_line_sweep_takes_no_run_setting(cli, option):
    done = cli("--thresholds-sweep", "--out", "out.json", *option)
    assert done.returncode == 2 and f"leave out {option[0]}" in done.stderr


def test_command_line_run_needs_a_split(cli, tmp_path):
    done = cli(*cli.run[2:], "--out", "out.json")
    assert done.returncode == 2 and "a run needs --split" in done.stderr
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize("models,message", [({"chat": "down"}, "the chat model does not answer"),
                                            ({"judge": "down"}, "the judge does not answer")])
def test_command_line_preflight(cli, tmp_path, models, message):
    done = cli(*cli.run, "--out", "out.json", **models)
    assert done.returncode == 1 and message in done.stderr, done.stderr
    assert not (tmp_path / "out.json").exists()
