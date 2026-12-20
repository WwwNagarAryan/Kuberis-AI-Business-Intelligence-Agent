"""Compile a QueryPlan into SQL with sqlglot.

User values never touch the SQL text: every filter value is a bound parameter
(`?`). Column names come only from the metrics layer and are quoted by sqlglot.
Measure expressions come from the layer, which Kuberis wrote itself.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp

from kuberis.plan.schema import QueryPlan, validate_plan
from kuberis.semantic.model import MetricsLayer

DIALECT = "duckdb"
DATE_TYPES = {"DATE", "TIMESTAMP"}
GRAIN_SQL = {
    "month_of_year": "month", "quarter_of_year": "quarter",
}


@dataclass
class CompiledQuery:
    sql: str
    params: list[Any]
    stats_sql: str  # rows used and nulls skipped in the measure column, same filters
    stats_params: list[Any]


def _col(name: str) -> exp.Column:
    return exp.column(name, quoted=True)


def _param(value: Any, params: list[Any], cast: str | None) -> exp.Expression:
    params.append(value)
    ph = exp.Placeholder()
    return exp.cast(ph, cast) if cast else ph


def _where(plan: QueryPlan, cols: list[str], types: dict[str, str], params: list[Any]) -> exp.Expression | None:
    conds = []
    for f, col in zip(plan.filters, cols):
        c = _col(col)
        ctype = types.get(col, "")
        cast = "DATE" if ctype in DATE_TYPES else None
        if f.op == "between":
            lo, hi = f.value
            if ctype == "TIMESTAMP" and isinstance(hi, str) and len(hi) == 10:
                # Whole days: '2023-03-31' includes every time on March 31.
                # Parameters bind in SQL order, so the lower bound is added first.
                lower = exp.GTE(this=c, expression=_param(lo, params, "DATE"))
                upper = exp.Add(this=_param(hi, params, "DATE"), expression=exp.Interval(
                    this=exp.Literal.string("1"), unit=exp.var("DAY")))
                conds.append(exp.and_(lower, exp.LT(this=c, expression=upper)))
            else:
                conds.append(exp.Between(this=c, low=_param(lo, params, cast), high=_param(hi, params, cast)))
        elif f.op == "in":
            conds.append(exp.In(this=c, expressions=[_param(v, params, cast) for v in f.value]))
        else:
            if ctype == "TIMESTAMP" and f.op == "=" and isinstance(f.value, str) and len(f.value) == 10:
                c = exp.cast(c, "DATE")  # a timestamp "equals" a day
            klass = {"=": exp.EQ, "!=": exp.NEQ, "<": exp.LT, "<=": exp.LTE, ">": exp.GT, ">=": exp.GTE}[f.op]
            conds.append(klass(this=c, expression=_param(f.value, params, cast)))
    return exp.and_(*conds) if conds else None


def _period(plan: QueryPlan, layer: MetricsLayer) -> exp.Expression:
    t = _col(layer.time_column)
    if plan.time_grain in GRAIN_SQL:
        return exp.Anonymous(this=GRAIN_SQL[plan.time_grain], expressions=[t])
    return exp.Anonymous(this="date_trunc", expressions=[exp.Literal.string(plan.time_grain), t])


def compile_plan(plan: QueryPlan, layer: MetricsLayer, types: dict[str, str], table: str = "data") -> CompiledQuery:
    resolved = validate_plan(plan, layer)
    if not plan.answerable:
        raise ValueError("cannot compile an unanswerable plan")
    measure = resolved["measure"]
    measure_expr = sqlglot.parse_one(measure.expr, read=DIALECT)

    select: list[exp.Expression] = []
    group: list[exp.Expression] = []
    if plan.time_grain:
        period = _period(plan, layer)
        select.append(exp.alias_(period, "period", quoted=True))
        group.append(period)
    for col in resolved["group_by"]:
        select.append(_col(col))
        group.append(_col(col))
    select.append(exp.alias_(measure_expr, "value", quoted=True))

    params: list[Any] = []
    where = _where(plan, resolved["filters"], types, params)
    q = exp.select(*select).from_(exp.to_table(table, quoted=True))
    if where is not None:
        q = q.where(where)
    if group:
        q = q.group_by(*group)
    if plan.order:
        q = q.order_by(exp.Ordered(this=exp.column("value", quoted=True), desc=plan.order == "desc"))
    elif plan.time_grain:
        q = q.order_by(exp.column("period", quoted=True))
    if plan.limit:
        q = q.limit(plan.limit)

    stats_params: list[Any] = []
    stats_where = _where(plan, resolved["filters"], types, stats_params)
    nulls = (exp.Count(this=exp.Star()) if measure.column is None else
             exp.Sum(this=exp.Case(ifs=[exp.If(this=exp.Is(this=_col(measure.column), expression=exp.Null()),
                                                true=exp.Literal.number(1))], default=exp.Literal.number(0))))
    if measure.column is None:
        nulls = exp.Literal.number(0)
    stats = exp.select(exp.alias_(exp.Count(this=exp.Star()), "rows_used", quoted=True),
                       exp.alias_(nulls, "nulls_skipped", quoted=True)).from_(exp.to_table(table, quoted=True))
    if stats_where is not None:
        stats = stats.where(stats_where)
    return CompiledQuery(q.sql(dialect=DIALECT), params, stats.sql(dialect=DIALECT), stats_params)
