"""Evaluate saved optimizer results on the held-out test split several times, to measure run-to-run noise.

Rollouts vary between runs even at temperature 0.001 (mostly on multi_turn_base), so a single test
run cannot separate two methods that differ by a few examples. This script reruns the test split
--repeats times for every saved method (see load_methods) and reports, per category, the mean and
sample standard deviation of accuracy plus a paired sign test against the no-prompt baseline.
No optimization is rerun. A method is a system prompt plus an optional AutoIndex representation
program; methods are grouped as "prompt" (prompt only) or "program" (changes tool schemas/results).

Every finished rollout is appended to output/eval/<model>/rollouts.jsonl, keyed by prompt (and
program), repeat and example; rerunning the same command skips saved work, so a dropped VPN loses
only rollouts in flight. Per-example scores stay in that file for paired tests and error analysis.

Run: .venv/bin/python -m scripts.evaluate_prompts --model GLM-5.3 --repeats 3
Writes output/eval/<model>/rollouts.jsonl, log.txt and report.json (report-<phase>.json with --phase).
--phase transfer / trained evaluate the other multi-turn categories; see scripts/full_dimensions.py.
"""

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client
from scripts.autoindex_optimize import IDENTITY_PROGRAM, compile_program
from scripts.gepa_optimize import (
    ALL_CATEGORIES, CATEGORIES, NEW_CATEGORIES, BFCLSystemPromptAdapter, _Tee, load_examples,
)

# Run folders of methods retrained on all five categories end in this, next to the original runs.
TRAINED_SUFFIX = "-all5"
PHASES = {"transfer": NEW_CATEGORIES, "trained": ALL_CATEGORIES}

USAGE_FIELDS = ("input_tokens", "output_tokens", "latency", "model_calls")


def _hash(text, program=None):
    # Prompt-only keys stay the prompt's hash, so rollouts saved before programs existed still count.
    key = text if program is None else f"{text}\0program\0{program}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def bfcl_prompt():
    """BFCL's own hand-written system prompt for prompt-mode models (classic style), minus its call-format
    and tool-list parts, which FC mode supplies natively. A baseline that optimizers should beat."""
    from bfcl_eval.constants.default_prompts import PROMPT_STYLE_TEMPLATES

    classic = PROMPT_STYLE_TEMPLATES["classic"]
    return f"{classic['persona']} {classic['task']}\n\n{classic['multiturn_behavior']}"


def load_methods(model, suffix=""):
    """Named (system prompt, program code or None) pairs to evaluate; a method with no saved report is skipped.
    With suffix (e.g. TRAINED_SUFFIX), reads each method's run folder with that suffix and adds no baselines."""
    out = PROJECT_ROOT / "output"
    methods = {} if suffix else {"none": ("", None), "bfcl": (bfcl_prompt(), None)}
    for method, path in (("gepa_inspired", out / f"{model}{suffix}" / "report.json"),
                         ("gepa_full", out / f"{model}-gepa{suffix}" / "report.json"),
                         # gpt-oss only: full GEPA with DeepSeek as the reflection model (its own reflection overfit)
                         ("gepa_full_reflect_deepseek", out / f"{model}-gepa-reflect-DeepSeek{suffix}" / "report.json"),
                         ("opro", out / "opro" / f"{model}{suffix}" / "report.json"),
                         ("two_stage", out / f"{model}-two-stage{suffix}" / "report.json"),
                         ("autoindex", out / f"{model}-autoindex{suffix}" / "report.json"),
                         ("autoindex_transfer", out / f"{model}-autoindex-transfer{suffix}" / "report.json"),
                         ("autoindex_on_two_stage", out / f"{model}-autoindex-layered{suffix}" / "report.json"),
                         ("autoindex_on_gepa", out / f"{model}-autoindex-on-gepa{suffix}" / "report.json"),
                         ("gepa_autoindex", out / f"{model}-gepa-autoindex{suffix}" / "report.json")):
        method += suffix.replace("-", "_")
        if not path.exists():
            print(f"No {method} report for {model} at {path}; skipping it.", flush=True)
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        if "best_system_prompt" in report:  # prompt optimizers and the joint GEPA + program search
            prompt = report["best_system_prompt"]
        else:  # autoindex_optimize.py: the prompt it kept fixed, if any
            seed = report.get("seed_prompt_from")
            prompt = json.loads((PROJECT_ROOT / seed).read_text(encoding="utf-8"))["best_system_prompt"] if seed else ""
        if "evaluated_program" in report:
            code = (PROJECT_ROOT / report["evaluated_program"]).read_text(encoding="utf-8")
        else:
            code = report.get("best_program_code")
        # A search that kept the identity program is the bare prompt; sharing its rollouts avoids rerunning it.
        methods[method] = (prompt or "", None if code is None or code.strip() == IDENTITY_PROGRAM.strip() else code)
    return methods


def sign_test(method_scores, baseline_scores):
    """Paired two-sided sign test over examples, each scored by its mean across repeats."""
    diffs = [m - b for m, b in zip(method_scores, baseline_scores) if m != b]
    wins, n = sum(d > 0 for d in diffs), len(diffs)
    p = min(1.0, 2 * sum(math.comb(n, k) for k in range(min(wins, n - wins) + 1)) / 2**n) if n else 1.0
    return {"wins": wins, "losses": n - wins, "p_value": p}


def summarize(rows, methods, repeats, categories=CATEGORIES):
    """Per method: accuracy per category in each repeat, mean and sample std across repeats,
    and a paired sign test against the "none" method on per-example mean scores."""
    by_key = {(r["prompt_hash"], r["repeat"], r["id"]): r for r in rows}

    def example_means(h, category):
        scores = {}
        for (ph, _, example_id), r in by_key.items():
            if ph == h and r["category"] == category:
                scores.setdefault(example_id, []).append(r["score"])
        return {example_id: statistics.fmean(s) for example_id, s in scores.items()}

    summary = {}
    for name, (text, program) in methods.items():
        h = _hash(text, program)
        per_category = {}
        for category in categories:
            runs = []
            for repeat in range(repeats):
                scores = [r["score"] for (ph, rep, _), r in by_key.items()
                          if ph == h and rep == repeat and r["category"] == category]
                if scores:
                    runs.append(sum(scores) / len(scores))
            # Rows saved before usage was recorded have no usage fields, so cost averages only newer rows.
            measured = [r for (ph, _, _), r in by_key.items()
                        if ph == h and r["category"] == category and "latency" in r]
            per_category[category] = {
                "mean": statistics.fmean(runs) if runs else None,
                "std": statistics.stdev(runs) if len(runs) > 1 else None,
                "runs": runs,
                "usage_per_example": {k: statistics.fmean(r[k] for r in measured) for k in USAGE_FIELDS}
                                     if measured else None,
                "usage_rollouts": len(measured),
            }
            if name != "none" and "none" in methods:
                mine, base = example_means(h, category), example_means(_hash(*methods["none"]), category)
                shared = sorted(set(mine) & set(base))
                per_category[category]["vs_none"] = sign_test([mine[i] for i in shared], [base[i] for i in shared])
        summary[name] = {"group": "prompt" if program is None else "program", "system_prompt": text,
                         "program": program, "test_accuracy": per_category}
    return summary


def evaluate(adapter, methods, test, repeats, rollouts_path, workers, traces_path=None):
    """Runs every (method, repeat, example) not yet in rollouts_path, appending each result as it finishes.
    With traces_path, each new rollout is also appended there with BFCL's error_type and its trace
    (inputs, model calls, checker feedback), so the main file stays small."""
    rows = []
    if rollouts_path.exists():
        for line in rollouts_path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:  # a line cut off by a crash mid-write
                continue
    done = {(r["prompt_hash"], r["repeat"], r["id"]) for r in rows}
    # Identical methods (e.g. an optimizer that kept the empty prompt) are run once and shared.
    pairs = list(dict.fromkeys(methods.values()))
    programs = {code: compile_program(code) for _, code in pairs if code is not None}
    jobs = [(pair, repeat, example) for repeat in range(repeats) for pair in pairs for example in test
            if (_hash(*pair), repeat, example["entry"]["id"]) not in done]
    print(f"{len(done)} rollouts already saved, {len(jobs)} to run", flush=True)

    if traces_path:
        traces_path.parent.mkdir(parents=True, exist_ok=True)
    with open(rollouts_path, "a", encoding="utf-8") as out, \
            open(traces_path or os.devnull, "a", encoding="utf-8") as trace_out:
        def one(job):
            (text, code), repeat, example = job
            # Errors propagate: a failed call must not count as a text answer.
            rollout = (adapter.run_one_reconnecting(example, text) if code is None
                       else adapter.run_one_reconnecting(example, text, program=programs[code]))
            row = {"prompt_hash": _hash(text, code), "repeat": repeat, "id": rollout["id"],
                   "category": rollout["category"], "score": rollout["score"], **rollout.get("usage", {})}
            out.write(json.dumps(row) + "\n")
            out.flush()
            if traces_path:
                trace_out.write(json.dumps({**row, "error_type": rollout.get("error_type"),
                                            "record": rollout["record"]}) + "\n")
                trace_out.flush()
            return row

        with ThreadPoolExecutor(workers) as pool:
            for i, row in enumerate(pool.map(one, jobs), 1):
                rows.append(row)
                if i % 25 == 0 or i == len(jobs):
                    print(f"  {i}/{len(jobs)} rollouts done", flush=True)
    # Report only the categories in this test set; rows for other categories stay saved for other runs.
    return summarize(rows, methods, repeats, tuple(dict.fromkeys(e["category"] for e in test)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="GLM-5.3")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    parser.add_argument("--phase", choices=PHASES,
                        help="transfer: saved methods on the three categories they never trained on. "
                        "trained: all five categories, adding the methods retrained on them (folders ending "
                        f"in {TRAINED_SUFFIX}). Omit for the original multi_turn_base + irrelevance run.")
    parser.add_argument("--categories", nargs="+", choices=ALL_CATEGORIES, help="Override the phase's categories.")
    parser.add_argument("--methods", nargs="+",
                        help="Only run these methods (names as in load_methods); omit for all saved methods.")
    parser.add_argument("--traces", action="store_true",
                        help="Also save the trace and BFCL error type of each rollout this run adds, in "
                             "output/eval/<model>-traces/rollouts.jsonl (for scripts/error_analysis.py).")
    args = parser.parse_args()

    run_dir = PROJECT_ROOT / "output" / "eval" / args.model
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "log.txt", "a", encoding="utf-8")  # append, so a resumed run keeps the earlier log
    sys.stdout, sys.stderr = _Tee(sys.stdout, log), _Tee(sys.stderr, log)

    configure_bfcl_client(load_settings())  # must run before bfcl_eval is imported
    categories = tuple(args.categories or PHASES.get(args.phase, CATEGORIES))
    # Each category has its own fixed split, so adding categories never changes another's test rows.
    _, _, test = load_examples(categories)
    methods = load_methods(args.model)
    if args.phase == "trained":
        methods.update(load_methods(args.model, TRAINED_SUFFIX))
    if args.methods:
        for name in set(args.methods) - set(methods):
            print(f"Method {name!r} has no saved report for {args.model} (or is misspelled); skipping it.", flush=True)
        methods = {k: v for k, v in methods.items() if k == "none" or k in args.methods}  # "none" for the sign tests
    adapter = BFCLSystemPromptAdapter(args.model, args.workers)
    traces_path = run_dir.with_name(f"{args.model}-traces") / "rollouts.jsonl" if args.traces else None
    summary = evaluate(adapter, methods, test, args.repeats, run_dir / "rollouts.jsonl", args.workers, traces_path)

    report = {"model": args.model, "phase": args.phase, "categories": list(categories), "repeats": args.repeats,
              "test_size": len(test), "methods": summary}
    report_name = f"report-{args.phase}.json" if args.phase else "report.json"
    (run_dir / report_name).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for group in ("prompt", "program"):
        print(f"-- {group} methods")
        for name, result in summary.items():
            if result["group"] != group:
                continue
            cells = ", ".join(
                f"{c} {a['mean']:.4f} ± {a['std'] or 0:.4f}"
                + (f" (vs none {a['vs_none']['wins']}+/{a['vs_none']['losses']}-, p={a['vs_none']['p_value']:.3f})"
                   if "vs_none" in a else "")
                for c, a in result["test_accuracy"].items() if a["mean"] is not None)
            print(f"{name}: {cells}")


if __name__ == "__main__":
    main()
