"""Error analysis from saved rollouts; makes no model calls.

Reads output/eval/<model>/ (scores from evaluate_prompts.py) and, if present, output/eval/<model>-traces/
(a run with --traces). Writes to output/error_analysis/<model>/:
  summary.md   noise floor, which examples each method helps (overlap), irrelevance examples no method fixes,
               and, from the traces run, BFCL error types per method plus hand-label counts
  labels.csv   one row per failed multi-turn traced rollout; fill the "label" column (never overwritten)
  to_label.md  the traces for those rows, side by side per example, to read while labeling
  diagnoses.md the optimizers' own failure diagnoses (two-stage and AutoIndex reflection rounds)

Run: .venv/bin/python -m scripts.error_analysis --model DeepSeek-V4.1-Flash
"""

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from itertools import combinations

from core.config import PROJECT_ROOT, load_settings
from scripts.evaluate_prompts import _hash

LABELS = ("missing_step", "wrong_argument", "extra_call", "wrong_order", "wrong_tool",
          "clarified_instead_of_acting", "other")
MT, IRR = "multi_turn_base", "irrelevance"


def load_scores(run_dir):
    """{method: {example id: [score per repeat]}} with methods that share a prompt and program merged under
    one "a, b" name, plus the rows themselves."""
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))["methods"]
    rows = [json.loads(line) for line in (run_dir / "rollouts.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip().endswith("}")]
    names = defaultdict(list)
    for name, m in report.items():
        names[_hash(m["system_prompt"], m.get("program"))].append(name)
    by_hash = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_hash[r["prompt_hash"]][r["id"]].append(r["score"])
    scores = {", ".join(n): dict(by_hash[h]) for h, n in names.items()}
    return scores, rows, {h: ", ".join(n) for h, n in names.items()}


def baseline_name(scores):
    return next(n for n in scores if "none" in n.split(", "))


def noise_floor(base, category):
    """Examples whose no-prompt score differs between repeats."""
    ids = [i for i in base if i.startswith(category)]
    return sum(1 for i in ids if len(set(base[i])) > 1), len(ids)


def helped(scores, base, category):
    """Per method, the examples whose mean score beats the baseline's mean."""
    return {m: {i for i, s in ex.items() if i.startswith(category) and i in base
                and statistics.fmean(s) > statistics.fmean(base[i])}
            for m, ex in scores.items() if ex is not base}


def jaccard(a, b):
    return len(a & b) / len(a | b) if a | b else 1.0


def overlap_section(scores, category):
    base = scores[baseline_name(scores)]
    sets = helped(scores, base, category)
    lines = [f"### Examples helped vs none: {category}", "",
             "| Method | Helped | Stable fixes (0/n → n/n) |", "| --- | ---: | ---: |"]
    for m, s in sets.items():
        stable = sum(1 for i in s if max(base[i]) == 0 and min(scores[m][i]) == 1)
        lines.append(f"| {m} | {len(s)} | {stable} |")
    counts = Counter(i for s in sets.values() for i in s)
    hist = Counter(counts.values())
    lines += ["", "Examples helped by exactly k methods: "
              + ", ".join(f"k={k}: {hist[k]}" for k in sorted(hist)), "",
              "Pairwise Jaccard of the helped sets (1 = the methods help the same examples):", ""]
    for a, b in combinations(sets, 2):
        lines.append(f"- {a} / {b}: {jaccard(sets[a], sets[b]):.2f}")
    return lines


def irrelevance_section(scores):
    """Irrelevance examples that no method gets right in every repeat, with their request text."""
    from llm.client import configure_bfcl_client
    configure_bfcl_client(load_settings())  # must run before bfcl_eval is imported
    from bfcl_eval.utils import load_dataset_entry

    text = {e["id"]: e["question"][-1][-1]["content"] for e in load_dataset_entry(IRR)}
    ids = {i for ex in scores.values() for i in ex if i.startswith(IRR)}
    hard = sorted(i for i in ids if all(min(ex.get(i, [0])) < 1 for ex in scores.values()))
    base = scores[baseline_name(scores)]
    fixed_by_all = sum(1 for i in ids if min(base.get(i, [1])) < 1
                       and all(min(ex.get(i, [0])) == 1 for m, ex in scores.items() if ex is not base))
    lines = ["## Irrelevance", "",
             f"{fixed_by_all} examples that `none` misses at least once are right in every repeat under every method.",
             f"{len(hard)} examples are missed at least once under every method (no method reliably declines):", ""]
    lines += [f"- `{i}`: {text.get(i, '?')[:200]}" for i in hard]
    return lines


def trace_sections(traced_rows, names, out_dir):
    """Error types per method among failed multi-turn rollouts; writes the labeling sheet and trace dump."""
    failed = sorted((r for r in traced_rows if r["category"] == MT and r["score"] == 0),
                    key=lambda r: (int(r["id"].rsplit("_", 1)[1]), names.get(r["prompt_hash"], ""), r["repeat"]))
    per_method = defaultdict(Counter)
    for r in failed:
        per_method[names.get(r["prompt_hash"], r["prompt_hash"])][r.get("error_type") or "unknown"] += 1
    types = sorted({t for c in per_method.values() for t in c})
    lines = ["## Multi-turn failures in the traces run", "", "BFCL error type per method (failed rollouts):", "",
             "| Method | " + " | ".join(t.removeprefix("multi_turn:") for t in types) + " | Total |",
             "| --- |" + " ---: |" * (len(types) + 1)]
    for m, c in per_method.items():
        lines.append(f"| {m} | " + " | ".join(str(c[t]) for t in types) + f" | {sum(c.values())} |")

    labels_path = out_dir / "labels.csv"
    if not labels_path.exists():  # holds hand labels: never overwrite
        with open(labels_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "method", "repeat", "error_type", "label", "note"])
            for r in failed:
                w.writerow([r["id"], names.get(r["prompt_hash"], r["prompt_hash"]), r["repeat"],
                            r.get("error_type") or "", "", ""])
    dump = [f"# Failed multi-turn rollouts\n\nLabels for labels.csv: {', '.join(LABELS)}\n"]
    for r in failed:
        rec = r.get("record", {})
        dump.append(f"\n## {r['id']} | {names.get(r['prompt_hash'], r['prompt_hash'])} | repeat {r['repeat']} "
                    f"| {r.get('error_type')}\n")
        for key in ("Inputs", "Generated Outputs", "Feedback"):
            dump.append(f"\n**{key}**\n\n```\n{rec.get(key, '')}\n```\n")
    (out_dir / "to_label.md").write_text("".join(dump), encoding="utf-8")

    with open(labels_path, newline="", encoding="utf-8") as f:
        labeled = [row for row in csv.DictReader(f) if row["label"].strip()]
    if labeled:
        counts = defaultdict(Counter)
        for row in labeled:
            counts[row["method"]][row["label"].strip()] += 1
        found = sorted({l for c in counts.values() for l in c})
        lines += ["", f"Hand labels ({len(labeled)} labeled):", "",
                  "| Method | " + " | ".join(found) + " |", "| --- |" + " ---: |" * len(found)]
        lines += [f"| {m} | " + " | ".join(str(c[l]) for l in found) + " |" for m, c in counts.items()]
    return lines


def diagnoses(model):
    """The reflection model's diagnosis of each round, from optimizers that record one."""
    out = ["# Optimizer diagnoses (train minibatch failures, as the reflection model described them)\n"]
    for folder in (f"{model}-two-stage", f"{model}-autoindex", f"{model}-autoindex-layered",
                   f"{model}-autoindex-on-gepa"):
        path = PROJECT_ROOT / "output" / folder / "report.json"
        if not path.exists():
            continue
        for h in json.loads(path.read_text(encoding="utf-8")).get("history", []):
            if h.get("diagnosis"):
                out.append(f"\n## {folder}, round {h.get('round')} (promoted: {h.get('promoted')})\n\n"
                           f"{h['diagnosis']}\n")
    return "".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default="DeepSeek-V4.1-Flash")
    args = parser.parse_args()

    eval_dir = PROJECT_ROOT / "output" / "eval"
    out_dir = PROJECT_ROOT / "output" / "error_analysis" / args.model
    out_dir.mkdir(parents=True, exist_ok=True)

    scores, _, names = load_scores(eval_dir / args.model)
    base = scores[baseline_name(scores)]
    lines = [f"# Error analysis: {args.model}", "", "## Noise floor (no prompt)", ""]
    for category in (MT, IRR):
        n, total = noise_floor(base, category)
        lines.append(f"- {category}: {n}/{total} examples change score between repeats")
    lines += [""] + overlap_section(scores, MT) + [""] + overlap_section(scores, IRR) + [""] + irrelevance_section(scores)

    traced = eval_dir / f"{args.model}-traces"
    if (traced / "rollouts.jsonl").exists():  # written alongside the main run by evaluate_prompts --traces
        rows = [json.loads(line) for line in (traced / "rollouts.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip().endswith("}")]
        lines += [""] + trace_sections(rows, names, out_dir)
    else:
        lines += ["", f"No traces run yet ({traced.relative_to(PROJECT_ROOT)}); see scripts.evaluate_prompts --traces."]

    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "diagnoses.md").write_text(diagnoses(args.model), encoding="utf-8")
    print("\n".join(lines))
    print(f"\nWrote {out_dir.relative_to(PROJECT_ROOT)}/")


if __name__ == "__main__":
    main()
