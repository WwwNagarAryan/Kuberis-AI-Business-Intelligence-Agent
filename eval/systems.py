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
