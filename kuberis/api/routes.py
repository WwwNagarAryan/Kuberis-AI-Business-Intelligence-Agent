"""The /api/v2 routes around the v2 pipeline.

POST /api/v2/sessions                upload a file: session id, load report, draft metrics layer
GET  /api/v2/sessions/{id}           what the session holds and when it expires
GET  /api/v2/sessions/{id}/metrics   the metrics layer
PUT  /api/v2/sessions/{id}/metrics   confirm or edit the metrics layer
POST /api/v2/sessions/{id}/ask       ask a question: answer, grade, How I got this, chart

A well-formed id whose files are gone gets 409 {"code": "session_expired"}, so the
page can re-send its copy of the file. Asks and uploads are rate-limited per IP.
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from typing import Any, Callable

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from kuberis.api.sessions import Session, SessionExpired, SessionNotFound, SessionStore
from kuberis.pipeline import Pipeline, llm_planner, rule_planner
from kuberis.plan.schema import QueryPlan
from kuberis.semantic.draft import draft_from_profile
from kuberis.semantic.model import Measure, MetricsLayer
from kuberis.values import json_safe

ASKS_PER_MINUTE = 30
UPLOADS_PER_MINUTE = 10
MAX_QUESTION_CHARS = 500
SAMPLE_ROWS = 5


def env_flag(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


class RateLimiter:
    """Sliding one-minute window per (client, kind). In memory, so it resets on restart."""

    def __init__(self, limits: dict[str, int], window_s: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.limits, self.window_s, self.clock = limits, window_s, clock
        self._hits: dict[tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, client: str, kind: str) -> bool:
        now = self.clock()
        with self._lock:
            hits = self._hits[(client, kind)]
            while hits and now - hits[0] >= self.window_s:
                hits.popleft()
            if len(hits) >= self.limits[kind]:
                return False
            hits.append(now)
            return True


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    # None means the server default (SEND_SAMPLE_ROWS, off unless set).
    send_sample_rows: bool | None = None


def safe_table(table: dict[str, Any] | None) -> dict[str, Any] | None:
    if table is None:
        return None
    return {"columns": list(table["columns"]), "rows": [[json_safe(v) for v in row] for row in table["rows"]]}


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _expired() -> JSONResponse:
    return JSONResponse(status_code=409, content={"code": "session_expired",
                                                  "detail": "Session expired, resend the file."})


def canonical_expr(agg: str, column: str | None) -> str:
    if column is None:
        if agg != "count":
            raise ValueError("only a count can have no column")
        return "COUNT(*)"
    q = '"' + column.replace('"', '""') + '"'
    exprs = {"sum": f"SUM({q})", "avg": f"AVG({q})", "count": f"COUNT({q})", "count_distinct": f"COUNT(DISTINCT {q})"}
    if agg not in exprs:
        raise ValueError(f"a new '{agg}' measure can't be added by hand")
    return exprs[agg]


def accept_layer(edited: MetricsLayer, current: MetricsLayer, profile: dict[str, Any]) -> MetricsLayer:
    """Check an edited layer against the table and rebuild every SQL expression.

    The browser never supplies SQL: a measure keeps the expression Kuberis wrote for it
    if its name, column and aggregation are unchanged; otherwise Kuberis writes a new one.
    """
    columns = {c["name"] for c in profile["columns"]}
    old = {m.name: m for m in current.measures}
    measures = []
    names = set()
    for m in edited.measures:
        if m.name in names:
            raise ValueError(f"measure '{m.name}' appears twice")
        names.add(m.name)
        if m.column is not None and m.column not in columns:
            raise ValueError(f"measure '{m.name}' uses unknown column '{m.column}'")
        prev = old.get(m.name)
        if prev is not None and (prev.column, prev.agg) == (m.column, m.agg):
            expr = prev.expr
        else:
            expr = canonical_expr(m.agg, m.column)
        measures.append(Measure(name=m.name, expr=expr, column=m.column, agg=m.agg, unit=m.unit,
                                synonyms=m.synonyms))
    if not measures:
        raise ValueError("the layer needs at least one measure")
    for d in edited.dimensions:
        if d.column not in columns:
            raise ValueError(f"dimension '{d.name}' uses unknown column '{d.column}'")
    if edited.time_column is not None and edited.time_column not in columns:
        raise ValueError(f"unknown time column '{edited.time_column}'")
    return MetricsLayer(grain=edited.grain, time_column=edited.time_column, measures=measures,
                        dimensions=edited.dimensions, assumptions=edited.assumptions, confirmed=True)


def chart_spec(plan: QueryPlan, table: dict[str, Any] | None, label: str) -> dict[str, Any] | None:
    """One bar or line chart, picked by rule from the plan; None when a chart adds nothing."""
    if not table or plan.chart == "none":
        return None
    cols, rows = table["columns"], table["rows"]
    xs = [c for c in cols if c != "value"]
    if "value" not in cols or not xs or len(rows) < 2:
        return None
    kind = plan.chart or ("line" if plan.time_grain else "bar")
    return {"type": kind, "x": xs[0], "y": "value", "label": label}


def session_info(store: SessionStore, s: Session) -> dict[str, Any]:
    return {"session_id": s.id, "filename": s.meta.get("filename"), "row_count": s.profile["row_count"],
            "columns": [{"name": c["name"], "type": c["type"]} for c in s.profile["columns"]],
            "metrics_confirmed": s.layer.confirmed, "expires_at": store.expires_at(s.id)}


def build_router(store: SessionStore, read_upload: Callable, max_upload_bytes: int,
                 limiter: RateLimiter | None = None, get_llm: Callable | None = None,
                 sample_file: str | None = None) -> APIRouter:
    """read_upload(file, limit) -> bytes, raising HTTPException(413) past the limit.
    get_llm() -> a chat model, or raises when there is no key (then the rule planner answers)."""
    limiter = limiter or RateLimiter({"ask": ASKS_PER_MINUTE, "upload": UPLOADS_PER_MINUTE})
    router = APIRouter(prefix="/api/v2")

    def llm_or_none():
        if get_llm is None or not os.environ.get("GROQ_API_KEY"):
            return None
        try:
            return get_llm()
        except Exception:  # noqa: BLE001 - no model means the rule planner answers
            return None

    def session(sid: str) -> Session:
        store.maybe_cleanup()
        try:
            return store.get(sid)
        except SessionNotFound:
            raise HTTPException(status_code=404, detail="Unknown session.")

    def new_session(raw: bytes, filename: str) -> dict[str, Any]:
        llm = llm_or_none()

        def draft(prof):
            layer = draft_from_profile(prof)
            if llm is not None:
                try:
                    from kuberis.semantic.llm_draft import llm_additions
                    layer = llm_additions(prof, layer, llm=llm)
                except Exception as exc:  # noqa: BLE001 - the rule draft stands on its own
                    print(f"WARNING: model additions to the metrics layer failed: {exc!r}")
            return layer
        try:
            s = store.create(raw, filename, draft)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Could not read the file: {exc}")
        return {**session_info(store, s), "load_report": s.meta["load_report"],
                "metrics": s.layer.model_dump()}

    @router.post("/sessions")
    async def create_session(request: Request, file: UploadFile = File(...)):
        if not limiter.allow(_client(request), "upload"):
            raise HTTPException(status_code=429, detail="Too many uploads. Try again in a minute.")
        store.maybe_cleanup()
        raw = await read_upload(file, max_upload_bytes)
        return new_session(raw, file.filename or "upload.csv")

    @router.post("/sessions/sample")
    def create_sample_session(request: Request):
        if not limiter.allow(_client(request), "upload"):
            raise HTTPException(status_code=429, detail="Too many uploads. Try again in a minute.")
        if not sample_file or not os.path.exists(sample_file):
            raise HTTPException(status_code=404, detail="Sample dataset not found on server.")
        store.maybe_cleanup()
        with open(sample_file, "rb") as f:
            return new_session(f.read(), os.path.basename(sample_file))

    @router.get("/sessions/{sid}")
    def get_session(sid: str):
        try:
            s = session(sid)
        except SessionExpired:
            return _expired()
        return {**session_info(store, s), "load_report": s.meta.get("load_report")}

    @router.get("/sessions/{sid}/metrics")
    def get_metrics(sid: str):
        try:
            s = session(sid)
        except SessionExpired:
            return _expired()
        return s.layer.model_dump()

    @router.put("/sessions/{sid}/metrics")
    def put_metrics(sid: str, body: dict[str, Any]):
        try:
            s = session(sid)
        except SessionExpired:
            return _expired()
        try:
            edited = MetricsLayer.model_validate(body)
            layer = accept_layer(edited, s.layer, s.profile)
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        store.save_layer(s, layer)
        return layer.model_dump()

    @router.post("/sessions/{sid}/ask")
    def ask(sid: str, req: AskRequest, request: Request):
        if not limiter.allow(_client(request), "ask"):
            raise HTTPException(status_code=429, detail="Too many questions. Try again in a minute.")
        try:
            s = session(sid)
        except SessionExpired:
            return _expired()
        started = time.perf_counter()
        llm = llm_or_none()
        send_rows = env_flag("SEND_SAMPLE_ROWS") if req.send_sample_rows is None else req.send_sample_rows
        if llm is None:
            planner, mode = rule_planner(s.layer, s.profile), "rules"
        else:
            sample = None
            if send_rows:
                cols, rows = s.runner.run(f'SELECT * FROM "data" LIMIT {SAMPLE_ROWS}')
                sample = safe_table({"columns": cols, "rows": rows})
            planner, mode = llm_planner(s.layer, s.profile, llm, sample_rows=sample), "model"
        a = Pipeline(s.runner, s.layer, s.types, planner, explainer_llm=llm).ask(req.question.strip())
        store.touch(sid)
        measure = a.plan.measure or ""
        table = safe_table(a.table)
        return {
            "question": a.question,
            "answer": a.text.model_dump(),
            "answer_text": a.text.text(),
            "grade": a.grade,
            "assumptions": a.assumptions,
            "plan_words": a.plan_words,
            "plan": a.plan.model_dump(exclude_none=True),
            "sql": a.sql,
            "rows_used": a.rows_used,
            "nulls_skipped": a.nulls_skipped,
            "table": table,
            "chart": chart_spec(a.plan, table, measure.replace("_", " ")) if a.grade != "Refused" else None,
            "numbers_ok": a.numbers_ok,
            "refused_reason": a.refused_reason,
            "examples": a.examples,
            "metrics_confirmed": s.layer.confirmed,
            "planner": mode,
            "sample_rows_sent": bool(llm is not None and send_rows),
            "tokens": {"in": a.tokens_in, "out": a.tokens_out},
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    return router
