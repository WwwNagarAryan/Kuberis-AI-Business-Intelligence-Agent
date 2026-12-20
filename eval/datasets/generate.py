"""Generate the six synthetic evaluation datasets for Kuberis v2.

Run from the repo root:  python -m eval.datasets.generate
The seed is fixed, so the same files come out every time. Each dataset has a
different business shape and carries traps that broke Kuberis v1: money stored
as text, day-first dates, repeated order ids, a percentage column, and column
names that contain "state", "city", "cost", "customer" or "sales".
"""
from __future__ import annotations

import os
from datetime import date, timedelta

import numpy as np
import pandas as pd

SEED = 20261220
OUT_DIR = os.path.dirname(os.path.abspath(__file__))


def _rng(offset: int) -> np.random.Generator:
    return np.random.default_rng(SEED + offset)


def saas_mrr() -> pd.DataFrame:
    """Monthly recurring revenue by plan and country, Jan-Dec 2024."""
    rng = _rng(1)
    plans = {"Starter": 29.0, "Pro": 99.0, "Enterprise": 499.0}
    countries = {"India": 1.4, "USA": 1.0, "Germany": 0.6, "UK": 0.5, "Brazil": 0.7}
    rows = []
    for m in range(1, 13):
        for plan, price in plans.items():
            for country, weight in countries.items():
                base = {"Starter": 120, "Pro": 60, "Enterprise": 12}[plan]
                active = int(base * weight * (1 + 0.04 * m) + rng.integers(0, 8))
                new = int(rng.integers(1, max(2, active // 6)))
                churned = int(rng.integers(0, max(1, active // 12)))
                mrr = round(active * price * rng.uniform(0.92, 1.0), 2)
                rows.append([date(2024, m, 1).isoformat(), plan, country, mrr, active, new, churned])
    return pd.DataFrame(
        rows,
        columns=["Month", "Plan", "Country", "MRR", "Active Customers", "New Customers", "Churned Customers"],
    )


def restaurant_orders() -> pd.DataFrame:
    """Order lines for a restaurant chain; one order has several lines. Dates are DD-MM-YYYY."""
    rng = _rng(2)
    menu = {
        "Paneer Tikka": ("Starter", 260.0), "Veg Soup": ("Starter", 150.0),
        "Dal Makhani": ("Main", 320.0), "Butter Naan": ("Main", 60.0), "Veg Biryani": ("Main", 340.0),
        "Gulab Jamun": ("Dessert", 120.0), "Kulfi": ("Dessert", 140.0),
        "Masala Chai": ("Drink", 50.0), "Lassi": ("Drink", 90.0),
    }
    cities = ["Jaipur", "Delhi", "Mumbai", "Pune"]
    items = list(menu)
    rows = []
    start = date(2025, 1, 1)
    for order_id in range(1001, 1601):
        day = start + timedelta(days=int(rng.integers(0, 181)))
        city = cities[int(rng.choice(4, p=[0.35, 0.25, 0.25, 0.15]))]
        for item in rng.choice(items, size=int(rng.integers(1, 5)), replace=False):
            cat, price = menu[str(item)]
            qty = int(rng.integers(1, 4))
            rows.append([order_id, day.strftime("%d-%m-%Y"), city, str(item), cat, qty, round(qty * price, 2)])
    return pd.DataFrame(
        rows, columns=["Order ID", "Order Date", "Branch City", "Item", "Category", "Quantity", "Line Total"]
    )


def company_expenses() -> pd.DataFrame:
    """Company expense claims for 2024. Amount is money stored as text, like "$1,234.50"."""
    rng = _rng(3)
    depts = ["Engineering", "Sales", "Marketing", "Finance", "Operations"]
    cats = {"Travel": 900, "Software": 600, "Office": 150, "Electricity": 400, "Meals": 80}
    vendors = {"Travel": ["IndiGo", "MakeMyTrip"], "Software": ["Atlassian", "Figma", "AWS"],
               "Office": ["Staples"], "Electricity": ["JVVNL"], "Meals": ["Swiggy", "Zomato"]}
    rows = []
    for i in range(420):
        cat = list(cats)[int(rng.integers(0, len(cats)))]
        d = date(2024, 1, 1) + timedelta(days=int(rng.integers(0, 366)))
        amount = round(float(rng.gamma(2.0, cats[cat] / 2.0)) + 5, 2)
        vendor = vendors[cat][int(rng.integers(0, len(vendors[cat])))]
        rows.append([
            f"EXP-{3000 + i}", d.isoformat(), depts[int(rng.integers(0, len(depts)))], cat, vendor,
            f"${amount:,.2f}", "Yes" if rng.random() < 0.85 else "No",
        ])
    return pd.DataFrame(
        rows, columns=["Claim ID", "Statement Date", "Department", "Expense Category", "Vendor", "Amount", "Approved"]
    )


def ecommerce_sales() -> pd.DataFrame:
    """Online store orders for 2024 with a sales rep, a profit margin % and returns."""
    rng = _rng(4)
    products = {
        "Wireless Mouse": ("Electronics", 899.0, 22.0), "USB-C Hub": ("Electronics", 2499.0, 18.0),
        "Desk Lamp": ("Home", 1299.0, 30.0), "Water Bottle": ("Home", 499.0, 45.0),
        "Running Shoes": ("Apparel", 3999.0, 35.0), "Rain Jacket": ("Apparel", 2799.0, 40.0),
        "Notebook Pack": ("Stationery", 349.0, 50.0), "Gel Pens": ("Stationery", 199.0, 55.0),
    }
    regions = ["North", "South", "East", "West", "Central"]
    reps = ["Asha Verma", "Rohan Mehta", "Kabir Singh", "Neha Iyer"]
    rows = []
    for i in range(700):
        prod = list(products)[int(rng.integers(0, len(products)))]
        cat, price, margin = products[prod]
        units = int(rng.integers(1, 6))
        ts = pd.Timestamp("2024-01-01") + pd.Timedelta(minutes=int(rng.integers(0, 366 * 24 * 60)))
        rows.append([
            f"ORD-{50000 + i}", ts.strftime("%Y-%m-%d %H:%M:%S"), regions[int(rng.integers(0, 5))], prod, cat,
            reps[int(rng.integers(0, 4))], units, round(units * price * rng.uniform(0.9, 1.0), 2),
            round(margin + rng.normal(0, 3), 1), "Yes" if rng.random() < 0.08 else "No",
        ])
    return pd.DataFrame(
        rows,
        columns=["Order ID", "Order Date", "Region", "Product", "Category", "Sales Rep", "Units", "Revenue",
                 "Profit Margin %", "Returned"],
    )


def utility_billing() -> pd.DataFrame:
    """Monthly electricity bills, Jan-Jun 2025. Dates are MM/DD/YYYY."""
    rng = _rng(5)
    cities = ["Jaipur", "Udaipur", "Jodhpur", "Kota"]
    plans = {"Residential": 7.5, "Commercial": 10.0}
    customers = [(f"C{100 + i}", cities[i % 4], "Commercial" if i % 5 == 0 else "Residential") for i in range(60)]
    rows = []
    for m in range(1, 7):
        for cid, city, plan in customers:
            kwh = round(float(rng.normal(320 if plan == "Residential" else 1400, 60)), 1)
            cost = round(kwh * 6.2, 2)
            billed = round(kwh * plans[plan], 2)
            rows.append([date(2025, m, 28).strftime("%m/%d/%Y"), cid, city, plan, kwh, cost, billed])
    return pd.DataFrame(
        rows,
        columns=["Statement Date", "Customer ID", "City", "Plan Type", "Units kWh", "Electricity Cost",
                 "Customer Cost"],
    )


def regional_finance() -> pd.DataFrame:
    """Quarterly results by Indian state, 2023-2024."""
    rng = _rng(6)
    states = {"Rajasthan": 1.0, "Maharashtra": 2.1, "Karnataka": 1.7, "Gujarat": 1.3, "Tamil Nadu": 1.5}
    rows = []
    for year in (2023, 2024):
        for q in range(1, 5):
            for state, w in states.items():
                revenue = round(w * 1_000_000 * (1 + 0.03 * (q + 4 * (year - 2023))) * rng.uniform(0.9, 1.1), 2)
                cost = round(revenue * rng.uniform(0.62, 0.8), 2)
                rows.append([f"{year}-Q{q}", state, revenue, cost, round(revenue - cost, 2),
                             int(w * 40 + rng.integers(-3, 4))])
    return pd.DataFrame(rows, columns=["Quarter", "State", "Revenue", "Cost", "Profit", "Headcount"])


DATASETS = {
    "saas_mrr.csv": saas_mrr,
    "restaurant_orders.csv": restaurant_orders,
    "company_expenses.csv": company_expenses,
    "ecommerce_sales.csv": ecommerce_sales,
    "utility_billing.csv": utility_billing,
    "regional_finance.csv": regional_finance,
}


def write_all(out_dir: str = OUT_DIR) -> list[str]:
    paths = []
    for name, build in DATASETS.items():
        path = os.path.join(out_dir, name)
        build().to_csv(path, index=False, lineterminator="\n")
        paths.append(path)
    return paths


if __name__ == "__main__":
    for p in write_all():
        print(p, len(pd.read_csv(p)), "rows")
