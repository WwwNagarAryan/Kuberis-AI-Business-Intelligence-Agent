"""Eval runs that stop on a rate limit and carry on later. The system under test is a fake."""
import json

import pytest

from eval import run
from eval.score import PENDING, WRONG
from eval.systems import SYSTEMS

TABLE = {"columns": ["v"], "rows": [[1.0]]}
QUESTIONS = [{"id": f"q{i}", "dataset": "d.csv", "kind": "total", "answerable": True,
              "question": f"q{i}", "gold_result": TABLE} for i in range(1, 5)]


def error(name: str, code: int) -> Exception:
    return type(name, (Exception,), {})(f"Error code: {code} - mocked")


@pytest.fixture
def fake(monkeypatch):
    """Register system "fake". `fails` maps a question to the error it raises."""
    calls, fails = [], {}

    def system(question, dataset):
        calls.append(question)
        if question in fails:
            raise fails[question]
        return TABLE

    monkeypatch.setitem(SYSTEMS, "fake", system)
    return calls, fails


def outcomes(report):
    return {r["id"]: r["outcome"] for r in report["questions"]}


def test_429_is_pending_and_stops_the_run(fake):
    calls, fails = fake
    fails["q2"] = error("RateLimitError", 429)
    report = run.run("fake", QUESTIONS)
    s = report["summary"]
    assert calls == ["q1", "q2"]
    assert outcomes(report) == {"q1": "correct", "q2": PENDING}
    assert s["pending"] == 3 and s["incomplete"] and report["n"] == 4
    assert s["execution_accuracy"]["n"] == 1 and s["counts"]["refused"] == 0


def test_400_is_wrong_and_the_run_goes_on(fake):
    calls, fails = fake
    fails["q2"] = error("BadRequestError", 400)
    report = run.run("fake", QUESTIONS)
    assert len(calls) == 4 and outcomes(report)["q2"] == WRONG
    assert not report["summary"]["incomplete"]


def test_unparseable_tool_call_is_wrong():
    from kuberis.plan.llm_planner import plan_question
    from kuberis.semantic.model import MetricsLayer
    from eval.score import final_outcome

    class Model:
        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, messages):
            return {"raw": None, "parsed": None, "parsing_error": ValueError("bad json")}

    layer = MetricsLayer.load("eval/datasets/metrics/saas_mrr.metrics.yaml")
    plan = plan_question("total?", layer, {"columns": [], "row_count": 0}, llm=Model()).plan
    assert final_outcome({"outcome": "refused", "plan": plan.model_dump(), "error": None}) == WRONG


def test_resume_skips_finished_questions(fake):
    calls, fails = fake
    fails["q3"] = error("RateLimitError", 429)
    first = run.run("fake", QUESTIONS)
    calls.clear()
    fails.clear()
    report = run.run("fake", QUESTIONS, first["questions"])
    assert calls == ["q3", "q4"]
    assert set(outcomes(report).values()) == {"correct"} and report["summary"]["pending"] == 0


def test_partial_run_saves_after_each_question(fake):
    saved = []
    run.run("fake", QUESTIONS, save=lambda r: saved.append(len(r["questions"])))
    assert saved == [1, 2, 3, 4]


def test_command_keeps_work_when_killed_and_resumes(fake, monkeypatch, tmp_path):
    calls, fails = fake
    monkeypatch.setattr(run, "read_jsonl", lambda path: QUESTIONS)
    out = tmp_path / "fake_dev.json"
    args = ["--system", "fake", "--split", "dev", "--out", str(out)]
    fails["q3"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run.main(args)
    assert [r["id"] for r in json.loads(out.read_text())["questions"]] == ["q1", "q2"]
    calls.clear()
    fails.clear()
    run.main(args + ["--resume"])
    assert calls == ["q3", "q4"]
    assert json.loads(out.read_text())["summary"]["pending"] == 0


def test_rescore_calls_nothing_and_leaves_the_file_alone(fake, tmp_path, capsys):
    calls, _ = fake
    old = {"system": "fake", "split": "dev", "n": 2, "questions": [
        {"id": "q1", "answerable": True, "outcome": "refused", "latency_ms": 1,
         "error": "RateLimitError: Error code: 429 - x"},
        {"id": "q2", "answerable": False, "outcome": "correct_refusal", "latency_ms": 1,
         "error": "BadRequestError: Error code: 400 - x"}]}
    out = tmp_path / "old.json"
    out.write_text(json.dumps(old))
    before = out.read_bytes()
    run.main(["--system", "fake", "--split", "dev", "--out", str(out), "--rescore"])
    assert not calls and out.read_bytes() == before
    assert "Right 0, wrong 1, refused 0, pending 1, out of 2" in capsys.readouterr().out
