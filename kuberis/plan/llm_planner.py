"""Model planner: Groq openai/gpt-oss-120b fills in a QueryPlan.

The model receives the question, the metrics layer and the column profile, never
data rows. Its answer must parse as a QueryPlan and pass validate_plan against the
layer. If it doesn't, the error is sent back once; a second failure becomes a
refusal. Prompt tokens, output tokens and latency are recorded for the evaluation.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any

from kuberis.plan.schema import PlanError, QueryPlan, validate_plan
from kuberis.semantic.model import MetricsLayer

PROMPT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts", "planner.md")
MAX_ATTEMPTS = 2  # the first answer, plus one retry with the validation error
UNPARSEABLE = "the planner's tool call could not be parsed"  # the eval scores this as wrong


@dataclass
class PlanResult:
    plan: QueryPlan
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: float = 0.0
    attempts: int = 0
    error: str | None = None


def system_prompt() -> str:
    with open(PROMPT_PATH, encoding="utf-8") as f:
        return f.read()


def build_context(layer: MetricsLayer, profile: dict[str, Any], sample_rows: dict[str, Any] | None = None) -> str:
    """Everything the model sees about the table: the layer and the profile.

    No rows, unless the user turned on sample rows (SEND_SAMPLE_ROWS); then at most 5.
    """
    measures = [{"name": m.name, "agg": m.agg, "unit": m.unit, "column": m.column, "synonyms": m.synonyms}
                for m in layer.measures]
    dimensions = [{"name": d.name, "column": d.column, "kind": d.kind, "values": d.values} for d in layer.dimensions]
    columns = [{k: c.get(k) for k in ("name", "type", "min", "max", "top_values") if c.get(k) is not None}
               for c in profile["columns"]]
    ctx = {"time_column": layer.time_column, "grain": layer.grain, "measures": measures,
           "dimensions": dimensions, "columns": columns, "row_count": profile["row_count"]}
    if sample_rows:
        ctx["sample_rows"] = {"columns": sample_rows["columns"], "rows": sample_rows["rows"][:5]}
    return json.dumps(ctx, ensure_ascii=False, default=str)


def _usage(raw: Any) -> tuple[int, int]:
    meta = getattr(raw, "usage_metadata", None) or {}
    return int(meta.get("input_tokens", 0) or 0), int(meta.get("output_tokens", 0) or 0)


def _raw_text(raw: Any) -> str:
    calls = getattr(raw, "tool_calls", None) or []
    if calls:
        return json.dumps(calls[0].get("args", {}))
    return str(getattr(raw, "content", "") or "")


def plan_question(question: str, layer: MetricsLayer, profile: dict[str, Any], llm=None,
                  feedback: list[str] | None = None, sample_rows: dict[str, Any] | None = None) -> PlanResult:
    if llm is None:
        from config import get_llm  # needs GROQ_API_KEY

        llm = get_llm()
    structured = llm.with_structured_output(QueryPlan, method="function_calling", include_raw=True)
    messages: list[tuple[str, str]] = [
        ("system", system_prompt()),
        ("human", f"Table:\n{build_context(layer, profile, sample_rows)}\n\nQuestion: {question}"),
    ]
    if feedback:
        # A check rejected the first plan (Set 6): say why, once.
        messages.append(("human", "A check rejected your earlier plan for this question: " + "; ".join(feedback)
                         + ". Return a plan that covers the whole question, or answerable=false with a reason."))
    result = PlanResult(plan=QueryPlan(answerable=False, reason="the planner did not return a valid plan"))
    start = time.perf_counter()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        result.attempts = attempt
        out = structured.invoke(messages)
        tin, tout = _usage(out.get("raw"))
        result.tokens_in += tin
        result.tokens_out += tout
        plan, error = out.get("parsed"), out.get("parsing_error")
        if plan is not None and error is None:
            if not isinstance(plan, QueryPlan):
                plan = QueryPlan.model_validate(plan)
            try:
                validate_plan(plan, layer)
                result.plan, result.error = plan, None
                break
            except PlanError as exc:
                error = exc
        result.error = str(error)
        result.plan = QueryPlan(answerable=False, reason=UNPARSEABLE if out.get("parsed") is None
                                else "the planner did not return a valid plan")
        messages += [("ai", _raw_text(out.get("raw"))),
                     ("human", f"That plan was rejected: {error}. Return a corrected plan using only names "
                               "from the table description, or answerable=false with a reason.")]
    result.latency_ms = round((time.perf_counter() - start) * 1000, 1)
    return result
