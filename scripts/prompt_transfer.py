"""Run each model's best full-GEPA prompt on every model's test split (a prompt transfer matrix).

Every target model also reruns the no-prompt baseline and its own prompt in the
same batch, so each cell is compared against a baseline from the same run.

Run: .venv/bin/python -m scripts.prompt_transfer
Writes output/prompt_transfer.json after every cell; rerunning skips finished cells,
so a crash (e.g. an ARC 403) only loses the cell that was running.

With --categories, runs every example of those BFCL categories instead of the test split
(the prompts never saw these categories), and writes output/prompt_transfer_<categories>.json.
"""

import argparse
import json

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client
from scripts.gepa_optimize import CATEGORIES, BFCLSystemPromptAdapter, category_accuracy, load_examples

MODELS = ("GLM-5.3", "DeepSeek-V4.1-Flash", "gpt-oss-120b")
# run_one scores irrelevance with the relevance checker and everything else with the multi-turn checker.
SCORABLE_CATEGORIES = ("multi_turn_base", "multi_turn_miss_func", "multi_turn_miss_param",
                       "multi_turn_long_context", "irrelevance")
# Keys name each prompt by the model it was optimized for; gpt-oss's own-reflection prompt
# did not help, so its key and report are the run where DeepSeek wrote the prompt.
PROMPT_REPORTS = {
    "GLM-5.3": "output/GLM-5.3-gepa/report.json",
    "DeepSeek-V4.1-Flash": "output/DeepSeek-V4.1-Flash-gepa/report.json",
    "gpt-oss-120b-by-DeepSeek": "output/gpt-oss-120b-gepa-reflect-DeepSeek/report.json",
}


def load_full_categories(categories):
    from bfcl_eval.utils import load_dataset_entry, load_ground_truth_entry

    examples = []
    for category in categories:
        ground_truth = {} if category == "irrelevance" else {
            entry["id"]: entry["ground_truth"] for entry in load_ground_truth_entry(category)
        }
        examples += [{"category": category, "entry": entry, "ground_truth": ground_truth.get(entry["id"])}
                     for entry in load_dataset_entry(category)]
    return examples


def transfer_matrix(make_adapter, prompts, targets, test, matrix=None, on_cell_done=lambda matrix: None,
                    categories=CATEGORIES):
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
            done[name] = category_accuracy(adapter.evaluate(test, prompts[name]), categories)
            on_cell_done(matrix)
    return matrix


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", default=list(MODELS), help="Target models to run the prompts on.")
    parser.add_argument("--prompts", nargs="+", choices=["no prompt", *PROMPT_REPORTS],
                        help="Run only these prompts; default: all.")
    parser.add_argument("--categories", nargs="+", choices=SCORABLE_CATEGORIES,
                        help="Run all examples of these categories instead of the test split.")
    parser.add_argument("--limit", type=int, help="Use only the first N examples per category (smoke test).")
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    configure_bfcl_client(load_settings())  # must run before bfcl_eval is imported
    categories = args.categories or CATEGORIES
    test = load_full_categories(categories) if args.categories else load_examples()[2]
    if args.limit:
        test = [e for c in categories for e in [x for x in test if x["category"] == c][:args.limit]]
    prompts = {"no prompt": ""}
    for name, path in PROMPT_REPORTS.items():
        prompts[name] = json.loads((PROJECT_ROOT / path).read_text(encoding="utf-8"))["best_system_prompt"]
        assert prompts[name], f"{path} has an empty best prompt"
    if args.prompts:
        prompts = {name: prompts[name] for name in args.prompts}

    suffix = "_" + "_".join(args.categories) if args.categories else ""
    out = PROJECT_ROOT / "output" / f"prompt_transfer{suffix}.json"
    previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    if previous and (previous["test_size"] != len(test) or previous["prompt_sources"] != PROMPT_REPORTS):
        raise SystemExit(f"{out} is from a different test size or prompt set; move it away to start over.")

    def save(matrix):
        report = {"prompt_sources": PROMPT_REPORTS, "categories": list(categories), "test_size": len(test),
                  "accuracy": matrix}
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    matrix = transfer_matrix(
        lambda model: BFCLSystemPromptAdapter(model, args.workers), prompts, args.models, test,
        previous["accuracy"] if previous else None, save, categories,
    )
    print(json.dumps(matrix, indent=2))


if __name__ == "__main__":
    main()
