"""Run a system on a question split and score it.

  python -m eval.run --system v1 --split dev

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
from eval.score import outcome, summarize  # noqa: E402
from eval.systems import NOT_BUILT, SYSTEMS  # noqa: E402


def heldout_hash_ok() -> bool:
    with open(os.path.join(QUESTIONS_DIR, "heldout.jsonl"), "rb") as f:
        actual = hashlib.sha256(f.read()).hexdigest()
    with open(os.path.join(EVAL_DIR, "TARGETS.md"), encoding="utf-8") as f:
        recorded = re.search(r"SHA-256 of heldout\.jsonl:\s*`([0-9a-f]{64})`", f.read())
    return bool(recorded) and recorded.group(1) == actual


def run(system: str, questions: list[dict]) -> dict:
    fn = SYSTEMS[system]
    per_question, latencies = [], []
    for q in questions:
        start = time.perf_counter()
        meta: dict = {}
        try:
            prediction = fn(q["question"], q["dataset"])
            if isinstance(prediction, tuple):
                prediction, meta = prediction
            error = None
        except Exception as exc:  # noqa: BLE001 - a crash counts as a refusal, and is recorded
            prediction, error = None, f"{type(exc).__name__}: {exc}"
        ms = (time.perf_counter() - start) * 1000
        latencies.append(ms)
        per_question.append({
            "id": q["id"], "dataset": q["dataset"], "kind": q["kind"], "answerable": q["answerable"],
            "outcome": outcome(q, prediction), "prediction": prediction, "error": error,
            "latency_ms": round(ms, 3), **meta,
        })
    summary = summarize([r["outcome"] for r in per_question], [q["answerable"] for q in questions])
    lat_sorted = sorted(latencies)
    summary["latency_ms"] = {
        "p50": round(statistics.median(lat_sorted), 3),
        "p95": round(lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))], 3),
    }
    checked = [r["numbers_ok"] for r in per_question if "numbers_ok" in r and r["outcome"] != "correct_refusal"]
    if checked:
        from eval.score import rate

        summary["number_match_rate"] = rate(sum(checked), len(checked))
    tokens_in = sum(r.get("tokens_in") or 0 for r in per_question)
    tokens_out = sum(r.get("tokens_out") or 0 for r in per_question)
    if tokens_in or tokens_out:
        summary["tokens"] = {"prompt": tokens_in, "output": tokens_out,
                             "prompt_per_question": round(tokens_in / len(questions), 1),
                             "output_per_question": round(tokens_out / len(questions), 1)}
    return {"system": system, "n": len(questions), "summary": summary, "questions": per_question}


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
    parser.add_argument("--out", help="Result file (default eval/results/<system>_<split>.json)")
    args = parser.parse_args(argv)

    if args.system in NOT_BUILT:  # nothing is left unbuilt after Set 5
        parser.error(f"{args.system} is not built yet (it arrives in {NOT_BUILT[args.system]}).")
    if args.system.startswith("v2-llm") and not os.environ.get("GROQ_API_KEY"):
        parser.error("v2-llm calls Groq: set GROQ_API_KEY first (run it on your own machine).")
    if args.split == "heldout":
        if not args.final_heldout_run:
            parser.error("the held-out split is locked; it runs once, in Set 9, with --final-heldout-run.")
        if not heldout_hash_ok():
            parser.error("heldout.jsonl does not match the SHA-256 in eval/TARGETS.md. Stop and check.")

    questions = read_jsonl(os.path.join(QUESTIONS_DIR, f"{args.split}.jsonl"))
    report = run(args.system, questions)
    report["split"] = args.split
    out = args.out or os.path.join(RESULTS_DIR, f"{args.system}_{args.split}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=1, sort_keys=True)
        f.write("\n")

    s = report["summary"]
    print(f"{args.system} on {args.split} ({report['n']} questions)")
    print(f"  Execution accuracy: {fmt(s['execution_accuracy'])}")
    print(f"  Wrong-answer rate:  {fmt(s['wrong_answer_rate'])}")
    print(f"  Refusal recall:     {fmt(s['refusal_recall'])}")
    print(f"  Refusal precision:  {fmt(s['refusal_precision'])}")
    print(f"  Counts: {s['counts']}")
    print(f"  Latency p50 {s['latency_ms']['p50']} ms, p95 {s['latency_ms']['p95']} ms")
    if "number_match_rate" in s:
        print(f"  Number-match rate:  {fmt(s['number_match_rate'])}")
    if "tokens" in s:
        t = s["tokens"]
        print(f"  Tokens: {t['prompt']} prompt, {t['output']} output "
              f"({t['prompt_per_question']} / {t['output_per_question']} per question)")
    print(f"  Wrote {os.path.relpath(out, ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
