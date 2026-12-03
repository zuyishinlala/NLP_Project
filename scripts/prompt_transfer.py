"""Run each model's best full-GEPA prompt on every model's test split (a prompt transfer matrix).

Every target model also reruns the no-prompt baseline and its own prompt in the
same batch, so each cell is compared against a baseline from the same run.

Run: .venv/bin/python -m scripts.prompt_transfer
Writes output/prompt_transfer.json after every cell; rerunning skips finished cells,
so a crash (e.g. an ARC 403) only loses the cell that was running.
"""

import argparse
import json

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client
from scripts.gepa_optimize import CATEGORIES, BFCLSystemPromptAdapter, category_accuracy, load_examples

MODELS = ("GLM-5.3", "DeepSeek-V4.1-Flash", "gpt-oss-120b")
# Keys name each prompt by the model it was optimized for; gpt-oss's own-reflection prompt
# did not help, so its key and report are the run where DeepSeek wrote the prompt.
PROMPT_REPORTS = {
    "GLM-5.3": "output/GLM-5.3-gepa/report.json",
    "DeepSeek-V4.1-Flash": "output/DeepSeek-V4.1-Flash-gepa/report.json",
    "gpt-oss-120b-by-DeepSeek": "output/gpt-oss-120b-gepa-reflect-DeepSeek/report.json",
}


def transfer_matrix(make_adapter, prompts, targets, test, matrix=None, on_cell_done=lambda matrix: None):
    """Returns {target model: {prompt name: per-category accuracy}}; prompts maps name -> prompt text.

    Cells already in `matrix` are skipped, so a rerun resumes where the last one stopped.
    """
    matrix = matrix or {}
    for target in targets:
        done = matrix.setdefault(target, {})
        todo = [name for name in prompts if name not in done]
        if not todo:
            continue
        adapter = make_adapter(target)
        for name in todo:
            done[name] = category_accuracy(adapter.evaluate(test, prompts[name]))
            on_cell_done(matrix)
    return matrix


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", default=list(MODELS), help="Target models to run the prompts on.")
    parser.add_argument("--prompts", nargs="+", choices=["no prompt", *PROMPT_REPORTS],
                        help="Run only these prompts; default: all.")
    parser.add_argument("--limit", type=int, help="Use only the first N test examples per category (smoke test).")
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    configure_bfcl_client(load_settings())  # must run before bfcl_eval is imported
    _, _, test = load_examples()
    if args.limit:
        test = [e for c in CATEGORIES for e in [x for x in test if x["category"] == c][:args.limit]]
    prompts = {"no prompt": ""}
    for name, path in PROMPT_REPORTS.items():
        prompts[name] = json.loads((PROJECT_ROOT / path).read_text(encoding="utf-8"))["best_system_prompt"]
        assert prompts[name], f"{path} has an empty best prompt"
    if args.prompts:
        prompts = {name: prompts[name] for name in args.prompts}

    out = PROJECT_ROOT / "output" / "prompt_transfer.json"
    previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    if previous and (previous["test_size"] != len(test) or previous["prompt_sources"] != PROMPT_REPORTS):
        raise SystemExit(f"{out} is from a different test size or prompt set; move it away to start over.")

    def save(matrix):
        report = {"prompt_sources": PROMPT_REPORTS, "test_size": len(test), "accuracy": matrix}
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    matrix = transfer_matrix(
        lambda model: BFCLSystemPromptAdapter(model, args.workers), prompts, args.models, test,
        previous["accuracy"] if previous else None, save,
    )
    print(json.dumps(matrix, indent=2))


if __name__ == "__main__":
    main()
