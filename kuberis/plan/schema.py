"""QueryPlan: the small, fixed-shape form every question is turned into.

The model (Set 5) fills this form; it never writes SQL. Every name in a plan must
exist in the confirmed metrics layer, checked by `validate_plan` before any SQL is
built.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from kuberis.semantic.model import MetricsLayer

Op = Literal["=", "!=", "<", "<=", ">", ">=", "in", "between"]
Grain = Literal["day", "week", "month", "quarter", "year", "month_of_year", "quarter_of_year"]
Scalar = str | int | float | bool


class Filter(BaseModel):
    column: str
    op: Op
    value: Scalar | list[Scalar]

    @model_validator(mode="after")
    def _shape(self) -> "Filter":
        if self.op == "in" and not (isinstance(self.value, list) and 1 <= len(self.value) <= 50):
            raise ValueError("'in' needs a list of 1 to 50 values")
        if self.op == "between" and not (isinstance(self.value, list) and len(self.value) == 2):
            raise ValueError("'between' needs exactly two values")
        if self.op not in ("in", "between") and isinstance(self.value, list):
            raise ValueError(f"'{self.op}' needs a single value")
        return self


class QueryPlan(BaseModel):
    answerable: bool
    reason: str | None = None
    measure: str | None = None
    group_by: list[str] = Field(default_factory=list, max_length=3)
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    time_grain: Grain | None = None
    order: Literal["asc", "desc"] | None = None
    limit: int | None = Field(default=None, ge=1, le=100)
    chart: Literal["none", "bar", "line"] | None = None

    @model_validator(mode="after")
    def _answerable_needs_measure(self) -> "QueryPlan":
        if self.answerable and not self.measure:
            raise ValueError("an answerable plan needs a measure")
        if not self.answerable and not self.reason:
            raise ValueError("an unanswerable plan needs a reason")
        return self


class PlanError(ValueError):
    """The plan names something the metrics layer doesn't have."""


def resolve_column(layer: MetricsLayer, name: str, allowed: set[str]) -> str:
    """Map a dimension name or a column name to a column in `allowed`."""
    for d in layer.dimensions:
        if name in (d.name, d.column) and d.column in allowed:
            return d.column
    if name in allowed:
        return name
    raise PlanError(f"unknown column {name!r}")


def filterable_columns(layer: MetricsLayer) -> set[str]:
    cols = {d.column for d in layer.dimensions} | {m.column for m in layer.measures if m.column}
    if layer.time_column:
        cols.add(layer.time_column)
    return cols


def validate_plan(plan: QueryPlan, layer: MetricsLayer) -> dict[str, Any]:
    """Check every name against the layer. Returns resolved names, or raises PlanError."""
    if not plan.answerable:
        return {}
    if plan.measure not in layer.measure_names():
        raise PlanError(f"unknown measure {plan.measure!r}")
    group_cols = [resolve_column(layer, g, layer.dimension_columns()) for g in plan.group_by]
    filter_cols = [resolve_column(layer, f.column, filterable_columns(layer)) for f in plan.filters]
    if plan.time_grain and not layer.time_column:
        raise PlanError("time_grain needs a time column, and this layer has none")
    return {"measure": layer.measure(plan.measure), "group_by": group_cols, "filters": filter_cols}
