"""The metrics layer: what each column means, confirmed by the user.

Every later step (planner, compiler, checker) reads this layer and the profile,
never raw column-name guesses. Saved as metrics.yaml.
"""
from __future__ import annotations

from typing import Literal

import yaml
from pydantic import BaseModel, Field

Agg = Literal["sum", "avg", "count", "count_distinct", "ratio"]
Unit = Literal["currency", "count", "percent", "number"]


class Measure(BaseModel):
    name: str
    expr: str  # SQL aggregate over the table, e.g. SUM("Revenue")
    column: str | None = None  # None for COUNT(*)
    agg: Agg
    unit: Unit = "number"
    synonyms: list[str] = Field(default_factory=list)


class Dimension(BaseModel):
    name: str
    column: str
    kind: Literal["category", "date", "key"] = "category"
    values: list[str] | None = None


class MetricsLayer(BaseModel):
    grain: str
    time_column: str | None = None
    measures: list[Measure]
    dimensions: list[Dimension]
    assumptions: list[str] = Field(default_factory=list)
    confirmed: bool = False

    def measure(self, name: str) -> Measure:
        return next(m for m in self.measures if m.name == name)

    def dimension(self, name: str) -> Dimension:
        return next(d for d in self.dimensions if d.name == name)

    def measure_names(self) -> set[str]:
        return {m.name for m in self.measures}

    def dimension_columns(self) -> set[str]:
        return {d.column for d in self.dimensions}

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.model_dump(), sort_keys=False, allow_unicode=True)

    @classmethod
    def from_yaml(cls, text: str) -> "MetricsLayer":
        return cls.model_validate(yaml.safe_load(text))

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(self.to_yaml())

    @classmethod
    def load(cls, path: str) -> "MetricsLayer":
        with open(path, encoding="utf-8") as f:
            return cls.from_yaml(f.read())
