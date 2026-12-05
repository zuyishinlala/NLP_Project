"""Cost of each method: what its search spent, and what it costs per test example at inference.

Search cost = rollouts the optimizer ran before its final test run, read from its saved report:
rollouts_used for full GEPA, otherwise reconstructed from each round's history (this matched the
saved checkpoints). A layered method (autoindex_on_*) also lists the cost of finding its fixed prompt.
Inference cost = server-reported tokens per test example, averaged over the rollouts that
evaluate_prompts.py measured. Latency is saved too but is wall-clock under parallel workers on a
shared server, so compare tokens, not latency.

Run: .venv/bin/python -m scripts.cost_report   (no model calls; run after evaluate_prompts.py)
Writes output/cost/report.json and output/cost/report.md.
"""

import json

from core.config import PROJECT_ROOT
from scripts.gepa_optimize import CATEGORIES

MODELS = ("GLM-5.3", "DeepSeek-V4.1-Flash", "gpt-oss-120b")
MINIBATCH, SCORE_SET, FINALISTS = 16, 32, 3  # defaults used by every saved run
REPORTS = {
    "gepa_inspired": "{m}", "gepa_full": "{m}-gepa", "gepa_full_reflect_deepseek": "{m}-gepa-reflect-DeepSeek",
    "opro": "opro/{m}", "two_stage": "{m}-two-stage", "autoindex": "{m}-autoindex",
    "autoindex_on_two_stage": "{m}-autoindex-layered", "autoindex_on_gepa": "{m}-autoindex-on-gepa",
    "gepa_autoindex": "{m}-gepa-autoindex",
}
BUILDS_ON = {"autoindex_on_two_stage": "two_stage", "autoindex_on_gepa": "gepa_full"}


def loop_rollouts(report, val_size):
    """gepa_optimize / autoindex_optimize: baseline val run, then per round a minibatch run, a minibatch
    screen per verified candidate, and a val run per candidate that passed the screen."""
    n = val_size
    for entry in report["history"]:
        n += MINIBATCH
        for c in entry.get("candidates", []):
            if "minibatch_correct" in c:
                n += MINIBATCH + (0 if c.get("screened_out") else val_size)
    return n


def opro_rollouts(report, val_size):
    """No prompt and every new prompt on the scoring set, then no prompt and the finalists on val."""
    new = sum(e.get("new_prompts", 0) for e in report["history"])
    return SCORE_SET * (1 + new) + val_size * (1 + min(FINALISTS, 1 + new))


def search_rollouts(model, method, val_size):
    path = PROJECT_ROOT / "output" / REPORTS[method].format(m=model) / "report.json"
    if not path.exists():
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    if "rollouts_used" in report:
        return report["rollouts_used"]
    return (opro_rollouts if method == "opro" else loop_rollouts)(report, val_size)


def main():
    from scripts.gepa_optimize import load_examples

    val_size = len(load_examples()[1])
    rows, md = [], []
    for model in MODELS:
        evaluated = json.loads((PROJECT_ROOT / "output" / "eval" / model / "report.json").read_text(encoding="utf-8"))
        md += [f"### {model}", "",
               "| Method | Search rollouts | Prompt chars | " + " | ".join(
                   f"{c} acc % | {c} in / out tokens" for c in CATEGORIES) + " |",
               "| --- | ---: | ---: | " + " | ".join("---: | ---:" for _ in CATEGORIES) + " |"]
        for method, result in evaluated["methods"].items():
            own = search_rollouts(model, method, val_size) if method in REPORTS else 0
            base = search_rollouts(model, BUILDS_ON[method], val_size) if method in BUILDS_ON else None
            row = {"model": model, "method": method, "group": result["group"],
                   "prompt_chars": len(result["system_prompt"]), "search_rollouts": own,
                   "search_rollouts_with_prompt": own + base if own is not None and base is not None else None,
                   "test": {c: {"accuracy": a["mean"], "usage_per_example": a["usage_per_example"]}
                            for c, a in result["test_accuracy"].items()}}
            rows.append(row)
            search = "?" if own is None else f"{own}" + (f" (+{base} prompt)" if base is not None else "")
            cells = []
            for c in CATEGORIES:
                a, u = result["test_accuracy"][c], result["test_accuracy"][c]["usage_per_example"]
                cells.append(f"{100 * a['mean']:.1f}" if a["mean"] is not None else "-")
                cells.append(f"{u['input_tokens']:,.0f} / {u['output_tokens']:,.0f}" if u else "-")
            md.append(f"| {method} | {search} | {row['prompt_chars']:,} | " + " | ".join(cells) + " |")
        md.append("")

    out = PROJECT_ROOT / "output" / "cost"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
