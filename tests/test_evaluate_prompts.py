import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hashlib

from scripts.evaluate_prompts import _hash, evaluate, sign_test
from scripts.gepa_optimize import BFCLSystemPromptAdapter, usage


def _examples(n=2):
    return [{"category": c, "entry": {"id": f"{c}_{i}"}, "ground_truth": None}
            for c in ("multi_turn_base", "irrelevance") for i in range(n)]


class EvaluatePromptsTests(unittest.TestCase):
    def test_repeats_resume_and_shared_prompts(self):
        calls = []

        def run_one(example, system_prompt):
            calls.append((example["entry"]["id"], system_prompt))
            # The first multi-turn example fails on the first pass only, so repeats disagree.
            fail = example["entry"]["id"] == "multi_turn_base_0" and calls.count(calls[-1]) == 1
            return {"id": example["entry"]["id"], "category": example["category"],
                    "score": 0.0 if fail else 1.0, "record": {}}

        adapter = BFCLSystemPromptAdapter("m", 1)
        prompts = {"none": ("", None), "opro": ("", None)}  # an empty optimized prompt must not be run twice
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "run_one", side_effect=run_one):
            path = Path(tmp) / "rollouts.jsonl"
            summary = evaluate(adapter, prompts, _examples(), 2, path, 1)
            self.assertEqual(len(calls), 8)  # 1 unique prompt x 2 repeats x 4 examples
            mt = summary["none"]["test_accuracy"]["multi_turn_base"]
            self.assertEqual(mt["runs"], [0.5, 1.0])
            self.assertEqual(mt["mean"], 0.75)
            self.assertAlmostEqual(mt["std"], 0.3536, places=4)
            for category, acc in summary["none"]["test_accuracy"].items():
                self.assertEqual(summary["opro"]["test_accuracy"][category]["runs"], acc["runs"])
                self.assertEqual(summary["opro"]["test_accuracy"][category]["vs_none"]["p_value"], 1.0)

            # A truncated last line (crash mid-write) is skipped; only the lost rollout is redone.
            lines = path.read_text().splitlines()
            path.write_text("\n".join(lines[:-1]) + "\n" + lines[-1][:10])
            evaluate(adapter, prompts, _examples(), 2, path, 1)
            self.assertEqual(len(calls), 9)
            self.assertEqual(sum(1 for l in path.read_text().splitlines() if l.startswith("{") and l.endswith("}")), 8)


    def test_programs_get_own_key_and_prompt_keys_are_unchanged(self):
        # Rollouts saved before programs existed were keyed by the prompt's hash alone.
        self.assertEqual(_hash("Be careful."), hashlib.sha256(b"Be careful.").hexdigest()[:16])
        code = "def transform_tools(tools):\n    return tools\n"
        self.assertNotEqual(_hash("", code), _hash(""))

        calls = []

        def run_one(example, system_prompt, program=None):
            calls.append(program)
            ok = program is not None or example["category"] == "multi_turn_base"
            return {"id": example["entry"]["id"], "category": example["category"],
                    "score": float(ok), "record": {}}

        adapter = BFCLSystemPromptAdapter("m", 1)
        methods = {"none": ("", None), "autoindex": ("", code)}
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "run_one", side_effect=run_one):
            summary = evaluate(adapter, methods, _examples(), 1, Path(tmp) / "rollouts.jsonl", 1)
        self.assertEqual(len(calls), 8)
        self.assertEqual(sum(c is not None for c in calls), 4)
        self.assertEqual(summary["none"]["group"], "prompt")
        self.assertEqual(summary["autoindex"]["group"], "program")
        self.assertEqual(summary["autoindex"]["test_accuracy"]["irrelevance"]["mean"], 1.0)
        self.assertEqual(summary["autoindex"]["test_accuracy"]["irrelevance"]["vs_none"],
                         {"wins": 2, "losses": 0, "p_value": 0.5})

    def test_usage_is_saved_and_averaged_skipping_older_rows(self):
        # Single-turn metadata holds numbers; multi-turn holds per-turn, per-step lists.
        self.assertEqual(usage({"input_token_count": 10, "output_token_count": 2, "latency": 1.5}),
                         {"input_tokens": 10, "output_tokens": 2, "latency": 1.5, "model_calls": 1})
        self.assertEqual(usage({"input_token_count": [[10, 20], [30]], "output_token_count": [[1, None], [3]],
                                "latency": [[1.0, 2.0], [3.0]]}),
                         {"input_tokens": 60, "output_tokens": 4, "latency": 6.0, "model_calls": 3})

        def run_one(example, system_prompt):
            n = 100 if example["entry"]["id"].endswith("0") else 300
            return {"id": example["entry"]["id"], "category": example["category"], "score": 1.0, "record": {},
                    "usage": {"input_tokens": n, "output_tokens": 5, "latency": 2.0, "model_calls": 1}}

        adapter = BFCLSystemPromptAdapter("m", 1)
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "run_one", side_effect=run_one):
            path = Path(tmp) / "rollouts.jsonl"
            # A repeat-0 row saved before usage was recorded: its score counts, its (missing) usage does not.
            path.write_text(json.dumps({"prompt_hash": _hash(""), "repeat": 0, "id": "irrelevance_0",
                                        "category": "irrelevance", "score": 0.0}) + "\n")
            summary = evaluate(adapter, {"none": ("", None)}, _examples(), 1, path, 1)
            self.assertIn('"latency": 2.0', path.read_text())
        irr = summary["none"]["test_accuracy"]["irrelevance"]
        self.assertEqual(irr["mean"], 0.5)
        self.assertEqual(irr["usage_rollouts"], 1)
        self.assertEqual(irr["usage_per_example"]["input_tokens"], 300)
        self.assertEqual(summary["none"]["test_accuracy"]["multi_turn_base"]["usage_per_example"]["input_tokens"], 200)

    def test_traces_go_to_a_side_file(self):
        def run_one(example, system_prompt):
            return {"id": example["entry"]["id"], "category": example["category"], "score": 0.0,
                    "error_type": "multi_turn:force_terminated", "record": {"Feedback": "Wrong."}}

        adapter = BFCLSystemPromptAdapter("m", 1)
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "run_one", side_effect=run_one):
            main, traces = Path(tmp) / "m" / "rollouts.jsonl", Path(tmp) / "m-traces" / "rollouts.jsonl"
            main.parent.mkdir()
            evaluate(adapter, {"none": ("", None)}, _examples(1), 1, main, 1, traces)
            main_rows = [json.loads(l) for l in main.read_text().splitlines()]
            trace_rows = [json.loads(l) for l in traces.read_text().splitlines()]
        self.assertEqual(len(main_rows), 2)
        self.assertTrue(all("record" not in r for r in main_rows))
        self.assertEqual([r["error_type"] for r in trace_rows], ["multi_turn:force_terminated"] * 2)
        self.assertEqual({r["id"] for r in trace_rows}, {r["id"] for r in main_rows})

    def test_sign_test(self):
        self.assertEqual(sign_test([1, 1, 1, 0], [1, 1, 1, 0]), {"wins": 0, "losses": 0, "p_value": 1.0})
        # 9 wins, 1 loss: two-sided p = 2 * 11 / 1024
        result = sign_test([1] * 9 + [0], [0] * 9 + [1])
        self.assertEqual((result["wins"], result["losses"]), (9, 1))
        self.assertAlmostEqual(result["p_value"], 22 / 1024)

    def test_reports_only_the_test_sets_categories_and_keeps_other_rows(self):
        adapter = BFCLSystemPromptAdapter("m", 1)
        run_one = lambda example, system_prompt: {"id": example["entry"]["id"], "category": example["category"],
                                                  "score": 1.0, "record": {}}
        new = [{"category": "multi_turn_miss_func", "entry": {"id": f"multi_turn_miss_func_{i}"}, "ground_truth": None}
               for i in range(2)]
        with tempfile.TemporaryDirectory() as tmp, patch.object(adapter, "run_one", side_effect=run_one):
            path = Path(tmp) / "rollouts.jsonl"
            evaluate(adapter, {"none": ("", None)}, _examples(), 1, path, 1)  # an earlier two-category run
            summary = evaluate(adapter, {"none": ("", None)}, new, 1, path, 1)
            self.assertEqual(list(summary["none"]["test_accuracy"]), ["multi_turn_miss_func"])
            self.assertEqual(len(path.read_text().splitlines()), 6)


if __name__ == "__main__":
    unittest.main()
