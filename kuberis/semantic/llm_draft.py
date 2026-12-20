"""Optional: ask the model to suggest additions to a rule-drafted metrics layer.

Runs only when GROQ_API_KEY is set (or a client is passed in). The model sees the
profile and the rule draft, never data rows. Its answer is validated, and it can
only ADD measures and dimensions on existing columns: it never changes or removes
anything, never runs on a confirmed layer, and never supplies SQL. Kuberis builds
each new measure's expression itself from the column and aggregation.
"""
from __future__ import annotations

import json
import os
from typing import Any, Literal

from pydantic import BaseModel, Field

from kuberis.semantic.draft import NUMERIC, snake
from kuberis.semantic.model import Dimension, Measure, MetricsLayer

SYSTEM_PROMPT = (
    "You help describe a business data table for an analytics tool. You get the table's "
    "column profile and a draft metrics layer written by rules. Suggest only ADDITIONS: "
    "measures (numeric columns, aggregated with sum, avg, count or count_distinct) and "
    "dimensions (columns to group by) that the draft is missing. Never repeat or change "
    "an existing entry. Use exact column names from the profile. Add one short "
    "assumption per suggestion saying why."
)


class SuggestedMeasure(BaseModel):
    name: str
    column: str
    agg: Literal["sum", "avg", "count_distinct"]
    unit: Literal["currency", "count", "percent", "number"] = "number"


class SuggestedDimension(BaseModel):
    name: str
    column: str


class LayerAdditions(BaseModel):
    measures: list[SuggestedMeasure] = Field(default_factory=list)
    dimensions: list[SuggestedDimension] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


def build_request(profile: dict[str, Any], draft: MetricsLayer) -> dict[str, str]:
    """The only data sent to the model: column profile plus the draft. No rows."""
    columns = [{k: c.get(k) for k in ("name", "type", "null_count", "distinct_count", "min", "max", "top_values")
                if k in c} for c in profile["columns"]]
    return {
        "system": SYSTEM_PROMPT,
        "profile": json.dumps({"row_count": profile["row_count"], "columns": columns}, default=str),
        "draft": draft.to_yaml(),
    }


def merge_additions(draft: MetricsLayer, additions: LayerAdditions, profile: dict[str, Any]) -> MetricsLayer:
    """Add only valid, new entries. Returns a new layer; the draft is not modified."""
    if draft.confirmed:
        return draft
    types = {c["name"]: c["type"] for c in profile["columns"]}
    layer = draft.model_copy(deep=True)
    taken_measures = {m.name for m in layer.measures}
    measured = {(m.column, m.agg) for m in layer.measures}
    taken_dims = {d.name for d in layer.dimensions} | {d.column for d in layer.dimensions}
    added = []
    for s in additions.measures:
        name = snake(s.name)
        if s.column not in types or name in taken_measures or (s.column, s.agg) in measured:
            continue
        if s.agg in ("sum", "avg") and types[s.column] not in NUMERIC:
            continue
        q = '"' + s.column.replace('"', '""') + '"'
        expr = {"sum": f"SUM({q})", "avg": f"AVG({q})", "count_distinct": f"COUNT(DISTINCT {q})"}[s.agg]
        layer.measures.append(Measure(name=name, expr=expr, column=s.column, agg=s.agg, unit=s.unit))
        taken_measures.add(name)
        measured.add((s.column, s.agg))
        added.append(f"measure '{name}'")
    for s in additions.dimensions:
        name = snake(s.name)
        if s.column not in types or name in taken_dims or s.column in taken_dims or types[s.column] in NUMERIC:
            continue
        layer.dimensions.append(Dimension(name=name, column=s.column, kind="category"))
        taken_dims |= {name, s.column}
        added.append(f"dimension '{name}'")
    if added:
        layer.assumptions.append("Suggested by the model, please check: " + ", ".join(added) + ".")
        layer.assumptions.extend(a.strip() for a in additions.assumptions[:5] if a.strip())
    return layer


def llm_additions(profile: dict[str, Any], draft: MetricsLayer, llm=None) -> MetricsLayer:
    """Ask the model for additions. Without a key and without a client, returns the draft unchanged."""
    if draft.confirmed:
        return draft
    if llm is None:
        if not os.environ.get("GROQ_API_KEY"):
            return draft
        from config import get_llm

        llm = get_llm()
    request = build_request(profile, draft)
    structured = llm.with_structured_output(LayerAdditions, method="function_calling")
    messages = [("system", request["system"]),
                ("human", f"Column profile:\n{request['profile']}\n\nDraft metrics layer:\n{request['draft']}")]
    additions = structured.invoke(messages)
    if not isinstance(additions, LayerAdditions):
        additions = LayerAdditions.model_validate(additions)
    return merge_additions(draft, additions, profile)
