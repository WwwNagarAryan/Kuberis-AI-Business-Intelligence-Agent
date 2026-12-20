"""Check every number in a written answer against the result table.

A number in the text is accepted only if it matches, within its own rounding, a
cell of the result, a column total, a cell's share of its column total, or the
row count. Years (1900-2100 written plainly) and numbers that appear in the
question are ignored. "2.9M", "₹29.16 lakh", "333.4k", "1.37 crore", "43.7%" and
"37.18 percent" are all read as numbers.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

MULTIPLIERS = {
    "k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9,
    "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7,
}
NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.\-/:])(?P<neg>-)?(?:[$₹€£]|rs\.?\s?|inr\s?|usd\s?)?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?![\d])"
    r"(?:\s?(?P<mult>thousand|million|billion|crores?|lakhs?|lacs?|mn|bn|cr|k|m|b)(?![A-Za-z]))?"
    r"(?P<pct>\s?%|\s?percent\b)?"
    r"(?![\-/:]\d)",  # part of a date or time like 2024-01-01 or 10:30, not a number
    re.IGNORECASE,
)


@dataclass
class TextNumber:
    raw: str
    value: float
    tolerance: float
    percent: bool


@dataclass
class NumberCheck:
    ok: bool
    checked: list[str] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)


def extract_numbers(text: str) -> list[TextNumber]:
    out = []
    for m in NUMBER.finditer(text):
        num = m.group("num")
        digits = num.replace(",", "")
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        mult = MULTIPLIERS[m.group("mult").lower()] if m.group("mult") else 1.0
        value = float(digits) * mult * (-1 if m.group("neg") else 1)
        tol = 0.5 * (10 ** -decimals) * mult + 1e-9
        out.append(TextNumber(m.group(0).strip(), value, tol, bool(m.group("pct"))))
    return out


def _is_year(n: TextNumber) -> bool:
    return (not n.percent and n.value.is_integer() and 1900 <= n.value <= 2100
            and re.fullmatch(r"\d{4}", n.raw) is not None)


def _candidates(result: dict[str, Any]) -> tuple[list[float], list[float]]:
    """(plain values, fractions that may be written as percents)."""
    rows = result.get("rows", [])
    plain, fractions = [float(len(rows))], []
    ncols = max((len(r) for r in rows), default=0)
    for j in range(ncols):
        col = [r[j] for r in rows if j < len(r) and isinstance(r[j], (int, float)) and not isinstance(r[j], bool)
               and math.isfinite(r[j])]
        plain += [float(v) for v in col]
        fractions += [float(v) for v in col]
        if len(col) > 1:
            total = sum(col)
            plain.append(total)
            if total:
                fractions += [v / total for v in col]
        elif len(col) == 1:
            fractions.append(1.0)
    return plain, fractions


def check_numbers(text: str, result: dict[str, Any], question: str = "") -> NumberCheck:
    plain, fractions = _candidates(result)
    asked = {n.value for n in extract_numbers(question)}
    report = NumberCheck(ok=True)
    for n in extract_numbers(text):
        if _is_year(n) or n.value in asked:
            continue
        report.checked.append(n.raw)
        if n.percent:
            ok = any(abs(f * 100 - n.value) <= n.tolerance for f in fractions) or \
                any(abs(v - n.value) <= n.tolerance for v in plain)
        else:
            ok = any(abs(abs(v) - abs(n.value)) <= n.tolerance for v in plain)
        if not ok:
            report.ok = False
            report.mismatches.append(n.raw)
    return report
