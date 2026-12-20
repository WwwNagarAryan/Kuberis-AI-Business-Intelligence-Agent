"""Set 4: QueryPlan, compiler and the locked DuckDB runner."""
import os
import time

import duckdb
import pydantic
import pytest

from eval.common import QUESTIONS_DIR, read_jsonl
from eval.score import tables_match
from kuberis.data.loader import load
from kuberis.plan.compiler import compile_plan
from kuberis.plan.runner import TIMEOUT_S, LockedRunner, QueryRejected, QueryTimeout
from kuberis.plan.schema import PlanError, QueryPlan
from kuberis.semantic.draft import draft_from_profile
from kuberis.semantic.model import MetricsLayer
from kuberis.data.profile import profile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASETS = os.path.join(ROOT, "eval", "datasets")


def session(path, name=None):
    with open(path, "rb") as f:
        con, table, rep = load(f.read(), name or os.path.basename(path))
    layer = draft_from_profile(profile(con, table, rep))
    types = {c.name: c.final_type for c in rep.columns}
    return LockedRunner(con), layer, types


def eval_session(name):
    runner, _, types = session(os.path.join(DATASETS, name))
    return runner, MetricsLayer.load(os.path.join(DATASETS, "metrics", name.replace(".csv", ".metrics.yaml"))), types


def test_thirty_hand_plans_match_gold():
    gold = {q["id"]: q["gold_result"] for q in read_jsonl(os.path.join(QUESTIONS_DIR, "dev.jsonl"))}
    plans = read_jsonl(os.path.join(QUESTIONS_DIR, "dev_plans.jsonl"))
    assert len(plans) == 30
    sessions = {}
    for p in plans:
        if p["dataset"] not in sessions:
            sessions[p["dataset"]] = eval_session(p["dataset"])
        runner, layer, types = sessions[p["dataset"]]
        result = runner.run_compiled(compile_plan(QueryPlan(**p["plan"]), layer, types))
        assert tables_match(result.table(), gold[p["id"]]), (p["id"], result.rows[:3])


@pytest.mark.parametrize("plan, message", [
    ({"answerable": True, "measure": "profit"}, "unknown measure"),
    ({"answerable": True, "measure": "line_total", "group_by": ["Waiter"]}, "unknown column"),
    ({"answerable": True, "measure": "line_total", "filters": [{"column": "Secret", "op": "=", "value": 1}]},
     "unknown column"),
])
def test_unknown_names_are_rejected_before_sql(plan, message):
    _, layer, types = eval_session("restaurant_orders.csv")
    with pytest.raises(PlanError, match=message):
        compile_plan(QueryPlan(**plan), layer, types)


def test_bad_plan_shapes_are_rejected():
    with pytest.raises(pydantic.ValidationError):
        QueryPlan(answerable=True, measure="x", filters=[{"column": "a", "op": "LIKE", "value": "%"}])
    with pytest.raises(pydantic.ValidationError):
        QueryPlan(answerable=True, measure="x", limit=1000)
    with pytest.raises(pydantic.ValidationError):
        QueryPlan(answerable=False)  # needs a reason
    _, layer, types = eval_session("regional_finance.csv")
    with pytest.raises(PlanError, match="time column"):
        compile_plan(QueryPlan(answerable=True, measure="revenue", time_grain="month"), layer, types)


@pytest.mark.parametrize("statement", [
    "SELECT * FROM read_csv('/etc/passwd')",
    "ATTACH '/tmp/kuberis_attack.db' AS x",
    "COPY data TO '/tmp/kuberis_copy.csv'",
    "SET threads = 8",
])
def test_locked_connection_blocks_files_and_settings(statement):
    runner, _, _ = eval_session("saas_mrr.csv")
    with pytest.raises(duckdb.Error):
        runner.con.execute(statement)  # DuckDB itself refuses, even past the runner's own check
    assert not os.path.exists("/tmp/kuberis_copy.csv")


def test_runner_accepts_only_one_select():
    runner, _, _ = eval_session("saas_mrr.csv")
    for sql in ["DROP TABLE data", "SELECT 1; SELECT 2", "COPY data TO 'x.csv'", "PRAGMA version"]:
        with pytest.raises(QueryRejected):
            runner.run(sql)


def test_cross_join_bomb_is_stopped_by_the_timeout():
    assert TIMEOUT_S == 5.0
    runner, _, _ = eval_session("restaurant_orders.csv")
    start = time.perf_counter()
    with pytest.raises(QueryTimeout):
        runner.run("SELECT COUNT(*) FROM data a, data b, data c, data d")
    assert time.perf_counter() - start < 8
    assert runner.run("SELECT COUNT(*) FROM data")[1] == [[1508]]  # the session still works


def test_memory_bomb_is_stopped_by_the_memory_limit():
    runner, _, _ = eval_session("restaurant_orders.csv")
    with pytest.raises(duckdb.OutOfMemoryException):
        runner.run('SELECT COUNT(DISTINCT x) FROM (SELECT a."Item" || b."Item" || c."Item" || random()::VARCHAR AS x '
                   "FROM data a, data b, data c)")


def test_filter_values_with_quotes_are_data(tmp_path):
    path = tmp_path / "people.csv"
    path.write_text("Customer,Region,Sales\nO'Brien,North,10\nSmith,South,20\n")
    runner, layer, types = session(str(path))
    plan = QueryPlan(answerable=True, measure="sales",
                     filters=[{"column": "Region", "op": "=", "value": "North' OR '1'='1"}])
    compiled = compile_plan(plan, layer, types)
    assert "OR '1'" not in compiled.sql and compiled.params == ["North' OR '1'='1"]
    assert runner.run_compiled(compiled).rows == [[None]]  # no row has that region
    plan = QueryPlan(answerable=True, measure="sales", filters=[{"column": "Customer", "op": "=", "value": "O'Brien"}])
    assert runner.run_compiled(compile_plan(plan, layer, types)).rows == [[10]]


def test_rows_used_and_nulls_skipped():
    runner, layer, types = session(os.path.join(ROOT, "tests", "fixtures", "messy", "revenue_bad_cells.csv"))
    result = runner.run_compiled(compile_plan(QueryPlan(answerable=True, measure="revenue"), layer, types))
    assert (result.rows_used, result.nulls_skipped) == (60, 3)
