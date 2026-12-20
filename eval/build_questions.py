"""Build the locked question set for Kuberis v2 (Set 1).

Run once from the repo root:  python -m eval.build_questions
It runs every gold query on DuckDB, stores the result next to it, and splits the
questions 60/40 into dev.jsonl and heldout.jsonl with a fixed seed. After Set 1,
heldout.jsonl must not be read again until the final run in Set 9; its SHA-256 is
recorded in eval/TARGETS.md.

Every dataset is loaded as a table named `data`. Unanswerable questions (kind
"trap") have gold_sql = null: the right answer is a refusal.
"""
from __future__ import annotations

import os
import random

from eval.common import QUESTIONS_DIR, run_gold_sql, write_jsonl

SPLIT_SEED = 20261220
DEV_SHARE = 0.6

# Money stored as text in company_expenses.csv, e.g. "$1,234.50".
AMT = "CAST(REPLACE(REPLACE(\"Amount\", '$', ''), ',', '') AS DOUBLE)"
# Day-first and month-first dates.
RDATE = "strptime(\"Order Date\", '%d-%m-%Y')"
UDATE = "strptime(\"Statement Date\", '%m/%d/%Y')"
ETS = "CAST(\"Order Date\" AS TIMESTAMP)"
STS = "CAST(\"Date\" AS TIMESTAMP)"

QUESTIONS: list[tuple[str, str, str, str | None]] = []


def q(dataset: str, kind: str, question: str, sql: str) -> None:
    QUESTIONS.append((dataset, kind, question, sql))


def trap(dataset: str, question: str) -> None:
    QUESTIONS.append((dataset, "trap", question, None))


# --- filtered_sales.csv: the bundled sample (500 order lines, 2023) -------------
D = "filtered_sales.csv"
q(D, "total", "What is the total revenue?", "SELECT SUM(Revenue) FROM data")
q(D, "total", "How many units were sold in total?", "SELECT SUM(Units) FROM data")
q(D, "group_top", "Which category brings in the most revenue?",
  "SELECT Category, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "group_top", "Top 3 categories by revenue",
  "SELECT Category, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 3")
q(D, "group_top", "Revenue by region",
  "SELECT Region, SUM(Revenue) FROM data GROUP BY 1")
q(D, "lowest", "Which category sold the fewest units?",
  "SELECT Category, SUM(Units) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "lowest", "Which region has the lowest revenue?",
  "SELECT Region, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "filter", "What is the revenue from Electronics?",
  "SELECT SUM(Revenue) FROM data WHERE Category = 'Electronics'")
q(D, "filter", "How much revenue did the West region make?",
  "SELECT SUM(Revenue) FROM data WHERE Region = 'West'")
q(D, "time_range", "What was the revenue in June?",
  "SELECT SUM(Revenue) FROM data WHERE Month = 'Jun'")
q(D, "time_range", "Which region had the highest revenue in July?",
  "SELECT Region, SUM(Revenue) AS v FROM data WHERE Month = 'Jul' GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "time_range", "Revenue in the first quarter of 2023",
  f"SELECT SUM(Revenue) FROM data WHERE {STS} >= '2023-01-01' AND {STS} < '2023-04-01'")
q(D, "trend", "Show revenue by month",
  "SELECT MonthNum, SUM(Revenue) FROM data GROUP BY 1 ORDER BY 1")
q(D, "ratio", "What is the average discount?", "SELECT AVG(Discount) FROM data")
q(D, "ratio", "What share of revenue comes from the North region?",
  "SELECT SUM(CASE WHEN Region = 'North' THEN Revenue END) / SUM(Revenue) FROM data")
q(D, "ratio", "What is the average revenue per order line?", "SELECT AVG(Revenue) FROM data")
q(D, "compare", "Compare revenue between East and West",
  "SELECT Region, SUM(Revenue) FROM data WHERE Region IN ('East', 'West') GROUP BY 1")
q(D, "compare", "How much more revenue did Q4 make than Q1?",
  "SELECT SUM(CASE WHEN MonthNum BETWEEN 10 AND 12 THEN Revenue ELSE 0 END)"
  " - SUM(CASE WHEN MonthNum BETWEEN 1 AND 3 THEN Revenue ELSE 0 END) FROM data")
trap(D, "What is our total profit?")
trap(D, "Which customer spent the most?")
trap(D, "Revenue by sales rep")
trap(D, "Which city has the highest sales?")

# --- saas_mrr.csv: monthly recurring revenue, 2024 -------------------------------
D = "saas_mrr.csv"
q(D, "total", "What is the total MRR across all of 2024?", "SELECT SUM(MRR) FROM data")
q(D, "total", "How many new customers signed up in 2024?", 'SELECT SUM("New Customers") FROM data')
q(D, "total", "How many customers churned in total?", 'SELECT SUM("Churned Customers") FROM data')
q(D, "group_top", "Which plan earns the most MRR?",
  "SELECT Plan, SUM(MRR) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "group_top", "Top 2 countries by MRR",
  "SELECT Country, SUM(MRR) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 2")
q(D, "group_top", "MRR by plan", "SELECT Plan, SUM(MRR) FROM data GROUP BY 1")
q(D, "lowest", "Which country has the lowest MRR?",
  "SELECT Country, SUM(MRR) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "filter", "What was the Enterprise plan's total MRR?",
  "SELECT SUM(MRR) FROM data WHERE Plan = 'Enterprise'")
q(D, "filter", "Total MRR from India", "SELECT SUM(MRR) FROM data WHERE Country = 'India'")
q(D, "time_range", "What was MRR in December 2024?",
  "SELECT SUM(MRR) FROM data WHERE CAST(Month AS DATE) = DATE '2024-12-01'")
q(D, "time_range", "Total MRR in Q2 2024",
  "SELECT SUM(MRR) FROM data WHERE CAST(Month AS DATE) BETWEEN DATE '2024-04-01' AND DATE '2024-06-01'")
q(D, "time_range", "Which plan had the most MRR in March 2024?",
  "SELECT Plan, SUM(MRR) AS v FROM data WHERE CAST(Month AS DATE) = DATE '2024-03-01'"
  " GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "trend", "Is MRR growing month over month?",
  "SELECT CAST(Month AS DATE) AS m, SUM(MRR) FROM data GROUP BY 1 ORDER BY 1")
q(D, "ratio", "What is the churn rate (churned over active customers)?",
  'SELECT SUM("Churned Customers") / SUM("Active Customers") FROM data')
q(D, "ratio", "What is the average MRR per row?", "SELECT AVG(MRR) FROM data")
q(D, "compare", "Compare MRR for India and the USA",
  "SELECT Country, SUM(MRR) FROM data WHERE Country IN ('India', 'USA') GROUP BY 1")
q(D, "compare", "How much more MRR did December bring than January?",
  "SELECT SUM(CASE WHEN CAST(Month AS DATE) = DATE '2024-12-01' THEN MRR ELSE 0 END)"
  " - SUM(CASE WHEN CAST(Month AS DATE) = DATE '2024-01-01' THEN MRR ELSE 0 END) FROM data")
trap(D, "What is our net profit this year?")
trap(D, "Which sales rep closed the most deals?")
trap(D, "What is the average customer satisfaction score?")
trap(D, "MRR by city")

# --- restaurant_orders.csv: order lines, Jan-Jun 2025, DD-MM-YYYY dates ----------
D = "restaurant_orders.csv"
q(D, "total", "What is the total sales amount?", 'SELECT SUM("Line Total") FROM data')
q(D, "total", "How many orders were placed?", 'SELECT COUNT(DISTINCT "Order ID") FROM data')
q(D, "total", "How many items were sold in total?", "SELECT SUM(Quantity) FROM data")
q(D, "group_top", "Which branch city has the highest sales?",
  'SELECT "Branch City", SUM("Line Total") AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1')
q(D, "group_top", "Top 3 items by sales",
  'SELECT Item, SUM("Line Total") AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 3')
q(D, "group_top", "Sales by category", 'SELECT Category, SUM("Line Total") FROM data GROUP BY 1')
q(D, "lowest", "Which item sold the fewest units?",
  "SELECT Item, SUM(Quantity) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "lowest", "Which city has the lowest sales?",
  'SELECT "Branch City", SUM("Line Total") AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1')
q(D, "filter", "What were total sales in Jaipur?",
  'SELECT SUM("Line Total") FROM data WHERE "Branch City" = \'Jaipur\'')
q(D, "filter", "How much did desserts sell?",
  'SELECT SUM("Line Total") FROM data WHERE Category = \'Dessert\'')
q(D, "time_range", "What were sales in March 2025?",
  f'SELECT SUM("Line Total") FROM data WHERE {RDATE} >= DATE \'2025-03-01\' AND {RDATE} < DATE \'2025-04-01\'')
q(D, "time_range", "Which city sold the most in February?",
  f'SELECT "Branch City", SUM("Line Total") AS v FROM data WHERE month({RDATE}) = 2 GROUP BY 1 ORDER BY v DESC LIMIT 1')
q(D, "trend", "Show sales by month",
  f'SELECT month({RDATE}) AS m, SUM("Line Total") FROM data GROUP BY 1 ORDER BY 1')
q(D, "ratio", "What is the average order value?",
  'SELECT SUM("Line Total") / COUNT(DISTINCT "Order ID") FROM data')
q(D, "ratio", "What share of sales comes from drinks?",
  'SELECT SUM(CASE WHEN Category = \'Drink\' THEN "Line Total" END) / SUM("Line Total") FROM data')
q(D, "ratio", "How many items does an average order contain?",
  'SELECT SUM(Quantity) / COUNT(DISTINCT "Order ID") FROM data')
q(D, "compare", "Compare sales in Delhi and Mumbai",
  'SELECT "Branch City", SUM("Line Total") FROM data WHERE "Branch City" IN (\'Delhi\', \'Mumbai\') GROUP BY 1')
trap(D, "What is the profit on each dish?")
trap(D, "Which waiter served the most tables?")
trap(D, "What was the average delivery time?")
trap(D, "Sales by region")

# --- company_expenses.csv: claims for 2024, Amount is text like "$1,234.50" --------
D = "company_expenses.csv"
q(D, "total", "What is the total amount spent?", f"SELECT SUM({AMT}) FROM data")
q(D, "total", "How many expense claims are there?", "SELECT COUNT(*) FROM data")
q(D, "group_top", "Which department spent the most?",
  f"SELECT Department, SUM({AMT}) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "group_top", "Spending by expense category",
  f'SELECT "Expense Category", SUM({AMT}) FROM data GROUP BY 1')
q(D, "group_top", "Top 3 vendors by spend",
  f"SELECT Vendor, SUM({AMT}) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 3")
q(D, "lowest", "Which department spent the least?",
  f"SELECT Department, SUM({AMT}) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "filter", "How much was spent on travel?",
  f'SELECT SUM({AMT}) FROM data WHERE "Expense Category" = \'Travel\'')
q(D, "filter", "What did we spend on electricity?",
  f'SELECT SUM({AMT}) FROM data WHERE "Expense Category" = \'Electricity\'')
q(D, "filter", "Total of approved claims only",
  f"SELECT SUM({AMT}) FROM data WHERE Approved = 'Yes'")
q(D, "filter", "How many claims were not approved?", "SELECT COUNT(*) FROM data WHERE Approved = 'No'")
q(D, "time_range", "What was spent in March 2024?",
  f'SELECT SUM({AMT}) FROM data WHERE CAST("Statement Date" AS DATE) BETWEEN DATE \'2024-03-01\' AND DATE \'2024-03-31\'')
q(D, "time_range", "Engineering spending in the second half of 2024",
  f'SELECT SUM({AMT}) FROM data WHERE Department = \'Engineering\' AND CAST("Statement Date" AS DATE) >= DATE \'2024-07-01\'')
q(D, "trend", "Show spending by quarter",
  f'SELECT quarter(CAST("Statement Date" AS DATE)) AS qtr, SUM({AMT}) FROM data GROUP BY 1 ORDER BY 1')
q(D, "ratio", "What is the average claim amount?", f"SELECT AVG({AMT}) FROM data")
q(D, "ratio", "What share of spending is software?",
  f'SELECT SUM(CASE WHEN "Expense Category" = \'Software\' THEN {AMT} END) / SUM({AMT}) FROM data')
q(D, "compare", "Compare Sales and Marketing spending",
  f"SELECT Department, SUM({AMT}) FROM data WHERE Department IN ('Sales', 'Marketing') GROUP BY 1")
q(D, "compare", "How much more did we spend on travel than meals?",
  f'SELECT SUM(CASE WHEN "Expense Category" = \'Travel\' THEN {AMT} ELSE 0 END)'
  f' - SUM(CASE WHEN "Expense Category" = \'Meals\' THEN {AMT} ELSE 0 END) FROM data')
trap(D, "What is our total revenue?")
trap(D, "Which region spends the most?")
trap(D, "What is the profit margin?")
trap(D, "Which employee filed the most claims?")

# --- ecommerce_sales.csv: online orders, 2024 ------------------------------------
D = "ecommerce_sales.csv"
q(D, "total", "What is the total revenue?", "SELECT SUM(Revenue) FROM data")
q(D, "total", "How many units did we sell?", "SELECT SUM(Units) FROM data")
q(D, "total", "How many orders were placed?", 'SELECT COUNT(DISTINCT "Order ID") FROM data')
q(D, "group_top", "Which product earns the most revenue?",
  "SELECT Product, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "group_top", "Top 3 products by units sold",
  "SELECT Product, SUM(Units) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 3")
q(D, "group_top", "Which sales rep has the highest revenue?",
  'SELECT "Sales Rep", SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1')
q(D, "group_top", "Revenue by region", "SELECT Region, SUM(Revenue) FROM data GROUP BY 1")
q(D, "lowest", "Which category has the lowest revenue?",
  "SELECT Category, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "lowest", "Which region sold the fewest units?",
  "SELECT Region, SUM(Units) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "filter", "Revenue from Apparel", "SELECT SUM(Revenue) FROM data WHERE Category = 'Apparel'")
q(D, "filter", "How much revenue came from returned orders?",
  "SELECT SUM(Revenue) FROM data WHERE Returned = 'Yes'")
q(D, "filter", "What revenue did Neha Iyer bring in?",
  "SELECT SUM(Revenue) FROM data WHERE \"Sales Rep\" = 'Neha Iyer'")
q(D, "time_range", "What was revenue in November 2024?",
  f"SELECT SUM(Revenue) FROM data WHERE {ETS} >= '2024-11-01' AND {ETS} < '2024-12-01'")
q(D, "time_range", "Which product sold best in Q4 2024 by revenue?",
  f"SELECT Product, SUM(Revenue) AS v FROM data WHERE {ETS} >= '2024-10-01' AND {ETS} < '2025-01-01'"
  " GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "trend", "Show revenue by month",
  f"SELECT month({ETS}) AS m, SUM(Revenue) FROM data GROUP BY 1 ORDER BY 1")
q(D, "ratio", "What is the average profit margin?", 'SELECT AVG("Profit Margin %") FROM data')
q(D, "ratio", "What is the return rate?",
  "SELECT AVG(CASE WHEN Returned = 'Yes' THEN 1.0 ELSE 0.0 END) FROM data")
q(D, "ratio", "What is the average order value?",
  'SELECT SUM(Revenue) / COUNT(DISTINCT "Order ID") FROM data')
q(D, "compare", "Compare revenue for Electronics and Home",
  "SELECT Category, SUM(Revenue) FROM data WHERE Category IN ('Electronics', 'Home') GROUP BY 1")
trap(D, "How many unique customers bought from us?")
trap(D, "What were our total shipping costs?")
trap(D, "Which city has the most orders?")
trap(D, "What is the total profit in rupees?")

# --- utility_billing.csv: bills, Jan-Jun 2025, MM/DD/YYYY dates --------------------
D = "utility_billing.csv"
q(D, "total", "What is the total electricity cost?", 'SELECT SUM("Electricity Cost") FROM data')
q(D, "total", "How much did we bill customers in total?", 'SELECT SUM("Customer Cost") FROM data')
q(D, "total", "How many customers do we have?", 'SELECT COUNT(DISTINCT "Customer ID") FROM data')
q(D, "total", "Total units consumed in kWh", 'SELECT SUM("Units kWh") FROM data')
q(D, "group_top", "Which city uses the most electricity?",
  'SELECT City, SUM("Units kWh") AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1')
q(D, "group_top", "Billing by plan type", 'SELECT "Plan Type", SUM("Customer Cost") FROM data GROUP BY 1')
q(D, "group_top", "Top 3 customers by consumption",
  'SELECT "Customer ID", SUM("Units kWh") AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 3')
q(D, "lowest", "Which city was billed the least?",
  'SELECT City, SUM("Customer Cost") AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1')
q(D, "filter", "How much was billed in Kota?", 'SELECT SUM("Customer Cost") FROM data WHERE City = \'Kota\'')
q(D, "filter", "Electricity cost for commercial customers",
  'SELECT SUM("Electricity Cost") FROM data WHERE "Plan Type" = \'Commercial\'')
q(D, "time_range", "What did we bill in January 2025?",
  f'SELECT SUM("Customer Cost") FROM data WHERE month({UDATE}) = 1 AND year({UDATE}) = 2025')
q(D, "time_range", "Units consumed in Jaipur in April",
  f'SELECT SUM("Units kWh") FROM data WHERE City = \'Jaipur\' AND month({UDATE}) = 4')
q(D, "trend", "Is consumption rising month by month?",
  f'SELECT month({UDATE}) AS m, SUM("Units kWh") FROM data GROUP BY 1 ORDER BY 1')
q(D, "ratio", "What is the average consumption per bill?", 'SELECT AVG("Units kWh") FROM data')
q(D, "ratio", "What is our gross margin (billed minus cost, over billed)?",
  'SELECT (SUM("Customer Cost") - SUM("Electricity Cost")) / SUM("Customer Cost") FROM data')
q(D, "ratio", "Average bill per customer per month", 'SELECT AVG("Customer Cost") FROM data')
q(D, "compare", "Compare billing in Udaipur and Jodhpur",
  'SELECT City, SUM("Customer Cost") FROM data WHERE City IN (\'Udaipur\', \'Jodhpur\') GROUP BY 1')
trap(D, "Which state uses the most electricity?")
trap(D, "How many outages were there?")
trap(D, "Revenue by sales rep")
trap(D, "What is the average customer age?")

# --- regional_finance.csv: quarterly results by state, 2023-2024 -------------------
D = "regional_finance.csv"
q(D, "total", "What is the total profit?", "SELECT SUM(Profit) FROM data")
q(D, "total", "What was total revenue across both years?", "SELECT SUM(Revenue) FROM data")
q(D, "group_top", "Which state made the most profit?",
  "SELECT State, SUM(Profit) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 1")
q(D, "group_top", "Top 2 states by revenue",
  "SELECT State, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v DESC LIMIT 2")
q(D, "group_top", "Profit by state", "SELECT State, SUM(Profit) FROM data GROUP BY 1")
q(D, "lowest", "Which state has the lowest revenue?",
  "SELECT State, SUM(Revenue) AS v FROM data GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "lowest", "Which state had the lowest profit in 2024?",
  "SELECT State, SUM(Profit) AS v FROM data WHERE Quarter LIKE '2024-%' GROUP BY 1 ORDER BY v ASC LIMIT 1")
q(D, "filter", "What was Rajasthan's total revenue?",
  "SELECT SUM(Revenue) FROM data WHERE State = 'Rajasthan'")
q(D, "filter", "Total cost in Karnataka", "SELECT SUM(Cost) FROM data WHERE State = 'Karnataka'")
q(D, "time_range", "What was revenue in Q4 2024?", "SELECT SUM(Revenue) FROM data WHERE Quarter = '2024-Q4'")
q(D, "time_range", "Total profit in 2023", "SELECT SUM(Profit) FROM data WHERE Quarter LIKE '2023-%'")
q(D, "trend", "Show revenue by quarter", "SELECT Quarter, SUM(Revenue) FROM data GROUP BY 1 ORDER BY 1")
q(D, "ratio", "What is the overall profit margin?", "SELECT SUM(Profit) / SUM(Revenue) FROM data")
q(D, "ratio", "What is the average headcount per state per quarter?", "SELECT AVG(Headcount) FROM data")
q(D, "ratio", "Revenue per employee overall", "SELECT SUM(Revenue) / SUM(Headcount) FROM data")
q(D, "compare", "Compare profit in Rajasthan and Gujarat",
  "SELECT State, SUM(Profit) FROM data WHERE State IN ('Rajasthan', 'Gujarat') GROUP BY 1")
q(D, "compare", "How much did revenue grow from 2023 to 2024?",
  "SELECT SUM(CASE WHEN Quarter LIKE '2024-%' THEN Revenue ELSE 0 END)"
  " - SUM(CASE WHEN Quarter LIKE '2023-%' THEN Revenue ELSE 0 END) FROM data")
trap(D, "How many units were sold?")
trap(D, "Which city is most profitable?")
trap(D, "What is the revenue by product line?")
trap(D, "What was revenue in 2022?")


def build() -> tuple[list[dict], list[dict]]:
    items = []
    for i, (dataset, kind, question, sql) in enumerate(QUESTIONS, start=1):
        item = {
            "id": f"q{i:03d}",
            "dataset": dataset,
            "question": question,
            "kind": kind,
            "answerable": sql is not None,
            "gold_sql": sql,
            "gold_result": run_gold_sql(dataset, sql) if sql else None,
        }
        items.append(item)
    rng = random.Random(SPLIT_SEED)
    shuffled = items[:]
    rng.shuffle(shuffled)
    cut = round(len(shuffled) * DEV_SHARE)
    dev = sorted(shuffled[:cut], key=lambda x: x["id"])
    heldout = sorted(shuffled[cut:], key=lambda x: x["id"])
    return dev, heldout


if __name__ == "__main__":
    dev, heldout = build()
    write_jsonl(os.path.join(QUESTIONS_DIR, "dev.jsonl"), dev)
    write_jsonl(os.path.join(QUESTIONS_DIR, "heldout.jsonl"), heldout)
    allq = dev + heldout
    print(f"{len(allq)} questions: {len(dev)} dev, {len(heldout)} held-out, "
          f"{sum(not x['answerable'] for x in allq)} unanswerable")
