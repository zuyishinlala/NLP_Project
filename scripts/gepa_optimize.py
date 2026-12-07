"""Optimize a system prompt on BFCL multi_turn_base + irrelevance by reflective hill climbing.

Each round: run the best prompt on a train minibatch, give its failure traces plus a
replay sample of rollouts from earlier prompts (off-policy data) to a reflection LLM
that proposes K new prompts, screen each on the same minibatch, score the
survivors on validation, and promote the best one if it beats the current best by a margin. The held-out test split is evaluated once at the end.

Run: .venv/bin/python -m scripts.gepa_optimize --model GLM-5.3
Writes output/<model>/log.txt (everything printed) and output/<model>/report.json.
"""

import argparse
import copy
import json
import random
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import openai
from gepa.strategies.instruction_proposal import InstructionProposalSignature

from core.config import PROJECT_ROOT, load_settings
from llm.client import configure_bfcl_client, create_arc_client


CATEGORIES = ("multi_turn_base", "irrelevance")
TRAIN_FRACTION, VAL_FRACTION = 0.4, 0.2  # the rest is the held-out test split
SEED = 0
# shortcut: traces are cut to this many characters per field, raise it if the reflection model needs more context.
MAX_TRACE_CHARS = 6000
GENERAL_RULES_PROMPT = (
    InstructionProposalSignature.default_prompt_template
    + "\n\nWrite general rules about how and when to use tools. Do not mention specific "
    "tasks, file names, people, or values from these examples; the instruction will be "
    "tested on different tasks. Do not specify an output format, JSON layout, or "
    "tool-call examples: tool calls go through the native function-calling interface, "
    "and models that follow such a format write calls as text that is never executed."
)
REFLECTION_PROMPT = GENERAL_RULES_PROMPT + (
    " Some examples were produced by earlier versions of the "
    "instruction (see 'System Prompt Used' and 'Score'); keep what made those versions "
    "succeed and avoid what made them fail."
)
DIAGNOSIS_PROMPT = """You are an error-analysis agent diagnosing failures of a tool-calling assistant on BFCL tasks.

## Current System Prompt
```
{current_prompt}
```

## Previous Rounds
{history_summary}

## Rollouts to Analyze (current failures + off-policy replays)
{rollouts_text}

Produce a concise diagnostic report (no full system prompt yet):
1. Group failures into 2-5 recurring root-cause patterns (e.g., false-positive calls on irrelevant requests, missing precondition recovery, redundant state-changing calls, parameter/verbatim fidelity).
2. Note any regressions or what earlier prompts got right/wrong in the replayed rollouts.
3. Recommend 2-5 concrete, general rule additions, clarifications, or deletions.
Do NOT mention specific task names, file names, people, or values. Do NOT recommend output formats, JSON schemas, or tool-call syntax examples (tool calls use the native function-calling API)."""

SYNTHESIS_PROMPT = """Revise the assistant's system prompt based strictly on the diagnostic report below.

## Current System Prompt
```
{current_prompt}
```

## Diagnostic Report
{diagnosis}

Rules:
- Keep working guidance from the current prompt, fix the diagnosed failure patterns, and prune redundant or overly specific text.
- Write general rules about how and when to use tools; do not mention specific tasks, file names, people, or values.
- Do not specify an output format, JSON layout, or tool-call examples: tool calls go through the native function-calling interface, and models that follow such a format write calls as text that is never executed.
{length_rule}
Provide the complete revised system prompt inside ``` blocks."""


def split_ids(ids, seed=SEED):
    ids = sorted(ids)
    random.Random(seed).shuffle(ids)
    n_train = round(len(ids) * TRAIN_FRACTION)
    n_val = round(len(ids) * VAL_FRACTION)
    return ids[:n_train], ids[n_train : n_train + n_val], ids[n_train + n_val :]


def load_examples(categories=CATEGORIES):
    from bfcl_eval.utils import load_dataset_entry, load_ground_truth_entry

    ground_truth = {}
    for category in categories:
        if category != "irrelevance":
            for entry in load_ground_truth_entry(category):
                ground_truth[entry["id"]] = entry["ground_truth"]
    splits = ([], [], [])
    for category in categories:
        by_id = {entry["id"]: entry for entry in load_dataset_entry(category)}
        for split, ids in zip(splits, split_ids(by_id)):
            split.extend(
                {"category": category, "entry": by_id[i], "ground_truth": ground_truth.get(i)}
                for i in ids
            )
    return splits


def _clip(value):
    return (value if isinstance(value, str) else json.dumps(value, default=str))[:MAX_TRACE_CHARS]


def _summarize_inference_log(outputs):
    """Render BFCL's multi-turn inference_log as plain turns so harness keys never leak into prompts."""
    if not isinstance(outputs, list) or not any(
        isinstance(turn, dict) and "begin_of_turn_query" in turn for turn in outputs
    ):
        return outputs
    lines = []
    turn_idx = 0
    for item in outputs:
        if not isinstance(item, dict) or "begin_of_turn_query" not in item:
            continue
        turn_idx += 1
        user_text = " ".join(
            m.get("content", "") for m in item.get("begin_of_turn_query", []) if isinstance(m, dict)
        )
        lines.append(f"Turn {turn_idx} user: {user_text}")
        for key, step in item.items():
            if not key.startswith("step_") or not isinstance(step, list):
                continue
            for msg in step:
                if not isinstance(msg, dict) or msg.get("role") == "handler_log":
                    continue
                role, content = msg.get("role", ""), msg.get("content", "")
                if role == "assistant" and isinstance(content, list):
                    lines.append(f"  assistant tool_calls: {json.dumps(content, default=str)}")
                else:
                    lines.append(f"  {role}: {content}")
    return "\n".join(lines)


class BFCLSystemPromptAdapter:
    """Runs BFCL examples with a given system prompt (and optional representation program)."""

    def __init__(self, model, workers):
        from bfcl_eval.model_handler.api_inference.openai_completion import (
            OpenAICompletionsHandler,
        )

        class SystemPromptHandler(OpenAICompletionsHandler):
            def __init__(self, *args, program=None, verifier=None, **kwargs):
                super().__init__(*args, **kwargs)
                self.program = program
                self.verifier = verifier
                self._is_multi_turn = False
                self._turn_retries = 0
                self._turn_start_idx = 0
                self._verifier_stats = {
                    "checks": 0,
                    "retries": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "latency": 0.0,
                    "feedbacks": [],
                }

            def _pre_query_processing_FC(self, inference_data, test_entry):
                self._is_multi_turn = "involved_classes" in test_entry
                return super()._pre_query_processing_FC(inference_data, test_entry)

            def add_first_turn_message_FC(self, inference_data, first_turn_message):
                if self.system_prompt:
                    first_turn_message = [
                        {"role": "system", "content": self.system_prompt},
                        *first_turn_message,
                    ]
                inference_data = super().add_first_turn_message_FC(inference_data, first_turn_message)
                self._turn_retries = 0
                self._turn_start_idx = 1 if self.system_prompt else 0
                return inference_data

            def _add_next_turn_user_message_FC(self, inference_data, user_message):
                self._turn_retries = 0
                self._turn_start_idx = len(inference_data["message"])
                return super()._add_next_turn_user_message_FC(inference_data, user_message)

            def _query_FC(self, inference_data):
                api_response, query_latency = super()._query_FC(inference_data)
                if self.verifier is None or not self._is_multi_turn:
                    return api_response, query_latency
                msg = api_response.choices[0].message
                if getattr(msg, "tool_calls", None) or self._turn_retries >= self.verifier.max_retries:
                    return api_response, query_latency
                # Model returned plain text to end the turn; verify completion before BFCL advances.
                turn_messages = inference_data["message"][self._turn_start_idx :]
                if not self.verifier.should_verify(turn_messages):
                    return api_response, query_latency
                prior_start = 1 if self.system_prompt else 0
                draft_reply = msg.content or ""
                verdict = self.verifier.verify_turn(
                    client=self.client,
                    turn_messages=turn_messages,
                    draft_reply=draft_reply,
                    tools=inference_data.get("tools", []),
                    prior_messages=inference_data["message"][prior_start : self._turn_start_idx],
                )
                self._verifier_stats["checks"] += 1
                self._verifier_stats["input_tokens"] += verdict.get("input_tokens", 0)
                self._verifier_stats["output_tokens"] += verdict.get("output_tokens", 0)
                self._verifier_stats["latency"] += verdict.get("latency", 0.0)
                if verdict["ok"]:
                    return api_response, query_latency
                self._turn_retries += 1
                self._verifier_stats["retries"] += 1
                self._verifier_stats["feedbacks"].append(verdict["feedback"])
                # Keep role alternation valid (assistant -> user -> next assistant) for OpenAI APIs.
                inference_data["message"].append(
                    {"role": "assistant", "content": draft_reply or "(no response)"}
                )
                inference_data["message"].append(
                    {"role": "user", "content": self.verifier.format_nudge(verdict["feedback"])}
                )
                retry_response, retry_latency = super()._query_FC(inference_data)
                return retry_response, query_latency + retry_latency

            def _compile_tools(self, inference_data, test_entry):
                inference_data = super()._compile_tools(inference_data, test_entry)
                if self.program is not None:
                    inference_data["tools"] = self.program.apply_tools(inference_data["tools"])
                return inference_data

            def _add_execution_results_FC(self, inference_data, execution_results, model_response_data):
                if self.program is not None:
                    calls = model_response_data.get("model_responses") or []
                    tool_names = [
                        next(iter(call.keys()), "") if isinstance(call, dict) else ""
                        for call in calls
                    ]
                    execution_results = [
                        self.program.apply_observation(
                            res, tool_names[i] if i < len(tool_names) else ""
                        )
                        for i, res in enumerate(execution_results)
                    ]
                return super()._add_execution_results_FC(
                    inference_data, execution_results, model_response_data
                )

        self.handler_class = SystemPromptHandler
        self.model = model
        self.workers = workers

    def run_one(self, example, system_prompt, program=None, verifier=None):
        from bfcl_eval.eval_checker import eval_runner
        from bfcl_eval.eval_checker.multi_turn_eval import multi_turn_utils

        # BFCL caches environment instances in module globals keyed by this name;
        # a unique name per rollout keeps repeated runs of a task from sharing state.
        run_name = f"gepa_{uuid.uuid4().hex}"
        handler = self.handler_class(
            model_name=self.model,
            temperature=0.001,
            registry_name=f"arc-{self.model}-FC",
            is_fc_model=True,
            system_prompt=system_prompt,
            program=program,
            verifier=verifier,
        )
        handler.model_name_underline_replaced = run_name
        # A single ARC call can take over a minute; retry transient failures here.
        handler.client = handler.client.with_options(timeout=300, max_retries=5)
        entry, category = example["entry"], example["category"]
        try:
            # Errors must propagate: scored as text answers they pass every irrelevance check.
            result, metadata = handler.inference(copy.deepcopy(entry), False, True)
            if category == "irrelevance":
                check = eval_runner._evaluate_single_relevance_entry(
                    handler, entry["id"], result, entry, run_name, category
                )
            else:
                check = eval_runner._evaluate_single_multi_turn_entry(
                    handler,
                    entry["id"],
                    result,
                    example["ground_truth"],
                    copy.deepcopy(entry),
                    run_name,
                    category,
                )
        finally:
            handler.client.close()  # each rollout builds its own client; free its sockets now, not at garbage collection
            for key in list(vars(multi_turn_utils)):
                if run_name in key:
                    vars(multi_turn_utils).pop(key, None)

        valid = bool(check["valid"])
        if category == "irrelevance":
            inputs = {"user_request": entry["question"], "available_functions": entry["function"]}
            outputs = result
            feedback = (
                "Correct: the assistant answered without calling a function."
                if valid
                else "Wrong: none of the available functions can fulfil this request, so "
                "the assistant should have replied in text without calling any function."
            )
        else:
            inputs = {"user_turns": entry["question"], "involved_classes": entry["involved_classes"]}
            outputs = _summarize_inference_log(metadata.get("inference_log", result))
            feedback = (
                "Correct: the final environment state and execution results match."
                if valid
                else f"Wrong. Checker result: {_clip(check.get('error'))}. "
                f"Expected function calls per turn: {_clip(example['ground_truth'])}"
            )
        rollout = {
            "id": entry["id"],
            "category": category,
            "score": float(valid),
            "record": {
                "Inputs": _clip(inputs),
                "Generated Outputs": _clip(outputs),
                "Feedback": feedback,
            },
        }
        if verifier is not None:
            rollout["verifier"] = dict(handler._verifier_stats)
        return rollout

    def run_one_reconnecting(self, example, system_prompt, waits=(30, 60, 120, 240), **kwargs):
        """Reruns a rollout from scratch after a lost connection; the SDK's own retries give up within seconds."""
        for wait in waits:
            try:
                return self.run_one(example, system_prompt, **kwargs)
            except openai.APIConnectionError as error:
                print(f"  connection lost ({error.__cause__!r}); retrying this rollout in {wait}s", flush=True)
                time.sleep(wait)
        return self.run_one(example, system_prompt, **kwargs)  # still down after ~7 minutes: let the error stop the run

    def evaluate(self, examples, system_prompt, program=None, verifier=None):
        kwargs = {}
        if program is not None:
            kwargs["program"] = program
        if verifier is not None:
            kwargs["verifier"] = verifier
        with ThreadPoolExecutor(self.workers) as pool:
            return list(pool.map(lambda example: self.run_one_reconnecting(example, system_prompt, **kwargs), examples))


def category_accuracy(rollouts, categories=CATEGORIES):
    return {
        category: sum(r["score"] for r in rollouts if r["category"] == category)
        / max(1, sum(r["category"] == category for r in rollouts))
        for category in categories
    }


def heuristic_score(accuracy, baseline, regression_penalty):
    """Mean per-category accuracy, minus a penalty for each category that drops below baseline."""
    regression = sum(max(0.0, baseline[c] - accuracy[c]) for c in accuracy)
    return sum(accuracy.values()) / len(accuracy) - regression_penalty * regression


def format_history_summary(history, baseline):
    if not history:
        return f"Baseline val accuracy: {baseline}. No prior rounds."
    lines = [f"Baseline val accuracy: {baseline}"]
    for h in history:
        scored = [c for c in h.get("candidates", []) if "score" in c]
        best_c = max(scored, key=lambda c: c["score"], default=None)
        best_info = (
            f"top_val={best_c['val_accuracy']} score={best_c['score']:.4f}"
            if best_c
            else "no candidate passed minibatch screen"
        )
        lines.append(
            f"- Round {h['round']}: {h['minibatch_failures']} failures, {best_info}, promoted={h['promoted']}"
        )
    return "\n".join(lines)


def diagnose_failures(reflection_lm, system_prompt, rollouts, history_summary=""):
    """Analysis step (AutoIndex-style): summarize recurring error modes before proposing edits."""
    blocks = []
    for idx, r in enumerate(rollouts, 1):
        rec = r["record"]
        used = r.get("behavior_prompt") or "(none)"
        blocks.append(
            f"### Example {idx} (category={r.get('category', '?')}, score={r['score']}, "
            f"prompt_chars={len(r.get('behavior_prompt') or '')})\n"
            f"Prompt excerpt: {used[:300]}\n"
            f"Inputs: {rec['Inputs']}\n"
            f"Outputs: {rec['Generated Outputs']}\n"
            f"Feedback: {rec['Feedback']}"
        )
    prompt = DIAGNOSIS_PROMPT.format(
        current_prompt=system_prompt or "(no system prompt)",
        history_summary=history_summary or "(none)",
        rollouts_text="\n\n".join(blocks),
    )
    try:
        return (reflection_lm(prompt) or "").strip()
    except openai.APIError as error:  # fall back to single-stage reflection instead of aborting the run
        print(f"  diagnosis call failed, falling back to single-stage: {error!r}", flush=True)
        return ""


def propose_candidates(
    reflection_lm, system_prompt, failures, k, diagnosis=None, max_prompt_chars=None
):
    """`failures` are rollouts tagged with the `behavior_prompt` that produced them."""
    length_rule = (
        f"- Keep the entire prompt concise and strictly under {max_prompt_chars} characters.\n"
        if max_prompt_chars
        else ""
    )
    if diagnosis:
        prompt = SYNTHESIS_PROMPT.format(
            current_prompt=system_prompt or "(no system prompt)",
            diagnosis=diagnosis,
            length_rule=length_rule,
        )
    else:
        template = REFLECTION_PROMPT + (f" {length_rule.strip()}" if length_rule else "")
        prompt = InstructionProposalSignature.prompt_renderer({
            "current_instruction_doc": system_prompt or "(no system prompt)",
            "dataset_with_feedback": [
                {**r["record"], "System Prompt Used": r["behavior_prompt"] or "(none)", "Score": r["score"]}
                for r in failures
            ],
            "prompt_template": template,
        })
    texts = []
    for _ in range(k):
        try:
            candidate = InstructionProposalSignature.output_extractor(reflection_lm(prompt))[
                "new_instruction"
            ]
        except openai.APIError as error:  # a lost proposal only shrinks this round; crashing loses the whole run
            print(f"  reflection call failed, skipping this candidate: {error!r}", flush=True)
            continue
        if max_prompt_chars and len(candidate) > max_prompt_chars:
            print(
                f"  candidate rejected for length ({len(candidate)} > {max_prompt_chars} chars)",
                flush=True,
            )
            continue
        texts.append(candidate)
    return [t for t in dict.fromkeys(texts) if t and t != system_prompt]  # drop empty and duplicate proposals


def optimize(
    adapter, reflection_lm, train, val, seed_prompt="", rounds=5, k=3,
    minibatch_size=16, regression_penalty=0.0, replay_size=8, promotion_margin=0.02,
    seed=SEED, two_stage=False, max_prompt_chars=None, categories=CATEGORIES,
):
    rng = random.Random(seed)
    baseline = category_accuracy(adapter.evaluate(val, seed_prompt), categories)
    best = {"system_prompt": seed_prompt, "val_accuracy": baseline,
            "score": heuristic_score(baseline, baseline, regression_penalty)}
    history = []
    # Replay buffer of train rollouts only; val rollouts never reach reflection, so selection stays unbiased.
    buffer = []
    for round_idx in range(rounds):
        minibatch = rng.sample(train, min(minibatch_size, len(train)))
        rollouts = adapter.evaluate(minibatch, best["system_prompt"])
        for r in rollouts:
            r["behavior_prompt"] = best["system_prompt"]
        failures = [r for r in rollouts if r["score"] < 1]
        past = [r for r in buffer if r["behavior_prompt"] != best["system_prompt"]]
        replay = rng.sample(past, min(replay_size, len(past)))
        buffer.extend(rollouts)
        entry = {"round": round_idx, "minibatch_failures": len(failures), "replayed": len(replay),
                 "candidates": [], "promoted": False}
        history.append(entry)
        print(f"Round {round_idx}: {len(failures)}/{len(minibatch)} minibatch failures, best score {best['score']:.4f}")
        if not failures:
            continue
        best_correct = sum(r["score"] for r in rollouts)
        diagnosis = None
        if two_stage:
            print(f"  diagnosing {len(failures)} failures + {len(replay)} replayed rollouts", flush=True)
            diagnosis = diagnose_failures(
                reflection_lm,
                best["system_prompt"],
                failures + replay,
                format_history_summary(history[:-1], baseline),
            )
            entry["diagnosis"] = diagnosis
            print(f"  synthesizing {k} candidate prompts from diagnosis ({len(diagnosis)} chars)", flush=True)
        else:
            print(f"  reflecting on {len(failures)} failures + {len(replay)} replayed rollouts", flush=True)
        for text in propose_candidates(
            reflection_lm,
            best["system_prompt"],
            failures + replay,
            k,
            diagnosis=diagnosis or None,
            max_prompt_chars=max_prompt_chars,
        ):
            # Screen on the same minibatch first; only candidates that beat the current prompt there get a full VAL run.
            print(f"  screening candidate on {len(minibatch)} train questions", flush=True)
            correct = sum(r["score"] for r in adapter.evaluate(minibatch, text))
            if correct <= best_correct:
                entry["candidates"].append({"system_prompt": text, "minibatch_correct": correct, "screened_out": True})
                print(f"  candidate screened out on minibatch ({correct:.0f} vs {best_correct:.0f} correct)")
                continue
            print(f"  passed screen ({correct:.0f} vs {best_correct:.0f}); running {len(val)} val questions", flush=True)
            accuracy = category_accuracy(adapter.evaluate(val, text), categories)
            candidate = {"system_prompt": text, "minibatch_correct": correct, "val_accuracy": accuracy,
                         "score": heuristic_score(accuracy, baseline, regression_penalty)}
            entry["candidates"].append(candidate)
            print(f"  candidate score {candidate['score']:.4f} {accuracy}")
        top = max((c for c in entry["candidates"] if "score" in c), key=lambda c: c["score"], default=None)
        if top and top["score"] > best["score"] + promotion_margin:
            best, entry["promoted"] = top, True
    return best, baseline, history


class _Tee:
    """Writes to the terminal and the log file; flushes each write so a crash keeps the log."""

    def __init__(self, terminal, log):
        self.terminal, self.log = terminal, log

    def write(self, text):
        self.terminal.write(text)
        self.log.write(text)
        self.log.flush()

    def flush(self):
        self.terminal.flush()
        self.log.flush()

    def __getattr__(self, name):
        return getattr(self.terminal, name)


def make_reflection_lm(client, model):
    def reflection_lm(prompt):
        messages = prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
        # ARC caps non-streaming replies at 8000 tokens; with thinking on, GLM spent them all on hidden reasoning
        # and returned empty content. shortcut: assumes a vLLM-served model, stream with a higher max_tokens if thinking is needed.
        response = client.chat.completions.create(
            model=model, messages=messages,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        content = response.choices[0].message.content
        if not content:  # e.g. a reasoning model that spent its whole reply on hidden thinking
            print(f"  reflection reply was empty (finish_reason={response.choices[0].finish_reason})", flush=True)
        return content or ""

    return reflection_lm


def start_run_log(run_dir, append=False):
    """Create run_dir and copy everything printed (stdout and stderr) into run_dir/log.txt."""
    run_dir.mkdir(parents=True, exist_ok=True)
    log = open(run_dir / "log.txt", "a" if append else "w", encoding="utf-8")
    sys.stdout, sys.stderr = _Tee(sys.stdout, log), _Tee(sys.stderr, log)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="GLM-5.3")
    parser.add_argument("--reflection-model", help="ARC model that rewrites the prompt; defaults to --model.")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--candidates", type=int, default=3, help="Prompts proposed per round (K).")
    parser.add_argument("--regression-penalty", type=float, default=0.0,
                        help="Score penalty per point a category drops below the no-prompt baseline.")
    parser.add_argument("--replay-size", type=int, default=8,
                        help="Rollouts from earlier prompts added to each reflection (0 = on-policy only).")
    parser.add_argument("--promotion-margin", type=float, default=0.02,
                        help="Validation score gain needed to replace the best prompt; 0.02 is about 2 more "
                        "correct validation examples in either category.")
    parser.add_argument("--minibatch-size", type=int, default=16)
    parser.add_argument("--categories", nargs="+", default=list(CATEGORIES),
                        help="BFCL categories to optimize on (default: multi_turn_base irrelevance).")
    parser.add_argument("--two-stage", action="store_true",
                        help="Decouple reflection into Diagnose (failure clustering) -> Synthesize (prompt edits).")
    parser.add_argument("--max-prompt-chars", type=int, default=None,
                        help="Reject candidate prompts longer than this character budget.")
    parser.add_argument("--workers", type=int, default=5, choices=range(1, 11))
    args = parser.parse_args()

    categories = tuple(args.categories)
    suffix = "-two-stage" if args.two_stage else ""
    run_dir = PROJECT_ROOT / "output" / f"{args.model}{suffix}"
    start_run_log(run_dir)

    settings = load_settings()
    configure_bfcl_client(settings)  # must run before bfcl_eval is imported
    # Reflection prompts are long (~16 failure traces), so allow a slow reply but give up after one retry.
    client = create_arc_client(settings).with_options(timeout=600, max_retries=1)
    reflection_model = args.reflection_model or args.model
    reflection_lm = make_reflection_lm(client, reflection_model)

    train, val, test = load_examples(categories)
    print(f"Split sizes: train={len(train)} val={len(val)} test={len(test)}")
    adapter = BFCLSystemPromptAdapter(args.model, args.workers)

    best, baseline_val, history = optimize(
        adapter, reflection_lm, train, val,
        rounds=args.rounds, k=args.candidates,
        minibatch_size=args.minibatch_size, regression_penalty=args.regression_penalty,
        replay_size=args.replay_size, promotion_margin=args.promotion_margin,
        two_stage=args.two_stage, max_prompt_chars=args.max_prompt_chars, categories=categories,
    )

    baseline_test = category_accuracy(adapter.evaluate(test, ""), categories)
    optimized_test = (
        category_accuracy(adapter.evaluate(test, best["system_prompt"]), categories)
        if best["system_prompt"]
        else baseline_test
    )
    report = {
        "model": args.model,
        "reflection_model": reflection_model,
        "two_stage": args.two_stage,
        "max_prompt_chars": args.max_prompt_chars,
        "categories": list(categories),
        "best_system_prompt": best["system_prompt"],
        "val_accuracy": {"baseline": baseline_val, "optimized": best["val_accuracy"]},
        "test_accuracy": {"baseline": baseline_test, "optimized": optimized_test},
        "history": history,
    }
    (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
