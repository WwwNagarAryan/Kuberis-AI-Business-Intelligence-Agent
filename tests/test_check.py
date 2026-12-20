"""Set 6: plan checks, number checks, grades and the pipeline (fake model, no calls)."""
import json
import os

import pytest

from eval.common import QUESTIONS_DIR, read_jsonl
from kuberis.check.grade import ASSUMPTIONS, EXACT, PARTIAL, REFUSED, grade_answer
from kuberis.check.number_check import check_numbers, extract_numbers
from kuberis.check.plan_check import check_plan
from kuberis.data.loader import load
from kuberis.data.profile import profile
from kuberis.explain import Explanation, explain
from kuberis.pipeline import Pipeline, rule_planner
from kuberis.plan.runner import LockedRunner
from kuberis.plan.schema import QueryPlan
from kuberis.semantic.draft import draft_from_profile
from kuberis.semantic.model import MetricsLayer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASETS = os.path.join(ROOT, "eval", "datasets")
ANSWERS = read_jsonl(os.path.join(ROOT, "tests", "fixtures", "answers.jsonl"))


def eval_layer(name):
    return MetricsLayer.load(os.path.join(DATASETS, "metrics", name.replace(".csv", ".metrics.yaml")))


def eval_pipeline(name, planner=None, llm=None):
    with open(os.path.join(DATASETS, name), "rb") as f:
        con, table, rep = load(f.read(), name)
    prof = profile(con, table, rep)
    layer = eval_layer(name)
    types = {c.name: c.final_type for c in rep.columns}
    return Pipeline(LockedRunner(con), layer, types, planner or rule_planner(layer, prof), explainer_llm=llm)


def test_twenty_good_answers_are_accepted():
    good = [a for a in ANSWERS if a["good"]]
    assert len(good) == 20
    assert [a["text"] for a in good if not check_numbers(a["text"], a["result"], a["question"]).ok] == []


def test_twenty_bad_answers_are_rejected():
    bad = [a for a in ANSWERS if not a["good"]]
    assert len(bad) == 20
    assert [a["text"] for a in bad if check_numbers(a["text"], a["result"], a["question"]).ok] == []


def test_number_forms_years_dates_and_question_numbers():
    got = {n.raw: n.value for n in extract_numbers("₹2.92 lakh, 1.37 crore, 333.4k, 2.9M, 1,234,567 and 43.7%")}
    assert got == pytest.approx({"₹2.92 lakh": 292000, "1.37 crore": 13700000, "333.4k": 333400, "2.9M": 2900000,
                                 "1,234,567": 1234567, "43.7%": 43.7})
    result = {"columns": ["v"], "rows": [[100.0]]}
    assert check_numbers("In 2024, between 2024-01-01 and 2024-03-31, the top 3 made 100.", result,
                         "What did the top 3 make in 2024?").ok


def test_plan_check_catches_ignored_parts_of_the_question():
    layer = eval_layer("filtered_sales.csv")
    base = {"answerable": True, "measure": "revenue", "group_by": ["Region"], "order": "desc", "limit": 1}
    assert check_plan("Which region had the highest revenue?", QueryPlan(**base), layer) == []
    assert "March" in check_plan("Which region had the highest revenue in March?", QueryPlan(**base), layer)[0]
    assert "lowest" in check_plan("Which region has the lowest revenue?", QueryPlan(**base), layer)[0]
    assert "Electronics" in check_plan("What is the revenue from Electronics?",
                                       QueryPlan(answerable=True, measure="revenue"), layer)[0]


class ScriptedPlanner:
    def __init__(self, plans):
        self.plans, self.feedback = list(plans), []

    def __call__(self, question, feedback=None):
        self.feedback.append(feedback)
        return QueryPlan(**self.plans.pop(0)), 10, 2


def test_bad_plan_gets_one_replan_then_refusal():
    ignores_march = {"answerable": True, "measure": "revenue", "group_by": ["Region"], "order": "desc", "limit": 1}
    planner = ScriptedPlanner([ignores_march, ignores_march])
    ans = eval_pipeline("filtered_sales.csv", planner).ask("Which region had the highest revenue in March?")
    assert ans.grade == REFUSED and ans.replanned and planner.feedback[0] is None
    assert "March" in planner.feedback[1][0] and len(ans.examples) == 3


def test_replan_that_fixes_the_plan_is_answered():
    ignores = {"answerable": True, "measure": "revenue", "group_by": ["Region"], "order": "desc", "limit": 1}
    fixed = dict(ignores, filters=[{"column": "Month", "op": "=", "value": "Mar"}])
    ans = eval_pipeline("filtered_sales.csv", ScriptedPlanner([ignores, fixed])).ask(
        "Which region had the highest revenue in March?")
    assert ans.replanned and ans.grade != REFUSED and ans.numbers_ok and ans.table["rows"][0][0]


class FakeExplainer:
    def __init__(self, texts):
        self.texts, self.calls = list(texts), []

    def with_structured_output(self, schema, method=None, include_raw=False):
        return self

    def invoke(self, messages):
        self.calls.append(list(messages))
        return {"raw": None, "parsed": Explanation(answer=self.texts.pop(0)), "parsing_error": None}


def test_wrong_numbers_get_one_retry_then_the_code_answer():
    layer = eval_layer("filtered_sales.csv")
    plan = QueryPlan(answerable=True, measure="revenue")
    table = {"columns": ["value"], "rows": [[2915833.404]]}
    fake = FakeExplainer(["Revenue was 3.1M.", "Revenue was 3,000,000."])
    out = explain("What is the total revenue?", plan, layer, table, llm=fake)
    assert out.by_code and out.numbers_ok and "2,915,833.40" in out.explanation.answer
    assert "3.1M" in fake.calls[1][-1][1]
    sent = fake.calls[0][1][1]
    assert json.loads(sent) == {"question": "What is the total revenue?", "plan": "Total revenue.",
                                "result": table}  # question, plan words and result table only


def test_grades():
    layer = eval_layer("restaurant_orders.csv")
    total = QueryPlan(answerable=True, measure="quantity")
    sales = QueryPlan(answerable=True, measure="line_total")
    assert grade_answer(total, layer, 1508, 0, True).grade == EXACT
    g = grade_answer(sales, layer, 1508, 0, True)
    assert g.grade == ASSUMPTIONS and "treated as sales" in g.assumptions[0]
    assert grade_answer(total, layer, 100, 6, True).grade == PARTIAL  # 6% of rows left out
    assert grade_answer(total, layer, 100, 5, True).grade == EXACT  # 5% is not more than 5%
    assert grade_answer(total, layer, 1508, 0, False).grade == REFUSED
    assert grade_answer(QueryPlan(answerable=False, reason="x"), layer, None, None, True).grade == REFUSED


def test_every_dev_answer_has_a_grade_and_plain_words():
    with open(os.path.join(ROOT, "eval", "results", "v2-rules_dev.json"), encoding="utf-8") as f:
        saved = json.load(f)
    assert all(q["grade"] in (EXACT, ASSUMPTIONS, PARTIAL, REFUSED) and q["plan_words"] for q in saved["questions"])
    assert saved["summary"]["number_match_rate"]["rate"] == 1.0
    from eval.run import run

    dev = read_jsonl(os.path.join(QUESTIONS_DIR, "dev.jsonl"))
    assert run("v2-rules", dev)["summary"]["counts"] == saved["summary"]["counts"]
