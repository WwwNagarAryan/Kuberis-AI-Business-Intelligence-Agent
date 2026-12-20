---
title: "Kuberis v2 spec"
tags: [kuberis, spec, factory, build-sets]
last_updated: 2026-12-20
applies_to: [kuberis]
source: Claude Doc "Kuberis v2 spec" (Dec 20 2026), audit run on Claude's cloud computer
---
# Kuberis v2 spec

Dec 20, 2026 · @cole

Kuberis v2 turns the app from a keyword router into an analyst that shows its work: every answer comes from a checked query plan, carries a grade, and is measured on a locked question set. Built in 10 Claude Code sets, Set 0 first, because the live app has an upload bug that lets anyone write files on the server.

**Labels:** Verified = shown by running code on Dec 20. Likely = from reading the code. Uncertain = could not check. Repo checked: `WwwNagarAryan/Kuberis-AI-Business-Intelligence-Agent`, last commit Nov 23 2026. Nothing in any repo was changed.

**Top 3 changes v2 makes**

1. **Plan, then compile, then check.** The model no longer picks from 9 keyword routes. It writes a small structured query plan (metric, group by, filters, time range), Kuberis turns that plan into SQL itself and runs it on a locked-down DuckDB. On the bundled sample, v1 answered only 2 of 16 test questions correctly and gave the wrong number for 8 (Verified).
2. **A metrics layer you confirm.** On upload, Kuberis drafts a short `metrics.yaml` (what revenue, profit, region and date mean in this file) and you confirm it. This replaces substring matching, which today reads “Statement Date” and “Electricity Cost” as region columns (Verified). A 2026 study found a 4 KB metrics document lifted accuracy by 17 to 23 points across three frontier models.
3. **Answers that prove themselves.** Every number in the model’s written answer must match the result table, each answer gets a grade (Exact, With assumptions, Partial, or Refused), and a “How I got this” panel shows the plan, the SQL and the rows used. A locked question set measures accuracy, wrong-answer rate, refusals, latency and tokens against v1.

## Audit of the current repo, Dec 20

The core idea is sound (Pandas calculates, the model explains), but the question router answers the wrong question most of the time and the upload route has a security hole. Run on Claude’s cloud computer with no API key: Python 3.13, FastAPI 0.168, pandas 3.1, langchain-groq 1.2. The app is 6 Python files (666 lines) plus a 784-line HTML/CSS/JS frontend; the model is `openai/gpt-oss-120b` on Groq (sanctuary’s note says Llama 3.3 70B, which is out of date).

### Most serious findings

| # | Finding | What I saw | Label |
| --- | --- | --- | --- |
| 1 | Upload writes files anywhere on the server | `/api/upload` saves the file under the name the browser sends. Uploading `../PWNED.csv` wrote outside `uploads/`; `/tmp/kuberis_abs.csv` wrote to `/tmp`. The saved copy is never used. On the live app this lets anyone overwrite files such as `static/index.html` until the next restart. Tested on a local copy only; I did not touch the live app. | Verified |
| 2 | Wrong number, said with confidence | 16 questions on the bundled sample: 2 right, 8 answered with a number for a different question, 6 refused. “Which region has the lowest revenue?”, “revenue by month”, “revenue for the North region” and “is revenue going up?” all return the grand total 2,915,833.40. “Highest revenue in March” returns the all-year winner. The model is then asked to explain that number as the answer. | Verified |
| 3 | Column matching by substring | “Statement Date” and “Electricity Cost” are read as region columns (they contain “state” and “city”), “Sales Rep” as sales, “Customer Cost” as customer, and “Profit Margin %” is summed as profit. | Verified |
| 4 | Silent zeros and wrong averages | Money stored as text (“$1,200”) gives no metrics and no warning. Average order value is the mean per row, not per order: 20 instead of 30 on a 3-row test with a repeated order id. | Verified |
| 5 | “Zero-hallucination” claim is not enforced | The model writes the answer text, and nothing checks that numbers in that text match the Pandas result. | Likely |
| 6 | No key, no answer, even for computed numbers | With no key, `/api/ask` returns 503 for “total revenue?” although Pandas had already computed it. | Verified |

### Smaller findings

- No tests, no CI, unpinned dependencies (the README’s own roadmap lists pinning).
- README says MIT, but there is no LICENSE file. `__pycache__/` is committed.
- No upload size limit; `.xls` fails (needs `xlrd`, not installed); a Latin-1 CSV fails with a raw UTF-8 error.
- CORS allows every origin; sessions live in an unbounded in-memory dict and reset on every Render spin-down (Render’s free tier sleeps after 15 minutes idle).
- Five sample rows of every upload are sent to Groq, and the UI does not say so.
- `@app.on_event("startup")` is deprecated in current FastAPI.
- README links use the old username `WnagarAryan`. (Uncertain whether GitHub still redirects them.)
- The older repo `AI-Business-Intelligence-Agent` (Streamlit version) has a committed `.env`. It holds a placeholder, not a real key (Verified), but it should still be deleted.

### What already works

- Sample loads in 0.01 s with no key, and the Pandas-only summary takes over when the model fails (Verified).
- The frontend puts every model and data string through `textContent` or `escapeHtml`, so a prompt-injected answer cannot run script in the page (Likely, from reading `static/app.js`).
- Retry with backoff on malformed structured output, and readable 503s instead of bare 500s.

### Could not check

- The live site: my cloud computer cannot reach onrender.com.
- Answer quality with the model, since that needs your Groq key.

## What v2 is: design and why

v2 keeps v1’s rule (the model never invents a number) and adds the missing half: the model must also pick the right calculation, and Kuberis checks that it did. The pipeline is profile, metrics layer, plan, compile, run, check, explain, grade.

Every answer passes two checks before it is shown (diagram in the Claude Doc):

```
Once per file:  Upload file -> Typed load into DuckDB -> Profile -> Metrics layer (you confirm)
Each question:  Question -> Planner (query plan, no SQL) -> Check 1: plan (fails twice: Refused) -> Compile and run (locked DuckDB)
                -> Result table -> Explain (model writes text) -> Check 2: numbers (fails twice: table only) -> Answer + grade + How I got this
```

The metrics layer is built once per file and feeds every plan; a plan or an answer that fails its check twice is refused or shown as the bare table.

### The parts

1. **Typed load into DuckDB.** The upload becomes a DuckDB table with real types: “$1,200” becomes 1200, “15%” becomes 0.15, dates are parsed, encodings are sniffed. A profile records each column’s type, nulls, distinct count and min/max. DuckDB is free, runs in-process, and is built for exactly this kind of group-by query.
2. **Metrics layer (`metrics.yaml`).** Drafted from the profile using whole-word matching plus the model, then shown to you to confirm or edit. It names the measures (revenue = `SUM(Revenue)`), the dimensions (Region, Category), the time column and the grain (one row = one order line). Every later step reads only this file and the profile, never raw column guesses.
3. **Planner.** The model returns a `QueryPlan`, a small JSON object, never SQL or Python. Questions it can’t express return `{"answerable": false, "reason": ...}` instead of a guess. With no key, a rule planner (v1’s router, fixed) fills the same plan shape, so the app still works offline.
4. **Compiler and locked runner.** Kuberis turns the plan into SQL with `sqlglot`, checks every column and measure against the metrics layer, and runs it on a DuckDB connection with external access off, config locked, and memory, thread and time limits. Free-form model SQL stays in the Later list: PandasAI shipped exactly that pattern and got CVE-2024-12366 (prompt injection to code execution).
5. **Checker.** Before any text is written: the plan matches the question’s filters (a month named in the question must appear as a filter), row counts are sane, and nulls dropped are counted. After the text is written: every number in the answer must match a value in the result table, after rounding. A mismatch gets one retry, then the answer falls back to the table alone.
6. **Grade and “How I got this”.** Each answer carries a grade (table below), the plan in plain words, the SQL, and how many rows it used. This is the same idea as Synarq’s evidence grades, applied to BI.
7. **Sessions that survive a restart.** The server stores each table as Parquet with a 24-hour expiry. On Render’s free tier the disk is wiped on spin-down, so the browser also keeps the uploaded file (IndexedDB) and quietly re-sends it when the server says the session is gone. No paid database needed.
8. **Privacy by default.** Only the profile and the metrics layer go to the model, not raw rows. Sending sample rows becomes an opt-in switch that the UI explains.

### Example plan

The question “Which region had the highest revenue in March 2023?” becomes:

```json
{"answerable": true, "measure": "revenue", "group_by": ["Region"],
 "filters": [{"column": "Date", "op": "between", "value": ["2023-03-01", "2023-03-31"]}],
 "order": "desc", "limit": 1, "chart": "bar"}
```

v1 ignored “March” and returned the all-year winner. In v2 the checker sees “March” in the question and refuses a plan without a date filter.

### Answer grades

| Grade | When | What the user sees |
| --- | --- | --- |
| Exact | Plan uses only confirmed measures, no rows dropped, numbers in text match | The answer, with a green badge |
| With assumptions | A choice was made, such as treating each row as one order, or picking the only date column | The answer plus the assumptions, each one line |
| Partial | More than 5% of the rows needed were null or failed to parse | The answer plus how many rows were left out |
| Refused | Not expressible as a plan, or the checker failed twice | What it can answer instead, with three example questions |

### Why not the obvious alternatives

- **Let the model write SQL directly.** Top systems reach 83.6% execution accuracy on BIRD (human: 93.0%), but those use heavy multi-step pipelines. A plan with a fixed shape is easier to check and can’t drop a table. A free-SQL mode can come later, behind the same checker.
- **Let the model write Pandas code.** It needs a real sandbox (separate process, no network, resource limits), which is what took two PRs to get right in your Coding Assistant.
- **Bigger keyword lists.** That is what v1 is, and the 16-question test shows where it ends.

## Evaluation plan and pre-registered targets

v2’s numbers come from a locked question set scored by running code, with v1 as the baseline, the same bar as tonight’s six repos. Targets are written down in Set 1, before any v2 code, so they can’t drift to fit the results.

### The question set

- **Datasets:** the 6 synthetic datasets you already have, plus the bundled `filtered_sales.csv`, plus one public table chosen in Set 1 (for example a public retail sales CSV) so it isn’t all made by us.
- **Size:** about 150 questions, each with a gold SQL query whose result is the right answer. About 20% are unanswerable on purpose (a column the data doesn’t have), so refusals get tested.
- **Kinds:** totals, group-by and top-N, filters, time ranges and trends, ratios, “lowest” and “compare”, plus trap questions (“profit” when only revenue exists).
- **Split:** 60% dev, 40% held-out. The held-out file is hashed in Set 1 and only scored at the end (Set 9). The 16-question probe from this audit goes in as a free regression test.

### What gets measured

| Metric | How it’s scored |
| --- | --- |
| Execution accuracy | Result table matches gold (same rows, numbers within 0.5%), on answerable questions |
| Wrong-answer rate | Answers given (not refused) that are wrong, over all answers given. The number that matters most for a BI tool |
| Refusal precision and recall | On the unanswerable 20% |
| Number-match rate | Share of written answers whose every number is in the result table |
| Latency | p50 and p95 per question, end to end |
| Tokens and cost | Prompt and output tokens per question; cost from a price table you fill in ($0 on Groq’s free tier) |

Every rate is reported with a 95% Wilson interval and its sample size. v1 against v2 on the same questions uses McNemar’s test, as in the Civic repo.

### Targets (write these into `eval/TARGETS.md` in Set 1)

- Wrong-answer rate on held-out, with `openai/gpt-oss-120b`: at most 5%, and below v1’s.
- Execution accuracy on answerable held-out questions: at least 80%.
- Refusal recall on unanswerable questions: at least 90%.
- Number-match rate: 100% of shown answers (enforced by the checker, so a miss is a bug).
- p95 latency under 6 s on Groq’s free tier.

These are targets, not results. If v2 misses one, the README says so with the real number.

### Context from public benchmarks

These set expectations; Kuberis won’t be run on them in v2. DABstep (Adyen and Hugging Face, 450+ tasks) found the best reasoning agents at about 16% on its hard tasks at launch. Spider 2.0 (632 enterprise tasks) and BIRD are SQL benchmarks; BIRD’s top is 83.62% (Dec 9 2026) against 92.96% for humans. The paired semantic-layer study (100 questions, Contoso retail) is the closest match to Kuberis: 45.5 to 50.5% without a metrics document, 67.7 to 68.7% with one.

## MVP cut line and Later list

The MVP is Sets 0 to 9: a single-file, single-question analyst that plans, checks, grades and is measured. Set 0 is small and should ship first on its own, because it closes the live upload hole.

**In the MVP:** typed DuckDB load, metrics layer with your confirm step, structured planner with refusals, compiler and locked runner, number checker and grades, “How I got this” panel, one simple chart per answer (bar or line picked by rule from the plan), sessions that survive restarts, the locked evaluation and an honest README.

**Later (not in any MVP set):**

- Follow-up questions that edit the last plan (“and for March?”)
- Free-form SQL mode for power users, behind the same checker and runner
- Joining two uploaded files
- PDF or Word export of a Q&A session
- Forecasts and anomaly flags on time series
- Running a second model (Llama 3.3 70B on Groq) on the held-out set and comparing
- Exposing Kuberis as an MCP server so Claude can query a dataset through it
- Routing model calls through your llm-gateway instead of calling Groq directly
- Running Kuberis on BIRD Mini-Dev or DABstep for an outside number
- Updating the LaTeX paper with v2 results (after Set 9, from its result files)
- Accounts or multi-user sessions

## Build sets

Ten sets, each one issue, one branch `set-N-<name>`, one PR with “Closes #N”, then stop for your review, as in sanctuary’s factory rules. Run `/clear` between sets. Before Set 0, put this spec in the repo as `docs/SPEC_V2.md`: once the sanctuary PR is merged it is at `~/sanctuary/docs/kuberis/kuberis-v2-spec.md`.

| Set | Name | Recommended | Needs your Groq key |
| --- | --- | --- | --- |
| 0 | Close the upload hole, repo setup | Opus high | No |
| 1 | Question set, scorer, v1 baseline, targets | Opus high | No |
| 2 | Typed loader and profile | Opus high | No |
| 3 | Metrics layer | Opus high | Optional |
| 4 | Query plan, compiler, locked runner | Opus high | No |
| 5 | Planner (model and rules) | Opus medium | Yes, about 90 calls |
| 6 | Checker and grades | Opus high | Yes, about 90 calls |
| 7 | API v2 and sessions | Sonnet medium | No |
| 8 | Frontend v2 | Sonnet medium | No |
| 9 | Held-out run, README, CHANGES\_EXPLAINED | Opus medium | Yes, about 150 calls |

### Set 0: Close the upload hole, repo setup

- **Scope:** stop writing uploads to disk (the saved copy is never used), cap uploads at 20 MB, swap `on_event` for a lifespan handler, add LICENSE (MIT), `.env.example`, `.gitignore` for `__pycache__/`, `uploads/`, `.env`, remove the committed `__pycache__/`, pin dependencies, add `CLAUDE.md`, `LESSONS.md` and `docs/SPEC_V2.md`, and add the first tests.
- **Files:** `main.py`, `config.py`, `requirements.txt`, `LICENSE`, `.env.example`, `.gitignore`, `CLAUDE.md`, `LESSONS.md`, `docs/SPEC_V2.md`, `tests/test_upload.py`.
- **Done when:** `pytest` passes; uploading a file named `../x.csv` or `/tmp/x.csv` creates no file anywhere; a 21 MB upload returns 413; `uvicorn main:app` starts and the sample loads with no key.
- **Tests:** at most 8.
- **Recommended: Opus at high because it’s a security fix on a public, live app.**
- **After merge (yours):** Render redeploys from main. Separately, the old repo `AI-Business-Intelligence-Agent` still has a committed `.env` (a placeholder); archiving that repo is your call.

```
Set 0 of Kuberis v2. Read CLAUDE.md if present, then only the files named here.
First: git tag v1-final on main, then gh issue create "Set 0: Close the upload hole, repo setup" with the Done-when line below, then work on branch set-0-upload-hole.

1. Copy ~/sanctuary/docs/kuberis/kuberis-v2-spec.md to docs/SPEC_V2.md. Read only its "Set 0" part.
2. main.py /api/upload: never write the upload to disk; keep the bytes in memory only. Reject uploads over MAX_UPLOAD_MB (config.py, default 20) with HTTP 413, checking size while reading, not after.
3. Replace @app.on_event("startup") with a lifespan handler.
4. Add LICENSE (MIT, "Aryan Nagar", 2026), .env.example (GROQ_API_KEY=), and .gitignore lines for __pycache__/, uploads/, .env, .venv/. git rm -r --cached __pycache__.
5. Pin requirements.txt to the exact versions in a fresh venv that runs the app (pip freeze, top-level packages only). Add pytest and httpx to requirements-dev.txt.
6. Add CLAUDE.md with these rules: spec first with a Done-when line; build before tests; max 20 tests per set; read only the files a task needs; stop after two failed tries and report; every correction becomes one line in LESSONS.md; exact numbers come from running code. Add an empty LESSONS.md.
7. tests/test_upload.py (max 8 tests): ../x.csv and /tmp/x.csv uploads write no file; 21 MB upload gets 413; sample loads with GROQ_API_KEY unset and ai_available is false; /api/ask on an unknown session gets 404.

Done when: pytest passes; no upload writes a file; 21 MB gets 413; uvicorn main:app starts and the sample loads with no key.
Then gh pr create with "Closes #<issue>", what changed, how to check it, and the pytest output. Stop. Don't merge.
```

What this prompt does:

- Tags today’s code as `v1-final` so you can always go back.
- Stops the upload route from writing files, which closes the hole.
- Adds the missing licence, pins versions, and cleans up committed cache files.
- Adds the factory rules file and the first 8 tests, then opens a PR and stops.

### Set 1: Question set, scorer, v1 baseline, targets

- **Scope:** build the locked evaluation before any v2 code, score v1 on it, and write the targets down. Scoring compares result tables, not the model’s prose, so v1’s baseline needs no key.
- **Files:** `eval/datasets/`, `eval/questions/dev.jsonl`, `eval/questions/heldout.jsonl`, `eval/run.py`, `eval/score.py`, `eval/TARGETS.md`, `eval/results/v1_dev.json`, `tests/test_eval.py`.
- **Done when:** `python -m eval.run --system v1 --split dev` prints execution accuracy, wrong-answer rate and refusal recall with 95% Wilson intervals and writes `eval/results/v1_dev.json`; `TARGETS.md` holds the targets from this spec and the SHA-256 of `heldout.jsonl`; the 16 audit questions are a passing regression test that records v1’s 2 right, 8 wrong, 6 refused.
- **Tests:** at most 15.
- **Recommended: Opus at high because this is grading logic, and every later number depends on it.**
- **Your part:** send the six synthetic datasets if they’re not in the repo, and spot-check 20 gold answers.

```
Set 1 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Evaluation plan" and "Set 1" parts of docs/SPEC_V2.md.
gh issue create "Set 1: Question set, scorer, v1 baseline, targets" with the Done-when line; branch set-1-eval.

1. eval/datasets/: filtered_sales.csv plus my six synthetic datasets. If the six are not in the repo, stop and ask me for them; don't generate new ones. Propose one public sales table with its licence and ask before adding it.
2. Write about 150 questions in JSONL: {id, dataset, question, gold_sql, answerable, kind}. About 20% unanswerable on purpose. Kinds: total, group_top, filter, time_range, trend, ratio, lowest, compare, trap. Run every gold_sql on DuckDB and store its result next to it. Split 60/40 into dev.jsonl and heldout.jsonl with a fixed seed. Never read heldout.jsonl again after this set.
3. eval/score.py: a result matches gold if the same rows are present and every number is within 0.5% relative. Wrong-answer rate = wrong answers / answers given. Refusal recall on unanswerable questions. Wilson 95% intervals. McNemar exact test for two systems on the same questions.
4. eval/run.py --system v1|v2-rules|v2-llm --split dev|heldout: for v1, call detect_intent and execute_analysis directly (no model). Record latency per question. Write eval/results/<system>_<split>.json with per-question outcomes.
5. eval/TARGETS.md: copy the targets from the spec and add the sha256 of heldout.jsonl.
6. tests (max 15): scorer edge cases (row order, rounding, empty result, refusal), the Wilson and McNemar functions on known values, and the 16 audit questions from the spec as a regression test of v1's current behaviour.

Done when: the dev run prints the three metrics with intervals and writes eval/results/v1_dev.json; TARGETS.md has the hash; pytest passes.
PR with "Closes #<issue>", the printed v1 numbers, and a list of 20 random gold answers for me to spot-check. Stop.
```

What this prompt does:

- Builds the question set that every later number is measured on, and locks the held-out part.
- Scores today’s Kuberis on it for free, so v2 has an honest baseline.
- Writes your targets down before any v2 code exists.

### Set 2: Typed loader and profile

- **Scope:** load CSV and Excel into DuckDB with real types; build a profile per column. Start the `kuberis/` package; v1 routes keep working.
- **Files:** `kuberis/__init__.py`, `kuberis/data/loader.py`, `kuberis/data/profile.py`, `tests/fixtures/messy/`, `tests/test_loader.py`, `requirements.txt` (add `duckdb`, `xlrd`, `charset-normalizer`, pinned).
- **Done when:** every eval dataset and 12 messy fixtures load with the right types (money text, percents, three date formats, Latin-1, `.xls`, an all-null column, `inf`, `1e400`, thousands separators, a Revenue column with 3 bad cells); bad cells are counted, not silently dropped; `profile.json` is written per dataset; v1 tests still pass.
- **Tests:** at most 20.
- **Recommended: Opus at high because type parsing decides whether every number is right.**

```
Set 2 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Typed load" part and "Set 2" of docs/SPEC_V2.md.
gh issue create "Set 2: Typed loader and profile" with the Done-when line; branch set-2-loader.

1. kuberis/data/loader.py: load(file_bytes, filename) -> (duckdb connection, table name, LoadReport). Sniff encoding with charset-normalizer. Read CSV/XLSX/XLS. Convert text columns where at least 95% of non-null cells parse: money ($, ₹, commas), percent (15% -> 0.15), k/M suffix only when the whole column uses it, dates (ISO, DD-MM-YYYY, MM/DD/YYYY; when ambiguous, keep text and note it). inf, nan and overflow become NULL and are counted. LoadReport lists every conversion and how many cells failed.
2. kuberis/data/profile.py: per column type, null count, distinct count, min/max, top 10 values for text columns with up to 50 distinct values. Save as profile.json.
3. tests/fixtures/messy/: the 12 cases in the spec's Set 2, tiny files written by hand.
4. Tests (max 20): one per messy case plus: totals from the loader match v1 on filtered_sales.csv (Revenue sum 2,915,833.404).

Done when: all eval datasets and the 12 fixtures load with correct types, bad cells are counted, profile.json is written, and pytest passes including the old tests.
PR with "Closes #<issue>" and a table of each fixture's LoadReport. Stop.
```

What this prompt does:

- Reads messy files the way a person would: “$1,200” becomes a number, dates become dates.
- Counts every cell it couldn’t read instead of hiding it.
- Writes a short profile of each column that later steps use instead of guessing.

### Set 3: Metrics layer

- **Scope:** draft `metrics.yaml` from the profile, let the user confirm or edit it, and compute v1’s headline metrics from it.
- **Files:** `kuberis/semantic/model.py`, `kuberis/semantic/draft.py`, `kuberis/semantic/llm_draft.py`, `eval/datasets/expected_metrics.yaml`, `tests/test_semantic.py`.
- **Done when:** on every eval dataset the rule draft matches `expected_metrics.yaml`; the five collision columns from the audit (“Statement Date”, “Electricity Cost”, “Sales Rep”, “Customer Cost”, “Profit Margin %”) are not misread; headline totals computed from the layer equal v1’s on the sample; the model draft, when a key is set, is validated against the same schema and can only add, never override a confirmed field.
- **Tests:** at most 15.
- **Recommended: Opus at high because this file decides what every question means.**

```
Set 3 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Metrics layer" part and "Set 3" of docs/SPEC_V2.md.
gh issue create "Set 3: Metrics layer" with the Done-when line; branch set-3-metrics.

1. kuberis/semantic/model.py: Pydantic MetricsLayer {grain, time_column, measures: [{name, expr, column, agg, unit}], dimensions: [{name, column, values?}], assumptions: [str], confirmed: bool}. Load/save YAML.
2. kuberis/semantic/draft.py: draft from profile.json only. Split column names into words (snake, camel, spaces) and match whole words against a synonym list. Measures must be numeric; dimensions must be text or date with fewer than 1,000 distinct values. Columns with % or "margin" become ratio measures (AVG, never SUM). Record every guess in assumptions.
3. kuberis/semantic/llm_draft.py: optional; if GROQ_API_KEY is set, send only the profile and the rule draft, ask for additions, validate with the same model, and never change a confirmed field.
4. eval/datasets/expected_metrics.yaml: write the expected layer for each eval dataset and list it in the PR for me to check.
5. Tests (max 15): the five collision columns, ratio columns, a dataset with two date columns (pick one, record the assumption), and totals from the layer equal v1's on filtered_sales.csv.

Done when: rule drafts match expected_metrics.yaml on every eval dataset, the five collisions are handled, and pytest passes.
PR with "Closes #<issue>" and each dataset's drafted layer. Stop.
```

What this prompt does:

- Writes a short file per dataset saying what “revenue”, “region” and “date” mean, which you can check and edit.
- Matches whole words, so “Statement Date” is no longer a region.
- Treats percentages as averages, never sums.

## Sources

Pages opened on Dec 20 2026. The audit’s proof scripts are in the project files under `kuberis-audit/`.

- [Semantic Layers for Reliable LLM-Powered Data Analytics](https://arxiv.org/abs/2604.25149): paired study, 100 questions, three models, +17 to +23 points with a 4 KB metrics document
- [BIRD leaderboard](https://bird-bench.github.io): top 83.62% execution accuracy, human 92.96%
- [Spider 2.0](https://spider2-sql.github.io/): 632 enterprise text-to-SQL tasks
- [DABstep](https://huggingface.co/blog/dabstep): 450+ data analysis tasks, about 16% on hard tasks for the best agents at launch
- [DuckDB: Securing DuckDB](https://duckdb.org/docs/1.5/operations_manual/securing_duckdb/overview): the settings used in Set 4, and its warning that they don’t replace an OS sandbox
- [CERT VU#148244, PandasAI CVE-2024-12366](https://kb.cert.org/vuls/id/148244): prompt injection to code execution in an analyst tool
- [Render free tier](https://render.com/docs/free): spin-down after 15 minutes idle, ephemeral disk, free Postgres expires after 30 days
- [Groq models](https://console.groq.com/docs/models): `openai/gpt-oss-120b` and `llama-3.3-70b-versatile` both listed as production
- [GitHub deep check, Dec 18](https://claude.ai/artifact/Mpjra8jZ1WFLDGt9uJwKPd): the bar the six other repos were held to

### Set 4: Query plan, compiler, locked runner

- **Scope:** the `QueryPlan` schema, a compiler from plan to SQL, and a DuckDB runner that can’t touch anything but the session’s table.
- **Files:** `kuberis/plan/schema.py`, `kuberis/plan/compiler.py`, `kuberis/plan/runner.py`, `eval/questions/dev_plans.jsonl`, `tests/test_plan.py`.
- **Done when:** 30 hand-written plans for dev questions compile and match their gold results; plans naming an unknown column, measure or operator are rejected before SQL exists; after lock, `read_csv('/etc/passwd')`, `ATTACH`, `COPY` and `SET` all fail; a cross-join bomb is stopped by the 5 s timeout and the memory limit.
- **Tests:** at most 20.
- **Recommended: Opus at high because it’s the security boundary and the source of every number.**

```
Set 4 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Planner", "Compiler and locked runner", "Example plan" parts and "Set 4" of docs/SPEC_V2.md.
gh issue create "Set 4: Query plan, compiler, locked runner" with the Done-when line; branch set-4-plan.

1. kuberis/plan/schema.py: Pydantic QueryPlan {answerable, reason?, measure, group_by[], filters[{column, op in (=, !=, <, <=, >, >=, in, between), value}], time_grain? (day|week|month|quarter|year), order? (asc|desc), limit? (1-100), chart? (none|bar|line)}. Every name must exist in the MetricsLayer.
2. kuberis/plan/compiler.py: build SQL with sqlglot expressions (never string formatting of user values; values are bound parameters). Measures come from the layer's expr.
3. kuberis/plan/runner.py: one DuckDB connection per session. After loading the table: SET enable_external_access=false, autoload_known_extensions=false, autoinstall_known_extensions=false, allow_community_extensions=false, memory_limit='512MB', threads=2, max_temp_directory_size='0B', then lock_configuration=true. Run each query in a worker thread with a 5 s timeout that calls interrupt(). Return the result table plus rows scanned and nulls skipped in the measure column.
4. eval/questions/dev_plans.jsonl: hand-written plans for 30 dev questions (not held-out).
5. Tests (max 20): the 30 plans match gold; unknown names rejected; the four blocked statements fail after lock; the timeout; a filter value containing a quote is handled as data.

Done when: all of the above pass in pytest.
PR with "Closes #<issue>" and the list of DuckDB settings with what each one blocks. Stop.
```

What this prompt does:

- Defines the small form every question must be turned into.
- Turns that form into SQL in code we control, so the model never writes SQL.
- Locks DuckDB so a query can only read the uploaded table, with memory and time limits.

### Set 5: Planner (model and rules)

- **Scope:** turn a question into a `QueryPlan` with the model; rebuild v1’s router as a rule planner that emits the same plans, so the app works with no key.
- **Files:** `kuberis/plan/llm_planner.py`, `kuberis/plan/rule_planner.py`, `kuberis/prompts/planner.md`, `tests/test_planner.py`.
- **Done when:** `python -m eval.run --system v2-rules --split dev` and `--system v2-llm --split dev` both finish and write result files; the PR shows both next to v1’s dev numbers; the model receives only the profile and metrics layer, never rows (a test checks the request body).
- **Tests:** at most 12.
- **Recommended: Opus at medium because the pieces are specified and this set wires them together.**
- **Cost:** about 90 Groq calls on the free tier, run on your laptop.

```
Set 5 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Planner" part and "Set 5" of docs/SPEC_V2.md.
gh issue create "Set 5: Planner" with the Done-when line; branch set-5-planner.

1. kuberis/plan/llm_planner.py: Groq openai/gpt-oss-120b, temperature 0, structured output into QueryPlan. Input: the question, the MetricsLayer and profile.json (column names, types, top values). No data rows. If the plan fails validation, send the validation error back once; then return answerable=false. Log prompt and output tokens and latency.
2. kuberis/plan/rule_planner.py: v1's keyword routes, now emitting QueryPlans, plus: "lowest/least/worst" -> order asc; month names and years -> a date filter; any value from a dimension's top values found in the question -> an = filter. Anything else -> answerable=false.
3. kuberis/prompts/planner.md: the system prompt, with 6 worked examples taken only from dev questions.
4. Tests (max 12): rule planner on the 16 audit questions (the 8 wrong ones must now be right or refused); llm_planner with a mocked client: request contains no data rows, validation retry happens once.
5. Run both systems on dev and write the result files.

Done when: both dev runs complete and write result files, and pytest passes.
PR with "Closes #<issue>" and a table: v1, v2-rules, v2-llm on dev with intervals, plus tokens and p50/p95 latency. Stop. Don't touch heldout.jsonl.
```

What this prompt does:

- Lets the model fill in the small plan form, using only column names and stats, not your data.
- Keeps a no-key mode that is better than v1: it understands “lowest”, months and named regions.
- Measures both on the dev questions so you can see if the model is worth the calls.

### Set 6: Checker and grades

- **Scope:** check the plan against the question, check every number in the written answer against the result, and grade each answer.
- **Files:** `kuberis/check/plan_check.py`, `kuberis/check/number_check.py`, `kuberis/check/grade.py`, `kuberis/explain.py`, `tests/fixtures/answers.jsonl`, `tests/test_check.py`.
- **Done when:** the number checker accepts 0 of 20 bad answer texts and all 20 good ones in `answers.jsonl` (“2.9M”, “2,915,833”, “₹2.92 lakh” style variants included); on dev, v2-llm’s wrong-answer rate is reported with and without the checker; every answer has a grade and a plain-words plan.
- **Tests:** at most 15.
- **Recommended: Opus at high because this is grading logic and the core of the honesty claim.**
- **Cost:** about 90 Groq calls.

```
Set 6 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Checker", "Grade" and "Answer grades" parts and "Set 6" of docs/SPEC_V2.md.
gh issue create "Set 6: Checker and grades" with the Done-when line; branch set-6-checker.

1. kuberis/check/plan_check.py: before running, reject a plan if the question names a month, year or known dimension value that is not in its filters, or says lowest/least while order is desc (and the reverse). One re-plan with the reason, then refuse.
2. kuberis/explain.py: the model writes {answer, explanation, recommendation} from the question, the plan in plain words and the result table only.
3. kuberis/check/number_check.py: pull every number from the text (commas, k/M/B, lakh/crore, %, currency signs), and accept only if each matches a result cell or a sum/share of result cells within rounding. Years and the question's own numbers are ignored. One retry with the mismatches listed; then return the table with a one-line plain answer built by code.
4. kuberis/check/grade.py: Exact / With assumptions / Partial / Refused, using the rules in the spec's grade table. Partial when more than 5% of needed rows were null or failed to parse.
5. tests/fixtures/answers.jsonl: 20 good and 20 bad answer texts for results in the eval set. Tests (max 15) on these and on the plan checks.
6. Run v2-llm on dev with and without the checker.

Done when: 0 bad texts accepted, 20 good texts accepted, both dev runs written, pytest passes.
PR with "Closes #<issue>" and the with/without-checker table. Stop.
```

What this prompt does:

- Catches plans that ignore part of the question, like the month in “revenue in March”.
- Refuses any written answer whose numbers don’t match the result table.
- Gives every answer a grade so the user knows how much to trust it.

### Set 7: API v2 and sessions

- **Scope:** new `/api/v2` routes around the v2 pipeline, Parquet session store with 24-hour expiry, restore after restart, simple rate limit, CORS from an env setting. v1 routes stay until Set 8 switches the UI.
- **Files:** `kuberis/api/routes.py`, `kuberis/api/sessions.py`, `main.py`, `tests/test_api_v2.py`.
- **Done when:** after a server restart, a session still answers; with its Parquet file deleted the API returns 409 “session expired, resend file”; more than 30 asks a minute from one IP get 429; pytest passes.
- **Tests:** at most 12.
- **Recommended: Sonnet at medium because it’s routine API wiring with a clear spec.**

```
Set 7 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Sessions" and "Privacy" parts and "Set 7" of docs/SPEC_V2.md.
gh issue create "Set 7: API v2 and sessions" with the Done-when line; branch set-7-api.

1. Routes under /api/v2: POST /sessions (upload, returns session_id, LoadReport, draft metrics layer); GET and PUT /sessions/{id}/metrics (confirm or edit); POST /sessions/{id}/ask (returns answer, grade, assumptions, plan_words, sql, rows_used, result table, chart spec, tokens, latency_ms); GET /sessions/{id}.
2. kuberis/api/sessions.py: store table as Parquet plus metrics.yaml under DATA_DIR/<session_id>/; delete after 24 hours of no use (cleanup on startup and every hour). Restore on first use after a restart. Missing files -> 409 with {"code": "session_expired"}.
3. In-memory rate limit: 30 asks per minute per IP, 10 uploads per minute. CORS origins from ALLOWED_ORIGINS env.
4. Setting SEND_SAMPLE_ROWS=false by default; the planner and explainer never see rows unless it's true.
5. Tests (max 12): restart restore, 409 path, 429 path, metrics confirm, ask response fields.

Done when: all of the above pass in pytest.
PR with "Closes #<issue>" and an example ask response. Stop.
```

What this prompt does:

- Adds the new routes the v2 page will use.
- Saves each dataset on disk for a day so a restart doesn’t lose it.
- Adds basic limits so one visitor can’t use up your free Groq quota.

### Set 8: Frontend v2

- **Scope:** switch the page to `/api/v2`: metrics confirm screen, grade badge, “How I got this” panel, one chart per answer, auto-resend from the browser copy, the sample-rows switch. Keep the ledger look.
- **Files:** `static/index.html`, `static/app.js`, `static/style.css`, `static/vendor/chart.umd.min.js` (pinned, vendored), `tests/test_static.py`.
- **Done when:** the 8-step browser checklist in the PR passes (upload, confirm metrics, ask an Exact question, ask a Refused one, open “How I got this”, see a chart, restart the server and ask again with no re-upload, flip the sample-rows switch); a test fails if `app.js` assigns server data to `innerHTML`.
- **Tests:** at most 6.
- **Recommended: Sonnet at medium because it’s front-end work against a fixed API.**

```
Set 8 of Kuberis v2. Read CLAUDE.md, LESSONS.md and only the "Answer grades", "Grade and How I got this" parts and "Set 8" of docs/SPEC_V2.md. Read static/ and kuberis/api/routes.py only.
gh issue create "Set 8: Frontend v2" with the Done-when line; branch set-8-frontend.

1. Point the page at /api/v2. After upload, show the drafted metrics layer as a short editable list (measures, dimensions, time column, assumptions) with a Confirm button.
2. Each answer: grade badge, answer text, assumptions, and a collapsible "How I got this" with plan words, SQL and rows used. Refused answers show the reason and three example questions.
3. Chart: vendor Chart.js (pinned version, no CDN). Bar or line from the response's chart spec only.
4. Keep the uploaded file in IndexedDB; on 409 session_expired, resend it once and retry the question.
5. A clearly worded switch: "Send 5 sample rows to the AI to improve answers" (off by default).
6. Every server string goes through textContent or escapeHtml. tests/test_static.py fails if app.js puts a variable into innerHTML.
7. Remove v1 routes from main.py once the page no longer calls them.

Done when: the 8-step checklist passes in a browser and pytest passes.
PR with "Closes #<issue>", the checklist results and 3 screenshots. Stop.
```

What this prompt does:

- Shows you and recruiters exactly how each answer was worked out, with a trust badge.
- Adds simple charts and a screen to confirm what each column means.
- Brings a session back after Render wakes up, without asking the user to upload again.

### Set 9: Held-out run, README, CHANGES\_EXPLAINED

- **Scope:** the one held-out run, the honest write-up, and the v2.0 tag.
- **Files:** `eval/results/heldout_*.json`, `README.md`, `docs/CHANGES_EXPLAINED.md`, `tests/test_readme_numbers.py`.
- **Done when:** held-out results for v1, v2-rules and v2-llm are committed; `TARGETS.md` marks each target met or missed with the real number; a test fails if any number in the README results table differs from the JSON files; `docs/CHANGES_EXPLAINED.md` explains each change in plain words like your other six repos.
- **Tests:** at most 4.
- **Recommended: Opus at medium because it reviews finished work and the numbers are checked by a test.**
- **Cost:** about 150 Groq calls, on your laptop.

```
Set 9 of Kuberis v2. Read CLAUDE.md, LESSONS.md, eval/TARGETS.md and only the "Evaluation plan" part and "Set 9" of docs/SPEC_V2.md.
gh issue create "Set 9: Held-out run and write-up" with the Done-when line; branch set-9-heldout.

1. Check heldout.jsonl's sha256 matches TARGETS.md. If not, stop and tell me.
2. Run v1, v2-rules and v2-llm on heldout once each. Don't change any code between runs. Commit the result files.
3. McNemar v1 vs v2-llm and v2-rules vs v2-llm. Fill TARGETS.md with met/missed and the real numbers with intervals.
4. README: what Kuberis v2 does, the pipeline, a results table from the JSON files (with n and intervals), what it can't do, how to run it free with no key, and the live demo link. Fix old WnagarAryan links to WwwNagarAryan. No number that isn't in a result file.
5. docs/CHANGES_EXPLAINED.md: each v1 problem from the audit, what v2 does instead, and how to check it, in plain words.
6. tests/test_readme_numbers.py (max 4): README table numbers equal the JSON files.

Done when: results committed, TARGETS.md filled, README and CHANGES_EXPLAINED written, pytest passes.
PR with "Closes #<issue>" and the results table. Stop. After I merge, I tag v2.0.
```

What this prompt does:

- Runs the locked questions once and records the real result, good or bad.
- Writes the README from those result files only, with a test that keeps them in sync.
- Explains every change in plain words, as in your other six repos.
