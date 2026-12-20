"""Set 5: the rule planner and the model planner (with a fake client; no real calls)."""
import json
import os
import re

import pytest

from eval.common import QUESTIONS_DIR, read_jsonl
from eval.score import CORRECT, CORRECT_REFUSAL, REFUSED, WRONG, outcome
from eval.systems import run_v1, run_v2_rules
from kuberis.plan.llm_planner import PROMPT_PATH, build_context, plan_question
from kuberis.plan.rule_planner import RulePlanner
from kuberis.semantic.model import MetricsLayer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASETS = os.path.join(ROOT, "eval", "datasets")


def layer_and_profile(name):
    layer = MetricsLayer.load(os.path.join(DATASETS, "metrics", name.replace(".csv", ".metrics.yaml")))
    with open(os.path.join(DATASETS, "profiles", name.replace(".csv", ".profile.json")), encoding="utf-8") as f:
        return layer, json.load(f)


def test_audit_questions_v1_wrong_answers_are_now_right_or_refused():
    qs = read_jsonl(os.path.join(QUESTIONS_DIR, "audit16.jsonl"))
    v1 = [outcome(q, run_v1(q["question"], q["dataset"])) for q in qs]
    v2 = [outcome(q, run_v2_rules(q["question"], q["dataset"])[0]) for q in qs]
    assert all(new in (CORRECT, REFUSED, CORRECT_REFUSAL) for old, new in zip(v1, v2) if old == WRONG)
    assert (v2.count(CORRECT), v2.count(WRONG), v2.count(REFUSED), v2.count(CORRECT_REFUSAL)) == (10, 0, 2, 4)


def test_rule_planner_lowest_months_and_values():
    planner = RulePlanner(*layer_and_profile("filtered_sales.csv"))
    p = planner.plan("Which region has the lowest revenue?")
    assert (p.measure, p.group_by, p.order, p.limit) == ("revenue", ["Region"], "asc", 1)
    p = planner.plan("Which region had the highest revenue in March?")
    assert [f.model_dump() for f in p.filters] == [{"column": "Month", "op": "=", "value": "Mar"}]
    p = planner.plan("Show revenue for the North region")
    assert [f.model_dump() for f in p.filters] == [{"column": "Region", "op": "=", "value": "North"}]
    restaurant = RulePlanner(*layer_and_profile("restaurant_orders.csv"))
    p = restaurant.plan("What were sales in March 2025?")
    assert p.filters[0].model_dump() == {"column": "Order Date", "op": "between", "value": ["2025-03-01", "2025-03-31"]}


def test_rule_planner_refuses_instead_of_guessing():
    finance = RulePlanner(*layer_and_profile("regional_finance.csv"))
    assert not finance.plan("What was revenue in 2022?").answerable
    assert not finance.plan("Which city is most profitable?").answerable
    sample = RulePlanner(*layer_and_profile("filtered_sales.csv"))
    for q in ["What is our total profit?", "Revenue by sales rep", "total revenue excluding discounts"]:
        assert not sample.plan(q).answerable, q


class FakeRaw:
    def __init__(self, args, tokens=(100, 20)):
        self.tool_calls = [{"args": args}]
        self.usage_metadata = {"input_tokens": tokens[0], "output_tokens": tokens[1]}


class FakeLLM:
    """Returns the queued answers in order, recording every message list it gets."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def with_structured_output(self, schema, method=None, include_raw=False):
        assert include_raw and method == "function_calling"
        return self

    def invoke(self, messages):
        self.calls.append(list(messages))
        args = self.answers.pop(0)
        from kuberis.plan.schema import QueryPlan

        return {"raw": FakeRaw(args), "parsed": QueryPlan.model_validate(args), "parsing_error": None}


def test_model_request_holds_no_data_rows():
    layer, profile = layer_and_profile("restaurant_orders.csv")
    fake = FakeLLM([{"answerable": True, "measure": "line_total"}])
    plan_question("What is the total sales amount?", layer, profile, llm=fake)
    sent = "\n".join(text for _, text in fake.calls[0])
    assert "Question: What is the total sales amount?" in sent and build_context(layer, profile) in sent
    with open(os.path.join(DATASETS, "restaurant_orders.csv"), encoding="utf-8") as f:
        row = f.read().splitlines()[2]  # an order line, e.g. "1001,11-01-2025,Delhi,Masala Chai,..."
    assert row not in sent and row.split(",")[-1] not in sent.replace(".0,", ",")


def test_model_gets_one_retry_with_the_validation_error():
    layer, profile = layer_and_profile("restaurant_orders.csv")
    fake = FakeLLM([{"answerable": True, "measure": "profit"}, {"answerable": True, "measure": "line_total"}])
    result = plan_question("What is the total sales amount?", layer, profile, llm=fake)
    assert (result.attempts, result.plan.measure, result.tokens_in, result.tokens_out) == (2, "line_total", 200, 40)
    assert "unknown measure 'profit'" in fake.calls[1][-1][1]


def test_model_failing_twice_becomes_a_refusal():
    layer, profile = layer_and_profile("restaurant_orders.csv")
    fake = FakeLLM([{"answerable": True, "measure": "profit"}, {"answerable": True, "measure": "tips"}])
    result = plan_question("What is the profit?", layer, profile, llm=fake)
    assert result.attempts == 2 and not result.plan.answerable and "tips" in result.error


def test_prompt_examples_come_from_dev_only():
    dev_ids = {q["id"] for q in read_jsonl(os.path.join(QUESTIONS_DIR, "dev.jsonl"))}
    with open(PROMPT_PATH, encoding="utf-8") as f:
        ids = re.findall(r"### Example \d+ \((q\d{3}),", f.read())
    assert len(ids) == 6 and set(ids) <= dev_ids


def test_v2_rules_dev_result_file_is_current():
    from eval.run import run

    dev = read_jsonl(os.path.join(QUESTIONS_DIR, "dev.jsonl"))
    with open(os.path.join(ROOT, "eval", "results", "v2-rules_dev.json"), encoding="utf-8") as f:
        saved = json.load(f)
    assert run("v2-rules", dev)["summary"]["counts"] == saved["summary"]["counts"]
