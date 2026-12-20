"""Set 0: the upload route must never write a file, and must refuse oversized uploads."""
import asyncio
import io
import os
import uuid

import pytest
from fastapi import HTTPException, UploadFile

import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SMALL_CSV = b"Region,Revenue\nNorth,100\nSouth,200\n"


def _files_named(name, *dirs):
    return [os.path.join(d, name) for d in dirs if os.path.exists(os.path.join(d, name))]


def test_dotdot_filename_writes_no_file(client, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    name = f"x_{uuid.uuid4().hex}.csv"
    resp = client.post("/api/upload", files={"file": (f"../{name}", SMALL_CSV, "text/csv")})
    assert resp.status_code == 200, resp.text
    assert _files_named(name, str(tmp_path), str(work), ROOT, os.path.dirname(ROOT)) == []
    assert not os.path.exists(os.path.join(ROOT, "uploads"))


def test_absolute_filename_writes_no_file(client):
    target = f"/tmp/kuberis_test_{uuid.uuid4().hex}.csv"
    resp = client.post("/api/upload", files={"file": (target, SMALL_CSV, "text/csv")})
    assert resp.status_code == 200, resp.text
    assert not os.path.exists(target)


def test_21_mb_upload_gets_413(client):
    big = b"a,b\n" + b"1,2\n" * (21 * 1024 * 1024 // 4)
    resp = client.post("/api/upload", files={"file": ("big.csv", big, "text/csv")})
    assert resp.status_code == 413
    assert "20 MB" in resp.json()["detail"]


def test_read_capped_stops_past_limit_without_content_length():
    # Covers uploads sent without a Content-Length header (chunked), which
    # the middleware can't see: the handler's own chunked read must stop them.
    upload = UploadFile(file=io.BytesIO(b"x" * 5000), filename="a.csv")
    with pytest.raises(HTTPException) as err:
        asyncio.run(main.read_capped(upload, limit=4096, chunk_size=1024))
    assert err.value.status_code == 413
    ok = UploadFile(file=io.BytesIO(b"x" * 4096), filename="a.csv")
    assert len(asyncio.run(main.read_capped(ok, limit=4096, chunk_size=1024))) == 4096


def test_sample_loads_with_no_key(client):
    resp = client.post("/api/sample")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ai_available"] is False
    assert body["stats"]["row_count"] > 0
    assert body["metrics"]["total_revenue"] == pytest.approx(2915833.404, abs=0.01)


def test_ask_unknown_session_is_404(client):
    resp = client.post("/api/ask", json={"session_id": "nope", "question": "total revenue?"})
    assert resp.status_code == 404


def test_health_reports_missing_key(client):
    assert client.get("/api/health").json() == {"ok": True, "groq_key_set": False}


def test_app_starts_and_serves_page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "<html" in resp.text.lower()
