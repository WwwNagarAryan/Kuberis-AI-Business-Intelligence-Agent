"""Run a system on a question split and score it.

  python -m eval.run --system v1 --split dev
  python -m eval.run --system v2-llm --split dev --resume    (carry on after a rate limit)
  python -m eval.run --system v2-llm --split dev --rescore   (score the saved file, no model calls)

Writes eval/results/<system>_<split>.json with per-question outcomes and latency.
The held-out split is locked until the final run (Set 9): it only runs with
--final-heldout-run, after its SHA-256 is checked against eval/TARGETS.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from eval.common import EVAL_DIR, QUESTIONS_DIR, RESULTS_DIR, read_jsonl  # noqa: E402
from eval.score import PENDING, final_outcome, outcome, rate, summarize  # noqa: E402
from eval.systems import NOT_BUILT, SYSTEMS  # noqa: E402


def heldout_hash_ok() -> bool:
    with open(os.path.join(QUESTIONS_DIR, "heldout.jsonl"), "rb") as f:
        actual = hashlib.sha256(f.read()).hexdigest()
    with open(os.path.join(EVAL_DIR, "TARGETS.md"), encoding="utf-8") as f:
        recorded = re.search(r"SHA-256 of heldout\.jsonl:\s*`([0-9a-f]{64})`", f.read())
    return bool(recorded) and recorded.group(1) == actual


def build_report(system: str, records: list[dict], total: int) -> dict:
    """Score the records. Questions with no record yet count as pending."""
    scored = [r for r in records if r["outcome"] != PENDING]
    summary = summarize([r["outcome"] for r in scored], [r["answerable"] for r in scored])
    summary["pending"] = total - len(scored)
    summary["incomplete"] = summary["pending"] > 0
    lat_sorted = sorted(r["latency_ms"] for r in scored)
    summary["latency_ms"] = {
        "p50": round(statistics.median(lat_sorted), 3),
        "p95": round(lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))], 3),
    } if lat_sorted else {"p50": None, "p95": None}
    checked = [r["numbers_ok"] for r in scored if "numbers_ok" in r and r["outcome"] != "correct_refusal"]
    if checked:
        summary["number_match_rate"] = rate(sum(checked), len(checked))
    tokens_in = sum(r.get("tokens_in") or 0 for r in scored)
    tokens_out = sum(r.get("tokens_out") or 0 for r in scored)
    if tokens_in or tokens_out:
        summary["tokens"] = {"prompt": tokens_in, "output": tokens_out,
                             "prompt_per_question": round(tokens_in / len(scored), 1),
                             "output_per_question": round(tokens_out / len(scored), 1)}
    return {"system": system, "n": total, "summary": summary, "questions": records}


def rescored(records: list[dict]) -> list[dict]:
    return [{**r, "outcome": final_outcome(r)} for r in records]


def ask(fn, q: dict) -> dict:
    start = time.perf_counter()
    meta: dict = {}
    try:
        prediction = fn(q["question"], q["dataset"])
        if isinstance(prediction, tuple):
            prediction, meta = prediction
        error = None
    except Exception as exc:  # noqa: BLE001 - recorded; final_outcome decides how it scores
        prediction, error = None, f"{type(exc).__name__}: {exc}"
    record = {
        "id": q["id"], "dataset": q["dataset"], "kind": q["kind"], "answerable": q["answerable"],
        "outcome": outcome(q, prediction), "prediction": prediction, "error": error,
        "latency_ms": round((time.perf_counter() - start) * 1000, 3), **meta,
    }
    record["outcome"] = final_outcome(record)
    return record


def run(system: str, questions: list[dict], previous: list[dict] = (), save=None) -> dict:
    """Ask every question that has no final outcome in `previous`.

    `save` is called with the report so far after each question. The first
    rate limit ends the run: what's left stays pending.
    """
    fn = SYSTEMS[system]
    records = {r["id"]: r for r in rescored(previous)}

    def report() -> dict:
        return build_report(system, [records[q["id"]] for q in questions if q["id"] in records], len(questions))

    for q in questions:
        if q["id"] in records and records[q["id"]]["outcome"] != PENDING:
            continue
        records[q["id"]] = ask(fn, q)
        if save:
            save(report())
        if records[q["id"]]["outcome"] == PENDING:
            break
    return report()


def load_report(path: str, system: str, split: str) -> dict:
    with open(path, encoding="utf-8") as f:
        report = json.load(f)
    if (report.get("system"), report.get("split")) != (system, split):
        raise ValueError(f"{path} is not a {system} {split} result file")
    return report


def write_report(path: str, report: dict) -> None:
    """Write to a temporary file, then swap it in, so a stop can't leave half a file."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(path + ".tmp", path)


def print_report(report: dict) -> None:
    s, c = report["summary"], report["summary"]["counts"]
    print(f"{report['system']} on {report['split']} ({report['n']} questions)"
          + (" - incomplete" if s["incomplete"] else ""))
    print(f"  Right {c['correct'] + c['correct_refusal']}, wrong {c['wrong']}, refused {c['refused']}, "
          f"pending {s['pending']}, out of {report['n']}")
    print(f"  Execution accuracy: {fmt(s['execution_accuracy'])}")
    print(f"  Wrong-answer rate:  {fmt(s['wrong_answer_rate'])}")
    print(f"  Refusal recall:     {fmt(s['refusal_recall'])}")
    print(f"  Refusal precision:  {fmt(s['refusal_precision'])}")
    print(f"  Counts: {c}")
    print(f"  Latency p50 {s['latency_ms']['p50']} ms, p95 {s['latency_ms']['p95']} ms")
    if "number_match_rate" in s:
        print(f"  Number-match rate:  {fmt(s['number_match_rate'])}")
    if "tokens" in s:
        t = s["tokens"]
        print(f"  Tokens: {t['prompt']} prompt, {t['output']} output "
              f"({t['prompt_per_question']} / {t['output_per_question']} per question)")


def fmt(metric: dict) -> str:
    if metric["rate"] is None:
        return f"n/a (n={metric['n']})"
    lo, hi = metric["ci95"]
    return f"{metric['rate']:.1%} ({metric['k']}/{metric['n']}, 95% CI {lo:.1%} to {hi:.1%})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--system", required=True, choices=sorted(list(SYSTEMS) + list(NOT_BUILT)))
    parser.add_argument("--split", required=True, choices=["dev", "heldout"])
    parser.add_argument("--final-heldout-run", action="store_true",
                        help="Required to run the held-out split (Set 9 only).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true",
                      help="Keep finished questions from the result file and run only the rest.")
    mode.add_argument("--rescore", action="store_true", help="Score the result file again without running anything.")
    parser.add_argument("--out", help="Result file (default eval/results/<system>_<split>.json)")
    args = parser.parse_args(argv)

    if args.system in NOT_BUILT:  # nothing is left unbuilt after Set 5
        parser.error(f"{args.system} is not built yet (it arrives in {NOT_BUILT[args.system]}).")
    if args.system.startswith("v2-llm") and not args.rescore and not os.environ.get("GROQ_API_KEY"):
        parser.error("v2-llm calls Groq: set GROQ_API_KEY first (run it on your own machine).")
    if args.split == "heldout":
        if not args.final_heldout_run:
            parser.error("the held-out split is locked; it runs once, in Set 9, with --final-heldout-run.")
        if not heldout_hash_ok():
            parser.error("heldout.jsonl does not match the SHA-256 in eval/TARGETS.md. Stop and check.")

    out = args.out or os.path.join(RESULTS_DIR, f"{args.system}_{args.split}.json")
    if args.rescore:  # read-only: the saved file is left as it is
        saved = load_report(out, args.system, args.split)
        report = build_report(args.system, rescored(saved["questions"]), saved["n"])
        report["split"] = args.split
        print_report(report)
        return 0

    questions = read_jsonl(os.path.join(QUESTIONS_DIR, f"{args.split}.jsonl"))
    previous = []
    if args.resume and os.path.exists(out):
        previous = load_report(out, args.system, args.split)["questions"]

    def save(report: dict) -> None:
        report["split"] = args.split
        write_report(out, report)

    report = run(args.system, questions, previous, save)
    save(report)
    print_report(report)
    print(f"  Wrote {os.path.relpath(out, ROOT)}")
    if report["summary"]["pending"]:
        print(f"  {report['summary']['pending']} questions still pending. "
              "Run the same command with --resume when the rate limit resets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
