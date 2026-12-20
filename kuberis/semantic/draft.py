"""Draft a metrics layer from a profile.json, by rules only.

Column names are split into whole words (spaces, snake_case, camelCase), so
"Statement Date" is a date and never a "state", and "Electricity Cost" is a cost
and never a "city". Measures must be numeric; text columns are never summed, so
"Sales Rep" is a dimension, not sales. Percent and margin columns are averaged,
never summed. Every guess is written to `assumptions` for the user to confirm.
"""
from __future__ import annotations

import re
from typing import Any

from kuberis.semantic.model import Dimension, Measure, MetricsLayer

NUMERIC = {"BIGINT", "INTEGER", "DOUBLE", "FLOAT", "DECIMAL", "HUGEINT", "SMALLINT", "TINYINT"}
DATES = {"DATE", "TIMESTAMP"}
MAX_DIMENSION_DISTINCT = 1000

KEY_WORDS = {"id", "code", "uuid", "sku"}
TIME_PART_WORDS = {"month", "year", "quarter", "week", "day", "num", "qtr"}
RATIO_WORDS = {"margin", "rate", "ratio", "percent", "percentage", "pct", "share", "%"}
AVG_WORDS = {"price", "discount", "score", "rating", "age"}
MONEY_WORDS = {"revenue", "sales", "income", "turnover", "mrr", "arr", "gmv", "cost", "costs", "expense",
               "expenses", "spend", "profit", "amount", "total", "fee", "charge", "bill", "billed", "price",
               "salary", "payment"}
COUNT_WORDS = {"units", "quantity", "qty", "items", "customers", "headcount", "employees", "users", "count",
               "orders", "visits", "kwh"}
REVENUE_WORDS = {"revenue", "sales", "income", "turnover", "mrr", "arr", "gmv"}
COST_WORDS = {"cost", "costs", "expense", "expenses", "spend", "expenditure", "claim"}
ORDER_ENTITIES = {"order", "invoice", "transaction", "receipt", "bill"}
GROUPABLE_KEY_ENTITIES = {"customer", "user", "account", "client", "store", "employee", "product"}
TIME_PREFERENCE = ["order", "transaction", "sale", "invoice", "statement", "date", "month"]


def words(name: str) -> list[str]:
    """'Statement Date' -> [statement, date]; 'MonthNum' -> [month, num]; 'Profit Margin %' -> [..., %]."""
    # Split camelCase after two lowercase letters or a digit: MonthNum -> Month Num, kWh stays kWh.
    s = re.sub(r"(?<=[a-z]{2})(?=[A-Z])|(?<=[0-9])(?=[A-Z])", " ", str(name))
    s = s.replace("%", " % ")
    return [w for w in re.split(r"[^A-Za-z0-9%]+", s.lower()) if w]


def snake(name: str) -> str:
    w = ["pct" if x == "%" else x for x in words(name)]
    return "_".join(w) or "column"


def _entity(col: str) -> str:
    rest = [w for w in words(col) if w not in KEY_WORDS and w != "no" and w != "number"]
    return "_".join(rest) or "record"


def _is_key(col: dict, row_count: int) -> bool:
    w = set(words(col["name"]))
    if w & KEY_WORDS:
        return True
    return col["type"] == "VARCHAR" and row_count > 1 and col["distinct_count"] == row_count


def draft_from_profile(profile: dict[str, Any]) -> MetricsLayer:
    rows = int(profile["row_count"])
    cols = profile["columns"]
    measures: list[Measure] = []
    dims: list[Dimension] = []
    assumptions: list[str] = []
    keys: list[dict] = []
    dates: list[dict] = []

    for col in cols:
        name, ctype, w = col["name"], col["type"], set(words(col["name"]))
        q = '"' + name.replace('"', '""') + '"'
        if col.get("null_count", 0) == rows:
            assumptions.append(f"'{name}' is empty; ignored.")
            continue
        if _is_key(col, rows):
            keys.append(col)
            continue
        if ctype in DATES:
            dates.append(col)
            if col["distinct_count"] < MAX_DIMENSION_DISTINCT:
                dims.append(Dimension(name=snake(name), column=name, kind="date"))
            continue
        if ctype in NUMERIC:
            if w & TIME_PART_WORDS and not (w & (MONEY_WORDS | COUNT_WORDS)):
                dims.append(Dimension(name=snake(name), column=name, kind="category"))
                assumptions.append(f"'{name}' looks like a period number; used to group, not to add up.")
                continue
            if w & RATIO_WORDS or col.get("conversion") == "percent":
                measures.append(Measure(name=snake(name), expr=f"AVG({q})", column=name, agg="avg", unit="percent",
                                        synonyms=sorted(w - {"%"})))
                assumptions.append(f"'{name}' is a percentage or rate, so it is averaged, never summed.")
                continue
            if w & AVG_WORDS:
                measures.append(Measure(name=snake(name), expr=f"AVG({q})", column=name, agg="avg",
                                        unit="currency" if "price" in w else "number", synonyms=sorted(w)))
                assumptions.append(f"'{name}' is a per-row level (price, discount or score), so it is averaged.")
                continue
            unit = "currency" if w & MONEY_WORDS or col.get("conversion") == "money" else \
                "count" if w & COUNT_WORDS else "number"
            measures.append(Measure(name=snake(name), expr=f"SUM({q})", column=name, agg="sum", unit=unit,
                                    synonyms=sorted(w)))
            if unit == "number":
                assumptions.append(f"'{name}' is a number with no clear meaning; it is added up.")
            continue
        if ctype == "VARCHAR":
            if col["distinct_count"] < MAX_DIMENSION_DISTINCT:
                values = [str(v) for v, _ in col.get("top_values", [])] or None
                dims.append(Dimension(name=snake(name), column=name, kind="category", values=values))
                if w & {"quarter", "month", "year", "period"}:
                    assumptions.append(f"'{name}' is a period stored as text; grouped as a category.")
            else:
                assumptions.append(f"'{name}' has {col['distinct_count']} distinct values; too many to group by.")

    # Keys: count them, and group by people or places.
    grain_parts = []
    for col in keys:
        name, entity = col["name"], _entity(col["name"])
        q = '"' + name.replace('"', '""') + '"'
        measures.append(Measure(name=f"{entity}_count", expr=f"COUNT(DISTINCT {q})", column=name,
                                agg="count_distinct", unit="count", synonyms=[entity, f"{entity}s"]))
        repeated = col["distinct_count"] < rows
        if repeated and entity.split("_")[-1] in GROUPABLE_KEY_ENTITIES:
            dims.append(Dimension(name=snake(name), column=name, kind="key"))
        if repeated:
            grain_parts.append(f"'{name}' repeats ({col['distinct_count']} values in {rows} rows)")
        else:
            grain_parts.append(f"one row per '{name}'")

    measures.append(Measure(name="row_count", expr="COUNT(*)", column=None, agg="count", unit="count",
                            synonyms=["rows", "records"]))

    # The main money measure answers "sales"/"revenue" when no column says so, but
    # never a cost column, and not in a file that is about costs (an expense report).
    money = [m for m in measures if m.agg == "sum" and m.unit == "currency"]
    revenue = [m for m in money if set(m.synonyms) & REVENUE_WORDS]
    neutral = [m for m in money if not set(m.synonyms) & COST_WORDS]
    about_costs = any(set(words(c["name"])) & COST_WORDS for c in cols)
    main = (revenue or neutral or [None])[0]
    if main is not None and not revenue:
        if about_costs:
            main.synonyms = sorted(set(main.synonyms) | {"spend", "spending", "expenses"})
            assumptions.append(f"The file is about costs; '{main.column}' is treated as money spent.")
        else:
            main.synonyms = sorted(set(main.synonyms) | {"sales", "revenue"})
            assumptions.append(f"No revenue or sales column; '{main.column}' is treated as sales.")
    elif main is None and money:
        assumptions.append("No revenue or sales column; say which money column, if any, means sales.")

    # Average per order, when one order spans several rows.
    for col in keys:
        entity = _entity(col["name"])
        if col["distinct_count"] < rows and entity.split("_")[-1] in ORDER_ENTITIES and main is not None:
            q = '"' + col["name"].replace('"', '""') + '"'
            measures.append(Measure(
                name=f"{main.name}_per_{entity}", expr=f"{main.expr} / COUNT(DISTINCT {q})", column=main.column,
                agg="ratio", unit="currency", synonyms=[f"average {entity} value", f"avg {entity} value", "aov"]))
            assumptions.append(f"Average {entity} value = total '{main.column}' / distinct '{col['name']}', "
                               "not the average row.")

    # Time column: one date column, or a preferred one when there are several.
    time_column = None
    if len(dates) == 1:
        time_column = dates[0]["name"]
    elif len(dates) > 1:
        def rank(c: dict) -> int:
            w = words(c["name"])
            return min((TIME_PREFERENCE.index(x) for x in w if x in TIME_PREFERENCE), default=len(TIME_PREFERENCE))
        time_column = sorted(dates, key=rank)[0]["name"]
        others = ", ".join(f"'{c['name']}'" for c in dates if c["name"] != time_column)
        assumptions.append(f"Several date columns; '{time_column}' is the time column ({others} also available).")

    if not keys:
        grain = "One row = one record (no ID column found)."
        assumptions.append("No ID column; each row is treated as one record (for example one order line).")
    else:
        text = "; ".join(grain_parts)
        grain = text[:1].upper() + text[1:] + "."
    return MetricsLayer(grain=grain, time_column=time_column, measures=measures, dimensions=dims,
                        assumptions=assumptions, confirmed=False)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json
    import os

    parser = argparse.ArgumentParser(description="Draft metrics.yaml from profile.json files (rules only).")
    parser.add_argument("profiles", nargs="+")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)
    for path in args.profiles:
        with open(path, encoding="utf-8") as f:
            layer = draft_from_profile(json.load(f))
        name = os.path.basename(path).replace(".profile.json", "")
        out = os.path.join(args.out_dir, f"{name}.metrics.yaml")
        layer.save(out)
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
