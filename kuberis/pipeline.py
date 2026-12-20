"""The v2 pipeline: plan, check the plan, compile, run, explain, check the numbers, grade."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from kuberis.check.grade import REFUSED, Grade, grade_answer
from kuberis.check.plan_check import check_plan
from kuberis.explain import Explanation, explain, plan_words
from kuberis.plan.compiler import compile_plan
from kuberis.plan.runner import LockedRunner, QueryTimeout
from kuberis.plan.schema import PlanError, QueryPlan
from kuberis.semantic.model import MetricsLayer

# planner(question, feedback) -> (plan, tokens_in, tokens_out)
Planner = Callable[[str, list[str] | None], tuple[QueryPlan, int, int]]


@dataclass
class Answer:
    question: str
    plan: QueryPlan
    plan_words: str
    grade: str
    text: Explanation
    assumptions: list[str] = field(default_factory=list)
    sql: str = ""
    table: dict[str, Any] | None = None
    rows_used: int | None = None
    nulls_skipped: int | None = None
    numbers_ok: bool = True
    refused_reason: str | None = None
    examples: list[str] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    replanned: bool = False


def example_questions(layer: MetricsLayer) -> list[str]:
    sums = [m for m in layer.measures if m.agg in ("sum", "avg")] or layer.measures
    m = sums[0].name.replace("_", " ")
    dims = [d for d in layer.dimensions if d.kind == "category"]
    out = [f"What is the total {m}?"]
    if dims:
        out += [f"{m.capitalize()} by {dims[0].column}", f"Which {dims[0].column} has the highest {m}?"]
    if layer.time_column:
        out.append(f"Show {m} by month")
    return out[:3]


def rule_planner(layer: MetricsLayer, profile: dict) -> Planner:
    from kuberis.plan.rule_planner import RulePlanner

    rp = RulePlanner(layer, profile)
    return lambda q, feedback=None: (rp.plan(q), 0, 0)


def llm_planner(layer: MetricsLayer, profile: dict, llm=None, sample_rows: dict | None = None) -> Planner:
    from kuberis.plan.llm_planner import plan_question

    def plan(q: str, feedback: list[str] | None = None):
        r = plan_question(q, layer, profile, llm=llm, feedback=feedback, sample_rows=sample_rows)
        return r.plan, r.tokens_in, r.tokens_out
    return plan


class Pipeline:
    def __init__(self, runner: LockedRunner, layer: MetricsLayer, types: dict[str, str], planner: Planner,
                 explainer_llm=None, check: bool = True):
        self.runner, self.layer, self.types = runner, layer, types
        self.planner, self.explainer_llm, self.check = planner, explainer_llm, check

    def _refuse(self, question: str, plan: QueryPlan, reason: str, tin: int, tout: int, replanned=False) -> Answer:
        examples = example_questions(self.layer)
        text = Explanation(answer=f"I can't answer that from this file: {reason}.",
                           explanation="You could ask: " + " / ".join(examples))
        return Answer(question, plan, plan_words(plan, self.layer), REFUSED, text, refused_reason=reason,
                      examples=examples, tokens_in=tin, tokens_out=tout, replanned=replanned)

    def ask(self, question: str) -> Answer:
        plan, tin, tout = self.planner(question, None)
        replanned = False
        if self.check and plan.answerable:
            reasons = check_plan(question, plan, self.layer)
            if reasons:
                replanned = True
                plan, t1, t2 = self.planner(question, reasons)
                tin, tout = tin + t1, tout + t2
                again = check_plan(question, plan, self.layer) if plan.answerable else []
                if again:
                    return self._refuse(question, plan, "; ".join(again), tin, tout, True)
        if not plan.answerable:
            return self._refuse(question, plan, plan.reason or "not answerable", tin, tout, replanned)
        try:
            compiled = compile_plan(plan, self.layer, self.types)
            result = self.runner.run_compiled(compiled)
        except (PlanError, QueryTimeout) as exc:
            return self._refuse(question, plan, str(exc), tin, tout, replanned)
        table = result.table()
        ex = explain(question, plan, self.layer, table, llm=self.explainer_llm, enforce=self.check)
        g: Grade = grade_answer(plan, self.layer, result.rows_used, result.nulls_skipped,
                                numbers_ok=ex.numbers_ok or not self.check)
        return Answer(question, plan, plan_words(plan, self.layer), g.grade, ex.explanation, g.assumptions,
                      result.sql, table, result.rows_used, result.nulls_skipped, ex.numbers_ok,
                      tokens_in=tin + ex.tokens_in, tokens_out=tout + ex.tokens_out, replanned=replanned)
