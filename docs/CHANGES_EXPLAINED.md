# Changes explained

Plain-words notes for each Kuberis v2 set. Newest set at the bottom.

## Set 0: close the upload hole, repo setup

**1. Uploads are no longer written to disk.**
- Before: `/api/upload` saved every file under the name the browser sent. A name like `../PWNED.csv` or `/tmp/x.csv` wrote the file outside the `uploads/` folder, so anyone could overwrite files on the live server (for example `static/index.html`) until the next restart. The saved copy was never read again.
- Now: the file stays in memory only and is never saved. The browser's filename is used only to tell CSV from Excel.
- How to check: `pytest tests/test_upload.py -k filename`. Both tests upload a bad name and check that no file appeared.

**2. Uploads over 20 MB get HTTP 413.**
- Before: there was no limit, so one huge upload could fill the server's memory.
- Now: a request whose size header is over the limit is refused before it is read. If a client sends no size header, the upload is read in 1 MB pieces and stopped as soon as it passes 20 MB. The limit lives in `config.py` (`MAX_UPLOAD_MB`, default 20, can be set as an environment variable).
- How to check: `pytest tests/test_upload.py -k "413 or capped"`.

**3. Startup uses FastAPI's lifespan handler.** `@app.on_event("startup")` is deprecated in current FastAPI. The handler does the same thing: it warns in the log when `GROQ_API_KEY` is missing.

**4. Repo housekeeping.**
- `LICENSE` (MIT) added; the README already said MIT but the file was missing.
- `requirements.txt` pinned to the exact versions the tests passed with (Python 3.13). Test tools are in `requirements-dev.txt`.
- The committed `__pycache__/` folder is removed and ignored, along with `.env`, `uploads/` and virtual environments. `.env.example` shows the one setting you need.
- The static folder is found from the code's own location, so the app starts from any working directory.
- `CLAUDE.md` holds the factory rules, `LESSONS.md` is ready for corrections, and `docs/SPEC_V2.md` is the v2 spec copied from sanctuary.

**5. First tests.** `tests/test_upload.py` has 8 tests. On the old code, 4 of them fail (both bad filenames, the 21 MB upload and the chunked limit), which shows they catch the hole.

Run them with:

```
pip install -r requirements-dev.txt
pytest -q
```
