"""Score answers against gold results, and the statistics used in reports.

A prediction is either a refusal (None) or a result table {columns, rows}.
Tables are compared by content, never by the model's prose:

- the prediction must have the same number of rows as the gold result;
- each gold row must be matched to a different predicted row (any order);
- a predicted row matches when it contains every gold cell: text equal after
  trimming and ignoring case, numbers within 0.5% relative (or 1e-9 absolute
  near zero). Extra predicted columns are allowed, so a row "North, 801657, 27%"
  still answers "North, 801657".
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

from kuberis.plan.llm_planner import UNPARSEABLE

REL_TOL = 0.005
ABS_TOL = 1e-9

CORRECT = "correct"
WRONG = "wrong"
REFUSED = "refused"  # refused an answerable question
CORRECT_REFUSAL = "correct_refusal"  # refused an unanswerable question
PENDING = "pending"  # rate limited (HTTP 429): no answer yet, left out of every score


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _num_close(a: float, b: float) -> bool:
    return math.isclose(float(a), float(b), rel_tol=REL_TOL, abs_tol=ABS_TOL)


def _norm_text(v: Any) -> str:
    return str(v).strip().casefold()


def row_contains(pred_row: Iterable[Any], gold_row: Iterable[Any]) -> bool:
    """True if every gold cell appears in the predicted row (each predicted cell used once)."""
    pred = list(pred_row)
    used = [False] * len(pred)
    # Text and nulls first: they are exact, so they shouldn't steal a number's slot.
    gold = sorted(gold_row, key=lambda v: _is_number(v))
    for g in gold:
        found = False
        for i, p in enumerate(pred):
            if used[i]:
                continue
            if g is None:
                ok = p is None
            elif _is_number(g):
                ok = _is_number(p) and _num_close(p, g)
            else:
                ok = p is not None and not _is_number(p) and _norm_text(p) == _norm_text(g)
            if ok:
                used[i] = found = True
                break
        if not found:
            return False
    return True


def tables_match(pred: dict, gold: dict) -> bool:
    """Same row count, and a one-to-one matching of gold rows to predicted rows."""
    pred_rows, gold_rows = pred["rows"], gold["rows"]
    if len(pred_rows) != len(gold_rows):
        return False
    # Bipartite matching (augmenting paths); tables here are small.
    can = [[row_contains(p, g) for p in pred_rows] for g in gold_rows]
    match_of_pred = [-1] * len(pred_rows)

    def assign(gi: int, seen: list[bool]) -> bool:
        for pi, ok in enumerate(can[gi]):
            if ok and not seen[pi]:
                seen[pi] = True
                if match_of_pred[pi] == -1 or assign(match_of_pred[pi], seen):
                    match_of_pred[pi] = gi
                    return True
        return False

    return all(assign(gi, [False] * len(pred_rows)) for gi in range(len(gold_rows)))


def outcome(question: dict, prediction: dict | None) -> str:
    """Classify one answer. prediction=None means the system refused."""
    if not question["answerable"]:
        return CORRECT_REFUSAL if prediction is None else WRONG
    if prediction is None:
        return REFUSED
    return CORRECT if tables_match(prediction, question["gold_result"]) else WRONG


def final_outcome(record: dict) -> str:
    """A saved record's outcome once errors are taken into account.

    HTTP 429 is pending. HTTP 400 or an unparseable tool call is wrong.
    Any other record keeps the outcome it has.
    """
    error = record.get("error") or ""
    if re.match(r"\w+: Error code: 429\b", error):
        return PENDING
    reason = (record.get("plan") or {}).get("reason")
    if (re.match(r"\w+: Error code: 400\b", error) or error.startswith(("OutputParserException:", "ValidationError:"))
            or reason == UNPARSEABLE):
        return WRONG
    return record["outcome"]


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value. b, c = discordant pair counts."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def rate(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "rate": (k / n) if n else None, "ci95": [lo, hi]}


def summarize(outcomes: list[str], answerable: list[bool]) -> dict:
    """Headline metrics from per-question outcomes. Pending questions are left out."""
    pending = outcomes.count(PENDING)
    answerable = [a for o, a in zip(outcomes, answerable) if o != PENDING]
    n_ans = sum(answerable)
    n_unans = len(answerable) - n_ans
    correct = outcomes.count(CORRECT)
    wrong = outcomes.count(WRONG)
    refused = outcomes.count(REFUSED)
    good_refusals = outcomes.count(CORRECT_REFUSAL)
    return {
        "execution_accuracy": rate(correct, n_ans),
        "wrong_answer_rate": rate(wrong, correct + wrong),
        "refusal_recall": rate(good_refusals, n_unans),
        "refusal_precision": rate(good_refusals, good_refusals + refused),
        "counts": {CORRECT: correct, WRONG: wrong, REFUSED: refused, CORRECT_REFUSAL: good_refusals},
        "pending": pending,
    }
