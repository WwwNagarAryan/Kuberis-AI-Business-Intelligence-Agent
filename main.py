import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from config import ALLOWED_ORIGINS, APP_TITLE, DATA_DIR, MAX_UPLOAD_BYTES, MAX_UPLOAD_MB, get_llm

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
UPLOAD_PATHS = {"/api/v2/sessions"}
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

# Resolved against this file, not the working directory, so the sample still
# loads whatever directory the server is started from.
SAMPLE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "filtered_sales.csv")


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


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "groq_key_set": bool(os.environ.get("GROQ_API_KEY"))}


app.include_router(build_router(STORE, read_capped, MAX_UPLOAD_BYTES, get_llm=get_llm, sample_file=SAMPLE_FILE))


# Serve the frontend
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
