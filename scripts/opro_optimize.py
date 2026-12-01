"""Optimize a system prompt on BFCL multi_turn_base + irrelevance with OPRO (Yang et al., 2023).

Each step, an optimizer LLM reads a meta-prompt holding the best earlier prompts with their
scores (sorted ascending) and a few task exemplars, and writes K new prompts at temperature 1.
Every new prompt is scored on a fixed train subset and added to the trajectory. Unlike the
GEPA script, the optimizer never sees individual failures, only prompts and their scores.
At the end the top train-scored prompts are compared on validation, and the winner and the
no-prompt baseline are evaluated once on the held-out test split.

Uses the same splits, BFCL adapter and score as scripts/gepa_optimize.py.
Run: .venv/bin/python -m scripts.opro_optimize --model GLM-5.3
Writes output/opro/<model>/log.txt (everything printed) and output/opro/<model>/report.json.
"""

import argparse
import hashlib
import json
import random
import re
import sys
import threading

import openai

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client, create_arc_client
from scripts.gepa_optimize import (
    CATEGORIES,
    SEED,
    BFCLSystemPromptAdapter,
    _clip,
    _Tee,
    category_accuracy,
    heuristic_score,
    load_examples,
)


META_PROMPT_HEAD = (
    "Your task is to write a system prompt for an AI assistant that completes user requests "
    "by calling functions (tools). The assistant is tested on two kinds of tasks: multi-turn "
    "tasks, where it must call the right functions with the right arguments across several "
    "user turns, and irrelevant requests, where none of the available functions fit and it "
    "must answer in text without calling any function.\n\n"
    "Below are some previous system prompts with their scores. The score ranges from 0 to 100, "
    "and higher is better. The prompts are sorted from lowest to highest score.\n"
)
META_PROMPT_TAIL = (
    "Write a new system prompt that is different from all the prompts above and has a higher "
    "score than all of them. Write general rules about how and when to use tools. Do not "
    "mention specific tasks, file names, people, or values from the examples; the prompt will "
    "be tested on different tasks. Put the new system prompt between <INS> and </INS>."
)
# Expected behavior of the categories added after the original runs; base and irrelevance stay as they were,
# so meta-prompts (and the checkpoints that replay them) for the original two categories are unchanged.
NEW_CATEGORY_BEHAVIOR = {
    "multi_turn_miss_func": "A function the task needs is not available yet. Until it is provided, say the "
    "step cannot be done instead of calling a different function; once it is provided, use it.",
    "multi_turn_miss_param": "A user turn leaves out a required argument. Ask the user for it instead of "
    "guessing or inventing a value.",
    "multi_turn_long_context": "Tool results contain a lot of irrelevant data. Find the fields that matter "
    "and continue the task.",
}


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Checkpoint:
    """Appends each finished rollout and optimizer reply to a JSONL file, and replays them on restart.

    Replayed replies regenerate the same candidate prompts, so a rerun after a dropped
    connection repeats the run exactly and only calls ARC for work that never finished.
    """

    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        self.rollouts, self.replies, self.used = {}, {}, {}
        if path.exists():
            text = path.read_text(encoding="utf-8")
            if text and not text.endswith("\n"):  # end a line cut off by a crash so the next record is not glued to it
                self._append_raw("\n")
            for line in text.splitlines():
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:  # a line cut off by a crash mid-write
                    continue
                if record["kind"] == "rollout":
                    self.rollouts[(record["prompt"], record["id"])] = record
                else:
                    self.replies.setdefault(record["key"], []).append(record["reply"])

    def _append_raw(self, text):
        with self.lock, open(self.path, "a", encoding="utf-8") as file:
            file.write(text)

    def _append(self, record):
        self._append_raw(json.dumps(record) + "\n")

    def wrap_run_one(self, run_one):
        def cached(example, system_prompt):
            key = (_hash(system_prompt), example["entry"]["id"])
            saved = self.rollouts.get(key)
            if saved is None:
                rollout = run_one(example, system_prompt)
                saved = {"kind": "rollout", "prompt": key[0], "id": key[1],
                         "category": rollout["category"], "score": rollout["score"]}
                self._append(saved)
                with self.lock:
                    self.rollouts[key] = saved
            return {"id": saved["id"], "category": saved["category"], "score": saved["score"], "record": {}}
        return cached

    def wrap_lm(self, lm, model):
        def cached(prompt):
            key = _hash(f"{model}\n{prompt}")
            saved = self.replies.setdefault(key, [])
            index = self.used.get(key, 0)
            if index < len(saved):
                reply = saved[index]
            else:
                reply = lm(prompt)  # an APIError here is not saved, so the call is retried on resume
                self._append({"kind": "reply", "key": key, "reply": reply})
                saved.append(reply)
            self.used[key] = index + 1
            return reply
        return cached


def _shown(prompt):
    return prompt or "(no system prompt)"


def render_exemplar(example):
    entry = example["entry"]
    if example["category"] == "irrelevance":
        expected = "Answer in text; call no function, since none of the available functions fit."
        return f"Input: {_clip(entry['question'])}\nAvailable functions: {_clip(entry['function'])}\nExpected: {expected}"
    text = f"Input (user turns): {_clip(entry['question'])}\nExpected function calls per turn: {_clip(example['ground_truth'])}"
    if example["category"] in NEW_CATEGORY_BEHAVIOR:
        text += f"\nExpected behavior: {NEW_CATEGORY_BEHAVIOR[example['category']]}"
    return text


def build_meta_prompt(trajectory, exemplars, max_history=20, categories=CATEGORIES):
    # OPRO shows the top prompts in ascending order, so the best ones sit next to the instruction.
    top = sorted(trajectory, key=lambda t: t["score"])[-max_history:]
    history = "\n\n".join(f"text:\n{_shown(t['system_prompt'])}\nscore:\n{round(100 * t['score'])}" for t in top)
    head = META_PROMPT_HEAD
    extra = [NEW_CATEGORY_BEHAVIOR[c] for c in categories if c in NEW_CATEGORY_BEHAVIOR]
    if extra:  # right after the task description, before the scored prompts
        head = head.replace("\n\nBelow", " It is also tested on these multi-turn cases: " + " ".join(extra)
                            + "\n\nBelow", 1)
    parts = [head, history]
    if exemplars:
        parts.append("Below are some example tasks and the expected behavior.\n\n"
                     + "\n\n".join(render_exemplar(e) for e in exemplars))
    parts.append(META_PROMPT_TAIL)
    return "\n\n".join(parts)


def parse_instruction(text):
    match = re.search(r"<INS>(.*?)</INS>", text or "", re.DOTALL)
    return match.group(1).strip() if match else None


def _categories(examples):
    return tuple(dict.fromkeys(e["category"] for e in examples))


def stratified_subset(examples, per_category, rng):
    subset = []
    for category in _categories(examples):
        pool = [e for e in examples if e["category"] == category]
        subset.extend(rng.sample(pool, min(per_category, len(pool))))
    return subset


def optimize(adapter, optimizer_lm, train, val, rounds=5, k=8, score_per_category=16,
             n_exemplars=3, max_history=20, regression_penalty=0.0, finalists=3,
             promotion_margin=0.02, seed=SEED):
    rng = random.Random(seed)
    categories = _categories(train)
    # A fixed scoring set keeps trajectory scores comparable from step to step.
    score_set = stratified_subset(train, score_per_category, rng)
    baseline_train = category_accuracy(adapter.evaluate(score_set, ""), categories)
    trajectory = [{"system_prompt": "", "round": -1, "train_accuracy": baseline_train,
                   "score": heuristic_score(baseline_train, baseline_train, regression_penalty)}]
    history = []
    for round_idx in range(rounds):
        exemplars = rng.sample(train, min(n_exemplars, len(train)))
        meta_prompt = build_meta_prompt(trajectory, exemplars, max_history, categories)
        seen = {t["system_prompt"] for t in trajectory}
        new = []
        for _ in range(k):
            try:
                text = parse_instruction(optimizer_lm(meta_prompt))
            except openai.APIError as error:  # a lost proposal only shrinks this step; crashing loses the whole run
                print(f"  optimizer call failed, skipping this candidate: {error!r}", flush=True)
                continue
            if text and text not in seen:
                seen.add(text)
                new.append(text)
        entry = {"round": round_idx, "proposed": k, "new_prompts": len(new), "candidates": []}
        history.append(entry)
        print(f"Round {round_idx}: {len(new)} new prompts, best train score "
              f"{max(t['score'] for t in trajectory):.4f}", flush=True)
        for text in new:
            accuracy = category_accuracy(adapter.evaluate(score_set, text), categories)
            scored = {"system_prompt": text, "round": round_idx, "train_accuracy": accuracy,
                      "score": heuristic_score(accuracy, baseline_train, regression_penalty)}
            trajectory.append(scored)
            entry["candidates"].append(scored)
            print(f"  candidate train score {scored['score']:.4f} {accuracy}", flush=True)

    # Train scores were what the optimizer climbed, so pick the final prompt on validation.
    baseline_val = category_accuracy(adapter.evaluate(val, ""), categories)
    best = {"system_prompt": "", "val_accuracy": baseline_val,
            "score": heuristic_score(baseline_val, baseline_val, regression_penalty)}
    top = sorted((t for t in trajectory if t["system_prompt"]), key=lambda t: t["score"])[-finalists:]
    for t in reversed(top):
        accuracy = category_accuracy(adapter.evaluate(val, t["system_prompt"]), categories)
        t["val_accuracy"] = accuracy
        t["val_score"] = heuristic_score(accuracy, baseline_val, regression_penalty)
        print(f"Finalist val score {t['val_score']:.4f} {accuracy}", flush=True)
        if t["val_score"] > best["score"] + promotion_margin:
            best = {"system_prompt": t["system_prompt"], "val_accuracy": accuracy, "score": t["val_score"]}
    return best, baseline_val, trajectory, history


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="GLM-5.3")
    parser.add_argument("--optimizer-model", help="ARC model that writes new prompts; defaults to --model.")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--candidates", type=int, default=8, help="Prompts generated per step (OPRO uses 8).")
    parser.add_argument("--score-per-category", type=int, default=16,
                        help="Train examples per category in the fixed scoring set.")
    parser.add_argument("--exemplars", type=int, default=3, help="Task exemplars shown in each meta-prompt.")
    parser.add_argument("--max-history", type=int, default=20, help="Top earlier prompts shown in the meta-prompt.")
    parser.add_argument("--finalists", type=int, default=3, help="Top train-scored prompts compared on validation.")
    parser.add_argument("--regression-penalty", type=float, default=0.0,
                        help="Score penalty per point a category drops below the no-prompt baseline.")
    parser.add_argument("--promotion-margin", type=float, default=0.02,
                        help="Validation gain over no prompt needed to choose a finalist.")
    parser.add_argument("--temperature", type=float, default=1.0, help="Optimizer sampling temperature.")
    parser.add_argument("--categories", nargs="+", default=list(CATEGORIES),
                        help="BFCL categories to optimize on (default: multi_turn_base irrelevance).")
    parser.add_argument("--output-suffix", default="",
                        help="Appended to the run folder, e.g. -all5, so a new run never reuses a saved checkpoint.")
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    categories = tuple(args.categories)
    # Separate from output/<model>/ so OPRO runs never overwrite GEPA results.
    run_dir = PROJECT_ROOT / "output" / "opro" / f"{args.model}{args.output_suffix}"
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "log.txt", "a", encoding="utf-8")  # append, so a resumed run keeps the earlier log
    sys.stdout, sys.stderr = _Tee(sys.stdout, log), _Tee(sys.stderr, log)

    settings = load_settings()
    configure_bfcl_client(settings)  # must run before bfcl_eval is imported
    client = create_arc_client(settings).with_options(timeout=600, max_retries=1)
    optimizer_model = args.optimizer_model or args.model

    def optimizer_lm(prompt):
        # Thinking off for the same reason as the GEPA script: ARC's 8000-token cap can leave content empty.
        response = client.chat.completions.create(
            model=optimizer_model, messages=[{"role": "user", "content": prompt}],
            temperature=args.temperature,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        content = response.choices[0].message.content
        if not content:
            print(f"  optimizer reply was empty (finish_reason={response.choices[0].finish_reason})", flush=True)
        return content or ""

    train, val, test = load_examples(categories)
    print(f"Split sizes: train={len(train)} val={len(val)} test={len(test)}")
    adapter = BFCLSystemPromptAdapter(args.model, args.workers)
    checkpoint = Checkpoint(run_dir / "checkpoint.jsonl")
    print(f"Checkpoint: {len(checkpoint.rollouts)} rollouts and "
          f"{sum(map(len, checkpoint.replies.values()))} optimizer replies already saved", flush=True)
    adapter.run_one = checkpoint.wrap_run_one(adapter.run_one)

    best, baseline_val, trajectory, history = optimize(
        adapter, checkpoint.wrap_lm(optimizer_lm, optimizer_model), train, val,
        rounds=args.rounds, k=args.candidates, score_per_category=args.score_per_category,
        n_exemplars=args.exemplars, max_history=args.max_history,
        regression_penalty=args.regression_penalty, finalists=args.finalists,
        promotion_margin=args.promotion_margin,
    )

    baseline_test = category_accuracy(adapter.evaluate(test, ""), categories)
    optimized_test = (category_accuracy(adapter.evaluate(test, best["system_prompt"]), categories)
                      if best["system_prompt"] else baseline_test)
    report = {
        "method": "opro",
        "model": args.model,
        "categories": list(categories),
        "optimizer_model": optimizer_model,
        "best_system_prompt": best["system_prompt"],
        "val_accuracy": {"baseline": baseline_val, "optimized": best["val_accuracy"]},
        "test_accuracy": {"baseline": baseline_test, "optimized": optimized_test},
        "trajectory": trajectory,
        "history": history,
    }
    (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
