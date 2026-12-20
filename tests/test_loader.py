"""Set 2: the typed loader and the column profile."""
import datetime as dt
import json
import os

import pytest

from kuberis.data.loader import load
from kuberis.data.profile import profile, profile_file

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MESSY = os.path.join(ROOT, "tests", "fixtures", "messy")
DATASETS = os.path.join(ROOT, "eval", "datasets")


def load_file(path):
    with open(path, "rb") as f:
        return load(f.read(), os.path.basename(path))


def messy(name):
    return load_file(os.path.join(MESSY, name))


def values(con, column):
    return [r[0] for r in con.execute(f'SELECT "{column}" FROM data').fetchall()]


def test_money_text():
    con, _, rep = messy("money_text.csv")
    assert rep.column("Revenue").conversion == "money"
    assert values(con, "Revenue") == [1200.0, 2500.5, -300.0, 45.0]


def test_percent():
    con, _, rep = messy("percent.csv")
    assert rep.column("Discount").conversion == "percent"
    assert values(con, "Discount") == pytest.approx([0.15, 0.075, 0.0, 1.0])


def test_iso_dates():
    con, _, rep = messy("date_iso.csv")
    assert rep.column("Date").final_type == "DATE"
    assert values(con, "Date")[0] == dt.date(2025, 1, 15)


def test_day_first_dates():
    con, _, rep = messy("date_dmy.csv")
    assert rep.column("Order Date").conversion == "date:%d-%m-%Y"
    assert values(con, "Order Date") == [dt.date(2025, 1, 5), dt.date(2025, 3, 25), dt.date(2025, 12, 31)]


def test_month_first_dates():
    con, _, rep = messy("date_mdy.csv")
    assert rep.column("Bill Date").conversion == "date:%m/%d/%Y"
    assert values(con, "Bill Date")[2] == dt.date(2025, 12, 15)


def test_latin1_encoding():
    con, _, rep = messy("latin1.csv")
    assert rep.encoding == "cp1252"
    assert values(con, "City") == ["São Paulo", "Zürich", "Café Town"]


def test_old_excel_xls():
    con, _, rep = messy("sales.xls")
    assert rep.file_type == "xls"
    assert [c.final_type for c in rep.columns] == ["VARCHAR", "DATE", "DOUBLE", "BIGINT"]
    assert con.execute("SELECT SUM(Revenue) FROM data").fetchone()[0] == pytest.approx(2450.75)


def test_all_null_column():
    con, _, rep = messy("all_null.csv")
    notes = rep.column("Notes")
    assert notes.empty_cells == 3 and "all cells empty" in notes.notes
    assert values(con, "Notes") == [None, None, None]


def test_inf_and_nan_become_counted_nulls():
    con, _, rep = messy("inf.csv")
    assert rep.column("Value").nonfinite_cells == 3
    assert con.execute("SELECT SUM(Value), COUNT(Value) FROM data").fetchone() == (100, 4)


def test_overflow_becomes_counted_null():
    con, _, rep = messy("overflow.csv")
    assert rep.column("Value").nonfinite_cells == 1
    assert values(con, "Value") == [10.0, None, 30.0, 2500.0]


def test_thousands_separators():
    con, _, rep = messy("thousands.csv")
    assert rep.column("Units").final_type == "BIGINT"
    assert values(con, "Units") == [1234567, 1234567, 999]


def test_three_bad_revenue_cells_are_counted():
    con, _, rep = messy("revenue_bad_cells.csv")
    col = rep.column("Revenue")
    assert (col.final_type, col.failed_cells, rep.bad_cells) == ("DOUBLE", 3, 3)
    assert con.execute("SELECT COUNT(Revenue), COUNT(*) FROM data").fetchone() == (57, 60)


def test_ambiguous_dates_stay_text():
    con, _, rep = load(b"Day,Sales\n01-02-2025,1\n03-04-2025,2\n05-06-2025,3\n", "x.csv")
    col = rep.column("Day")
    assert col.final_type == "VARCHAR" and "kept as text" in col.notes[0]


def test_leading_zero_codes_stay_text():
    con, _, rep = load(b"Pin,Sales\n007,1\n042,2\n110,3\n", "x.csv")
    assert rep.column("Pin").final_type == "VARCHAR"
    assert values(con, "Pin") == ["007", "042", "110"]


def test_empty_file_is_refused():
    with pytest.raises(ValueError):
        load(b"", "x.csv")


def test_totals_match_v1_on_the_sample():
    con, _, rep = load_file(os.path.join(ROOT, "filtered_sales.csv"))
    assert con.execute("SELECT SUM(Revenue) FROM data").fetchone()[0] == pytest.approx(2915833.404, abs=1e-6)
    assert rep.rows == 500 and rep.bad_cells == 0


def test_eval_datasets_load_with_the_right_types():
    expected = {
        "filtered_sales.csv": {"Date": "TIMESTAMP", "Revenue": "DOUBLE", "Units": "BIGINT", "Region": "VARCHAR"},
        "saas_mrr.csv": {"Month": "DATE", "MRR": "DOUBLE", "Active Customers": "BIGINT"},
        "restaurant_orders.csv": {"Order ID": "BIGINT", "Order Date": "DATE", "Line Total": "DOUBLE"},
        "company_expenses.csv": {"Statement Date": "DATE", "Amount": "DOUBLE", "Claim ID": "VARCHAR"},
        "ecommerce_sales.csv": {"Order Date": "TIMESTAMP", "Profit Margin %": "DOUBLE", "Sales Rep": "VARCHAR"},
        "utility_billing.csv": {"Statement Date": "DATE", "Customer ID": "VARCHAR", "Electricity Cost": "DOUBLE"},
        "regional_finance.csv": {"Quarter": "VARCHAR", "Profit": "DOUBLE", "Headcount": "BIGINT"},
    }
    for name, types in expected.items():
        _, _, rep = load_file(os.path.join(DATASETS, name))
        got = {c.name: c.final_type for c in rep.columns}
        assert {k: got[k] for k in types} == types, name
        assert rep.bad_cells == 0, name
    _, _, rep = load_file(os.path.join(DATASETS, "company_expenses.csv"))
    assert rep.column("Amount").conversion == "money"


def test_profiles_are_written_and_current():
    for name in sorted(os.listdir(DATASETS)):
        if not name.endswith(".csv"):
            continue
        path = os.path.join(DATASETS, "profiles", name.replace(".csv", ".profile.json"))
        with open(path, encoding="utf-8") as f:
            assert json.load(f) == json.loads(json.dumps(profile_file(os.path.join(DATASETS, name)))), name
    con, table, rep = messy("money_text.csv")
    cols = {c["name"]: c for c in profile(con, table, rep)["columns"]}
    assert cols["Region"]["top_values"][0][1] == 1 and "top_values" not in cols["Revenue"]
    assert (cols["Revenue"]["min"], cols["Revenue"]["max"]) == (-300.0, 2500.5)
