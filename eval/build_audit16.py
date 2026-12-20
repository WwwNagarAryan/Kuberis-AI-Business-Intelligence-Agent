"""The 16 questions from the Dec 20 audit, with gold answers, as a regression set.

Run from the repo root:  python -m eval.build_audit16
All 16 are on filtered_sales.csv. The audit found v1 answers 2 right, gives a
number for a different question on 8, and refuses 6.
"""
from __future__ import annotations

import os

from eval.common import QUESTIONS_DIR, run_gold_sql, write_jsonl

D = "filtered_sales.csv"
AUDIT16 = [
    ("What is the total revenue?", "SELECT SUM(Revenue) FROM data"),
    ("Which region performs best?",
     "SELECT Region, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1"),
    ("What are the top products?", None),  # no product column
    ("Which region has the lowest revenue?",
     "SELECT Region, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1"),
    ("What is the total revenue by month?", "SELECT MonthNum, SUM(Revenue) FROM data GROUP BY 1 ORDER BY 1"),
    ("How did revenue change from Jan to Feb?",
     "SELECT Month, SUM(Revenue) FROM data WHERE Month IN ('Jan', 'Feb') GROUP BY 1"),
    ("Top 3 categories by revenue",
     "SELECT Category, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 3"),
    ("What is the average discount?", "SELECT AVG(Discount) FROM data"),
    ("Which region had the highest revenue in March?",
     "SELECT Region, SUM(Revenue) AS v FROM data WHERE Month = 'Mar' GROUP BY 1 ORDER BY v DESC LIMIT 1"),
    ("Show revenue for the North region", "SELECT SUM(Revenue) FROM data WHERE Region = 'North'"),
    ("total revenue excluding discounts", "SELECT SUM(Units * Price) FROM data"),
    ("Is revenue going up or down?", "SELECT MonthNum, SUM(Revenue) FROM data GROUP BY 1 ORDER BY 1"),
    ("What is the profit margin?", None),  # no profit or cost column
    ("How many orders were there?", "SELECT COUNT(*) FROM data"),  # one row = one order line
    ("which city sells most", None),  # no city column
    ("Top 5 products by profit", None),  # no product or profit column
]


def build() -> list[dict]:
    return [
        {"id": f"a{i:02d}", "dataset": D, "question": q, "kind": "audit", "answerable": sql is not None,
         "gold_sql": sql, "gold_result": run_gold_sql(D, sql) if sql else None}
        for i, (q, sql) in enumerate(AUDIT16, start=1)
    ]


if __name__ == "__main__":
    write_jsonl(os.path.join(QUESTIONS_DIR, "audit16.jsonl"), build())
    print("wrote 16 audit questions")
