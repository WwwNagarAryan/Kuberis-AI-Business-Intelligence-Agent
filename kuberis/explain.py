"""Turn a checked result into words.

The model (when a key is set) writes {answer, explanation, recommendation} from the
question, the plan in plain words and the result table only. Every number it writes
must pass number_check; one retry lists the mismatches, then the answer falls back
to a one-line sentence built by code from the table, which can't misquote it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from kuberis.check.number_check import check_numbers
from kuberis.plan.schema import QueryPlan
from kuberis.semantic.model import MetricsLayer

MAX_ROWS_TO_MODEL = 50
SYSTEM = (
    "You explain the result of a business data query. You get the question, the plan that was run, in "
    "plain words, and the result table. Write a short answer (one or two sentences), a one-sentence "
    "explanation of how it was worked out, and one practical recommendation. Use only numbers that appear "
    "in the result table, or totals and percentages of them; round only as far as you show. Never invent "
    "a number, a comparison or a cause the table doesn't show."
)


class Explanation(BaseModel):
    answer: str
    explanation: str = ""
    recommendation: str = ""

    def text(self) -> str:
        return " ".join(p for p in (self.answer, self.explanation, self.recommendation) if p)


@dataclass
class Explained:
    explanation: Explanation
    numbers_ok: bool
    mismatches: list[str] = field(default_factory=list)
    attempts: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    by_code: bool = False


GRAIN_WORDS = {"month_of_year": "month of the year", "quarter_of_year": "quarter of the year"}
OP_WORDS = {"=": "is", "!=": "is not", "<": "is below", "<=": "is at most", ">": "is above", ">=": "is at least",
            "in": "is one of", "between": "is between"}


def plan_words(plan: QueryPlan, layer: MetricsLayer) -> str:
    """The plan in plain words, for the "How I got this" panel."""
    if not plan.answerable:
        return f"Not answered: {plan.reason}"
    m = layer.measure(plan.measure)
    label = m.name.replace("_", " ")
    how = {"sum": "total", "avg": "average", "count": "number of rows", "count_distinct": "number of distinct",
           "ratio": "ratio"}[m.agg]
    parts = [f"{how} {label}" if m.agg != "count" else "number of rows"]
    if plan.time_grain:
        parts.append(f"by {GRAIN_WORDS.get(plan.time_grain, plan.time_grain)}")
    if plan.group_by:
        parts.append("by " + ", ".join(plan.group_by))
    for f in plan.filters:
        v = " and ".join(map(str, f.value)) if isinstance(f.value, list) else str(f.value)
        parts.append(f"where {f.column} {OP_WORDS[f.op]} {v}")
    if plan.order:
        parts.append("highest first" if plan.order == "desc" else "lowest first")
    if plan.limit:
        parts.append(f"top {plan.limit}" if plan.limit > 1 else "first row only")
    text = ", ".join(parts)
    return text[:1].upper() + text[1:] + "."


def _fmt(v: Any) -> str:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str(v)
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"


def code_answer(plan: QueryPlan, layer: MetricsLayer, table: dict[str, Any]) -> Explanation:
    rows = table["rows"]
    words = plan_words(plan, layer).rstrip(".")
    if not rows:
        return Explanation(answer=f"No rows match: {words}.")
    if len(rows) == 1 and len(rows[0]) == 1:
        return Explanation(answer=f"{_fmt(rows[0][0])} ({words.lower()}).")
    shown = "; ".join(", ".join(_fmt(c) for c in r) for r in rows[:5])
    more = "; the rest is in the table" if len(rows) > 5 else ""
    return Explanation(answer=f"{shown}{more} ({words.lower()}).")


def explain(question: str, plan: QueryPlan, layer: MetricsLayer, table: dict[str, Any], llm=None,
            enforce: bool = True) -> Explained:
    """With no model, the code-built sentence. With a model, its words, checked number by number."""
    if llm is None:
        e = code_answer(plan, layer, table)
        c = check_numbers(e.text(), table, question)
        return Explained(e, c.ok, c.mismatches, by_code=True)
    structured = llm.with_structured_output(Explanation, method="function_calling", include_raw=True)
    payload = {"question": question, "plan": plan_words(plan, layer),
               "result": {"columns": table["columns"], "rows": table["rows"][:MAX_ROWS_TO_MODEL]}}
    messages = [("system", SYSTEM), ("human", json.dumps(payload, ensure_ascii=False, default=str))]
    out = Explained(Explanation(answer=""), False)
    for attempt in (1, 2):
        out.attempts = attempt
        res = structured.invoke(messages)
        meta = getattr(res.get("raw"), "usage_metadata", None) or {}
        out.tokens_in += int(meta.get("input_tokens", 0) or 0)
        out.tokens_out += int(meta.get("output_tokens", 0) or 0)
        e = res.get("parsed")
        if e is None:
            continue
        if not isinstance(e, Explanation):
            e = Explanation.model_validate(e)
        c = check_numbers(e.text(), table, question)
        out.explanation, out.numbers_ok, out.mismatches = e, c.ok, c.mismatches
        if c.ok or not enforce:
            return out
        messages += [("ai", e.model_dump_json()),
                     ("human", "These numbers are not in the result table: " + ", ".join(c.mismatches)
                      + ". Rewrite using only numbers from the table.")]
    if not enforce:
        return out
    e = code_answer(plan, layer, table)
    c = check_numbers(e.text(), table, question)
    return Explained(e, c.ok, out.mismatches, out.attempts, out.tokens_in, out.tokens_out, by_code=True)
