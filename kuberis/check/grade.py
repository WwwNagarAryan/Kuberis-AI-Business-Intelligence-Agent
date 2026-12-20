"""Grade an answer: Exact, With assumptions, Partial or Refused (spec, "Answer grades").

- Refused: the question can't be expressed as a plan, or a check failed twice.
- Partial: more than 5% of the rows the answer needed had an empty or unreadable
  value in the measure column.
- With assumptions: a choice was made that the user should see, such as treating
  each row as one order or picking one of several date columns.
- Exact: confirmed measures only, no rows dropped, every number in the text matches.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from kuberis.plan.schema import QueryPlan
from kuberis.semantic.model import MetricsLayer

EXACT, ASSUMPTIONS, PARTIAL, REFUSED = "Exact", "With assumptions", "Partial", "Refused"
PARTIAL_SHARE = 0.05


@dataclass
class Grade:
    grade: str
    assumptions: list[str] = field(default_factory=list)
    rows_left_out: int = 0


def relevant_assumptions(plan: QueryPlan, layer: MetricsLayer) -> list[str]:
    """Layer assumptions about the columns this plan uses."""
    if not plan.answerable:
        return []
    measure = layer.measure(plan.measure)
    used = {c for c in [measure.column, *plan.group_by, *(f.column for f in plan.filters)] if c}
    if plan.time_grain or any(f.column == layer.time_column for f in plan.filters):
        used.add(layer.time_column)
    out = []
    for a in layer.assumptions:
        if any(f"'{c}'" in a for c in used):
            out.append(a)
        elif measure.agg in ("count",) and "each row is treated as one record" in a:
            out.append(a)
    return out


def grade_answer(plan: QueryPlan, layer: MetricsLayer, rows_used: int | None, nulls_skipped: int | None,
                 numbers_ok: bool, extra_assumptions: list[str] | None = None) -> Grade:
    if not plan.answerable or not numbers_ok:
        return Grade(REFUSED)
    assumptions = relevant_assumptions(plan, layer) + list(extra_assumptions or [])
    left_out = int(nulls_skipped or 0)
    if rows_used and left_out / rows_used > PARTIAL_SHARE:
        return Grade(PARTIAL, assumptions, left_out)
    if assumptions:
        return Grade(ASSUMPTIONS, assumptions, left_out)
    return Grade(EXACT, [], left_out)
