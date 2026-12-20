import os
import uuid
from contextlib import asynccontextmanager
from typing import Dict

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from analyzer import (
    detect_intent,
    execute_analysis,
    explain_result,
    generate_initial_insights,
    summarize_without_llm,
)
from config import ALLOWED_ORIGINS, APP_TITLE, DATA_DIR, MAX_UPLOAD_BYTES, MAX_UPLOAD_MB, get_llm
from data_loader import (
    calculate_business_metrics,
    detect_dataset_type,
    get_preview,
    get_statistics,
    load_dataset,
    validate_dataset,
)

from kuberis.api.routes import build_router
from kuberis.api.sessions import SessionStore

STORE = SessionStore(DATA_DIR)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not os.environ.get("GROQ_API_KEY"):
        # Don't crash the whole app -- let /api/health report it instead.
        print("WARNING: GROQ_API_KEY is not set.")
    STORE.cleanup()  # sessions unused for 24 hours; again at most hourly on requests
    yield


app = FastAPI(title=APP_TITLE, lifespan=lifespan)

# Multipart adds a little around the file itself (boundaries, headers).
UPLOAD_ENVELOPE_BYTES = 64 * 1024
UPLOAD_PATHS = {"/api/upload", "/api/v2/sessions"}
TOO_LARGE_DETAIL = f"File is too large. The limit is {MAX_UPLOAD_MB} MB."


@app.middleware("http")
async def reject_oversized_uploads(request: Request, call_next):
    """Refuse an oversized upload from its Content-Length, before the body is parsed."""
    if request.url.path in UPLOAD_PATHS:
        length = request.headers.get("content-length")
        if length is not None:
            try:
                too_big = int(length) > MAX_UPLOAD_BYTES + UPLOAD_ENVELOPE_BYTES
            except ValueError:
                return JSONResponse(status_code=400, content={"detail": "Bad Content-Length header."})
            if too_big:
                return JSONResponse(status_code=413, content={"detail": TOO_LARGE_DETAIL})
    return await call_next(request)

# Cross-site callers only from ALLOWED_ORIGINS; the page itself is same-site.
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type"],
)

# In-memory session store: {session_id: {"df": ..., "metrics": ..., "summary": ...}}
SESSIONS: Dict[str, dict] = {}

# Resolved against this file, not the working directory, so the sample still
# loads whatever directory the server is started from.
SAMPLE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "filtered_sales.csv")


def summarize(df, metrics) -> tuple:
    """Return (summary, ai_available). Falls back to a Pandas-only summary."""
    try:
        return generate_initial_insights(df, metrics, llm=get_llm()), True
    except Exception as exc:  # noqa: BLE001 - the dashboard works without the model
        print(f"WARNING: initial insights unavailable, using local summary: {exc!r}")
        return summarize_without_llm(df), False


async def read_capped(file: UploadFile, limit: int, chunk_size: int = 1024 * 1024) -> bytes:
    """Read an upload in chunks and stop with 413 as soon as it passes the limit."""
    chunks = []
    total = 0
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=TOO_LARGE_DETAIL)
        chunks.append(chunk)
    return b"".join(chunks)


class AskRequest(BaseModel):
    session_id: str
    question: str


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "groq_key_set": bool(os.environ.get("GROQ_API_KEY"))}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)) -> dict:
    # The upload stays in memory only. It is never written to disk, so the
    # filename the browser sends can't be used to write a file on the server.
    file_bytes = await read_capped(file, MAX_UPLOAD_BYTES)
    try:
        df = load_dataset(file_bytes, os.path.basename(file.filename or ""))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Could not read this file: {exc}") from exc

    warnings = validate_dataset(df)
    if warnings:
        raise HTTPException(status_code=400, detail="; ".join(warnings))

    metrics = calculate_business_metrics(df)
    dataset_summary, ai_available = summarize(df, metrics)
    stats = get_statistics(df)

    session_id = str(uuid.uuid4())
    SESSIONS[session_id] = {
        "df": df,
        "metrics": metrics,
        "summary": dataset_summary,
    }

    return {
        "session_id": session_id,
        "ai_available": ai_available,
        "dataset_type": dataset_summary.dataset_type,
        "summary": dataset_summary.summary,
        "data_quality_notes": dataset_summary.data_quality_notes,
        "suggested_questions": dataset_summary.suggested_questions,
        "metrics": metrics.model_dump(),
        "preview": {
            "columns": [str(c) for c in get_preview(df).columns],
            "rows": get_preview(df).astype(str).values.tolist(),
        },
        "stats": {
            "row_count": stats["row_count"],
            "column_count": stats["column_count"],
            "missing_values": {str(k): int(v) for k, v in stats["missing_values"].items()},
            "duplicate_rows": stats["duplicate_rows"],
        },
    }


@app.post("/api/sample")
def load_sample() -> dict:
    if not os.path.exists(SAMPLE_FILE):
        raise HTTPException(status_code=404, detail="Sample dataset not found on server.")
    with open(SAMPLE_FILE, "rb") as f:
        file_bytes = f.read()

    try:
        df = load_dataset(file_bytes, os.path.basename(SAMPLE_FILE))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Could not read the sample dataset: {exc}") from exc
    metrics = calculate_business_metrics(df)
    dataset_summary, ai_available = summarize(df, metrics)
    stats = get_statistics(df)

    session_id = str(uuid.uuid4())
    SESSIONS[session_id] = {
        "df": df,
        "metrics": metrics,
        "summary": dataset_summary,
    }

    return {
        "session_id": session_id,
        "ai_available": ai_available,
        "dataset_type": dataset_summary.dataset_type,
        "summary": dataset_summary.summary,
        "data_quality_notes": dataset_summary.data_quality_notes,
        "suggested_questions": dataset_summary.suggested_questions,
        "metrics": metrics.model_dump(),
        "preview": {
            "columns": [str(c) for c in get_preview(df).columns],
            "rows": get_preview(df).astype(str).values.tolist(),
        },
        "stats": {
            "row_count": stats["row_count"],
            "column_count": stats["column_count"],
            "missing_values": {str(k): int(v) for k, v in stats["missing_values"].items()},
            "duplicate_rows": stats["duplicate_rows"],
        },
    }


@app.post("/api/ask")
def ask(req: AskRequest) -> dict:
    session = SESSIONS.get(req.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found. Please reload your dataset.")

    df = session["df"]
    metrics = session["metrics"]
    dataset_summary = session["summary"]

    intent = detect_intent(req.question, df)
    result = execute_analysis(df, intent, metrics)
    try:
        response = explain_result(
            req.question, intent, result, dataset_summary, metrics, llm=get_llm()
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=503,
            detail=f"The model could not answer that just now ({type(exc).__name__}). Please try again.",
        ) from exc

    return {
        "question": req.question,
        "intent": intent["type"],
        "result": result,
        "answer": response.answer,
        "explanation": response.explanation,
        "recommendation": response.recommendation,
    }


app.include_router(build_router(STORE, read_capped, MAX_UPLOAD_BYTES, get_llm=get_llm, sample_file=SAMPLE_FILE))


# Serve the frontend
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
