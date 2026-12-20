"""Systems under test. Each takes (question, dataset file name) and returns a result
table {columns, rows}, or None for a refusal."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from eval.common import dataset_path, json_safe


@lru_cache(maxsize=None)
def _v1_frame(dataset: str):
    from data_loader import calculate_business_metrics, load_dataset

    path = dataset_path(dataset)
    with open(path, "rb") as f:
        df = load_dataset(f.read(), os.path.basename(path))
    return df, calculate_business_metrics(df)


def v1_result_to_table(result: dict[str, Any]) -> dict | None:
    """Turn v1's execute_analysis output into the table it presents as its answer.

    v1 hands this result to the model to explain, so it is what v1 "answers".
    Errors, the 'didn't match' note and recommendations count as refusals.
    """
    if "error" in result or "note" in result:
        return None
    if "metric" in result:
        return {"columns": [result["metric"]], "rows": [[json_safe(result["value"])]]}
    if "top_region" in result:
        return {"columns": ["region", "value"], "rows": [[json_safe(result["top_region"]), json_safe(result["value"])]]}
    if "top_products" in result:
        return {"columns": ["product", "value"],
                "rows": [[json_safe(k), json_safe(v)] for k, v in result["top_products"].items()]}
    return None


def run_v1(question: str, dataset: str) -> dict | None:
    """Kuberis v1 without the model: detect_intent + execute_analysis."""
    from analyzer import detect_intent, execute_analysis

    df, metrics = _v1_frame(dataset)
    intent = detect_intent(question, df)
    if intent["type"] in ("recommendation", "general"):
        return None
    return v1_result_to_table(execute_analysis(df, intent, metrics))


SYSTEMS = {"v1": run_v1}
NOT_BUILT = {"v2-rules": "Set 5", "v2-llm": "Set 5"}


# --- Kuberis v2 ------------------------------------------------------------------

@lru_cache(maxsize=None)
def _v2_session(dataset: str):
    """Load a dataset the v2 way: typed loader, profile, and its metrics layer (as if confirmed)."""
    from kuberis.data.loader import load
    from kuberis.data.profile import profile
    from kuberis.plan.runner import LockedRunner
    from kuberis.semantic.model import MetricsLayer
    from eval.common import DATASETS_DIR

    with open(dataset_path(dataset), "rb") as f:
        con, table, report = load(f.read(), os.path.basename(dataset))
    prof = profile(con, table, report)
    layer = MetricsLayer.load(os.path.join(DATASETS_DIR, "metrics", dataset.replace(".csv", ".metrics.yaml")))
    types = {c.name: c.final_type for c in report.columns}
    return LockedRunner(con), layer, prof, types


def _answer(dataset: str, planner_kind: str, check: bool):
    from kuberis.pipeline import Pipeline, llm_planner, rule_planner

    runner, layer, prof, types = _v2_session(dataset)
    if planner_kind == "rules":
        return Pipeline(runner, layer, types, rule_planner(layer, prof), check=check)
    from config import get_llm

    llm = get_llm()
    return Pipeline(runner, layer, types, llm_planner(layer, prof, llm), explainer_llm=llm, check=check)


def _run(question: str, dataset: str, planner_kind: str, check: bool):
    a = _answer(dataset, planner_kind, check).ask(question)
    meta = {"plan": a.plan.model_dump(exclude_none=True), "grade": a.grade, "plan_words": a.plan_words,
            "answer_text": a.text.text(), "tokens_in": a.tokens_in, "tokens_out": a.tokens_out,
            "replanned": a.replanned}
    if a.table is not None:
        meta["numbers_ok"] = a.numbers_ok
    return (a.table if a.grade != "Refused" else None), meta


def run_v2_rules(question: str, dataset: str):
    return _run(question, dataset, "rules", check=True)


def run_v2_llm(question: str, dataset: str):
    return _run(question, dataset, "llm", check=True)


def run_v2_llm_nocheck(question: str, dataset: str):
    return _run(question, dataset, "llm", check=False)


SYSTEMS["v2-rules"] = run_v2_rules
SYSTEMS["v2-llm"] = run_v2_llm
SYSTEMS["v2-llm-nocheck"] = run_v2_llm_nocheck
NOT_BUILT.clear()
