"""Rule planner: turns a question into a QueryPlan with no model and no key.

It is v1's keyword router rebuilt to emit plans, plus what v1 missed:
"lowest/least/worst" sorts ascending, month names and years become date filters,
and any known value of a dimension found in the question becomes a filter. When
it can't tell what is asked, it refuses (answerable=false) instead of guessing.
"""
from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any

from kuberis.plan.schema import Filter, QueryPlan
from kuberis.semantic.draft import words as name_words
from kuberis.semantic.model import Dimension, Measure, MetricsLayer

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
ASC = {"lowest", "least", "worst", "fewest", "bottom", "minimum", "smallest", "min"}
DESC = {"highest", "most", "top", "best", "largest", "maximum", "biggest", "max", "performs"}
TREND = {"trend", "monthly", "over time", "month over month", "by month", "per month", "each month",
         "going up", "going down", "growing", "rising", "falling"}
UNSUPPORTED = ["excluding", "except", "without", "before discount", "how much more", "how much less", "grow from",
               "difference", "share of", "what share", "percentage of", "per employee", "per customer"]
METRIC_WORDS = {"profit", "profits", "margin", "cost", "costs", "expense", "expenses", "customer", "customers",
                "orders", "order", "units", "shipping", "salary", "satisfaction", "nps", "age", "delivery",
                "outage", "outages", "deals", "tables", "waiter", "employee", "employees", "product", "products",
                "city", "region", "state", "country", "rep", "sales", "revenue", "spend", "spent"}
# Everyday words that mean the same measure. Each group expands to all its members.
CONCEPTS = [
    {"sales", "sale", "revenue", "sell", "sold", "income", "turnover"},
    {"unit", "units", "quantity", "qty", "item", "items"},
    {"spend", "spent", "spending", "expense", "expenses", "cost", "costs"},
    {"consumption", "consumed", "usage", "use", "uses", "used", "kwh"},
]
RATIO_ASKS = {"rate", "ratio", "margin", "share", "percentage", "proportion"}
YES_NO = {"yes", "no", "true", "false", "y", "n"}
STOP = {"what", "is", "the", "our", "total", "how", "much", "many", "was", "were", "which", "did", "do", "we",
        "in", "of", "by", "a", "an", "for", "from", "to", "and", "show", "me", "have", "has", "there", "all",
        "across", "only", "per", "each", "this", "that", "year", "overall", "are", "get", "give", "list",
        "number", "amount", "value"}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9%]+", text.lower())


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _has_phrase(text: str, phrase: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"(?![a-z0-9])", text) is not None


def _expand(ws: set[str]) -> set[str]:
    out = set(ws)
    for group in CONCEPTS:
        stems = {_stem(g) for g in group}
        if ws & stems:
            out |= stems
    return out


def _measure_words(m: Measure) -> set[str]:
    ws = {_stem(w) for s in m.synonyms for w in _tokens(s)}
    if m.column:
        ws |= {_stem(w) for w in name_words(m.column) if w != "%"}
    return ws


def _dim_words(d: Dimension) -> set[str]:
    return {_stem(w) for w in name_words(d.column)} | {_stem(w) for w in d.name.split("_")}


class RulePlanner:
    def __init__(self, layer: MetricsLayer, profile: dict[str, Any]):
        self.layer = layer
        self.cols = {c["name"]: c for c in profile["columns"]}

    def refuse(self, reason: str) -> QueryPlan:
        return QueryPlan(answerable=False, reason=reason)

    # --- pieces -------------------------------------------------------------------

    def _pick_measure(self, q: str, toks: set[str], wants_avg: bool, wants_count: bool) -> Measure | None:
        if any(_has_phrase(q, p) for p in ("average order value", "avg order value", "aov")):
            per = [m for m in self.layer.measures if m.agg == "ratio"]
            return per[0] if per else None
        best, best_score = None, 0
        # A word right after "most/fewest/many/total..." names the measure, so it counts double.
        focus = {_stem(m.group(1)) for m in re.finditer(
            r"\b(?:most|fewest|least|highest|lowest|many|much|total|average|avg)\s+([a-z]+)", q)}
        for m in self.layer.measures:
            if m.name == "row_count":
                continue
            if m.agg in ("count", "count_distinct") and not wants_count:
                continue  # "total of approved claims" is not a count of claims
            mw = _measure_words(m)
            score = sum((2 if t in focus else 1) for t in toks if _expand({t}) & mw)
            if score == 0:
                continue
            if wants_count and m.agg in ("count_distinct", "count"):
                score += 2
            if wants_avg and m.agg == "avg":
                score += 2
            if not wants_avg and m.agg in ("avg", "ratio"):
                score -= 1
            if score > best_score:
                best, best_score = m, score
        return best

    def _dimension_by_word(self, word: str, used: set[str]) -> Dimension | None:
        w = _stem(word)
        for d in self.layer.dimensions:
            if d.column not in used and d.kind != "date" and w in _dim_words(d):
                return d
        return None

    def _value_filters(self, q: str) -> tuple[list[Filter], set[str]]:
        found: dict[str, list[str]] = {}
        for d in self.layer.dimensions:
            if d.kind == "date":
                continue
            vals = [str(v) for v in (d.values or [])]
            if vals and {v.lower() for v in vals} <= YES_NO:
                # A yes/no column ("Approved", "Returned"): its own word in the question is the filter.
                col_words = [w for w in name_words(d.column) if w != "%"]
                if col_words and all(_has_phrase(q, w) for w in col_words):
                    negated = re.search(r"\b(?:not|n't|never)\s+(?:\w+\s+)?" + re.escape(col_words[0]), q)
                    want = {"no", "false", "n"} if negated else {"yes", "true", "y"}
                    match = [v for v in vals if v.lower() in want]
                    if match:
                        found.setdefault(d.column, []).append(match[0])
                continue
            for v in vals:
                if len(v) >= 2 and (_has_phrase(q, v) or _has_phrase(q, v + "s")):
                    found.setdefault(d.column, []).append(v)
        filters = []
        for col, vals in found.items():
            filters.append(Filter(column=col, op="=", value=vals[0]) if len(vals) == 1
                           else Filter(column=col, op="in", value=vals))
        return filters, set(found)

    def _month_dimension(self) -> Dimension | None:
        for d in self.layer.dimensions:
            vals = [str(v).lower() for v in (d.values or [])]
            if vals and all(v[:3] in MONTHS for v in vals):
                return d
        return None

    def _time_bounds(self) -> tuple[date, date] | None:
        tc = self.layer.time_column
        if not tc or tc not in self.cols or "min" not in self.cols[tc]:
            return None
        lo, hi = self.cols[tc]["min"], self.cols[tc]["max"]
        return date.fromisoformat(str(lo)[:10]), date.fromisoformat(str(hi)[:10])

    def _time_filters(self, q: str, toks: list[str], value_cols: set[str]) -> tuple[list[Filter], str | None]:
        """Month names, quarters and years -> filters. Returns (filters, refusal reason or None)."""
        years = [int(t) for t in toks if re.fullmatch(r"(19|20)\d\d", t)]
        months = [MONTHS[t] for t in toks if t in MONTHS and t not in ("may",) or (t == "may" and "in may" in q)]
        quarter = None
        m = re.search(r"\bq([1-4])\b", q)
        if m:
            quarter = int(m.group(1))
        for word, n in (("first quarter", 1), ("second quarter", 2), ("third quarter", 3), ("fourth quarter", 4)):
            if word in q:
                quarter = n
        if not (years or months or quarter):
            return [], None
        bounds = self._time_bounds()
        year = years[0] if years else (bounds[0].year if bounds and bounds[0].year == bounds[1].year else None)

        # A text column holding periods: months ("Jan") or quarters ("2024-Q1").
        month_dim = self._month_dimension()
        if months and month_dim and month_dim.column not in value_cols:
            sample = str((month_dim.values or ["Jan"])[0])
            def styled(mm: int) -> str:
                name = calendar.month_abbr[mm] if len(sample) == 3 else calendar.month_name[mm]
                return name.upper() if sample.isupper() else name.lower() if sample.islower() else name
            vals = [styled(mm) for mm in dict.fromkeys(months)]
            if vals:
                return [Filter(column=month_dim.column, op="=" if len(vals) == 1 else "in",
                               value=vals[0] if len(vals) == 1 else vals)], None
        for d in self.layer.dimensions:
            vals = [str(v) for v in (d.values or [])]
            if vals and all(re.fullmatch(r"\d{4}-Q[1-4]", v) for v in vals) and years:
                want = [v for v in vals if v.startswith(str(years[0])) and (quarter is None or v.endswith(f"Q{quarter}"))]
                if not want:
                    return [], f"no data for {years[0]}"
                return [Filter(column=d.column, op="=" if len(want) == 1 else "in",
                               value=want[0] if len(want) == 1 else want)], None

        if not self.layer.time_column or year is None:
            return [], "the question names a period, but this file has no date to filter on"
        if months:
            start = date(year, months[0], 1)
            end = date(year, months[-1], calendar.monthrange(year, months[-1])[1])
        elif quarter:
            start = date(year, 3 * quarter - 2, 1)
            end_month = 3 * quarter
            end = date(year, end_month, calendar.monthrange(year, end_month)[1])
        else:
            start, end = date(year, 1, 1), date(year, 12, 31)
        if bounds and (end < bounds[0] or start > bounds[1]):
            return [], f"no data for that period (the file covers {bounds[0]} to {bounds[1]})"
        if months and len(months) > 1 and not any(w in q for w in ("from", "between", "to")):
            return [], "several months named; ask one at a time"
        return [Filter(column=self.layer.time_column, op="between", value=[start.isoformat(), end.isoformat()])], None

    # --- main ---------------------------------------------------------------------

    def plan(self, question: str) -> QueryPlan:
        q = _norm(question)
        toks_list = _tokens(q)
        toks = {_stem(t) for t in toks_list}

        if "recommend" in q or "suggest" in q:
            return self.refuse("recommendations are not a calculation")
        for p in UNSUPPORTED:
            if p in q:
                return self.refuse(f"'{p}' needs a calculation the plan form can't express yet")

        wants_avg = bool({"average", "avg", "mean"} & toks)
        wants_count = bool(re.search(r"\bhow many\b|\bnumber of\b|\bcount\b", q))
        measure = self._pick_measure(q, toks, wants_avg, wants_count)
        if wants_count and measure is not None and measure.agg not in ("count", "count_distinct", "sum"):
            measure = None
        if measure is not None and "total" in toks and measure.agg in ("avg",):
            return self.refuse(f"'{measure.column}' is an average, so it has no total")
        if measure is not None and wants_avg and measure.agg == "sum":
            return self.refuse(f"no average of '{measure.column}' is defined; only its total")
        if measure is not None and RATIO_ASKS & toks and measure.agg not in ("avg", "ratio"):
            return self.refuse("a rate or share needs two measures, which the plan form can't combine yet")
        if measure is None and wants_count and re.search(r"\b(claims?|rows?|records?|entries)\b", q):
            measure = self.layer.measure("row_count")
        if measure is None and wants_count:
            # "how many claims" where claims are rows
            for m in self.layer.measures:
                if m.agg == "count_distinct" and _measure_words(m) & toks:
                    measure = m
        if measure is None and not wants_count and not wants_avg and (
                {"perform", "performs", "sell", "sells", "best", "worst"} & set(toks_list)):
            # "Which region performs best?" -> the file's sales measure, said as an assumption in Set 6.
            measure = next((m for m in self.layer.measures if m.agg == "sum"
                            and {"sales", "revenue"} & set(m.synonyms)), None)
        if measure is None:
            return self.refuse("no measure in this file matches the question")

        filters, value_cols = self._value_filters(q)
        time_filters, refusal = self._time_filters(q, toks_list, value_cols)
        if refusal:
            return self.refuse(refusal)
        quarter_cols = {f.column for f in time_filters if isinstance(f.value, list)
                        and all(re.fullmatch(r"\d{4}-Q[1-4]", str(v)) for v in f.value)}
        filters += time_filters

        # Group by: "which X", "by X", "top N X", "X with the most".
        group: list[str] = []
        used = set(value_cols)
        order = limit = None
        for m in re.finditer(r"\b(?:which|by|per|each|top \d+|bottom \d+)\s+([a-z]+)(?:\s+([a-z]+))?", q):
            word, nxt = m.group(1), m.group(2)
            if word in ("month", "quarter") and m.group(0).startswith(("by", "per", "each")):
                continue
            if word in STOP and word not in ("number",):
                continue
            dim = self._dimension_by_word(word, used) or (self._dimension_by_word(nxt, used) if nxt else None)
            if dim is None:
                if word in METRIC_WORDS or (nxt and nxt in METRIC_WORDS and word not in MONTHS):
                    if not (_stem(word) in _measure_words(measure)):
                        return self.refuse(f"this file has no '{word}' to group by")
                continue
            if dim.column not in group:
                group.append(dim.column)
                used.add(dim.column)
        # Two values of the same dimension ("India and the USA") -> compare them side by side.
        for f in filters:
            if f.op == "in" and f.column not in group and f.column != self.layer.time_column \
                    and f.column not in quarter_cols:
                group.append(f.column)

        # Words naming something this file doesn't have.
        known = _expand(set().union(*(_measure_words(m) for m in self.layer.measures),
                                    *(_dim_words(d) for d in self.layer.dimensions)))
        for f in filters:
            for v in (f.value if isinstance(f.value, list) else [f.value]):
                known |= {_stem(w) for w in _tokens(str(v))}
        for w in toks_list:
            if w in METRIC_WORDS and _stem(w) not in known:
                return self.refuse(f"this file has nothing about '{w}'")

        if ASC & toks:
            order = "asc"
        elif DESC & toks:
            order = "desc"
        if order and group:
            n = re.search(r"\b(?:top|bottom)\s+(\d+)\b", q)
            limit = int(n.group(1)) if n else 1
        elif order and not group:
            order = None  # "highest revenue" with nothing to rank: the total is the answer

        time_grain = None
        if any(t in q for t in TREND) and not group:
            if not self.layer.time_column:
                return self.refuse("a trend needs a date column")
            bounds = self._time_bounds()
            one_year = bounds is not None and bounds[0].year == bounds[1].year
            month_named = "month" in name_words(self.layer.time_column)
            time_grain = "month" if (month_named or not one_year) else "month_of_year"
        elif "by quarter" in q or "per quarter" in q:
            if not self.layer.time_column:
                qdim = next((d for d in self.layer.dimensions if "quarter" in _dim_words(d)), None)
                if qdim:
                    group = [qdim.column]
                else:
                    return self.refuse("no date column to group by quarter")
            else:
                bounds = self._time_bounds()
                one_year = bounds is not None and bounds[0].year == bounds[1].year
                time_grain = "quarter_of_year" if one_year else "quarter"

        chart = "line" if time_grain else ("bar" if group else "none")
        return QueryPlan(answerable=True, measure=measure.name, group_by=group[:3], filters=filters,
                         time_grain=time_grain, order=order, limit=limit, chart=chart)
