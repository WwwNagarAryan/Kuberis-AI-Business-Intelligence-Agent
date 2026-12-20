"""Check a plan against the question before it runs.

A plan is sent back when it ignores part of the question: a month or year that
appears in the question but in no filter, a known value of a column ("North",
"Dessert") that isn't filtered on, or a sort order that contradicts "lowest" or
"highest". The pipeline allows one re-plan with these reasons, then refuses.
"""
from __future__ import annotations

import calendar
import re

from kuberis.plan.schema import QueryPlan
from kuberis.semantic.model import MetricsLayer

MONTH_WORDS = {m.lower() for m in calendar.month_name if m} | {m.lower() for m in calendar.month_abbr if m}
LOW = {"lowest", "least", "fewest", "worst", "bottom", "smallest", "minimum"}
HIGH = {"highest", "most", "top", "best", "largest", "biggest", "maximum"}
YES_NO = {"yes", "no", "true", "false", "y", "n"}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _phrase(text: str, phrase: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"s?(?![a-z0-9])", text.lower()) is not None


def check_plan(question: str, plan: QueryPlan, layer: MetricsLayer) -> list[str]:
    """Reasons the plan doesn't fit the question; an empty list means it fits."""
    if not plan.answerable:
        return []
    words = _words(question)
    filter_text = " ".join(str(v) for f in plan.filters
                           for v in (f.value if isinstance(f.value, list) else [f.value])).lower()
    filter_cols = {f.column for f in plan.filters}
    time_cols = {layer.time_column} | {d.column for d in layer.dimensions
                                       if d.values and all(str(v).lower()[:3] in MONTH_WORDS for v in d.values)}
    reasons = []

    months = [w for w in words if w in MONTH_WORDS and w != "may"] + (["may"] if re.search(r"\bin may\b", question.lower()) else [])
    if months and not (filter_cols & time_cols):
        reasons.append(f"the question names {months[0].title()}, but the plan has no date filter")
    for y in [w for w in words if re.fullmatch(r"(19|20)\d\d", w)]:
        if y not in filter_text and plan.time_grain is None:
            reasons.append(f"the question names {y}, but no filter covers it")

    for d in layer.dimensions:
        for v in d.values or []:
            v = str(v)
            if len(v) < 3 or v.lower() in YES_NO or v.lower()[:3] in MONTH_WORDS:
                continue
            if _phrase(question, v) and v.lower() not in filter_text and d.column not in plan.group_by:
                reasons.append(f"the question names '{v}' ({d.column}), but the plan doesn't filter on it")

    wset = set(words)
    if plan.order == "desc" and wset & LOW and not wset & HIGH:
        reasons.append("the question asks for the lowest, but the plan sorts highest first")
    if plan.order == "asc" and wset & HIGH and not wset & LOW:
        reasons.append("the question asks for the highest, but the plan sorts lowest first")
    return reasons
