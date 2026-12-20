"""Shared helpers for the evaluation: paths, dataset loading and gold queries."""
from __future__ import annotations

import json
import os
from typing import Any

import pandas as pd

from kuberis.values import json_safe  # noqa: F401 - re-exported for eval code

EVAL_DIR = os.path.dirname(os.path.abspath(__file__))
DATASETS_DIR = os.path.join(EVAL_DIR, "datasets")
QUESTIONS_DIR = os.path.join(EVAL_DIR, "questions")
RESULTS_DIR = os.path.join(EVAL_DIR, "results")


def dataset_path(name: str) -> str:
    return os.path.join(DATASETS_DIR, name)


def run_gold_sql(dataset: str, sql: str) -> dict:
    """Run a gold query on a dataset loaded as table `data`. Returns {columns, rows}."""
    import duckdb

    df = pd.read_csv(dataset_path(dataset))
    con = duckdb.connect()
    try:
        con.register("data", df)
        cur = con.execute(sql)
        columns = [d[0] for d in cur.description]
        rows = [[json_safe(v) for v in row] for row in cur.fetchall()]
    finally:
        con.close()
    return {"columns": columns, "rows": rows}


def read_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path: str, items: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
