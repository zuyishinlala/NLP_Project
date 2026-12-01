"""Evaluate saved system prompts on the held-out test split several times, to measure run-to-run noise.

Rollouts vary between runs even at temperature 0.001 (mostly on multi_turn_base), so a single test
run cannot separate two prompts that differ by a few examples. This script reruns the test split
--repeats times for the no-prompt baseline, BFCL's own hand-written prompt, and the best prompt in each optimizer report
(output/<model>-gepa/report.json from full GEPA, output/opro/<model>/report.json from OPRO), and reports the
mean and sample standard deviation of each category's accuracy. No optimization is rerun.

Every finished rollout is appended to output/eval/<model>/rollouts.jsonl, keyed by prompt text,
repeat and example; rerunning the same command skips saved work, so a dropped VPN loses only
rollouts in flight. Per-example scores stay in that file for paired tests and error analysis.

Run: .venv/bin/python -m scripts.evaluate_prompts --model GLM-5.3 --repeats 3
Writes output/eval/<model>/rollouts.jsonl, log.txt and report.json.
"""

import argparse
import hashlib
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client
from scripts.gepa_optimize import CATEGORIES, BFCLSystemPromptAdapter, _Tee, load_examples


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def bfcl_prompt():
    """BFCL's own hand-written system prompt for prompt-mode models (classic style), minus its call-format
    and tool-list parts, which FC mode supplies natively. A baseline that optimizers should beat."""
    from bfcl_eval.constants.default_prompts import PROMPT_STYLE_TEMPLATES

    classic = PROMPT_STYLE_TEMPLATES["classic"]
    return f"{classic['persona']} {classic['task']}\n\n{classic['multiturn_behavior']}"


def load_prompts(model):
    """Named prompts to evaluate; a method with no saved report is skipped."""
    prompts = {"none": "", "bfcl": bfcl_prompt()}
    for method, path in (("gepa_full", PROJECT_ROOT / "output" / f"{model}-gepa" / "report.json"),
                         ("opro", PROJECT_ROOT / "output" / "opro" / model / "report.json")):
        if path.exists():
            prompts[method] = json.loads(path.read_text(encoding="utf-8"))["best_system_prompt"]
        else:
            print(f"No {method} report for {model} at {path}; skipping it.", flush=True)
    return prompts


def summarize(rows, prompts, repeats):
    """Per prompt: accuracy per category in each repeat, then mean and sample std across repeats."""
    by_key = {(r["prompt_hash"], r["repeat"], r["id"]): r for r in rows}
    summary = {}
    for name, text in prompts.items():
        h = _hash(text)
        per_category = {}
        for category in CATEGORIES:
            runs = []
            for repeat in range(repeats):
                scores = [r["score"] for (ph, rep, _), r in by_key.items()
                          if ph == h and rep == repeat and r["category"] == category]
                if scores:
                    runs.append(sum(scores) / len(scores))
            per_category[category] = {
                "mean": statistics.fmean(runs) if runs else None,
                "std": statistics.stdev(runs) if len(runs) > 1 else None,
                "runs": runs,
            }
        summary[name] = {"system_prompt": text, "test_accuracy": per_category}
    return summary


def evaluate(adapter, prompts, test, repeats, rollouts_path, workers):
    """Runs every (prompt, repeat, example) not yet in rollouts_path, appending each result as it finishes."""
    rows = []
    if rollouts_path.exists():
        for line in rollouts_path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:  # a line cut off by a crash mid-write
                continue
    done = {(r["prompt_hash"], r["repeat"], r["id"]) for r in rows}
    # Identical prompts (e.g. an optimizer that kept the empty prompt) are run once and shared.
    texts = list(dict.fromkeys(prompts.values()))
    jobs = [(text, repeat, example) for repeat in range(repeats) for text in texts for example in test
            if (_hash(text), repeat, example["entry"]["id"]) not in done]
    print(f"{len(done)} rollouts already saved, {len(jobs)} to run", flush=True)

    with open(rollouts_path, "a", encoding="utf-8") as out:
        def one(job):
            text, repeat, example = job
            rollout = adapter.run_one(example, text)  # errors propagate: a failed call must not count as a text answer
            row = {"prompt_hash": _hash(text), "repeat": repeat, "id": rollout["id"],
                   "category": rollout["category"], "score": rollout["score"]}
            out.write(json.dumps(row) + "\n")
            out.flush()
            return row

        with ThreadPoolExecutor(workers) as pool:
            for i, row in enumerate(pool.map(one, jobs), 1):
                rows.append(row)
                if i % 25 == 0 or i == len(jobs):
                    print(f"  {i}/{len(jobs)} rollouts done", flush=True)
    return summarize(rows, prompts, repeats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="GLM-5.3")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    run_dir = PROJECT_ROOT / "output" / "eval" / args.model
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "log.txt", "a", encoding="utf-8")  # append, so a resumed run keeps the earlier log
    sys.stdout, sys.stderr = _Tee(sys.stdout, log), _Tee(sys.stderr, log)

    configure_bfcl_client(load_settings())  # must run before bfcl_eval is imported
    _, _, test = load_examples()
    prompts = load_prompts(args.model)
    adapter = BFCLSystemPromptAdapter(args.model, args.workers)
    summary = evaluate(adapter, prompts, test, args.repeats, run_dir / "rollouts.jsonl", args.workers)

    report = {"model": args.model, "repeats": args.repeats, "test_size": len(test), "prompts": summary}
    (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, result in summary.items():
        cells = ", ".join(f"{c} {a['mean']:.4f} ± {a['std'] or 0:.4f}" for c, a in result["test_accuracy"].items()
                          if a["mean"] is not None)
        print(f"{name}: {cells}")


if __name__ == "__main__":
    main()
