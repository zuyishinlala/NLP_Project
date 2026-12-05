"""Run the saved and retrained optimizer methods on all BFCL multi-turn categories, one phase at a time.

--phase transfer  Evaluate every saved method (trained on multi_turn_base + irrelevance only) on
                  multi_turn_miss_func, multi_turn_miss_param and multi_turn_long_context. Nothing is trained.
--phase trained   Retrain each --methods optimizer on all five categories into run folders ending in
                  -all5 (a method whose -all5 report exists is not retrained), then evaluate the saved and
                  retrained methods on all five categories.

Both phases use the same held-out test rows per category, so a retrained method can be compared with its
transfer score on identical examples. Evaluation resumes from output/eval/<model>/rollouts.jsonl, so
rollouts already run in either phase (or in the original two-category run) are not repeated.

Run: .venv/bin/python -m scripts.full_dimensions --phase transfer --models GLM-5.3 --repeats 1
     .venv/bin/python -m scripts.full_dimensions --phase trained --models DeepSeek-V4.1-Flash --methods two_stage opro
Add --dry-run to print the commands without running them.
"""

import argparse
import subprocess
import sys

from core.config import PROJECT_ROOT
from scripts.evaluate_prompts import TRAINED_SUFFIX
from scripts.gepa_optimize import ALL_CATEGORIES

MODELS = ("GLM-5.3", "DeepSeek-V4.1-Flash", "gpt-oss-120b")
# Module, extra arguments and run folder (relative to output/) of each optimizer retrained in the trained phase.
# Settings match the saved runs; autoindex's --output-suffix replaces its folder suffix instead of appending.
# Suffixes use the --flag=value form: argparse reads a separate "-all5" as an unknown flag.
TRAINING = {
    "gepa_inspired": ("scripts.gepa_optimize", ["--regression-penalty", "0.5", "--output-suffix=" + TRAINED_SUFFIX],
                      "{model}" + TRAINED_SUFFIX),
    "two_stage": ("scripts.gepa_optimize",
                  ["--two-stage", "--regression-penalty", "0.5", "--output-suffix=" + TRAINED_SUFFIX],
                  "{model}-two-stage" + TRAINED_SUFFIX),
    "gepa_full": ("scripts.gepa_full", ["--output-suffix=" + TRAINED_SUFFIX], "{model}-gepa" + TRAINED_SUFFIX),
    "opro": ("scripts.opro_optimize",
             ["--rounds", "5", "--candidates", "4", "--regression-penalty", "0.5", "--output-suffix=" + TRAINED_SUFFIX],
             "opro/{model}" + TRAINED_SUFFIX),
    "autoindex": ("scripts.autoindex_optimize", ["--output-suffix=-autoindex" + TRAINED_SUFFIX],
                  "{model}-autoindex" + TRAINED_SUFFIX),
}


def commands(phase, model, methods, repeats, workers):
    """(description, argv) pairs to run for one model, in order; training skips methods already retrained."""
    python = [sys.executable, "-m"]
    out = []
    if phase == "trained":
        for method in methods:
            module, extra, folder = TRAINING[method]
            if (PROJECT_ROOT / "output" / folder.format(model=model) / "report.json").exists():
                print(f"{model} {method}: already retrained, skipping training", flush=True)
                continue
            out.append((f"train {method}", python + [module, "--model", model, "--categories", *ALL_CATEGORIES,
                                                      "--workers", str(workers), *extra]))
    out.append((f"evaluate {phase}", python + ["scripts.evaluate_prompts", "--model", model, "--phase", phase,
                                               "--repeats", str(repeats), "--workers", str(workers), "--traces"]))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--phase", required=True, choices=("transfer", "trained"))
    parser.add_argument("--models", nargs="+", default=list(MODELS))
    parser.add_argument("--methods", nargs="+", default=list(TRAINING), choices=list(TRAINING),
                        help="Optimizers to retrain in the trained phase (default: all).")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    parser.add_argument("--dry-run", action="store_true", help="Print the commands without running them.")
    args = parser.parse_args()

    failed = []
    for model in args.models:
        for description, argv in commands(args.phase, model, args.methods, args.repeats, args.workers):
            print(f"== {model}: {description}\n   {' '.join(argv)}", flush=True)
            if args.dry_run:
                continue
            # A failed training run is reported but does not stop the others; evaluation skips missing reports.
            if subprocess.run(argv, cwd=PROJECT_ROOT).returncode:
                failed.append(f"{model}: {description}")
    if failed:
        sys.exit("Failed: " + "; ".join(failed))


if __name__ == "__main__":
    main()
