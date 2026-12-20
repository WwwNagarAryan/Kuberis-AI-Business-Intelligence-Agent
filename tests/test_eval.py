"""Set 1: the scorer, the statistics, and the locked question set."""
import hashlib
import json
import os
import re

import pytest

from eval import score
from eval.common import EVAL_DIR, QUESTIONS_DIR, read_jsonl, run_gold_sql
from eval.score import CORRECT, CORRECT_REFUSAL, REFUSED, WRONG, outcome, tables_match
from eval.systems import run_v1, v1_result_to_table

T = lambda rows: {"columns": [], "rows": rows}  # noqa: E731


def test_row_order_is_ignored():
    assert tables_match(T([["West", 2.0], ["East", 1.0]]), T([["East", 1.0], ["West", 2.0]]))


def test_numbers_within_half_a_percent():
    assert tables_match(T([[1004.0]]), T([[1000.0]]))
    assert not tables_match(T([[1010.0]]), T([[1000.0]]))
    assert tables_match(T([[0.0]]), T([[0.0]]))


def test_empty_results():
    assert tables_match(T([]), T([]))
    assert not tables_match(T([]), T([[1.0]]))


def test_extra_columns_allowed_but_rows_and_text_must_match():
    assert tables_match(T([["north", 801657.4, 0.27]]), T([["North", 801657.3975]]))
    assert not tables_match(T([["South", 801657.4]]), T([["North", 801657.4]]))
    assert not tables_match(T([["North", 1.0], ["South", 2.0]]), T([["North", 1.0]]))


def test_outcomes_for_answers_and_refusals():
    answerable = {"answerable": True, "gold_result": T([[5.0]])}
    unanswerable = {"answerable": False, "gold_result": None}
    assert outcome(answerable, T([[5.0]])) == CORRECT
    assert outcome(answerable, T([[6.0]])) == WRONG
    assert outcome(answerable, None) == REFUSED
    assert outcome(unanswerable, None) == CORRECT_REFUSAL
    assert outcome(unanswerable, T([[5.0]])) == WRONG


def test_wilson_known_values():
    lo, hi = score.wilson(8, 10)
    assert lo == pytest.approx(0.4902, abs=1e-4) and hi == pytest.approx(0.9433, abs=1e-4)
    assert score.wilson(0, 0) == (0.0, 1.0)


def test_mcnemar_known_values():
    assert score.mcnemar_exact(0, 5) == pytest.approx(0.0625)
    assert score.mcnemar_exact(3, 3) == 1.0
    assert score.mcnemar_exact(1, 9) == pytest.approx(22 / 1024)


def test_v1_result_shapes():
    assert v1_result_to_table({"error": "x"}) is None
    assert v1_result_to_table({"note": "x"}) is None
    assert v1_result_to_table({"metric": "Total Revenue", "value": 5.0})["rows"] == [[5.0]]
    assert v1_result_to_table({"top_region": "North", "value": 3.0, "breakdown": {}})["rows"] == [["North", 3.0]]
    assert v1_result_to_table({"top_products": {"A": 2.0, "B": 1.0}})["rows"] == [["A", 2.0], ["B", 1.0]]


def test_audit_16_regression_v1():
    """v1 today: 2 right, 8 wrong numbers, 6 refused (2 answerable, 4 rightly)."""
    qs = read_jsonl(os.path.join(QUESTIONS_DIR, "audit16.jsonl"))
    got = [outcome(q, run_v1(q["question"], q["dataset"])) for q in qs]
    assert len(qs) == 16
    assert (got.count(CORRECT), got.count(WRONG), got.count(REFUSED), got.count(CORRECT_REFUSAL)) == (2, 8, 2, 4)


def test_dev_gold_results_reproduce():
    dev = read_jsonl(os.path.join(QUESTIONS_DIR, "dev.jsonl"))
    assert len(dev) == 90 and sum(not q["answerable"] for q in dev) == 18
    for q in dev:
        if q["answerable"]:
            assert tables_match(run_gold_sql(q["dataset"], q["gold_sql"]), q["gold_result"]), q["id"]


def test_heldout_hash_matches_targets():
    with open(os.path.join(QUESTIONS_DIR, "heldout.jsonl"), "rb") as f:
        actual = hashlib.sha256(f.read()).hexdigest()
    with open(os.path.join(EVAL_DIR, "TARGETS.md"), encoding="utf-8") as f:
        assert re.search(r"SHA-256 of heldout\.jsonl:\s*`([0-9a-f]{64})`", f.read()).group(1) == actual


def test_heldout_is_locked():
    from eval import run

    with pytest.raises(SystemExit):
        run.main(["--system", "v1", "--split", "heldout"])


def test_generator_is_deterministic(tmp_path):
    from eval.datasets import generate

    for path in generate.write_all(str(tmp_path)):
        name = os.path.basename(path)
        with open(path, "rb") as a, open(os.path.join(EVAL_DIR, "datasets", name), "rb") as b:
            assert a.read() == b.read(), name


def test_v1_dev_result_file_is_current():
    from eval.run import run

    dev = read_jsonl(os.path.join(QUESTIONS_DIR, "dev.jsonl"))
    with open(os.path.join(EVAL_DIR, "results", "v1_dev.json"), encoding="utf-8") as f:
        saved = json.load(f)
    assert run("v1", dev)["summary"]["counts"] == saved["summary"]["counts"]
