"""Set 0, moved to /api/v2 in Set 8: an upload never writes a file under the name the
browser sends, and oversized uploads are refused."""
import asyncio
import io
import os
import uuid

import pytest
from fastapi import HTTPException, UploadFile

import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SMALL_CSV = b"Region,Revenue\nNorth,100\nSouth,200\n"
UPLOAD = "/api/v2/sessions"


def _files_named(name, *dirs):
    return [os.path.join(d, name) for d in dirs if os.path.exists(os.path.join(d, name))]


def test_dotdot_filename_writes_no_file(client, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    name = f"x_{uuid.uuid4().hex}.csv"
    resp = client.post(UPLOAD, files={"file": (f"../{name}", SMALL_CSV, "text/csv")})
    assert resp.status_code == 200, resp.text
    assert _files_named(name, str(tmp_path), str(work), ROOT, os.path.dirname(ROOT), main.STORE.data_dir) == []
    assert not os.path.exists(os.path.join(ROOT, "uploads"))


def test_absolute_filename_writes_no_file(client):
    target = f"/tmp/kuberis_test_{uuid.uuid4().hex}.csv"
    resp = client.post(UPLOAD, files={"file": (target, SMALL_CSV, "text/csv")})
    assert resp.status_code == 200, resp.text
    assert not os.path.exists(target)


def test_21_mb_upload_gets_413(client):
    big = b"a,b\n" + b"1,2\n" * (21 * 1024 * 1024 // 4)
    resp = client.post(UPLOAD, files={"file": ("big.csv", big, "text/csv")})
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


def test_sample_loads_and_answers_with_no_key(client):
    resp = client.post(f"{UPLOAD}/sample")
    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]
    a = client.post(f"{UPLOAD}/{sid}/ask", json={"question": "What is the total revenue?"}).json()
    assert a["planner"] == "rules"
    assert a["table"]["rows"][0][0] == pytest.approx(2915833.404, abs=0.01)


def test_ask_unknown_session(client):
    assert client.post(f"{UPLOAD}/nope/ask", json={"question": "total revenue?"}).status_code == 404
    gone = client.post(f"{UPLOAD}/{uuid.uuid4().hex}/ask", json={"question": "total revenue?"})
    assert gone.status_code == 409 and gone.json()["code"] == "session_expired"


def test_health_reports_missing_key(client):
    assert client.get("/api/health").json() == {"ok": True, "groq_key_set": False}


def test_app_starts_and_serves_page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "<html" in resp.text.lower()
