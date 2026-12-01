"""Optimize a system prompt on BFCL multi_turn_base + irrelevance with the full GEPA search.

Same data split, BFCL scoring, reflection call, and final test comparison as
scripts/gepa_optimize.py, but the search is gepa.optimize(): a Pareto set of
prompts (any prompt that is best on some validation question is kept), parents
sampled from that set, minibatch acceptance, and merging of two prompts. It runs
until --budget rollouts are used and can resume after a crash.

With --with-program, each candidate also carries an AutoIndex representation program
(scripts/autoindex_optimize.py) that rewrites tool schemas and tool results; GEPA's round-robin
selector improves the prompt and the program in turn, and the Pareto set and merge cover both.

Run: .venv/bin/python -m scripts.gepa_full --model GLM-5.3 [--with-program]
Writes output/<model>-gepa/ (or output/<model>-gepa-autoindex/ with --with-program):
report.json, program.py (with --with-program), gepa_state/ and checkpoint.jsonl (for resuming).
"""

import argparse
import json

import gepa
from gepa.core.adapter import EvaluationBatch
from gepa.strategies.instruction_proposal import InstructionProposalSignature

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client, create_arc_client
from scripts.gepa_optimize import (
    CATEGORIES,
    GENERAL_RULES_PROMPT,
    SEED,
    BFCLSystemPromptAdapter,
    category_accuracy,
    load_examples,
    make_reflection_lm,
)
from scripts.autoindex_optimize import (
    IDENTITY_PROGRAM,
    Checkpoint,
    RepresentationProgramError,
    compile_program,
    compile_tool_batches,
    diagnose_representation_failures,
    propose_programs,
    verify_program,
)

COMPONENT = "system_prompt"
PROGRAM = "representation_program"


class BFCLGEPAAdapter:
    """Plugs the BFCL rollouts into gepa.optimize()."""

    # None = use GEPA's own proposer; without this attribute GEPA logs an error every step and never proposes.
    propose_new_texts = None

    def __init__(self, bfcl):
        self.bfcl = bfcl
        self._programs = {}

    def evaluate(self, batch, candidate, capture_traces=False):
        if PROGRAM not in candidate:
            rollouts = self.bfcl.evaluate(batch, candidate[COMPONENT])
        else:
            code = candidate[PROGRAM]
            try:
                if code not in self._programs:
                    self._programs[code] = compile_program(code)
                rollouts = self.bfcl.evaluate(batch, candidate[COMPONENT], program=self._programs[code])
            except RepresentationProgramError as error:
                # A program that crashes on real data scores 0 on the batch instead of stopping the search.
                feedback = f"Wrong: the representation program crashed: {error}"
                rollouts = [{"category": ex["category"], "score": 0.0,
                             "record": {"Inputs": "", "Generated Outputs": "", "Feedback": feedback}} for ex in batch]
        return EvaluationBatch(
            outputs=rollouts,
            scores=[r["score"] for r in rollouts],
            trajectories=rollouts if capture_traces else None,
        )

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        # Like GEPA's default adapter, show successes too; each record's Feedback says right or wrong.
        records = [r["record"] for r in eval_batch.trajectories]
        # The program proposer needs each rollout's category and score, not just its record.
        return {name: eval_batch.trajectories if name == PROGRAM else records for name in components_to_update}


def make_joint_proposer(reflection_lm, tool_batches):
    """Proposes a new prompt with GEPA's own reflection, or a new program with AutoIndex's Diagnose -> Synthesize."""

    def propose(candidate, reflective_dataset, components_to_update):
        new = {}
        for name in components_to_update:
            if name != PROGRAM:
                new[name] = InstructionProposalSignature.run(reflection_lm, {
                    "current_instruction_doc": candidate[name],
                    "dataset_with_feedback": reflective_dataset[name],
                    "prompt_template": GENERAL_RULES_PROMPT,
                })["new_instruction"]
                continue
            rollouts = reflective_dataset[name]
            failures = [r for r in rollouts if r["score"] < 1] or rollouts
            diagnosis = diagnose_representation_failures(reflection_lm, candidate[name], failures)
            new[name] = candidate[name]  # kept when the proposal fails the dry run
            for code in propose_programs(reflection_lm, candidate[name], diagnosis, tool_batches[0][0], 1):
                try:
                    verify_program(code, tool_batches)  # rejects bad programs before any rollout is spent
                    new[name] = code
                except ValueError as error:
                    print(f"  program rejected in dry-run verification: {error}", flush=True)
        return new

    return propose


def run_gepa(bfcl, reflection_lm, train, val, budget, minibatch_size, use_merge=True, run_dir=None, seed=SEED,
             with_program=False, tool_batches=None):
    """Returns (best prompt, per-category val accuracy of the seed and of the best, gepa result).
    With with_program, result.best_candidate[PROGRAM] holds the best program's code."""
    seed_candidate, proposer = {COMPONENT: ""}, None
    if with_program:
        seed_candidate[PROGRAM] = IDENTITY_PROGRAM
        proposer = make_joint_proposer(reflection_lm, tool_batches or compile_tool_batches(train))
    result = gepa.optimize(
        seed_candidate=seed_candidate,
        trainset=train,
        valset=val,
        adapter=BFCLGEPAAdapter(bfcl),
        reflection_lm=reflection_lm,
        reflection_prompt_template=None if with_program else GENERAL_RULES_PROMPT,
        custom_candidate_proposer=proposer,
        candidate_selection_strategy="pareto",
        use_merge=use_merge,
        reflection_minibatch_size=minibatch_size,
        max_metric_calls=budget,
        run_dir=run_dir,
        seed=seed,
    )

    categories = tuple(dict.fromkeys(example["category"] for example in val))

    def val_accuracy(index):
        # val_subscores maps each validation example's position to its 0/1 score.
        scores = result.val_subscores[index]
        return category_accuracy([{"category": val[i]["category"], "score": scores[i]} for i in scores], categories)

    return result.best_candidate[COMPONENT], val_accuracy(0), val_accuracy(result.best_idx), result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="GLM-5.3")
    parser.add_argument("--reflection-model", help="ARC model that rewrites the prompt; defaults to --model.")
    parser.add_argument("--budget", type=int, default=1300,
                        help="Total rollouts GEPA may use; ~1300 matches one default gepa_optimize run.")
    parser.add_argument("--minibatch-size", type=int, default=16)
    parser.add_argument("--no-merge", action="store_true", help="Turn off merging of two prompts.")
    parser.add_argument("--with-program", action="store_true",
                        help="Also search an AutoIndex representation program alongside the prompt.")
    parser.add_argument("--categories", nargs="+", default=list(CATEGORIES),
                        help="BFCL categories to optimize on (default: multi_turn_base irrelevance).")
    parser.add_argument("--output-suffix", default="",
                        help="Appended to the run folder, e.g. -all5, so a new run never overwrites a saved one.")
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    categories = tuple(args.categories)
    run_dir = (PROJECT_ROOT / "output"
               / f"{args.model}-gepa{'-autoindex' if args.with_program else ''}{args.output_suffix}")
    run_dir.mkdir(parents=True, exist_ok=True)

    settings = load_settings()
    configure_bfcl_client(settings)  # must run before bfcl_eval is imported
    client = create_arc_client(settings).with_options(timeout=600, max_retries=1)
    reflection_model = args.reflection_model or args.model

    train, val, test = load_examples(categories)
    print(f"Split sizes: train={len(train)} val={len(val)} test={len(test)}")
    bfcl = BFCLSystemPromptAdapter(args.model, args.workers)
    # gepa_state/ resumes at iteration boundaries; this also keeps rollouts of an unfinished iteration.
    # Reflection replies are not replayed: at most one is redone, and GEPA's resume would misalign replay.
    checkpoint = Checkpoint(run_dir / "checkpoint.jsonl")
    print(f"Checkpoint: {len(checkpoint.rollouts)} rollouts already saved", flush=True)
    bfcl.run_one = checkpoint.wrap_run_one(bfcl.run_one)

    best, baseline_val, best_val, result = run_gepa(
        bfcl, make_reflection_lm(client, reflection_model), train, val,
        budget=args.budget, minibatch_size=args.minibatch_size,
        use_merge=not args.no_merge, run_dir=str(run_dir / "gepa_state"), with_program=args.with_program,
    )

    code = result.best_candidate.get(PROGRAM, IDENTITY_PROGRAM)
    program = compile_program(code) if code != IDENTITY_PROGRAM else None
    baseline_test = category_accuracy(bfcl.evaluate(test, ""), categories)
    optimized_test = (category_accuracy(bfcl.evaluate(test, best, program=program), categories)
                      if best or program else baseline_test)
    report = {
        "model": args.model,
        "categories": list(categories),
        "reflection_model": reflection_model,
        "search": "gepa.optimize (pareto, merge=%s%s)" % (not args.no_merge, ", with program" if args.with_program else ""),
        "best_system_prompt": best,
        "val_accuracy": {"baseline": baseline_val, "optimized": best_val},
        "test_accuracy": {"baseline": baseline_test, "optimized": optimized_test},
        "rollouts_used": result.total_metric_calls,
        "full_val_evals": result.num_full_val_evals,
        "candidates": [
            {**c, "val_score": score, "parents": parents}
            for c, score, parents in zip(result.candidates, result.val_aggregate_scores, result.parents)
        ],
    }
    if args.with_program:
        report["best_program_code"] = code
        (run_dir / "program.py").write_text(code.rstrip() + "\n", encoding="utf-8")
    (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
