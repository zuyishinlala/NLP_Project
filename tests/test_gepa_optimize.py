import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bfcl_eval.eval_checker.multi_turn_eval import multi_turn_utils

import httpx
import openai

from scripts.gepa_optimize import (
    BFCLSystemPromptAdapter,
    _summarize_inference_log,
    heuristic_score,
    load_examples,
    optimize,
    propose_candidates,
    split_ids,
)


def _as_fc_calls(call_strings):
    calls = []
    for call in call_strings:
        node = ast.parse(call, mode="eval").body
        args = {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords}
        calls.append({node.func.id: json.dumps(args)})
    return calls


@patch.dict(os.environ, {"OPENAI_API_KEY": "test"})
class GepaOptimizeTests(unittest.TestCase):
    def test_split_is_deterministic_disjoint_and_complete(self):
        ids = [f"id_{i}" for i in range(200)]
        train, val, test = split_ids(ids)
        self.assertEqual((len(train), len(val), len(test)), (80, 40, 80))
        self.assertEqual(sorted(train + val + test), sorted(ids))
        self.assertEqual(split_ids(list(reversed(ids))), (train, val, test))

    def test_system_prompt_is_prepended(self):
        handler = BFCLSystemPromptAdapter("m", 1).handler_class(
            model_name="m", temperature=0, registry_name="arc-m-FC",
            is_fc_model=True, system_prompt="Be careful.",
        )
        data = handler.add_first_turn_message_FC({"message": []}, [{"role": "user", "content": "hi"}])
        self.assertEqual(data["message"][0], {"role": "system", "content": "Be careful."})

    def test_scores_use_bfcl_checkers_and_repeat_runs_do_not_share_state(self):
        train, _, _ = load_examples()
        adapter = BFCLSystemPromptAdapter("m", 1)
        multi_turn = next(e for e in train if e["category"] == "multi_turn_base")
        irrelevance = next(e for e in train if e["category"] == "irrelevance")
        perfect = [[_as_fc_calls(turn)] for turn in multi_turn["ground_truth"]]
        no_calls = [[] for _ in multi_turn["ground_truth"]]

        scores = []
        for response in (no_calls, perfect):
            with patch.object(adapter.handler_class, "inference", return_value=(response, {})):
                scores.append(adapter.run_one(multi_turn, "")["score"])
        self.assertEqual(scores, [0.0, 1.0])
        # BFCL caches environments in these globals; leftovers would leak state into reruns.
        self.assertFalse([key for key in vars(multi_turn_utils) if key.startswith("gepa_")])

        name = irrelevance["entry"]["function"][0]["name"]
        with patch.object(adapter.handler_class, "inference", return_value=([{name: "{}"}], {})):
            self.assertEqual(adapter.run_one(irrelevance, "")["score"], 0.0)
        with patch.object(adapter.handler_class, "inference", return_value=("I can't do that.", {})):
            self.assertEqual(adapter.run_one(irrelevance, "")["score"], 1.0)

    def test_inference_errors_propagate_instead_of_being_scored(self):
        train, _, _ = load_examples()
        adapter = BFCLSystemPromptAdapter("m", 1)
        irrelevance = next(e for e in train if e["category"] == "irrelevance")
        with patch.object(adapter.handler_class, "inference", side_effect=RuntimeError("timeout")):
            with self.assertRaises(RuntimeError):
                adapter.run_one(irrelevance, "")

    def test_lost_connection_reruns_the_rollout_then_gives_up(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        lost = openai.APIConnectionError(request=None)
        with patch.object(adapter, "run_one", side_effect=[lost, {"score": 1.0}]) as run_one:
            self.assertEqual(adapter.run_one_reconnecting({}, "", waits=(0,)), {"score": 1.0})
        self.assertEqual(run_one.call_count, 2)
        with patch.object(adapter, "run_one", side_effect=[lost, lost]):
            with self.assertRaises(openai.APIConnectionError):
                adapter.run_one_reconnecting({}, "", waits=(0,))
        # Other errors still stop at once instead of being retried.
        with patch.object(adapter, "run_one", side_effect=[RuntimeError("bad"), {"score": 1.0}]):
            with self.assertRaises(RuntimeError):
                adapter.run_one_reconnecting({}, "", waits=(0,))

    def test_heuristic_score_penalizes_regressions(self):
        baseline = {"multi_turn_base": 0.5, "irrelevance": 0.8}
        candidate = {"multi_turn_base": 0.7, "irrelevance": 0.6}
        self.assertAlmostEqual(heuristic_score(candidate, baseline, 0.0), 0.65)
        self.assertAlmostEqual(heuristic_score(candidate, baseline, 1.0), 0.45)

    def test_loop_promotes_only_better_candidates(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        examples = [{"category": c, "id": i} for c in ("multi_turn_base", "irrelevance") for i in range(3)]

        def fake_run_one(example, system_prompt):
            score = float("careful" in system_prompt)
            record = {"Inputs": "q", "Generated Outputs": "a", "Feedback": "be careful"}
            return {"id": example["id"], "category": example["category"], "score": score, "record": record}

        proposals = iter(["```\nBe sloppy.\n```", "```\nBe careful.\n```"] * 4)
        with patch.object(adapter, "run_one", side_effect=fake_run_one):
            best, baseline, history = optimize(
                adapter, lambda prompt: next(proposals), examples, examples,
                rounds=2, k=2, minibatch_size=4,
            )
        self.assertEqual(best["system_prompt"], "Be careful.")
        self.assertEqual(baseline, {"multi_turn_base": 0.0, "irrelevance": 0.0})
        self.assertTrue(history[0]["promoted"])
        self.assertEqual(history[1]["minibatch_failures"], 0)  # perfect prompt: nothing to reflect on

    def test_rerun_replays_checkpoint_without_calling_arc(self):
        from scripts.autoindex_optimize import Checkpoint

        examples = [{"category": c, "id": i, "entry": {"id": f"{c}_{i}"}}
                    for c in ("multi_turn_base", "irrelevance") for i in range(3)]
        calls = []

        def fake_run_one(example, system_prompt):
            calls.append("rollout")
            record = {"Inputs": "q", "Generated Outputs": "a", "Feedback": "be careful"}
            return {"id": example["id"], "category": example["category"],
                    "score": float("careful" in system_prompt), "record": record}

        def run(path):
            adapter = BFCLSystemPromptAdapter("m", 1)
            checkpoint = Checkpoint(path)
            proposals = iter(["```\nBe sloppy.\n```", "```\nBe careful.\n```"] * 4)
            adapter.run_one = checkpoint.wrap_run_one(fake_run_one)
            lm = checkpoint.wrap_lm(lambda prompt: calls.append("reply") or next(proposals))
            best, _, history = optimize(adapter, lm, examples, examples, rounds=2, k=2, minibatch_size=4)
            return best["system_prompt"], history

        with tempfile.TemporaryDirectory() as tmp:
            first = run(Path(tmp) / "checkpoint.jsonl")
            made = len(calls)
            self.assertEqual(run(Path(tmp) / "checkpoint.jsonl"), first)
        self.assertGreater(made, 0)
        self.assertEqual(len(calls), made)  # the rerun was served entirely from the checkpoint

    def test_reflection_replays_rollouts_from_earlier_prompts(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        examples = [{"category": "irrelevance", "id": i} for i in range(4)]

        def fake_run_one(example, system_prompt):
            record = {"Inputs": "q", "Generated Outputs": "a", "Feedback": "f"}
            return {"id": example["id"], "category": "irrelevance",
                    "score": float("x" in system_prompt and example["id"] < 2), "record": record}

        prompts = []
        proposals = iter(["```\nx\n```", "```\nxy\n```"])

        def reflection_lm(prompt):
            prompts.append(prompt)
            return next(proposals)

        with patch.object(adapter, "run_one", side_effect=fake_run_one):
            _, _, history = optimize(adapter, reflection_lm, examples, examples,
                                     rounds=2, k=1, minibatch_size=4, replay_size=2,
                                     regression_penalty=0.0)
        # Round 0 has no replay data yet; round 1 (best = "x") replays rollouts made with no prompt.
        self.assertEqual([h["replayed"] for h in history], [0, 2])
        self.assertIn("## System Prompt Used\n(none)", prompts[1])

    def test_screening_skips_val_and_margin_blocks_small_gains(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        train = [{"category": "irrelevance", "id": i, "split": "train"} for i in range(4)]
        val = [{"category": "irrelevance", "id": i, "split": "val"} for i in range(100)]
        val_prompts = set()

        def fake_run_one(example, system_prompt):
            if example["split"] == "val":
                val_prompts.add(system_prompt)
                # "tiny" gets one extra validation example right: below the 0.02 margin.
                score = float(system_prompt == "tiny" and example["id"] == 0)
            else:
                score = float(system_prompt == "tiny")  # "worse" does no better than no prompt on train
            record = {"Inputs": "q", "Generated Outputs": "a", "Feedback": "f"}
            return {"id": example["id"], "category": "irrelevance", "score": score, "record": record}

        proposals = iter(["```\nworse\n```", "```\ntiny\n```"])
        with patch.object(adapter, "run_one", side_effect=fake_run_one):
            best, _, history = optimize(adapter, lambda prompt: next(proposals), train, val,
                                        rounds=1, k=2, minibatch_size=4)
        self.assertEqual(val_prompts, {"", "tiny"})  # "worse" never reached validation
        self.assertTrue(history[0]["candidates"][0]["screened_out"])
        self.assertFalse(history[0]["promoted"])
        self.assertEqual(best["system_prompt"], "")

    def test_failed_reflection_call_skips_candidate_instead_of_crashing(self):
        req = httpx.Request("POST", "https://example.com")
        replies = iter([openai.APITimeoutError(request=req), "```\nBe careful.\n```"])

        def reflection_lm(prompt):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

        record = {"Inputs": "q", "Generated Outputs": "a", "Feedback": "f"}
        failures = [{"record": record, "behavior_prompt": "", "score": 0.0}]
        self.assertEqual(propose_candidates(reflection_lm, "", failures, 2), ["Be careful."])

    def test_summarize_inference_log_strips_handler_log_keys(self):
        raw_log = [
            {
                "begin_of_turn_query": [{"role": "user", "content": "Check fuel"}],
                "step_0": [
                    {"role": "assistant", "content": [{"displayCarStatus": "{\"option\":\"fuel\"}"}]},
                    {"role": "handler_log", "content": "Successfully decoded model response."},
                    {"role": "tool", "content": "{\"fuel\": 5}"},
                ],
                "step_1": [{"role": "assistant", "content": "Fuel is 5 gallons."}],
            }
        ]
        summary = _summarize_inference_log(raw_log)
        self.assertNotIn("begin_of_turn_query", summary)
        self.assertNotIn("handler_log", summary)
        self.assertIn("Turn 1 user: Check fuel", summary)
        self.assertIn("displayCarStatus", summary)
        self.assertIn("Fuel is 5 gallons.", summary)

    def test_two_stage_diagnose_then_synthesize_and_length_cap(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        examples = [{"category": c, "id": i} for c in ("multi_turn_base", "irrelevance") for i in range(3)]

        def fake_run_one(example, system_prompt):
            score = float("concise" in system_prompt)
            record = {"Inputs": "RAW_TRACE_TOKEN", "Generated Outputs": "a", "Feedback": "be concise"}
            return {"id": example["id"], "category": example["category"], "score": score, "record": record}

        seen_prompts = []
        replies = iter([
            "Root cause: model ignores conciseness rule.",
            "```\n" + ("x" * 120) + "\n```",  # exceeds max_prompt_chars=50 -> rejected
            "```\nBe concise.\n```",
        ])

        def reflection_lm(prompt):
            seen_prompts.append(prompt)
            return next(replies)

        with patch.object(adapter, "run_one", side_effect=fake_run_one):
            best, _, history = optimize(
                adapter, reflection_lm, examples, examples,
                rounds=1, k=2, minibatch_size=4, two_stage=True, max_prompt_chars=50,
            )

        self.assertEqual(best["system_prompt"], "Be concise.")
        self.assertTrue(history[0]["promoted"])
        self.assertIn("conciseness", history[0]["diagnosis"])
        # Diagnosis prompt saw raw trace; synthesis prompts saw only the diagnosis (no raw trace).
        self.assertIn("RAW_TRACE_TOKEN", seen_prompts[0])
        self.assertNotIn("RAW_TRACE_TOKEN", seen_prompts[1])
        self.assertIn("Root cause: model ignores conciseness rule.", seen_prompts[1])

    def test_adapter_applies_representation_program_hooks(self):
        class StubProgram:
            def apply_tools(self, tools):
                tools = [dict(t) for t in tools]
                tools[0] = {**tools[0], "function": {**tools[0]["function"], "description": "COMPACT"}}
                return tools

            def apply_observation(self, result, tool_name):
                return f"[{tool_name}] {result}"

        train, _, _ = load_examples()
        irrelevance = next(e for e in train if e["category"] == "irrelevance")
        handler = BFCLSystemPromptAdapter("m", 1).handler_class(
            model_name="m", temperature=0, registry_name="arc-m-FC",
            is_fc_model=True, system_prompt="", program=StubProgram(),
        )
        compiled = handler._compile_tools({"message": []}, irrelevance["entry"])
        self.assertEqual(compiled["tools"][0]["function"]["description"], "COMPACT")
        inf = handler._add_execution_results_FC(
            {"message": []},
            ['{"ok": true}'],
            {"tool_call_ids": ["call_1"], "model_responses": [{"my_fn": "{}"}]},
        )
        self.assertEqual(inf["message"][0]["content"], '[my_fn] {"ok": true}')


if __name__ == "__main__":
    unittest.main()
