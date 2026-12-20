"""Column profile of a loaded table, saved as profile.json.

Later steps (the metrics layer, the planner) read this profile instead of guessing
from raw column names. It holds no data rows beyond the top values of small text
columns.

  python -m kuberis.data.profile eval/datasets/*.csv --out-dir eval/datasets/profiles
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Any

from kuberis.data.loader import LoadReport, load

TOP_VALUES_MAX_DISTINCT = 50
TOP_N = 10
NUMERIC = {"BIGINT", "INTEGER", "DOUBLE", "FLOAT", "DECIMAL", "HUGEINT", "SMALLINT", "TINYINT"}
ORDERED = NUMERIC | {"DATE", "TIMESTAMP"}


def _plain(v: Any) -> Any:
    if v is None:
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ") if hasattr(v, "hour") and (v.hour or v.minute or v.second) else v.isoformat()[:10]
    if isinstance(v, float):
        return round(v, 6)
    return v


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def profile(con, table: str, report: LoadReport | None = None) -> dict:
    """Return {table, row_count, columns: [...]} for a DuckDB table."""
    cols = con.execute(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
        [table],
    ).fetchall()
    row_count = con.execute(f"SELECT COUNT(*) FROM {_q(table)}").fetchone()[0]
    by_name = {c.name: c for c in report.columns} if report else {}
    out = []
    for name, dtype in cols:
        dtype = {"TIMESTAMP_NS": "TIMESTAMP", "TIMESTAMP_US": "TIMESTAMP"}.get(dtype, dtype)
        q = _q(name)
        nulls, distinct = con.execute(
            f"SELECT COUNT(*) - COUNT({q}), COUNT(DISTINCT {q}) FROM {_q(table)}").fetchone()
        entry: dict[str, Any] = {"name": name, "type": dtype, "null_count": int(nulls), "distinct_count": int(distinct)}
        if dtype in ORDERED:
            lo, hi = con.execute(f"SELECT MIN({q}), MAX({q}) FROM {_q(table)}").fetchone()
            entry["min"], entry["max"] = _plain(lo), _plain(hi)
        elif dtype == "VARCHAR" and 0 < distinct <= TOP_VALUES_MAX_DISTINCT:
            rows = con.execute(
                f"SELECT {q}, COUNT(*) AS n FROM {_q(table)} WHERE {q} IS NOT NULL "
                f"GROUP BY 1 ORDER BY n DESC, 1 LIMIT {TOP_N}").fetchall()
            entry["top_values"] = [[v, int(n)] for v, n in rows]
        if name in by_name:
            rep = by_name[name]
            entry["conversion"] = rep.conversion
            entry["bad_cells"] = rep.failed_cells + rep.nonfinite_cells
            if rep.notes:
                entry["notes"] = rep.notes
        out.append(entry)
    return {"table": table, "row_count": int(row_count), "columns": out}


def profile_file(path: str) -> dict:
    with open(path, "rb") as f:
        con, table, report = load(f.read(), os.path.basename(path))
    try:
        result = profile(con, table, report)
    finally:
        con.close()
    result["source"] = os.path.basename(path)
    return result


def save_profile(result: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
        f.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write profile.json for each data file.")
    parser.add_argument("files", nargs="+")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)
    for path in args.files:
        name = os.path.splitext(os.path.basename(path))[0]
        out = os.path.join(args.out_dir, f"{name}.profile.json")
        save_profile(profile_file(path), out)
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
