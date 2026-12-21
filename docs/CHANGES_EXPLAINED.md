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

## Set 1: question set, scorer, v1 baseline, targets

**1. A fixed exam for every version of Kuberis.**
- Before: there was no way to measure whether an answer was right, so "zero hallucination" was a claim, not a number.
- Now: `eval/questions/` holds 150 questions on 7 datasets, each with a gold SQL query and its stored result. 28 questions are unanswerable on purpose (for example "total profit" on a file with no profit column), so a system gets credit for refusing.
- The datasets: the bundled sample plus 6 made by `eval/datasets/generate.py` with a fixed seed: SaaS revenue, restaurant orders (one order spans several rows), company expenses (money stored as text like "$1,234.50"), online store orders (a "Sales Rep" column and a "Profit Margin %"), electricity bills (month-first dates, "Electricity Cost" and "Customer Cost") and quarterly results by state. They carry the traps the audit found.
- The questions are split 90 dev and 60 held-out with a fixed seed. The held-out file is locked: its SHA-256 is in `eval/TARGETS.md`, and `eval.run` refuses to touch it without `--final-heldout-run` and a matching hash.

**2. A scorer that checks tables, not prose.** `eval/score.py` compares the result table with the gold table: same number of rows, every gold cell present, numbers within 0.5%. Row order and extra columns don't matter. It also has the 95% Wilson interval and the exact McNemar test for comparing two systems on the same questions.

**3. v1's honest baseline, free.** `python -m eval.run --system v1 --split dev` runs v1's own router and Pandas code, no model, so it costs nothing. On dev, v1 got 5 of 72 answerable questions right and gave a wrong number on 28 of the 33 questions where it answered at all. The full numbers are in `eval/results/v1_dev.json`.

**4. Targets written down first.** `eval/TARGETS.md` holds the v2 targets from the spec (wrong answers at most 5%, accuracy at least 80%, refusal recall at least 90%, p95 under 6 s) before any v2 code exists.

**5. The audit's 16 questions as a regression test.** `eval/questions/audit16.jsonl` gives them gold answers. The test confirms v1 still scores 2 right, 8 wrong and 6 refused, the same as the audit.

How to check: `pytest -q` (14 new tests) and `python -m eval.run --system v1 --split dev`.

## Set 2: typed loader and profile

**1. Files are read the way a person reads them.**
- Before: v1 read a CSV with pandas defaults. "$1,200" stayed text, so a Revenue column written that way gave no metrics and no warning. A Latin-1 file failed with a raw UTF-8 error, and .xls files failed because xlrd wasn't installed.
- Now: `kuberis/data/loader.py` reads every column as text first, then converts it only when at least 95% of its cells parse the same way: plain numbers with thousands separators (Indian grouping too), money ("$1,200", "₹2,500.50", "($300)" as -300), percents ("15%" becomes 0.15), "2.5k" style suffixes, and dates in ISO, DD-MM-YYYY or MM/DD/YYYY form. The result is a DuckDB table with real types.
- Nothing is hidden: a cell that doesn't parse, and any inf, nan or 1e400, becomes empty and is counted in the LoadReport for that column.
- Two cautious rules: dates that fit both day-first and month-first stay text with a note, and number-looking codes with leading zeros ("007") stay text.
- Encoding: UTF-8 first, then Windows-1252 (what Excel on Windows writes), then charset-normalizer's guess. charset-normalizer alone read a short Latin-1 file as Central European and turned "São" into "Săo".

**2. A profile of every column.** `kuberis/data/profile.py` records each column's type, empty count, distinct count, min and max, and the top 10 values of small text columns. Profiles for the 7 evaluation datasets are in `eval/datasets/profiles/`. Later sets read these profiles instead of guessing from column names.

**3. Twelve messy test files** in `tests/fixtures/messy/`, one per case above, each with a test.

v1's routes don't use the new loader yet; that switch comes with the v2 API in Set 7.

How to check: `pytest tests/test_loader.py` (18 tests).

## Set 3: metrics layer

**1. A short file that says what each column means.**
- Before: v1 matched column names by substring, so "Statement Date" and "Electricity Cost" counted as region columns (they contain "state" and "city"), "Sales Rep" counted as sales, "Customer Cost" as customers, and "Profit Margin %" was added up as profit.
- Now: `kuberis/semantic/draft.py` reads a dataset's profile and drafts a `metrics.yaml`: the measures (what can be added up or averaged, and how), the dimensions (what you can group by), the time column and the grain (what one row is). Column names are split into whole words, so "Statement Date" is a date and "Electricity Cost" is a cost. Only number columns can be measures, so a text column like "Sales Rep" is never summed. Percent, rate and margin columns are averaged, never summed. Prices and discounts are averaged too.
- Every guess is written down as an assumption for you to confirm, for example "No revenue or sales column; 'Line Total' is treated as sales", or which date column was picked when there are two.
- When one order spans several rows, the draft adds "average order value" as total / number of distinct orders, not the average row (v1 gave 20 instead of 30 on the audit's 3-row test).

**2. The model can only add, never change.** `kuberis/semantic/llm_draft.py` runs only with a Groq key. It sends the profile and the draft, never data rows, and asks for missing measures or dimensions. Kuberis keeps a suggestion only if it names a real column, is new, and makes sense (no summing text); it writes the SQL itself; and it never runs on a layer you have confirmed. Nothing in this set calls the model.

**3. Checked against a hand-written answer key.** `eval/datasets/expected_metrics.yaml` says what the layer should be for each of the 7 evaluation datasets. The rule drafts match all 7. The drafted files are in `eval/datasets/metrics/`.

How to check: `pytest tests/test_semantic.py` (11 tests).

## Set 4: query plan, compiler, locked runner

**1. Every question becomes a small, fixed form.** `kuberis/plan/schema.py` defines the QueryPlan: one measure, up to three things to group by, filters (=, !=, <, <=, >, >=, in, between), an optional time grain, sort order, a limit of 1 to 100, and a chart type. A question the form can't express is marked unanswerable with a reason. Before any SQL exists, every name in the plan is checked against the metrics layer; an unknown measure or column is refused. Two time grains were added to the spec's five: month_of_year and quarter_of_year, for "sales by month" within one year.

**2. Kuberis writes the SQL, not the model.** `kuberis/plan/compiler.py` builds the query with sqlglot. Values from the question (a region name, a date) are never pasted into the SQL text; they are passed separately as parameters, so a value like `North' OR '1'='1` is just a region name that matches nothing. Date ranges cover whole days, so "up to March 31" includes every sale on March 31. Next to each query, the compiler builds a second one that counts the rows used and the empty cells skipped in the measure column, for the answer's grade in Set 6.

**3. The database is locked before any question runs.** `kuberis/plan/runner.py` turns off file and network access, extension installs and loads, and spilling to disk. It caps memory at 512 MB and threads at 2, then locks the settings so nothing can turn them back on. On top of that, it accepts only a single SELECT and stops any query after 5 seconds.

| Setting | What it blocks |
|---|---|
| enable_external_access = false | reading or writing files (`read_csv('/etc/passwd')`, `COPY ... TO`), attaching database files, URLs |
| autoload_known_extensions = false | extensions loading themselves behind the scenes |
| autoinstall_known_extensions = false | downloading extensions |
| allow_community_extensions = false | third-party extensions |
| memory_limit = '512MB' | one query using up the server's memory |
| threads = 2 | one query using every CPU core |
| max_temp_directory_size = '0B' | spilling a huge query to disk |
| lock_configuration = true | changing any of the above later (`SET threads = 8` fails) |

DuckDB's own security guide says these settings don't replace an operating-system sandbox, which is why the model still never writes SQL.

**4. Checked on 30 hand-written plans.** `eval/questions/dev_plans.jsonl` holds plans for 30 dev questions. All 30 give the gold answer.

How to check: `pytest tests/test_plan.py` (14 tests).

## Set 5: planner (rules and model)

**1. A no-key planner that fixes v1's router.** `kuberis/plan/rule_planner.py` rebuilds v1's keyword routes so they fill in the plan form from Set 4, and adds what v1 missed:
- "lowest", "least", "fewest" and "worst" sort ascending, and "top 3" sets a limit.
- Month names, quarters and years become date filters. A text period column (Month, Quarter) is used when the file has one.
- Any known value of a column ("North", "Dessert", "India and the USA") becomes a filter. Yes/no columns ("Approved", "Returned") are filtered by their own word, and "not approved" picks No.
- Everyday words map to the right measure: "sold" means sales, "units" means quantity, "spent" means expenses, "uses" means consumption.
- It refuses instead of guessing: a column the file doesn't have, a period outside the data, a share or a difference between two periods, or "average X" when only the total of X is defined.

On the 16 audit questions, all 8 that v1 answered with the wrong number are now right. On the 90 dev questions, it gets 57 of 72 answerable questions right (v1: 5) and gives a wrong number once in 58 answers (v1: 28 in 33).

**2. A model planner with a safety net.** `kuberis/plan/llm_planner.py` asks Groq's openai/gpt-oss-120b to fill in the same form. It sends the metrics layer and the column profile, never data rows. If the model's plan names something that doesn't exist, the error goes back once for a correction; a second failure becomes a refusal. It records prompt tokens, output tokens and time. The system prompt, with 6 worked examples taken only from dev questions, is in `kuberis/prompts/planner.md`.

**3. Both plug into the evaluation.** `python -m eval.run --system v2-rules --split dev` runs here for free. `--system v2-llm` needs your Groq key, so it runs on your laptop; without a key it stops with a clear message instead of making calls.

How to check: `pytest tests/test_planner.py` (8 tests, the model ones with a fake client).

## Set 6: checker and grades

**1. The plan is checked against the question before it runs.** `kuberis/check/plan_check.py` sends a plan back when it ignores part of the question: a month or year in the question but in no filter, a known value like "North" or "Electronics" that isn't filtered on, or "lowest" with a highest-first sort (and the reverse). This is exactly v1's March mistake. The planner gets one second try with the reasons; then the question is refused.

**2. Every number in the written answer is checked.** `kuberis/check/number_check.py` reads every number in the text, including "2.9M", "₹29.16 lakh", "1.37 crore", "333.4k", "43.7%" and "37.18 percent". It accepts one only if it matches, within its own rounding, a cell of the result table, a column total, a cell's share of its column, or the row count. Years, dates and the question's own numbers are skipped. When the model's words fail, it gets one retry with the wrong numbers listed; then the answer becomes a plain sentence built by code from the table. That makes v2's "the model never invents a number" a checked claim, not a promise. On 40 test texts (`tests/fixtures/answers.jsonl`), it accepts all 20 good ones and none of the 20 bad ones.

**3. Every answer gets a grade.** `kuberis/check/grade.py`:
- **Exact:** confirmed measures only, no rows left out, every number matches.
- **With assumptions:** a choice was made that you should see, such as "'Line Total' is treated as sales". It is listed with the answer.
- **Partial:** more than 5% of the rows the answer needed had an empty or unreadable value; the answer says how many were left out.
- **Refused:** the question can't be expressed as a plan, or a check failed twice. Three example questions it can answer are offered instead.

**4. The plan in plain words.** `kuberis/explain.py` writes each plan as a sentence ("Total revenue, by Region, where Month is Mar, highest first, first row only.") for the "How I got this" panel in Set 8. With a key, the model writes the answer from the question, those words and the result table only.

**5. One pipeline.** `kuberis/pipeline.py` runs plan, check, compile, run, explain, check numbers, grade, and returns everything the API in Set 7 will send.

On dev with no key (v2-rules): 57 of 72 right, 1 wrong answer in 58, and every number in all 58 answers matched its table. The model runs need your key.

How to check: `pytest tests/test_check.py` (9 tests).

## Set 7: API v2 and sessions

**1. New routes for the v2 page.** `kuberis/api/routes.py` adds, under `/api/v2`:
- `POST /sessions`: upload a file. You get a session id, the load report (what each column was read as) and the drafted metrics layer. `POST /sessions/sample` does the same with the sample file.
- `GET /sessions/{id}`: the file name, row count, columns, whether the metrics layer is confirmed, and when the session expires.
- `GET` and `PUT /sessions/{id}/metrics`: read the metrics layer, or confirm or edit it. The page never sends SQL: if a measure keeps its name, column and calculation, it keeps the expression Kuberis wrote; otherwise Kuberis writes a new one from the column and calculation. A column that isn't in the file is refused (422).
- `POST /sessions/{id}/ask`: the answer, its grade, assumptions, the plan in plain words, the SQL, rows used, the result table, a chart spec (bar or line, picked by rule), tokens and time taken. A refusal comes with three example questions.

The v1 routes stay until Set 8 moves the page over.

**2. Sessions survive a restart.** `kuberis/api/sessions.py` saves each upload as Parquet plus `metrics.yaml`, `profile.json` and `meta.json` in its own folder, `DATA_DIR/<random id>/`. The file name the browser sends is never used as a path. After a restart, a session is rebuilt from its folder the first time it's used, with the same column types. A session unused for 24 hours is deleted (checked at startup and at most once an hour after that). If the files are gone, for example because Render wiped its disk on spin-down, the API answers 409 `{"code": "session_expired"}`, so the Set 8 page can quietly send its own copy of the file again.

**3. Limits.** 30 questions and 10 uploads a minute per visitor address, then 429. The upload size limit (20 MB) covers the new upload route too. Other websites can call the API only if they're listed in `ALLOWED_ORIGINS`; before, any site could.

**4. Data rows stay private by default.** The model sees the metrics layer and the column profile, not rows. With `SEND_SAMPLE_ROWS=true`, or a question sent with `"send_sample_rows": true`, the planner also gets 5 rows. With no key, nothing goes to any model.

How to check: `pytest tests/test_api_v2.py` (11 tests).

## Set 8: the new page

**1. The page now uses v2.** `static/app.js` talks only to `/api/v2`. The v1 routes (`/api/upload`, `/api/sample`, `/api/ask`) are removed from `main.py`; the v1 code in `analyzer.py` and `data_loader.py` stays only so the evaluation can still score v1 as the baseline. The Set 0 upload tests now run against the v2 upload route.

**2. You check the columns first.** After an upload, the page shows what Kuberis decided: the measures (what gets added up or averaged, and how), the groupings, the date column, the assumptions and how each column was read. You can untick a wrong measure or grouping, add other words people use for a measure ("takings" for revenue) and pick the date column, then press Confirm. The page sends no SQL; the server writes it.

**3. Each answer shows how much to trust it.** A grade badge (Exact, With assumptions, Partial, Refused), the answer, the assumptions it rests on, and a "How I got this" section with the plan in plain words, the SQL, how many rows were used, whether rules or the AI planned it, and the result table. A refused question shows why and offers three questions it can answer, as buttons.

**4. One chart per answer.** A bar or line chart when the answer is a list (by region, by month). Chart.js 4.6.3 is copied into `static/vendor/`, checked against npm's published hash, so the page loads no script from another site.

**5. No re-upload after Render sleeps.** The browser keeps a copy of your file. If the server says the session is gone, the page sends the copy again, puts back your confirmed columns and asks your question again, without you noticing.

**6. A switch for sample rows.** "Send 5 sample rows to the AI to improve answers" is off by default, and the page remembers your choice.

**7. Safe by construction.** Every piece of text from the server is put on the page as plain text, never as HTML, so a cell like `<img onerror=...>` in your file can't run code. A test fails if `app.js` ever assigns to `innerHTML`.

How to check: `pytest tests/test_static.py tests/test_upload.py` (6 and 8 tests), then the browser checklist in the pull request.

## Eval runs that carry over to the next day

Groq's free tier allows a limited number of requests a day, so one run can't finish all the questions.

**1. You can carry on where you stopped.**
- Before: every run started from the first question and wrote the result file only at the end.
- Now: the file is written after each question, and `--resume` keeps every finished question and asks only the ones still waiting: those that hit the rate limit and those not reached yet.

**2. A rate limit ends the run.** At the first "too many requests" error (HTTP 429) the run stops, saves, and says how many questions are still pending.

**3. Errors are scored differently.**
- A rate-limit error is "pending". It is not right, wrong or refused, and no score includes it. The run is marked "incomplete" while anything is pending.
- A bad request from the model (HTTP 400), or a tool call that can't be read, is "wrong", even on a question that should have been refused. Before, it counted as a refusal, which could earn credit.
- Other errors (for example a network failure) still count as a refusal, and `--resume` does not retry them.

**Commands.** Run these on your own laptop, with your Groq key for the first one:

```
python -m eval.run --system v2-llm --split dev --resume
python -m eval.run --system v2-llm --split dev --rescore
```

`--rescore` only reads the saved file and prints the scores. It calls no model and needs no key.

**Take care:** running without `--resume` starts over and replaces the saved file from the first question on.

How to check: `pytest tests/test_eval_resume.py` (7 tests, with a fake model).
