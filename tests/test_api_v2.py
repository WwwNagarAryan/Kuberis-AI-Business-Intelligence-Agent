"""Set 7: /api/v2 routes, sessions on disk, restore after restart, 409, 429, CORS."""
import json
import os
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import main
from kuberis.api.routes import RateLimiter, build_router, env_flag
from kuberis.api.sessions import SessionStore
from kuberis.plan.llm_planner import build_context

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "filtered_sales.csv")
CSV = (b"Date,Region,Revenue\n2023-01-05,North,100\n2023-01-20,South,250\n"
       b"2023-02-03,North,300\n2023-02-15,South,50\n")
ASK_FIELDS = {"answer", "grade", "assumptions", "plan_words", "sql", "rows_used", "table", "chart",
              "tokens", "latency_ms"}


def make_client(data_dir, limiter=None):
    store = SessionStore(str(data_dir))
    app = FastAPI()
    app.include_router(build_router(store, main.read_capped, main.MAX_UPLOAD_BYTES, limiter=limiter,
                                    sample_file=SAMPLE))
    return TestClient(app), store


def upload(c, name="sales.csv", body=CSV):
    r = c.post("/api/v2/sessions", files={"file": (name, body, "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


def ask(c, sid, q):
    return c.post(f"/api/v2/sessions/{sid}/ask", json={"question": q})


def test_upload_returns_report_and_draft_layer_and_writes_only_under_data_dir(tmp_path):
    c, _ = make_client(tmp_path / "data")
    d = upload(c, name="../../evil.csv")
    assert len(d["session_id"]) == 32 and d["row_count"] == 4
    assert d["load_report"]["rows"] == 4 and d["metrics"]["confirmed"] is False
    assert "revenue" in [m["name"] for m in d["metrics"]["measures"]]
    assert sorted(os.listdir(tmp_path / "data" / d["session_id"])) == [
        "data.parquet", "meta.json", "metrics.yaml", "profile.json"]
    assert not os.path.exists(tmp_path / "evil.csv") and not os.path.exists(os.path.join(ROOT, "evil.csv"))


def test_ask_returns_every_field(tmp_path):
    c, _ = make_client(tmp_path)
    sid = c.post("/api/v2/sessions/sample").json()["session_id"]
    a = ask(c, sid, "Which region had the highest revenue?").json()
    assert ASK_FIELDS <= set(a)
    assert a["grade"] == "Exact" and a["rows_used"] == 500
    assert a["table"]["rows"][0][0] == "North" and "SELECT" in a["sql"].upper()
    assert a["plan_words"] and a["tokens"] == {"in": 0, "out": 0}
    by_region = ask(c, sid, "Revenue by region").json()
    assert by_region["chart"] == {"type": "bar", "x": "Region", "y": "value", "label": "revenue"}


def test_session_still_answers_after_restart(tmp_path):
    c1, _ = make_client(tmp_path)
    sid = upload(c1)["session_id"]
    before = ask(c1, sid, "Revenue by region").json()
    c2, store2 = make_client(tmp_path)  # a new process: nothing in memory
    after = ask(c2, sid, "Revenue by region").json()
    assert after["table"] == before["table"] and after["grade"] == before["grade"]
    assert store2.get(sid).types["Date"] == "DATE"  # Parquet keeps the type


def test_deleted_parquet_gives_409_session_expired(tmp_path):
    c, _ = make_client(tmp_path)
    sid = upload(c)["session_id"]
    os.remove(tmp_path / sid / "data.parquet")
    for r in (ask(c, sid, "Revenue by region"), c.get(f"/api/v2/sessions/{sid}"),
              c.get(f"/api/v2/sessions/{sid}/metrics")):
        assert r.status_code == 409 and r.json()["code"] == "session_expired"


def test_bad_session_id_is_404(tmp_path):
    c, _ = make_client(tmp_path)
    assert c.get("/api/v2/sessions/not-a-session").status_code == 404
    assert ask(c, "..%2F..%2Fetc", "x").status_code == 404


def test_31st_ask_in_a_minute_gets_429(tmp_path):
    c, _ = make_client(tmp_path)
    sid = upload(c)["session_id"]
    codes = [ask(c, sid, "Total revenue").status_code for _ in range(31)]
    assert codes[:30] == [200] * 30 and codes[30] == 429


def test_rate_limit_window_and_upload_limit():
    now = [0.0]
    rl = RateLimiter({"ask": 30, "upload": 10}, clock=lambda: now[0])
    assert all(rl.allow("a", "upload") for _ in range(10)) and not rl.allow("a", "upload")
    assert rl.allow("b", "upload")  # another IP has its own count
    now[0] = 60.0
    assert rl.allow("a", "upload")


def test_put_metrics_confirms_and_never_takes_sql_from_the_browser(tmp_path):
    c, _ = make_client(tmp_path)
    d = upload(c)
    sid, layer = d["session_id"], d["metrics"]
    rev = next(m for m in layer["measures"] if m["name"] == "revenue")
    rev["expr"] = "SUM(\"Revenue\") FROM data; SELECT 1"
    rev["synonyms"] = ["takings"]
    layer["measures"].append({"name": "avg_revenue", "expr": "evil()", "column": "Revenue", "agg": "avg"})
    r = c.put(f"/api/v2/sessions/{sid}/metrics", json=layer)
    assert r.status_code == 200, r.text
    got = {m["name"]: m for m in r.json()["measures"]}
    assert r.json()["confirmed"] is True
    assert got["revenue"]["expr"] == 'SUM("Revenue")' and got["revenue"]["synonyms"] == ["takings"]
    assert got["avg_revenue"]["expr"] == 'AVG("Revenue")'
    assert ask(c, sid, "What is the total takings?").json()["metrics_confirmed"] is True
    layer["measures"].append({"name": "x", "expr": "", "column": "Nope", "agg": "sum"})
    assert c.put(f"/api/v2/sessions/{sid}/metrics", json=layer).status_code == 422


def test_cleanup_deletes_sessions_unused_for_24_hours(tmp_path):
    c, store = make_client(tmp_path)
    old, fresh = upload(c)["session_id"], upload(c)["session_id"]
    day_ago = time.time() - 24 * 3600 - 5
    os.utime(tmp_path / old / "meta.json", (day_ago, day_ago))
    assert store.cleanup() == [old]
    assert not os.path.exists(tmp_path / old)
    assert ask(c, old, "Total revenue").status_code == 409
    assert ask(c, fresh, "Total revenue").status_code == 200


def test_sample_rows_reach_the_planner_only_when_switched_on(monkeypatch):
    monkeypatch.delenv("SEND_SAMPLE_ROWS", raising=False)
    assert env_flag("SEND_SAMPLE_ROWS") is False
    from kuberis.semantic.model import Measure, MetricsLayer

    layer = MetricsLayer(grain="row", measures=[Measure(name="revenue", expr='SUM("Revenue")', column="Revenue",
                                                        agg="sum")], dimensions=[])
    prof = {"row_count": 9, "columns": [{"name": "Revenue", "type": "DOUBLE"}]}
    assert "sample_rows" not in build_context(layer, prof)
    rows = {"columns": ["Revenue"], "rows": [[i] for i in range(9)]}
    sent = json.loads(build_context(layer, prof, rows))["sample_rows"]["rows"]
    assert sent == [[0], [1], [2], [3], [4]]


def test_main_app_v2_upload_cap_and_cors():
    with TestClient(main.app) as c:
        big = c.post("/api/v2/sessions", files={"file": ("big.csv", b"a,b\n" + b"1,2\n" * 10, "text/csv")},
                     headers={"content-length": str(main.MAX_UPLOAD_BYTES + 10 ** 6)})
        assert big.status_code == 413
        r = c.get("/api/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in r.headers
