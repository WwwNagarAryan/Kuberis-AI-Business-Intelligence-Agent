"""Set 3: the metrics layer (rule draft, model additions, YAML)."""
import json
import os

import pytest
import yaml

from kuberis.data.loader import load
from kuberis.semantic.draft import draft_from_profile, words
from kuberis.semantic.llm_draft import LayerAdditions, SuggestedDimension, SuggestedMeasure, llm_additions, merge_additions
from kuberis.semantic.model import MetricsLayer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASETS = os.path.join(ROOT, "eval", "datasets")


def col(name, ctype, distinct=3, **extra):
    return {"name": name, "type": ctype, "null_count": 0, "distinct_count": distinct, **extra}


def prof(*cols, rows=10):
    return {"row_count": rows, "columns": list(cols)}


def eval_profile(name):
    with open(os.path.join(DATASETS, "profiles", name.replace(".csv", ".profile.json")), encoding="utf-8") as f:
        return json.load(f)


def test_whole_words():
    assert words("Statement Date") == ["statement", "date"]
    assert words("MonthNum") == ["month", "num"]
    assert words("Units kWh") == ["units", "kwh"]
    assert words("Profit Margin %") == ["profit", "margin", "%"]


def test_the_five_audit_collisions():
    layer = draft_from_profile(prof(
        col("Statement Date", "DATE"), col("Electricity Cost", "DOUBLE"), col("Sales Rep", "VARCHAR"),
        col("Customer Cost", "DOUBLE"), col("Profit Margin %", "DOUBLE"), col("Region", "VARCHAR")))
    measures = {m.column: m for m in layer.measures}
    dims = {d.column: d for d in layer.dimensions}
    assert layer.time_column == "Statement Date" and dims["Statement Date"].kind == "date"
    assert measures["Electricity Cost"].agg == "sum" and "Electricity Cost" not in dims
    assert "Sales Rep" in dims and "Sales Rep" not in measures
    assert measures["Customer Cost"].agg == "sum" and "Customer Cost" not in dims
    assert measures["Profit Margin %"].agg == "avg"
    assert not any(m.name == "customer_count" for m in layer.measures)


def test_ratio_columns_are_averaged():
    layer = draft_from_profile(prof(col("Conversion Rate", "DOUBLE"), col("Discount", "DOUBLE", conversion="percent"),
                                    col("Revenue", "DOUBLE")))
    aggs = {m.column: m.agg for m in layer.measures}
    assert aggs == {"Conversion Rate": "avg", "Discount": "avg", "Revenue": "sum", None: "count"}


def test_two_date_columns_pick_one_and_say_so():
    layer = draft_from_profile(prof(col("Ship Date", "DATE"), col("Order Date", "DATE"), col("Sales", "DOUBLE")))
    assert layer.time_column == "Order Date"
    assert any("Several date columns" in a and "Ship Date" in a for a in layer.assumptions)


def test_keys_and_empty_columns():
    layer = draft_from_profile(prof(col("Invoice No", "VARCHAR", distinct=10), col("Notes", "VARCHAR", distinct=0,
                                    null_count=10), col("Amount", "DOUBLE")))
    assert any(m.name == "invoice_count" and m.agg == "count_distinct" for m in layer.measures)
    assert "Invoice No" not in layer.dimension_columns() and "Notes" not in layer.dimension_columns()
    assert any("'Notes' is empty" in a for a in layer.assumptions)


def test_rule_drafts_match_expected_on_every_eval_dataset():
    with open(os.path.join(DATASETS, "expected_metrics.yaml"), encoding="utf-8") as f:
        expected = yaml.safe_load(f)
    assert len(expected) == 7
    for name, exp in expected.items():
        layer = draft_from_profile(eval_profile(name))
        assert layer.time_column == exp["time_column"], name
        assert {m.name: m.agg for m in layer.measures} == exp["measures"], name
        assert sorted(d.column for d in layer.dimensions) == sorted(exp["dimensions"]), name
        saved = MetricsLayer.load(os.path.join(DATASETS, "metrics", name.replace(".csv", ".metrics.yaml")))
        assert saved == layer, name


def test_totals_from_the_layer_equal_v1_on_the_sample():
    from data_loader import calculate_business_metrics, load_dataset

    raw = open(os.path.join(ROOT, "filtered_sales.csv"), "rb").read()
    v1 = calculate_business_metrics(load_dataset(raw, "filtered_sales.csv"))
    con, table, _ = load(raw, "filtered_sales.csv")
    layer = draft_from_profile(eval_profile("filtered_sales.csv"))
    revenue = con.execute(f"SELECT {layer.measure('revenue').expr} FROM {table}").fetchone()[0]
    assert revenue == pytest.approx(v1.total_revenue)
    assert con.execute(f"SELECT {layer.measure('row_count').expr} FROM {table}").fetchone()[0] == 500


def test_average_order_value_is_per_order_not_per_row():
    raw = open(os.path.join(DATASETS, "restaurant_orders.csv"), "rb").read()
    con, table, _ = load(raw, "restaurant_orders.csv")
    layer = draft_from_profile(eval_profile("restaurant_orders.csv"))
    aov = con.execute(f"SELECT {layer.measure('line_total_per_order').expr} FROM {table}").fetchone()[0]
    assert aov == pytest.approx(858.2833, abs=1e-3)  # the gold answer; the per-row mean is lower


def test_yaml_round_trip():
    layer = draft_from_profile(eval_profile("ecommerce_sales.csv"))
    assert MetricsLayer.from_yaml(layer.to_yaml()) == layer


def test_model_additions_only_add_valid_new_entries():
    profile = eval_profile("ecommerce_sales.csv")
    draft = draft_from_profile(profile)
    additions = LayerAdditions(
        measures=[SuggestedMeasure(name="revenue", column="Revenue", agg="avg"),  # name taken: ignored
                  SuggestedMeasure(name="avg units", column="Units", agg="avg"),  # new: added
                  SuggestedMeasure(name="ghost", column="No Such Column", agg="sum"),  # unknown column
                  SuggestedMeasure(name="rep total", column="Sales Rep", agg="sum")],  # text can't be summed
        dimensions=[SuggestedDimension(name="rep", column="Sales Rep"),  # already a dimension
                    SuggestedDimension(name="order", column="Order ID")],  # new: added
        assumptions=["Units per order line is useful."])
    merged = merge_additions(draft, additions, profile)
    assert merged.measure("revenue") == draft.measure("revenue")
    assert merged.measure("avg_units").expr == 'AVG("Units")'
    assert {m.name for m in merged.measures} - {m.name for m in draft.measures} == {"avg_units"}
    assert {d.column for d in merged.dimensions} - draft.dimension_columns() == {"Order ID"}
    assert draft.measures == draft_from_profile(profile).measures  # the draft itself is untouched


class FakeLLM:
    def __init__(self):
        self.messages = None

    def with_structured_output(self, schema, method=None):
        return self

    def invoke(self, messages):
        self.messages = messages
        return LayerAdditions()


def test_model_sees_no_rows_and_never_touches_a_confirmed_layer():
    profile = eval_profile("restaurant_orders.csv")
    draft = draft_from_profile(profile)
    fake = FakeLLM()
    llm_additions(profile, draft, llm=fake)
    sent = "\n".join(text for _, text in fake.messages)
    assert "Column profile" in sent and "Draft metrics layer" in sent
    assert "780.0" not in sent and "11-01-2025" not in sent  # values from data rows never appear
    confirmed = draft.model_copy(update={"confirmed": True})
    untouched = FakeLLM()
    assert llm_additions(profile, confirmed, llm=untouched) is confirmed and untouched.messages is None
    assert llm_additions(profile, draft) is draft  # no key, no client: no call
